"""The public demo of the support agent: the shop, the chat, a phone and the staff pages under one address. One Postgres inside the container, one schema for each visitor.

    python -m demo.live          (PORT, PUBLIC_URL)

With ANTHROPIC_API_KEY set, the real AI answers visitors. DEMO_DAILY_USD limits all visitors together, until the server restarts, so set a limit at Anthropic as well.
"""

import html
import itertools
import json
import os
import re
import secrets
import shutil
import tempfile
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

import psycopg
import uvicorn
from fastapi import Body, Depends
from fastapi.responses import HTMLResponse, RedirectResponse

from sandbox.run import temporary_postgres
from sandbox.vendors import CONVERSATIONS, Vendors
from shop import orders_api, site
from support import settings
from support.app import create_app
from support.db import Db
from support.knowledge import Embedder
from support.look import e, table

from . import known
from .rooms import Page, Room, Rooms

NUMBERED = {"messages": "n", "events": "id", "outbox": "id"}  # tables that count by themselves, and the column
PHONE, OWNER, HIS_ORDER = "33639980029", "Jonas", "70477"  # the phone in the demo belongs to a sample customer
SHOWN = 10  # rows of each list on the page about the other systems


def page(key: str) -> Page:
    ai = "The AI: the sample conversations were prepared in advance, and your own messages get a simple program with fixed rules. It looks up orders, books calls and quotes the documents, but it does not really understand you. In the real system, Claude answers."
    return Page(
        title="Support agent for the web and WhatsApp",
        summary="An assistant answers customers of an online shop, day and night. It looks up orders, saves leads, books calls and hands over to a person, on the website and on WhatsApp. The shop, Rocaille, and its customers are fictional.",
        entries={"shop": "Open the shop", "staff": "Open the staff pages"},
        try_this=[
            f"In the shop, click Help and ask “Where is my order?”. Use order {HIS_ORDER} with jonas.evrard@mail.example, then try it with a wrong address.",
            "Ask to talk to a person, then answer the customer yourself on the staff pages.",
            "Continue the chat on WhatsApp with the link under the chat. A phone opens in a new tab.",
        ],
        real=["The search in the shop's documents, with the real search model", "Every check: who may see an order, no reply without a source, no invented numbers", "Moving a chat from the website to WhatsApp, handoffs, bookings"],
        stand_in=([] if key else [ai]) + ["WhatsApp, Slack, Google Sheets and the calendar"],
        code="https://github.com/luqman304/support-agent-web-whatsapp",
        accent="#1f7a55",
    )


PHONE_PAGE = """<!doctype html><html lang=en><head><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1"><title>A customer's phone</title><style>
*{box-sizing:border-box}body{margin:0;font:16px/1.45 system-ui,sans-serif;background:#eceff1;color:#1b2622;display:flex;flex-wrap:wrap;gap:30px;justify-content:center;padding:28px 16px}
.phone{width:380px;max-width:100%;height:min(720px,calc(100dvh - 56px));background:#efe9df;border:9px solid #1b2622;border-radius:34px;display:flex;flex-direction:column;overflow:hidden}
.top{background:#24584a;color:#fff;padding:12px 16px}.top small{display:block;opacity:.9}#list{flex:1;overflow-y:auto;padding:14px;display:flex;flex-direction:column;gap:8px}
.b{max-width:84%;padding:8px 12px;border-radius:11px;background:#fff;white-space:pre-wrap;overflow-wrap:anywhere}.b.me{align-self:flex-end;background:#d3f3d6}.b button{display:block;width:100%;margin-top:7px;padding:8px;border:1px solid #b9c7c0;border-radius:8px;background:#fff;color:#1f6b53;font:inherit;cursor:pointer}
form{display:flex;gap:8px;padding:10px;background:#f5f2ec}textarea{flex:1;font:inherit;height:46px;resize:none;border:1px solid #9fb0a7;border-radius:10px;padding:10px;background:#fff;color:inherit}form button{border:0;border-radius:10px;background:#24584a;color:#fff;font:inherit;padding:0 16px;cursor:pointer}
aside{max-width:340px}h1{font-size:1.35rem;margin:6px 0 10px}aside a{color:#1f6b53}:focus-visible{outline:3px solid #e0a100;outline-offset:2px}@media(max-width:820px){.phone{order:1;height:78dvh}aside{order:2}}</style></head><body>
<main class=phone aria-label="Phone"><div class=top><b>Rocaille</b><small>Messages, a stand-in for WhatsApp</small></div><div id=list role=log aria-live=polite tabindex=0></div><form><textarea maxlength=2000 aria-label="Write a message" placeholder="Write a message">TEXT</textarea><button>Send</button></form></main>
<aside><h1>The phone of OWNER, a customer</h1><p>Messages from this phone are handled like real WhatsApp messages: saved first, then answered after two seconds, so that several short messages get one answer.</p><p>OWNER ordered number ORDER from this phone number. Ask “where is my order ORDER?”. No email address is needed, because the number fits the order.</p><p><a href="/">Shop</a> &nbsp; <a href="/admin">Staff pages</a> &nbsp; <a href="/demo/outside">What Slack, the sheet and the calendar received</a></p></aside>
<script>const list=document.querySelector('#list'),box=document.querySelector('textarea');let seen='';
const post=(b)=>fetch('/demo/phone',{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify(b)}).then(load);
async function load(){const r=await fetch('/demo/phone/messages').catch(()=>0);if(!r)return;if(!r.ok){list.textContent='Your copy of the demo has ended. Please open the start page again.';return}const t=await r.text();if(t===seen)return;seen=t;list.replaceChildren();
for(const m of JSON.parse(t)){const b=document.createElement('div');b.className='b '+(m.me?'me':'');b.append(m.text);for(const k of m.buttons||[]){const x=Object.assign(document.createElement('button'),{textContent:k.title});x.onclick=()=>post({button:k.id,title:k.title});b.append(x)}list.append(b)}list.scrollTop=list.scrollHeight}
document.querySelector('form').onsubmit=(e)=>{e.preventDefault();const t=box.value.trim();if(t){box.value='';post({text:t})}};box.onkeydown=(e)=>{if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing){e.preventDefault();document.querySelector('form').requestSubmit()}};
if(box.value)history.replaceState(0,'','/demo/phone');box.focus();load();setInterval(load,1000)</script></body></html>"""


def outside(app, v: Vendors) -> None:
    """Pages that exist only in the demo: a customer's phone, and what the other systems received."""
    look, desk, mine = app.state.look, app.state.desk, []  # mine: what the visitor typed on the phone, and how many messages had arrived before
    links = [("/admin", "Back to the conversations"), ("/", "Shop"), ("/demo/phone", "A customer's phone"), ("/demo/outside", "Slack, sheet and calendar")]

    @app.get("/demo/phone")
    @app.get("/demo/phone/{number}")
    def phone(number: str = "", text: str = ""):
        return HTMLResponse(PHONE_PAGE.replace("TEXT", html.escape(text[:500])).replace("OWNER", OWNER).replace("ORDER", HIS_ORDER))

    def inbox() -> list[dict]:
        with v.lock:
            return [m for m in v.wa_sent if m["to"] == PHONE]

    @app.get("/demo/phone/messages", include_in_schema=False)
    def messages():
        out, theirs = [], inbox()
        for i in range(len(theirs) + 1):
            out += [{"me": True, "text": text} for text, before in mine if before == i]
            if i < len(theirs):
                m = theirs[i]
                asks = m["type"] == "interactive"
                out.append({"text": m["interactive"]["body"]["text"] if asks else m["text"]["body"], "buttons": [b["reply"] for b in m["interactive"]["action"]["buttons"]] if asks else []})
        return out

    # The fixed address must win over /demo/phone/{number}.
    app.router.routes.sort(key=lambda r: getattr(r, "path", "") == "/demo/phone/{number}")

    @app.post("/demo/phone")
    def write(text: str = Body("", max_length=2000), button: str = Body("", max_length=40), title: str = Body("", max_length=40)):
        kind = {"type": "interactive", "interactive": {"button_reply": {"id": button, "title": title}}} if button else {"type": "text", "text": {"body": text}}
        if button or text.strip():
            mine.append((title if button else text.strip(), len(inbox())))
            desk.from_whatsapp({"from": PHONE, "id": f"wamid.{secrets.token_hex(8)}"} | kind)
        return {"sent": True}

    @app.get("/demo/outside", dependencies=[Depends(look.staff)])
    def received():
        with v.lock:
            posts, events = list(v.slack_posts), sorted(v.events.values(), key=lambda x: x["start"]["dateTime"])
            sheets = {t: [rows[r] for r in sorted(rows)] for t, rows in v.sheets.items()}

        def slack(p: dict) -> str:
            parts = [f"<b>{e(b['text']['text'])}</b>" if b["type"] == "header" else html.escape(html.unescape(b["text"]["text"])) for b in p.get("blocks") or [{"type": "section", "text": {"text": p["text"]}}]]
            text = re.sub(r"&lt;(https?://\S+?)\|(.+?)&gt;", r"<a href='\1'>\2</a>", "\n".join(parts))
            return "<div class=card style='margin-bottom:10px;padding:14px 18px;max-width:820px'>" + re.sub(r"\*(.+?)\*", r"<b>\1</b>", text).replace("\n", "<br>").replace(":warning:", "⚠️") + "</div>"

        when = lambda x: datetime.fromisoformat(x["start"]["dateTime"]).astimezone(desk.s.tz).strftime("%a %d %b, %H:%M")  # noqa: E731
        body = f"<p>Stand-ins that speak the same language as the real services. Newest first.</p><h2>Slack</h2>{''.join(map(slack, posts[:-6:-1])) or '<p class=card>No messages.</p>'}"
        body += "<h2>Calendar of the team</h2>" + table(["When", "Call", "Details"], [[e(when(x)), e(x["summary"]), e(x["description"].partition("\n")[0])] for x in events], "No calls yet. Ask the chat for a phone call.")
        for name, rows in sheets.items():
            if len(rows) > 1:
                body += f"<h2>Google Sheet, tab {e(name)}</h2><div class=sheet>{table(rows[0], [[e(str(c)[:90]) for c in r] for r in rows[:0:-1][:SHOWN]])}</div>"
        return look.page("What Slack, the sheet and the calendar received", body, links)

    @app.get("/demo/shop")
    def to_shop():
        return RedirectResponse("/", 303)


def serve(app) -> str:
    """The shop's product list and the order API run on their own inside addresses, as they would at a client's."""
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.02)
    return f"http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}"


def create(uri: str, folder: Path, embed: Embedder, url: str, key: str = "", daily_usd: float = 1.0, **rooms_options) -> tuple[Rooms, Callable[[], None]]:
    """The demo, and a function that fills the sample data every room is copied from."""
    first, numbers, spent = Vendors(), itertools.count(1), {}
    os.environ |= {"ORDER_API_KEY": first.env(folder)["ORDER_API_KEY"], "AGENT_URL": url}
    site.NOTE = "<a href='/demo'>Public demo</a> of a fictional shop. The chat is under Help. See also the <a href='/admin'>staff pages</a>, a <a href='/demo/phone'>customer's phone</a> and <a href='/demo/outside'>what the other systems received</a>."
    shop, orders = serve(site.app), serve(orders_api.app)

    def service(place: Path, schema: str, v: Vendors, clock=None, ai: str = ""):
        place.mkdir(parents=True, exist_ok=True)
        env = v.env(place) | {
            "PUBLIC_URL": url, "SHOP_URL": url, "SHOP_API_URL": shop, "ORDER_API_URL": orders, "WIDGET_ORIGINS": url, "WHATSAPP_LINK_URL": f"{url}/demo/phone", "DATABASE_URL": uri, "DATABASE_SCHEMA": schema, "SECRET_KEY": secrets.token_hex(16),
            "SAMPLE_NOTE": "[Public demo](/demo) with a fictional shop. Open the [shop with the chat](/demo/shop), a [customer's phone](/demo/phone), or [Slack, the sheet and the calendar](/demo/outside)." + ("" if ai else " No paid AI is connected."),
        }  # fmt: skip
        s = settings.load(env | ({"ANTHROPIC_API_KEY": ai, "ANTHROPIC_URL": ""} if ai else {}))
        s.config["daily_budget_usd"] = daily_usd if ai else 1e9
        v.usage = dict.fromkeys(v.usage, 0)  # the stand-in costs nothing, and the staff pages must not say otherwise
        app = create_app(s, clock=clock, embed=embed, background=False)
        app.state.db.idle.maxsize = 1  # each open connection is a Postgres process, and memory is short here
        own = app.state.desk.spent_today

        def spent_by_everybody() -> float:
            today = datetime.now(UTC).date()
            spent[today, schema] = own()
            return sum(usd for (day, _), usd in list(spent.items()) if day == today)

        if ai:
            app.state.desk.spent_today = spent_by_everybody
        return app

    def build(entry: str):
        schema = f"room{next(numbers)}"
        place, v = folder / schema, Vendors(like=first)
        db = Db(uri, schema)
        with db.transaction() as c:  # before the app starts, so that it finds the documents already indexed
            for t in ["conversations", "messages", "events", "chunks", "leads", "handoffs", "calls", "counters", "outbox"]:
                c.execute(f"INSERT INTO {t} {'OVERRIDING SYSTEM VALUE' if t in NUMBERED else ''} SELECT * FROM sample.{t}")
            for t, column in NUMBERED.items():
                c.execute(f"SELECT setval(pg_get_serial_sequence('{schema}.{t}', '{column}'), (SELECT max({column}) FROM {t}))")
        db.close()
        app = service(place, schema, v, ai=key)
        desk = app.state.desk
        outside(app, v)
        writer = threading.Thread(target=desk._replies, daemon=True)  # its own thread, so a slow answer does not keep other visitors waiting
        writer.start()

        async def both(scope, receive, send):
            path = scope["path"]
            in_shop = path in ("/", "/api/products") or path.startswith(("/products/", "/policies/"))
            await (site.app if in_shop else app)(scope, receive, send)

        def close():
            desk.stop.set()
            desk.wake.set()
            writer.join(20)
            desk.spent_today()  # what this room cost stays in the total
            app.state.db.close()
            v.close()
            with psycopg.connect(uri, autocommit=True) as c:
                c.execute(f"DROP SCHEMA {schema} CASCADE")
            shutil.rmtree(place, ignore_errors=True)

        return Room(both, lambda: desk.deliver() or desk.tick(), close), "/admin" if entry == "staff" else "/", {"staff": app.state.look.ticket("Demo visitor")}

    rooms = Rooms(page(key), build, secure=url.startswith("https"), **rooms_options)

    def prepare() -> None:
        past = [timedelta(0)]
        app = service(folder / "sample", "sample", first, clock=lambda: datetime.now(UTC) - past[0])
        desk, db = app.state.desk, app.state.db
        desk.sync_products()

        def settle():
            while db.one("SELECT 1 AS x FROM conversations WHERE answer_at IS NOT NULL") or db.one("SELECT 1 AS x FROM outbox WHERE status='waiting'"):
                db.rows("UPDATE conversations SET answer_at=%s WHERE answer_at IS NOT NULL", desk.now())
                db.rows("UPDATE outbox SET next_at=%s WHERE status='waiting'", desk.now())
                desk.answer_next()
                desk.deliver()

        talks = sorted(CONVERSATIONS.values(), key=lambda c: json.dumps(c["turns"]))  # mixed, always in the same order
        for i, c in enumerate(talks):
            past[0] = timedelta(hours=2.6 * (len(talks) - i))
            token = desk.start("fr" if re.search(r"\b(?:je|est|la|le|ma)\b", c["turns"][0]["say"], re.I) else "en", c["id"]) if c["channel"] == "web" else ""
            for k, t in enumerate(c["turns"]):
                if token:
                    desk.from_web(token, t["say"], f"{c['id']}-{k}")
                else:
                    desk.from_whatsapp({"from": c["channel"], "id": f"{c['id']}-{k}", "type": "text", "text": {"body": t["say"]}})
                settle()
            row = db.one("SELECT * FROM conversations ORDER BY customer_at DESC LIMIT 1")
            db.rows("UPDATE conversations SET rating_asked_at=%s WHERE id=%s", desk.now(), row["id"])
            if i % 3 == 0 and row["outcome"] in ("answered", "action completed"):  # some customers rated the chat
                desk.rate(row, "ok" if i == 9 else "good", "whatsapp" if row["wa"] else "web")
                settle()
        db.close()
        rooms.ready.set()

    return rooms, prepare


def setup(url: str) -> tuple[Rooms, Callable[[], None]]:
    folder = Path(tempfile.mkdtemp(prefix="support-demo-"))
    postgres = temporary_postgres(folder)
    embed = Embedder(os.environ.get("FASTEMBED_CACHE", ""), os.environ.get("SEARCH_MODEL_FOLDER", ""))
    return create(postgres.get_uri(), folder, embed, url, os.environ.get("ANTHROPIC_API_KEY", ""), float(os.environ.get("DEMO_DAILY_USD", "1")))


def main() -> None:
    port = int(os.environ.get("PORT", "8053"))
    url = (os.environ.get("PUBLIC_URL") or os.environ.get("RENDER_EXTERNAL_URL") or f"http://127.0.0.1:{port}").rstrip("/")
    known.use(known.load())
    rooms, prepare = setup(url)
    threading.Thread(target=prepare, daemon=True).start()
    print(f"Open {url}", flush=True)
    uvicorn.run(rooms, host="0.0.0.0" if os.environ.get("PORT") else "127.0.0.1", port=port, log_level="warning", proxy_headers=True, forwarded_allow_ips="*")


if __name__ == "__main__":
    main()
