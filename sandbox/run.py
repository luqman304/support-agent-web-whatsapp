"""Starts everything on this computer: the shop, its order API, the assistant and a temporary Postgres. No accounts are needed.

    python -m sandbox.run

Shop with the chat: http://127.0.0.1:8032     Staff pages: http://127.0.0.1:8030/admin (any name, password "sandbox-admin")
With ANTHROPIC_API_KEY set, the real AI answers. Without it, a simple program with fixed rules does (demo/simple_agent.py).
"""

import atexit
import os
import shutil
import signal
import sys
import tempfile
import threading
import time
from pathlib import Path

import pgserver
import uvicorn
from pgserver import postgres_server

from .vendors import CONVERSATIONS, Vendors


def temporary_postgres(folder: Path):
    """A Postgres that ends together with this program, also when the program is terminated from outside."""
    # pgserver waits ten seconds for the start. A free host with a tenth of a processor can need longer.
    os.environ.setdefault("PGCTLTIMEOUT", "300")
    control = postgres_server.pg_ctl
    postgres_server.pg_ctl = lambda args, **options: control(args, **options | {"timeout": 300})
    try:
        postgres = pgserver.get_server(folder / "pg")
    finally:
        postgres_server.pg_ctl = control
    atexit.register(lambda: (postgres.cleanup(), shutil.rmtree(folder, ignore_errors=True)))
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))  # without this, the line above would not run
    return postgres


def main() -> None:
    v, tmp = Vendors(), Path(tempfile.mkdtemp(prefix="support-"))
    postgres = temporary_postgres(tmp)
    key = os.environ.get("ANTHROPIC_API_KEY")
    env = v.env(tmp) | {
        "PUBLIC_URL": "http://127.0.0.1:8030", "DATABASE_URL": postgres.get_uri(), "SHOP_URL": "http://127.0.0.1:8032", "ORDER_API_URL": "http://127.0.0.1:8031", "WIDGET_ORIGINS": "http://127.0.0.1:8032",
        "FASTEMBED_CACHE": os.environ.get("FASTEMBED_CACHE", ""), **({"ANTHROPIC_API_KEY": key, "ANTHROPIC_URL": os.environ.get("ANTHROPIC_URL", "")} if key else {}),
    }  # fmt: skip
    os.environ |= {"ORDER_API_KEY": env["ORDER_API_KEY"], "AGENT_URL": env["PUBLIC_URL"]}
    from shop import orders_api, site
    from support import settings
    from support.app import create_app

    for app, port in ((orders_api.app, 8031), (site.app, 8032)):
        server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
        threading.Thread(target=server.run, daemon=True).start()
        while not server.started:
            time.sleep(0.05)
    app = create_app(settings.load(env))
    if os.environ.get("FILL"):  # sample conversations for the staff pages
        app.state.desk.sync_products()
        for c in CONVERSATIONS.values():
            token = app.state.desk.start("en", c["id"]) if c["channel"] == "web" else ""
            for i, t in enumerate(c["turns"]):
                if token:
                    app.state.desk.from_web(token, t["say"], f"{c['id']}-{i}")
                else:
                    app.state.desk.from_whatsapp({"from": c["channel"], "id": f"{c['id']}-{i}", "type": "text", "text": {"body": t["say"]}})
                while app.state.desk.answer_next():
                    pass
    print("Shop: http://127.0.0.1:8032   Staff: http://127.0.0.1:8030/admin", flush=True)
    uvicorn.run(app, host="127.0.0.1", port=8030, log_level="warning")


if __name__ == "__main__":
    main()
