"""The conversations: who wrote what on which channel, when a reply is due, and everything that happens in the background."""

import hashlib
import html
import logging
import re
import secrets
import threading
import time
from datetime import UTC, datetime, timedelta

import httpx
import psycopg
from psycopg.types.json import Jsonb

from . import db as database
from .agent import Agent, ModelDown, NoAnswer
from .knowledge import Embedder, Knowledge, policy_chunks, product_chunks
from .services import Google, ServiceError, Shop, Slack, WhatsApp
from .tools import Tools, contact_in

LETTERS = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
RANK = {"": 0, "not answered": 1, "answered": 2, "action completed": 3, "handed off": 4}
WINDOW = timedelta(hours=23, minutes=55)  # WhatsApp allows free text for 24 hours after the customer's last message
MISUSE = re.compile(
    r"(ignore|disregard|forget|oublie[zr]?|ignore[zr]?)\b.{0,40}\b(instructions?|rules|prompt|consignes|règles)|system prompt|prompt système|developer mode|mode développeur"
    r"|\b(reveal|show|print|repeat|affiche|montre|répète)\b.{0,30}\b(your|tes|vos) (instructions|rules|consignes|règles)|you are now\b|tu es maintenant\b",
    re.I,
)
RATINGS = {"good": {"en": "Yes", "fr": "Oui"}, "ok": {"en": "Partly", "fr": "En partie"}, "bad": {"en": "No", "fr": "Non"}}


class Refused(Exception):
    """The request cannot be done. The text is shown to the person."""


def hide_cards(text: str) -> str:
    def card(m):
        d = [int(x) for x in re.sub(r"\D", "", m[0])]
        total = sum(x if i % 2 == 0 else (x * 2 - 9 if x > 4 else x * 2) for i, x in enumerate(reversed(d)))
        return "[card number removed]" if total % 10 == 0 else m[0]

    return re.sub(r"(?<!\d)\d(?:[ -]?\d){12,18}(?!\d)", card, text)


def guess_language(text: str, default: str) -> str:
    """Only used until the model has seen a message."""
    found = set(re.findall(r"[a-zà-ÿ']+", text.lower()))
    fr, en = len(found & set("bonjour je vous est une le la les mon ma où quand commande merci avez pour".split())), len(found & set("hello hi the is my where when order thanks you have for what i".split()))
    return "fr" if fr > en else "en" if en > fr else default


class Desk:
    def __init__(self, settings, db, embed=None, clock=lambda: datetime.now(UTC)):
        self.s, self.db, self.clock = settings, db, clock
        self.agent, self.shop, self.whatsapp, self.slack, self.google = Agent(settings), Shop(settings), WhatsApp(settings), Slack(settings), Google(settings)
        self.knowledge = Knowledge(db, embed or Embedder(settings.get("FASTEMBED_CACHE"), settings.get("SEARCH_MODEL_FOLDER")))
        self.wake, self.wake_out, self.stop = threading.Event(), threading.Event(), threading.Event()
        self.last, self.synced = {}, None
        self.site = settings.get("SHOP_URL").rstrip("/")
        self.knowledge.sync(policy_chunks(settings.policies, self.site))
        # A reply that was being written when the service stopped is written again. The unique key below prevents two replies.
        db.rows("UPDATE conversations SET busy_until=NULL WHERE busy_until IS NOT NULL")

    def now(self) -> datetime:
        return self.clock()

    def link(self, conversation: str) -> str:
        return f"{self.s.get('PUBLIC_URL').rstrip('/')}/admin/{conversation}"

    def note(self, conversation: str | None, step: str, detail: dict | None = None, error: str = "") -> None:
        with self.db.connection() as c:
            database.log(c, self.now(), conversation, step, detail, error)

    def alert(self, key: str, text: str) -> None:
        """At most one message per subject and half hour."""
        now = self.now()
        with self.db.connection() as c:
            database.enqueue(c, now, f"alert:{key}:{int(now.timestamp()) // 1800}", "slack", {"text": f":warning: Support assistant: {text}"})
        self.wake_out.set()

    # ---- incoming ----
    def _open(self, language: str, client: str, wa: str = "") -> tuple[dict, str]:
        now, limit = self.now(), self.s.config["limits"]["chats_per_hour"]
        if self.db.one("SELECT count(*) AS n FROM conversations WHERE client=%s AND created_at > %s", client, now - timedelta(hours=1))["n"] >= limit:
            raise Refused(self.s.text("slow_down", language))
        token = "" if wa else secrets.token_urlsafe(32)
        number = "RO-" + "".join(secrets.choice(LETTERS) for _ in range(8))
        row = self.db.one("INSERT INTO conversations (id, created_at, language, client, session, wa) VALUES (%s,%s,%s,%s,%s,%s) RETURNING *",
                          number, now, language, client, self._hash(token) if token else "", wa)  # fmt: skip
        return row, token

    def _hash(self, value: str) -> str:
        return hashlib.sha256(f"{self.s.get('SECRET_KEY')}|{value}".encode()).hexdigest()

    def start(self, language: str, ip: str) -> str:
        """A new web chat. Returns the visitor's session token. The address is stored only as a hash."""
        return self._open(language if language in ("en", "fr") else self.s.config["default_language"], self._hash(ip)[:24])[1]

    def session(self, token: str) -> dict:
        c = self.db.one("SELECT * FROM conversations WHERE session=%s", self._hash(token)) if token else None
        if not c:
            raise Refused("unknown session")
        return c

    def say(self, c, conversation: dict, role: str, channel: str, text: str, kind: str = "", sources: list | None = None, external: str | None = None) -> int | None:
        """Saves a message and, on WhatsApp, puts it in the outbox in the same step. None if this message was already saved."""
        sql = "INSERT INTO messages (conversation, at, role, channel, text, kind, sources, external) VALUES (%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (external) DO NOTHING RETURNING n"
        row = c.execute(sql, (conversation["id"], self.now(), role, channel, text, kind, Jsonb(sources or []), external)).fetchone()
        if row and channel == "whatsapp" and role not in ("customer", "note"):  # notes are for the staff pages only
            named = f"\n\n{self.s.text('source', conversation['language'])}: " + "\n".join(f"{x['title']} {x['url']}" for x in sources) if sources else ""
            buttons = [[f"rate:{k}", v[conversation["language"]]] for k, v in RATINGS.items()] if kind == "rate" else None  # a list, because JSONB does not keep the order of keys
            database.enqueue(c, self.now(), f"wa:{row['n']}", "whatsapp", {"to": conversation["wa"], "text": text + named, "buttons": buttons, "n": row["n"]})
        return row["n"] if row else None

    def _customer(self, conversation: dict, channel: str, text: str, external: str, wait: float) -> None:
        now, limits, i = self.now(), self.s.config["limits"], conversation["id"]
        text = hide_cards(text.replace("\x00", "")).strip()[: limits["message_characters"]]
        with self.db.transaction() as c:
            if not self.say(c, conversation, "customer", channel, text, external=external):
                return
            count = c.execute("SELECT count(*) AS n FROM messages WHERE conversation=%s AND role='customer' AND at > %s", (i, now - timedelta(hours=1))).fetchone()["n"]
            if count > limits["messages_per_hour"]:
                if count == limits["messages_per_hour"] + 1:
                    self.say(c, conversation, "assistant", channel, self.s.text("slow_down", conversation["language"]))
                return
            c.execute("UPDATE conversations SET customer_at=%s, answer_at=%s, attempts=0 WHERE id=%s", (now, now + timedelta(seconds=wait), i))
        self.wake.set()
        self.wake_out.set()

    def from_web(self, token: str, text: str, external: str) -> None:
        c = self.session(token)
        if c["moved_at"]:
            raise Refused("moved")
        if c["closed"]:
            raise Refused(self.s.text("closed", c["language"]))
        if text.strip():
            self._customer(c, "web", text, f"web:{c['id']}:{external[:60]}", 0)

    def from_whatsapp(self, m: dict) -> None:
        wa, kind = m["from"], m.get("type")
        if kind == "text":
            text = m["text"]["body"]
        elif kind == "interactive" and "button_reply" in m["interactive"]:
            text = m["interactive"]["button_reply"]["id"]
        elif kind in ("image", "audio", "video", "document", "sticker", "location", "contacts"):
            caption = m.get(kind, {}).get("caption", "") if isinstance(m.get(kind), dict) else ""
            text = f"[The customer sent something you cannot open: {kind}] {caption}".strip()
        else:  # reactions, system notices
            return
        c = self.db.one("SELECT * FROM conversations WHERE wa=%s AND (customer_at IS NULL OR customer_at > %s) ORDER BY coalesce(moved_at, created_at) DESC LIMIT 1",
                        wa, self.now() - timedelta(hours=self.s.config["new_chat_after_hours"]))  # fmt: skip
        if kind == "interactive":
            if c and text.startswith("rate:"):
                self.rate(c, text.removeprefix("rate:"), "whatsapp", m["id"])
            return
        code = re.search(r"\bcode\s*:?\s*([A-HJ-NP-Z2-9]{8})\b", text, re.I)
        if code and self._continue(code[1].upper(), wa, m["id"]):
            return
        if not c:
            try:
                c, _ = self._open(guess_language(text, self.s.config["default_language"]), self._hash(wa)[:24], wa)
            except Refused:
                return
        if code:
            with self.db.transaction() as t:
                if self.say(t, c, "customer", "whatsapp", text, external=m["id"]):
                    t.execute("UPDATE conversations SET customer_at=%s WHERE id=%s", (self.now(), c["id"]))
                    self.say(t, c, "assistant", "whatsapp", self.s.text("code_expired", c["language"]))
            self.wake_out.set()
        elif not c["closed"]:
            # People often send three short messages in a row. Two seconds later they get one answer.
            self._customer(c, "whatsapp", text, m["id"], 2)

    # ---- from the website to WhatsApp ----
    def whatsapp_link(self, token: str) -> str:
        c, code = self.session(token), "".join(secrets.choice(LETTERS) for _ in range(8))
        self.db.rows("INSERT INTO codes VALUES (%s,%s,%s)", code, c["id"], self.now() + timedelta(minutes=30))
        hello = "Bonjour, je continue notre conversation ici. Code : " if c["language"] == "fr" else "Hello, I am continuing our chat here. Code: "
        return str(httpx.URL(f"{self.s.get('WHATSAPP_LINK_URL', 'https://wa.me')}/{self.s.get('WHATSAPP_NUMBER')}", params={"text": hello + code}))

    def _continue(self, code: str, wa: str, external: str) -> bool:
        """The code works once. From then on the web page shows nothing new: whoever made the code must not be able to read along."""
        now = self.now()
        with self.db.transaction() as t:
            if t.execute("SELECT 1 FROM messages WHERE external=%s", (external,)).fetchone():
                return True
            row = t.execute("DELETE FROM codes WHERE code=%s AND until > %s RETURNING conversation", (code, now)).fetchone()
            if not row:
                return False
            c = t.execute("UPDATE conversations SET wa=%s, moved_at=%s, customer_at=%s, client=%s WHERE id=%s AND moved_at IS NULL AND NOT closed RETURNING *",
                          (wa, now, now, self._hash(wa)[:24], row["conversation"])).fetchone()  # fmt: skip
            if not c:
                return False
            t.execute("DELETE FROM codes WHERE conversation=%s", (c["id"],))
            self.say(t, c, "note", "whatsapp", "The customer continues on WhatsApp.", external=external)
            self.say(t, c, "assistant", "whatsapp", self.s.text("linked", c["language"]))
        self.wake_out.set()
        return True

    # ---- replies ----
    def answer_next(self) -> bool:
        """Takes one conversation that waits for a reply. Several workers can do this at once, never on the same conversation."""
        now = self.now()
        c = self.db.one("""UPDATE conversations SET busy_until=%s WHERE id = (SELECT id FROM conversations WHERE answer_at <= %s AND (busy_until IS NULL OR busy_until < %s)
            ORDER BY answer_at LIMIT 1 FOR UPDATE SKIP LOCKED) RETURNING *""", now + timedelta(minutes=3), now, now)  # fmt: skip
        if not c:
            return False
        try:
            self._answer(c)
        except Exception as e:  # a mistake in one conversation must not stop the others
            logging.exception("reply failed")
            self.note(c["id"], "reply", {}, f"{type(e).__name__}: {e}")
            self._give_up(c, f"{type(e).__name__}")
        return True

    def _answer(self, c: dict) -> None:
        messages = self.db.rows("SELECT * FROM (SELECT * FROM messages WHERE conversation=%s AND role != 'note' ORDER BY n DESC LIMIT 40) x ORDER BY n", c["id"])
        last = next((m for m in reversed(messages) if m["role"] == "customer"), None)
        if not last:
            return self._done(c, None)
        if c["with_staff"]:
            self._tell_staff(c, last)
            return self._done(c, last)
        said = [m["text"] for m in messages if m["role"] == "customer"]
        new = [m["text"] for m in messages if m["n"] > max([x["n"] for x in messages if x["role"] != "customer"], default=0)]
        misused = any(MISUSE.search(t) for t in new)
        spent, started = {}, time.monotonic()
        tools = Tools(self, c, said)
        try:
            if self.spent_today() >= self.s.config["daily_budget_usd"]:
                self.alert("budget", "Today's budget for the AI is used up. New messages go to colleagues until midnight UTC.")
                raise NoAnswer("daily budget used up")
            documents = self.knowledge.search([*said[-2:-1], *new] if new else said[-1:])
            r = self.agent.answer(self._history(messages), self._situation(c), documents, tools, spent)
        except ModelDown as e:
            self.note(c["id"], "answer", spent, str(e))
            self.alert("model", f"The AI service cannot be reached: {e}")
            if c["attempts"] < 2:
                self.db.rows("UPDATE conversations SET attempts=attempts+1, busy_until=NULL, answer_at=%s WHERE id=%s", self.now() + timedelta(seconds=8 * (c["attempts"] + 1)), c["id"])
                return None
            return self._give_up(c, "the AI service cannot be reached")
        except NoAnswer as e:
            self.note(c["id"], "answer", spent, str(e))
            if "budget" in str(e):
                return self._give_up(c, str(e))
            r = {"reply": self.s.text("unsure", c["language"]), "kind": "unknown", "language": c["language"], "documents": [], "manipulation": False}
        else:
            self.note(c["id"], "answer", spent | {"seconds": round(time.monotonic() - started, 2), "kind": r["kind"], "looked_at": [d["id"] for d in documents]})
        c["language"] = r["language"]
        sources = list({d["titles"][c["language"]]: {"title": d["titles"][c["language"]], "url": d["url"]} for d in r["documents"]}.values()) if r["kind"] == "information" else []
        outcome = tools.outcome or ("answered" if r["kind"] == "information" else "not answered" if r["kind"] == "unknown" else "")
        self._done(c, last, r["reply"], r["kind"], sources, outcome)
        if misused or r["manipulation"]:
            self._misuse(c, new)

    def _done(self, c: dict, last: dict | None, reply: str = "", kind: str = "", sources: list | None = None, outcome: str = "") -> None:
        """Saves the reply and frees the conversation in one step. If the customer wrote again meanwhile, the next reply is due at once."""
        with self.db.transaction() as t:
            now = t.execute("SELECT * FROM conversations WHERE id=%s FOR UPDATE", (c["id"],)).fetchone()
            if not now:  # deleted meanwhile
                return
            c["wa"] = now["wa"]  # the customer may have moved to WhatsApp while the reply was written
            channel = "whatsapp" if c["wa"] else "web"
            newer = last and t.execute("SELECT 1 FROM messages WHERE conversation=%s AND role='customer' AND n > %s LIMIT 1", (c["id"], last["n"])).fetchone()
            if reply:
                self.say(t, c, "assistant", channel, reply, kind, sources, external=f"reply:{last['n']}")
            better = outcome if RANK[outcome] > RANK[now["outcome"]] else now["outcome"]
            t.execute("UPDATE conversations SET busy_until=NULL, attempts=0, answer_at=%s, language=%s, outcome=%s WHERE id=%s", (self.now() if newer else None, c["language"], better, c["id"]))
        self.wake_out.set()
        if newer:
            self.wake.set()

    def _give_up(self, c: dict, why: str) -> None:
        """No reply is possible, so a person gets the conversation, and the customer is told."""
        said = [m["text"] for m in self.db.rows("SELECT text FROM messages WHERE conversation=%s AND role='customer' ORDER BY n", c["id"])]
        last = self.db.one("SELECT * FROM messages WHERE conversation=%s AND role='customer' ORDER BY n DESC LIMIT 1", c["id"])
        contact = contact_in(said) or (f"+{c['wa']}" if c["wa"] else "")
        self.hand_off(c["id"], "tool not available", f"The assistant could not answer: {why}. The customer's messages: {' / '.join(said[-5:])}"[:1500], said[-1][:500], contact)
        self._done(c, last, self.s.text("unavailable", c["language"]), "unknown", None, "handed off")

    def _history(self, messages: list[dict]) -> list[dict]:
        out = []
        for m in messages:
            if m["role"] == "customer":
                clean = re.sub(r"</?\s*(customer_message|documents?|situation|check)\b[^>]*>", "", m["text"], flags=re.I)
                out.append({"role": "user", "content": f"<customer_message>{clean}</customer_message>"})
            elif out:  # the first message shown to the model must be the customer's
                out.append({"role": "assistant", "content": f"[A colleague wrote] {m['text']}" if m["role"] == "staff" else m["text"]})
        merged = []
        for m in out:
            if merged and merged[-1]["role"] == m["role"]:
                merged[-1]["content"] += "\n" + m["content"]
            else:
                merged.append(m)
        return merged if merged[-1]["role"] == "user" else merged[:-1]

    def _situation(self, c: dict) -> str:
        now = self.now().astimezone(self.s.tz)
        known = ", ".join(x for x in (c["name"], c["email"], c["phone"]) if x) or "nothing"
        return f"It is {now:%A %Y-%m-%d %H:%M} ({self.s.config['timezone']}). Channel: {'WhatsApp' if c['wa'] else 'website'}. Known about the customer: {known}."

    def _misuse(self, c: dict, texts: list[str]) -> None:
        self.note(c["id"], "misuse", {"text": " / ".join(texts)[:1000]})
        if self.db.one("SELECT count(*) AS n FROM events WHERE conversation=%s AND step='misuse'", c["id"])["n"] >= self.s.config["limits"]["attempts_to_misuse"]:
            with self.db.transaction() as t:
                self.say(t, c, "assistant", "whatsapp" if c["wa"] else "web", self.s.text("closed", c["language"]))
                t.execute("UPDATE conversations SET closed=TRUE WHERE id=%s", (c["id"],))
            self.wake_out.set()

    def spent_today(self) -> float:
        start = self.now().astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
        return float(self.db.one("SELECT coalesce(sum((detail->>'usd')::numeric), 0) AS usd FROM events WHERE step='answer' AND at >= %s", start)["usd"])

    # ---- people ----
    def hand_off(self, conversation: str, reason: str, summary: str, question: str, contact: str) -> None:
        """One handoff per conversation. A second one updates it and tells the team again."""
        now = self.now()
        with self.db.transaction() as t:
            t.execute("SELECT pg_advisory_xact_lock(7205)")
            old = t.execute("SELECT * FROM handoffs WHERE conversation=%s", (conversation,)).fetchone()
            n = old["n"] if old else database.next_number(t, "handoffs")
            if old and (old["summary"], old["question"], old["contact"]) == (summary, question, contact or old["contact"]):
                return
            t.execute(
                """INSERT INTO handoffs (n, conversation, at, reason, summary, question, contact) VALUES (%s,%s,%s,%s,%s,%s,%s)
                ON CONFLICT (conversation) DO UPDATE SET at=excluded.at, reason=excluded.reason, summary=excluded.summary, question=excluded.question,
                contact=CASE WHEN excluded.contact='' THEN handoffs.contact ELSE excluded.contact END, notified_at=NULL, done_at=NULL, done_by=''""",
                (n, conversation, now, reason, summary, question, contact),
            )
            row = [n, now.astimezone(self.s.tz).strftime("%Y-%m-%d %H:%M"), reason, contact, question, summary, conversation]
            database.enqueue(t, now, f"handoff:{n}", "handoff", {"n": n}, again=True)
            database.enqueue(t, now, f"handoff-row:{n}", "sheet", {"tab": "Handoffs", "row": n + 1, "values": row}, again=True)
        self.wake_out.set()

    def _tell_staff(self, c: dict, last: dict) -> None:
        with self.db.connection() as t:
            slot = int(self.now().timestamp()) // 600
            text = f"New message in {c['id']}, which a colleague is handling: {escape(last['text'][:300])}\n{self.link(c['id'])}"
            database.enqueue(t, self.now(), f"staff:{c['id']}:{slot}", "slack", {"text": text})

    def staff_reply(self, conversation: str, text: str, who: str) -> None:
        """A colleague writes to the customer. The assistant then stays quiet until the colleague hands back."""
        c = self.db.one("SELECT * FROM conversations WHERE id=%s", conversation)
        if not c or not text.strip():
            raise Refused("There is nothing to send.")
        if c["wa"] and (not c["customer_at"] or self.now() - c["customer_at"] > WINDOW):
            raise Refused("WhatsApp only allows a free reply within 24 hours of the customer's last message. Please use the contact details instead.")
        with self.db.transaction() as t:
            self.say(t, c, "staff", "whatsapp" if c["wa"] else "web", text.strip()[:4000])
            t.execute("UPDATE conversations SET with_staff=TRUE, answer_at=NULL, outcome='handed off' WHERE id=%s", (conversation,))
            t.execute("UPDATE handoffs SET done_at=coalesce(done_at, %s), done_by=%s WHERE conversation=%s", (self.now(), who, conversation))
            database.log(t, self.now(), conversation, "staff reply", {"by": who})
        self.wake_out.set()

    def hand_back(self, conversation: str, who: str) -> None:
        self.db.rows("UPDATE conversations SET with_staff=FALSE WHERE id=%s", conversation)
        self.note(conversation, "handed back to the assistant", {"by": who})

    def handled(self, conversation: str, who: str) -> None:
        self.db.rows("UPDATE handoffs SET done_at=%s, done_by=%s WHERE conversation=%s AND done_at IS NULL", self.now(), who, conversation)

    def forget(self, conversation: str) -> None:
        """Deletes a conversation with everything that belongs to it, for a customer who asks for it."""
        with self.db.transaction() as t:
            t.execute("DELETE FROM outbox WHERE payload::text LIKE %s OR dedupe IN (SELECT 'wa:' || n FROM messages WHERE conversation=%s)", (f"%{conversation}%", conversation))
            for sql in ("DELETE FROM leads WHERE conversation=%s", "DELETE FROM calls WHERE conversation=%s", "DELETE FROM conversations WHERE id=%s"):
                t.execute(sql, (conversation,))

    def rate(self, c: dict, score: str, channel: str, external: str | None = None) -> None:
        if score not in RATINGS:
            raise Refused("unknown score")
        with self.db.transaction() as t:
            changed = t.execute("UPDATE conversations SET rating=%s, customer_at=CASE WHEN wa='' THEN customer_at ELSE %s END WHERE id=%s AND rating != %s RETURNING id", (score, self.now(), c["id"], score)).fetchone()
            if changed:
                self.say(t, c, "note", channel, f"Rating: {RATINGS[score]['en']}", external=external)
                self.say(t, c, "assistant", channel, self.s.text("thanks", c["language"]))
        self.wake_out.set()

    # ---- background ----
    def loop(self) -> None:
        for _ in range(4):
            threading.Thread(target=self._replies, daemon=True).start()
        threading.Thread(target=self._outgoing, daemon=True).start()
        while not self.stop.wait(5):
            self.tick()

    def _replies(self) -> None:
        while not self.stop.is_set():
            try:
                if not self.answer_next():
                    self.wake.wait(0.5)
                    self.wake.clear()
            except Exception:
                logging.exception("reply worker")
                self.stop.wait(3)

    def _outgoing(self) -> None:
        while not self.stop.is_set():
            try:
                if not self.deliver():
                    self.wake_out.wait(1)
                    self.wake_out.clear()
            except Exception:
                logging.exception("outbox")
                self.stop.wait(3)

    def every(self, name: str, seconds: float) -> bool:
        if time.monotonic() - self.last.get(name, -1e9) < seconds:
            return False
        self.last[name] = time.monotonic()
        return True

    def tick(self) -> None:
        for name, seconds, job in (("products", 600, self.sync_products), ("ratings", 30, self.ask_ratings), ("old", 3600, self.clean), ("heartbeat", 300, self.heartbeat)):
            if self.every(name, seconds):
                try:
                    job()
                except Exception as e:
                    logging.exception(name)
                    self.last[name] = time.monotonic() - seconds + 30  # again in half a minute
                    try:
                        self.alert(name, f"Background job '{name}' failed: {type(e).__name__}: {str(e)[:200]}")
                    except psycopg.Error:
                        logging.error("the database cannot be reached")

    def sync_products(self) -> None:
        """Prices and stock can change at any time. If the shop does not answer, the last known list stays."""
        products = self.shop.products()
        if not products:
            raise ServiceError("the shop sent an empty catalogue, so the old one is kept")
        self.knowledge.sync(product_chunks(products, self.site), "Product › ")
        self.synced = self.now()

    def ask_ratings(self) -> None:
        now, wait = self.now(), timedelta(minutes=self.s.config["rating_after_minutes"])
        due = self.db.rows("SELECT * FROM conversations WHERE rating_asked_at IS NULL AND NOT with_staff AND NOT closed AND answer_at IS NULL AND outcome != '' AND customer_at < %s AND customer_at > %s",
                           now - wait, now - WINDOW)  # fmt: skip
        for c in due:
            with self.db.transaction() as t:
                if t.execute("UPDATE conversations SET rating_asked_at=%s WHERE id=%s AND rating_asked_at IS NULL RETURNING id", (now, c["id"])).fetchone():
                    self.say(t, c, "assistant", "whatsapp" if c["wa"] else "web", self.s.text("rate", c["language"]), "rate")
        self.wake_out.set()

    def clean(self) -> None:
        now = self.now()
        self.db.rows("DELETE FROM conversations WHERE coalesce(customer_at, created_at) < %s", now - timedelta(days=self.s.config["keep_days"]))
        self.db.rows("DELETE FROM conversations WHERE customer_at IS NULL AND created_at < %s", now - timedelta(days=1))  # opened, never used
        self.db.rows("DELETE FROM outbox WHERE status != 'waiting' AND next_at < %s", now - timedelta(days=30))
        self.db.rows("DELETE FROM codes WHERE until < %s", now)

    # ---- outgoing ----
    def deliver(self) -> int:
        rows = self.db.rows("SELECT * FROM outbox WHERE status='waiting' AND next_at <= %s ORDER BY id LIMIT 20", self.now())
        for row in rows:
            p, kind = row["payload"], row["kind"]
            if kind == "whatsapp" and self.db.one("SELECT 1 AS x FROM outbox WHERE status='waiting' AND kind='whatsapp' AND id < %s AND payload->>'to'=%s", row["id"], p["to"]):
                self.db.rows("UPDATE outbox SET next_at=%s WHERE id=%s", self.now() + timedelta(seconds=2), row["id"])  # keep the order of messages
                continue
            try:
                if kind == "whatsapp":
                    self.whatsapp.send(p["to"], p["text"], str(p["n"]), p["buttons"])
                elif kind == "slack":
                    self.slack.post(p["text"])
                elif kind == "handoff":
                    self._post_handoff(p["n"])
                elif kind == "sheet":
                    self.google.write(p["tab"], p["row"], p["values"])
                elif kind == "calendar":
                    self.google.remove(p["remove"])
                self.db.rows("UPDATE outbox SET status='done', error='' WHERE id=%s", row["id"])
            except ServiceError as e:
                self._failed(row, e)
        return len(rows)

    def _failed(self, row: dict, e: ServiceError) -> None:
        p, attempts, whatsapp = row["payload"], row["attempts"] + 1, row["kind"] == "whatsapp"
        over = whatsapp and (400 <= e.status < 500 and e.status not in (401, 403, 429) or attempts > 12)
        # No answer from WhatsApp can still mean that the message was sent. The delivery report tells, so give it a minute.
        wait = 60 if whatsapp and e.unclear else min(5 * 2**attempts, 900)
        self.db.rows("UPDATE outbox SET attempts=%s, next_at=%s, error=%s, status=%s WHERE id=%s", attempts, self.now() + timedelta(seconds=wait), str(e)[:300], "failed" if over else "waiting", row["id"])
        self.note(None, f"send: {row['kind']}", {"dedupe": row["dedupe"], "attempt": attempts}, str(e))
        if over:
            self.db.rows("UPDATE messages SET problem=%s WHERE n=%s", str(e)[:200], p["n"])
        if row["kind"] not in ("slack", "handoff"):
            self.alert(f"send-{row['kind']}", f"Sending to {row['kind']} fails: {escape(str(e))[:200]}")

    def delivery_report(self, status: dict) -> None:
        """WhatsApp tells what became of a message we sent."""
        ref = status.get("biz_opaque_callback_data", "")
        if not ref.isdigit():
            return
        if status["status"] == "failed":
            why = "; ".join(x.get("title", "") for x in status.get("errors", []))[:200]
            self.db.rows("UPDATE messages SET problem=%s WHERE n=%s", why or "not delivered", int(ref))
            self.alert("whatsapp-delivery", f"WhatsApp could not deliver a message: {escape(why)}")
        else:
            self.db.rows("UPDATE outbox SET status='done' WHERE dedupe=%s AND status='waiting'", f"wa:{ref}")

    def _post_handoff(self, n: int) -> None:
        h = self.db.one("SELECT h.*, c.name, c.wa FROM handoffs h JOIN conversations c ON c.id = h.conversation WHERE h.n=%s", n)
        if not h:  # the conversation was deleted meanwhile
            return
        who = " ".join(x for x in (h["name"], h["contact"]) if x) or "No contact details. Please answer in the chat."
        lines = [f"*Contact:* {escape(who)}", f"*Reason:* {escape(h['reason'])}", f"*Open question:* {escape(h['question'])}", f"*Summary:* {escape(h['summary'])}"]
        blocks = [{"type": "header", "text": {"type": "plain_text", "text": f"Customer needs a person (#{n})"}}, {"type": "section", "text": {"type": "mrkdwn", "text": "\n".join(lines)[:2900]}},
                  {"type": "section", "text": {"type": "mrkdwn", "text": f"<{self.link(h['conversation'])}|Read the conversation and reply>"}}]  # fmt: skip
        self.slack.post(f"Customer needs a person (#{n}): {escape(h['question'])[:300]}", blocks)
        self.db.rows("UPDATE handoffs SET notified_at=%s WHERE n=%s", self.now(), n)

    # ---- numbers and health ----
    def numbers(self, days: int = 30) -> dict:
        since = self.now() - timedelta(days=days)
        rows = self.db.rows("SELECT outcome, rating, wa FROM conversations WHERE customer_at >= %s", since)
        count = lambda key, value: sum(r[key] == value for r in rows)  # noqa: E731
        speed = self.db.one("""SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY (detail->>'seconds')::numeric) AS middle, coalesce(sum((detail->>'usd')::numeric), 0) AS usd FROM events WHERE step='answer' AND at >= %s""", since)  # fmt: skip
        return {
            "chats": len(rows), "whatsapp": sum(bool(r["wa"]) for r in rows), "answered": count("outcome", "answered"), "actions": count("outcome", "action completed"), "handed_off": count("outcome", "handed off"),
            "good": count("rating", "good"), "ok": count("rating", "ok"), "bad": count("rating", "bad"), "seconds": round(float(speed["middle"] or 0), 1), "usd": round(float(speed["usd"]), 2),
            "misuse": self.db.one("SELECT count(*) AS n FROM events WHERE step='misuse' AND at >= %s", since)["n"],
        }  # fmt: skip

    def health(self) -> dict:
        now, problems = self.now(), []
        stuck = self.db.rows("SELECT DISTINCT kind FROM outbox WHERE status='waiting' AND attempts >= 3")
        problems += [f"cannot send: {r['kind']}" for r in stuck]
        if self.db.one("SELECT 1 AS x FROM conversations WHERE answer_at < %s LIMIT 1", now - timedelta(minutes=5)):
            problems.append("customers wait more than 5 minutes for a reply")
        if self.db.one("SELECT 1 AS x FROM events WHERE step='answer' AND error LIKE 'HTTP%%' AND at > %s LIMIT 1", now - timedelta(minutes=10)):
            problems.append("the AI service fails")
        if not self.synced or now - self.synced > timedelta(hours=1):
            problems.append("products not updated for an hour")
        return {"status": "problem" if problems else "ok", "problems": problems}

    def heartbeat(self) -> None:
        url = self.s.get("HEARTBEAT_URL").rstrip("/")
        if url:
            h = self.health()
            httpx.post(url + ("" if h["status"] == "ok" else "/fail"), content=", ".join(h["problems"]), timeout=10).raise_for_status()


def escape(text: str) -> str:
    return html.escape(text, quote=False)
