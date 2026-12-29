import hashlib
import hmac
import itertools
import json
import os
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pgserver
import pytest
import uvicorn
from fastapi.testclient import TestClient

from sandbox.vendors import Vendors
from support import settings
from support.app import create_app
from support.knowledge import Embedder

CACHE = Path(__file__).resolve().parents[2] / ".tooling" / "fastembed_cache"
IDS = itertools.count(1)


@pytest.fixture(scope="session")
def vendors():
    return Vendors()


@pytest.fixture(scope="session")
def postgres(tmp_path_factory):
    """A real Postgres with pgvector, only for the tests. TEST_DATABASE_URL uses an existing one instead."""
    if os.environ.get("TEST_DATABASE_URL"):
        yield os.environ["TEST_DATABASE_URL"]
        return
    server = pgserver.get_server(tmp_path_factory.mktemp("pg"))
    yield server.get_uri()
    server.cleanup()


@pytest.fixture(scope="session")
def embed():
    """The real search model, loaded once."""
    return Embedder(os.environ.get("FASTEMBED_CACHE") or (str(CACHE) if CACHE.exists() else ""))


def serve(app) -> str:
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.02)
    return f"http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}"


@pytest.fixture(scope="session")
def shop_urls():
    os.environ["ORDER_API_KEY"] = "sandbox-orders"
    from shop import orders_api, site

    return serve(site.app), serve(orders_api.app)


class Support:
    """The whole service with a clock that can be moved. The shop, its order API and Postgres are real, the outside accounts are stand-ins."""

    def __init__(self, vendors, tmp, postgres, embed, shop_urls, **extra):
        self.v, self.embed, self.skip = vendors, embed, timedelta(0)
        self.env = vendors.env(tmp) | {
            "PUBLIC_URL": "https://assistant.example", "DATABASE_URL": postgres, "DATABASE_SCHEMA": f"t{next(IDS)}_{os.getpid()}", "SHOP_URL": shop_urls[0], "ORDER_API_URL": shop_urls[1],
            "WIDGET_ORIGINS": "https://shop.example", **extra,
        }  # fmt: skip
        self.start()

    def start(self):
        self.s = settings.load(self.env)
        self.app = create_app(self.s, clock=lambda: datetime.now(UTC) + self.skip, embed=self.embed, background=False)
        self.http = TestClient(self.app, follow_redirects=False)
        self.db, self.desk = self.app.state.db, self.app.state.desk
        self.desk.agent.client.max_retries = 0
        self.desk.sync_products()

    def settle(self):
        """Lets all waiting work happen now."""
        for _ in range(6):
            self.db.rows("UPDATE conversations SET answer_at=%s WHERE answer_at IS NOT NULL", self.desk.now())
            self.db.rows("UPDATE outbox SET next_at=%s WHERE status='waiting'", self.desk.now())
            busy = self.desk.answer_next()
            if not self.desk.deliver() and not busy:
                break

    def web(self, text, token=None, settle=True, key=None):
        token = token or self.http.post("/api/start", json={"language": "en"}).json()["token"]
        r = self.http.post("/api/messages", json={"text": text, "id": key or f"message-{next(IDS)}"}, headers={"authorization": f"Bearer {token}"})
        assert r.status_code == 202, r.text
        if settle:
            self.settle()
        return token

    def read(self, token, after=0):
        return self.http.get(f"/api/messages?after={after}", headers={"authorization": f"Bearer {token}"}).json()

    def last(self, token):
        return self.read(token)["messages"][-1]

    def webhook(self, value, secret="sandbox-app"):
        data = {"object": "whatsapp_business_account", "entry": [{"changes": [{"value": {"metadata": {"phone_number_id": "555"}} | value}]}]}
        body = json.dumps(data).encode()
        return self.http.post("/whatsapp", content=body, headers={"x-hub-signature-256": "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()})

    def wa(self, number, text=None, settle=True, key=None, **message):
        message = message or {"type": "text", "text": {"body": text}}
        r = self.webhook({"messages": [{"from": number, "id": key or f"wamid.{next(IDS)}"} | message]})
        assert r.status_code == 200, r.text
        if settle:
            self.settle()
        return r

    def talk(self, c):
        """Plays one scripted conversation. Returns the row and every reply of the assistant."""
        token, self.skip = None, self.skip + timedelta(minutes=5)  # the limit per visitor and hour also counts here
        for t in c["turns"]:
            if c["channel"] == "web":
                token = self.web(t["say"], token)
            else:
                self.wa(c["channel"], t["say"])
        row = self.db.one("SELECT * FROM conversations WHERE id=(SELECT conversation FROM messages WHERE role='customer' AND text=%s ORDER BY n DESC LIMIT 1)", c["turns"][-1]["say"])
        return row, self.db.rows("SELECT * FROM messages WHERE conversation=%s AND role='assistant' ORDER BY n", row["id"])

    def admin(self, path, **form):
        auth = ("marie", "sandbox-admin")
        if not form:
            return self.http.get(path, auth=auth)
        token = self.http.get(path.rsplit("/", 1)[0], auth=auth).text.split("name=token value=")[1].split(">")[0]
        return self.http.post(path, data=form | {"token": token}, auth=auth)


@pytest.fixture
def make(vendors, tmp_path, postgres, embed, shop_urls):
    vendors.reset()
    made = []

    def build(**kw):
        made.append(Support(vendors, tmp_path, postgres, embed, shop_urls, **kw))
        return made[-1]

    yield build
    for x in made:
        x.db.rows(f"DROP SCHEMA {x.env['DATABASE_SCHEMA']} CASCADE")
        x.db.close()


@pytest.fixture
def shop(make):
    return make()


@pytest.fixture
def no_orders(shop):
    """The order API is off: nothing listens at its address."""
    shop.desk.shop.orders = "http://127.0.0.1:9"
    shop.desk.shop.http = httpx.Client(timeout=2)
    return shop
