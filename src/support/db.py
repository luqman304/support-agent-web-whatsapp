"""Postgres access. Works with Supabase or any Postgres that has pgvector."""

import json
import logging
import queue
from contextlib import contextmanager

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

# Own schema: Supabase publishes the "public" schema through its web API, and customer conversations must not be there.
SCHEMA = """
CREATE TABLE IF NOT EXISTS conversations (
  id TEXT PRIMARY KEY, created_at TIMESTAMPTZ NOT NULL, language TEXT NOT NULL, client TEXT NOT NULL,
  session TEXT DEFAULT '', wa TEXT DEFAULT '', moved_at TIMESTAMPTZ,      -- web session, WhatsApp number, when it moved from web to WhatsApp
  name TEXT DEFAULT '', email TEXT DEFAULT '', phone TEXT DEFAULT '',
  outcome TEXT DEFAULT '', rating TEXT DEFAULT '', rating_asked_at TIMESTAMPTZ,
  with_staff BOOLEAN DEFAULT FALSE, closed BOOLEAN DEFAULT FALSE,
  customer_at TIMESTAMPTZ, answer_at TIMESTAMPTZ, busy_until TIMESTAMPTZ, attempts INT DEFAULT 0  -- answer_at: a reply is due from this time on
);
CREATE INDEX IF NOT EXISTS conversations_wa ON conversations (wa, customer_at);
CREATE INDEX IF NOT EXISTS conversations_client ON conversations (client, created_at);
CREATE TABLE IF NOT EXISTS messages (
  n BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY, conversation TEXT NOT NULL REFERENCES conversations ON DELETE CASCADE, at TIMESTAMPTZ NOT NULL,
  role TEXT NOT NULL, channel TEXT NOT NULL, text TEXT NOT NULL, kind TEXT DEFAULT '', sources JSONB DEFAULT '[]', external TEXT UNIQUE, problem TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS messages_conversation ON messages (conversation, n);
CREATE TABLE IF NOT EXISTS events (
  id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY, at TIMESTAMPTZ NOT NULL, conversation TEXT REFERENCES conversations ON DELETE CASCADE,
  step TEXT NOT NULL, detail JSONB NOT NULL DEFAULT '{}', error TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS events_step ON events (step, at);
CREATE TABLE IF NOT EXISTS chunks (
  id TEXT PRIMARY KEY, titles JSONB NOT NULL, url TEXT NOT NULL, text TEXT NOT NULL, hash TEXT NOT NULL, embedding vector(384) NOT NULL
);
CREATE TABLE IF NOT EXISTS leads (
  n INT PRIMARY KEY, conversation TEXT, at TIMESTAMPTZ NOT NULL, email TEXT NOT NULL, name TEXT DEFAULT '', product TEXT NOT NULL, kind TEXT NOT NULL, UNIQUE (email, product, kind)
);
CREATE TABLE IF NOT EXISTS handoffs (
  n INT PRIMARY KEY, conversation TEXT UNIQUE REFERENCES conversations ON DELETE CASCADE, at TIMESTAMPTZ NOT NULL, reason TEXT NOT NULL, summary TEXT NOT NULL, question TEXT NOT NULL,
  contact TEXT DEFAULT '', notified_at TIMESTAMPTZ, done_at TIMESTAMPTZ, done_by TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS calls (
  start_at TIMESTAMPTZ PRIMARY KEY, conversation TEXT, event TEXT NOT NULL, name TEXT NOT NULL, phone TEXT NOT NULL, topic TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS counters (name TEXT PRIMARY KEY, n INT NOT NULL);
CREATE TABLE IF NOT EXISTS codes (code TEXT PRIMARY KEY, conversation TEXT NOT NULL REFERENCES conversations ON DELETE CASCADE, until TIMESTAMPTZ NOT NULL);
CREATE TABLE IF NOT EXISTS outbox (
  id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY, dedupe TEXT UNIQUE NOT NULL, kind TEXT NOT NULL, payload JSONB NOT NULL, status TEXT NOT NULL DEFAULT 'waiting',
  attempts INT DEFAULT 0, next_at TIMESTAMPTZ NOT NULL, error TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS outbox_waiting ON outbox (next_at) WHERE status = 'waiting';
"""


class Db:
    def __init__(self, url: str, schema: str = "support"):
        self.url, self.schema, self.idle = url, schema, queue.LifoQueue(8)
        with psycopg.connect(url, autocommit=True, prepare_threshold=None) as c:
            if not c.execute("SELECT 1 FROM pg_extension WHERE extname='vector'").fetchone():
                c.execute("CREATE EXTENSION vector")
            c.execute(f"CREATE SCHEMA IF NOT EXISTS {schema}")
        with self.transaction() as c:
            c.execute("SELECT pg_advisory_xact_lock(7203)")  # two copies starting together must not create the tables twice
            c.execute(SCHEMA)

    def _connect(self):
        # autocommit: a single statement is its own transaction. No prepared statements, so connection poolers work.
        c = psycopg.connect(self.url, autocommit=True, prepare_threshold=None, row_factory=dict_row, connect_timeout=10)
        c.execute(f"SET search_path = {self.schema}, public, extensions")
        return c

    @contextmanager
    def connection(self):
        try:
            c = self.idle.get_nowait()
            if c.closed or c.broken:
                c = self._connect()
        except queue.Empty:
            c = self._connect()
        try:
            yield c
        except psycopg.Error:
            c.close()
            raise
        finally:
            try:
                if not c.closed:
                    self.idle.put_nowait(c)
            except queue.Full:
                c.close()

    @contextmanager
    def transaction(self):
        with self.connection() as c, c.transaction():
            yield c

    def rows(self, sql: str, *args) -> list[dict]:
        for last in (False, True):
            try:
                with self.connection() as c:
                    done = c.execute(sql, args)
                    return done.fetchall() if done.description else []
            except psycopg.OperationalError:  # an idle connection the server closed. A new one is tried once, for reads only.
                if last or not sql.lstrip().upper().startswith("SELECT"):
                    raise
        return []

    def one(self, sql: str, *args) -> dict | None:
        found = self.rows(sql, *args)
        return found[0] if found else None

    def close(self) -> None:
        while not self.idle.empty():
            self.idle.get_nowait().close()


def log(c, at, conversation: str | None, step: str, detail: dict | None = None, error: str = "") -> None:
    c.execute("INSERT INTO events (at, conversation, step, detail, error) VALUES (%s,%s,%s,%s,%s)", (at, conversation, step, Jsonb(detail or {}), error[:500]))
    if error:
        logging.warning("%s failed: %s", step, error[:200])


def enqueue(c, at, dedupe: str, kind: str, payload: dict, again: bool = False) -> None:
    """One row per dedupe key. With again, a finished row is opened again with the new content."""
    json.dumps(payload)
    then = "UPDATE SET payload=excluded.payload, status='waiting', attempts=0, next_at=excluded.next_at" if again else "NOTHING"
    c.execute(f"INSERT INTO outbox (dedupe, kind, payload, next_at) VALUES (%s,%s,%s,%s) ON CONFLICT (dedupe) DO {then}", (dedupe, kind, Jsonb(payload), at))


def next_number(c, name: str) -> int:
    """1, 2, 3 without gaps. It is also the row in the Sheet, so a number is never used twice."""
    return c.execute("INSERT INTO counters VALUES (%s, 1) ON CONFLICT (name) DO UPDATE SET n = counters.n + 1 RETURNING n", (name,)).fetchone()["n"]
