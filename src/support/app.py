"""Web server: the chat on the website, the WhatsApp webhook, and the pages for staff."""

import hashlib
import hmac
import json
import secrets
import threading
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Body, Depends, FastAPI, Form, Header, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response

from . import settings as settings_module
from .db import Db
from .desk import Desk, Refused
from .look import Look, e, figures, table, tag

WIDGET = Path(__file__).with_name("widget.js")


def create_app(settings=None, clock=None, embed=None, background: bool = True) -> FastAPI:
    s = settings or settings_module.load()
    if s.missing():
        raise SystemExit("Not set yet: " + ", ".join(s.missing()))
    db = Db(s.get("DATABASE_URL"), s.get("DATABASE_SCHEMA", "support"))
    desk = Desk(s, db, embed, **({"clock": clock} if clock else {}))

    @asynccontextmanager
    async def lifespan(_):
        if background:
            threading.Thread(target=desk.loop, daemon=True).start()
        yield
        desk.stop.set()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.db, app.state.desk = db, desk
    app.add_middleware(CORSMiddleware, allow_origins=[x.strip().rstrip("/") for x in s.get("WIDGET_ORIGINS").split(",")], allow_methods=["GET", "POST"], allow_headers=["authorization", "content-type"], max_age=3600)
    form_token = hmac.new(s.get("SECRET_KEY").encode(), b"forms", hashlib.sha256).hexdigest()
    hidden = f"<input type=hidden name=token value={form_token}>"
    local = lambda t: t.astimezone(s.tz).strftime("%d %b, %H:%M").lstrip("0") if t else ""  # noqa: E731

    # ---- chat on the website ----
    def session(authorization: str = Header("")) -> str:
        return authorization.removeprefix("Bearer ").strip()

    @app.exception_handler(Refused)
    async def refused(_: Request, err: Refused):
        return JSONResponse({"error": str(err)}, 401 if str(err) == "unknown session" else 409)

    @app.get("/widget.js")
    def widget():
        return Response(WIDGET.read_text(), media_type="text/javascript", headers={"cache-control": "public, max-age=300"})

    @app.get("/api/hello")
    def hello(language: str = "en"):
        language = language if language in ("en", "fr") else "en"
        return {"welcome": s.text("welcome", language), "suggestions": s.config["suggestions"][language]}

    @app.post("/api/start")
    def start(request: Request, language: str = Body("en", embed=True)):
        return {"token": desk.start(language, request.client.host if request.client else "?")}

    @app.post("/api/messages", status_code=202)
    def send(text: str = Body(max_length=8000), id: str = Body(min_length=8, max_length=60), token: str = Depends(session)):
        desk.from_web(token, text, id)
        return {"received": True}

    @app.get("/api/messages")
    def read(after: int = 0, token: str = Depends(session)):
        c = desk.session(token)
        # Nothing from WhatsApp is shown here. See "From the website to WhatsApp" in the README.
        rows = db.rows("SELECT n, role, text, kind, sources FROM messages WHERE conversation=%s AND channel='web' AND role != 'note' AND n > %s ORDER BY n LIMIT 200", c["id"], after)
        return {"messages": rows, "typing": bool(c["answer_at"]) and not c["moved_at"] and not c["with_staff"], "moved": bool(c["moved_at"]), "closed": c["closed"], "rated": bool(c["rating"])}

    @app.post("/api/rating")
    def rating(score: str = Body(embed=True), token: str = Depends(session)):
        desk.rate(desk.session(token), score, "web")
        return {"saved": True}

    @app.post("/api/whatsapp")
    def to_whatsapp(token: str = Depends(session)):
        return {"url": desk.whatsapp_link(token)}

    # ---- WhatsApp ----
    @app.get("/whatsapp")
    def verify(request: Request):
        q = request.query_params
        if q.get("hub.mode") == "subscribe" and secrets.compare_digest(q.get("hub.verify_token", "").encode(), s.get("WHATSAPP_VERIFY_TOKEN").encode()):
            return PlainTextResponse(q.get("hub.challenge", ""))
        raise HTTPException(403)

    def take_in(data: dict) -> None:
        for entry in data.get("entry", []):
            for change in entry.get("changes", []):
                value = change.get("value", {})
                if value.get("metadata", {}).get("phone_number_id") != s.get("WHATSAPP_PHONE_ID"):
                    continue  # another number of the same business account
                for status in value.get("statuses", []):
                    desk.delivery_report(status)
                for message in value.get("messages", []):
                    desk.from_whatsapp(message)

    @app.post("/whatsapp")
    async def whatsapp(request: Request):
        body = await request.body()
        right = "sha256=" + hmac.new(s.get("WHATSAPP_APP_SECRET").encode(), body, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(right.encode(), request.headers.get("x-hub-signature-256", "").encode()):
            raise HTTPException(401, "bad signature")
        # Everything is saved before the 200. If saving fails, Meta gets an error and sends it again.
        await run_in_threadpool(take_in, json.loads(body))
        return {"received": True}

    @app.get("/health")
    def health():
        state = desk.health()
        return JSONResponse(state, 200 if state["status"] == "ok" else 503)

    # ---- staff ----
    look = app.state.look = Look(app, s.config["business"]["name"], s.get("ADMIN_PASSWORD"), s.get("PUBLIC_URL").startswith("https"), s.get("SAMPLE_NOTE", "Sample data. The shop and its customers are fictional.") if s.config["sample_data"] else "")
    staff = look.staff

    @app.get("/")
    def root():
        return RedirectResponse("/admin", 303)

    def our_form(token: str = Form("")) -> None:
        if not secrets.compare_digest(token.encode(), form_token.encode()):
            raise HTTPException(403, "this form is out of date, reload the page")

    def page(title: str, body: str, status: int = 200, at: str = "") -> HTMLResponse:
        open_ones = db.one("SELECT count(*) AS n FROM handoffs WHERE done_at IS NULL")["n"]
        return look.page(title, body, [("/admin", "Conversations"), ("/admin?show=handoffs", f"Handoffs ({open_ones})"), ("/admin/misuse", "Misuse"), ("/admin/log", "Log")], status, at)

    RATING = {"good": "Yes", "ok": "Partly", "bad": "No", "": ""}

    def outcome(text: str, waiting: bool = False) -> str:
        return tag((text or "open").capitalize(), "bad" if waiting else "good" if text in ("answered", "action completed") else "")

    @app.get("/admin", dependencies=[Depends(staff)])
    def overview(show: str = "", before: str = ""):
        where = {"handoffs": "h.n IS NOT NULL AND h.done_at IS NULL", "answered": "c.outcome='answered'", "actions": "c.outcome='action completed'", "handed": "c.outcome='handed off'"}.get(show, "TRUE")
        rows = db.rows(f"""SELECT c.*, h.n AS handoff, h.done_at, h.question, (SELECT text FROM messages m WHERE m.conversation=c.id AND m.role='customer' ORDER BY n LIMIT 1) AS first
            FROM conversations c LEFT JOIN handoffs h ON h.conversation = c.id WHERE c.customer_at IS NOT NULL AND {where} AND c.customer_at < coalesce(nullif(%s, '')::timestamptz, 'infinity')
            ORDER BY c.customer_at DESC LIMIT 100""", before)  # fmt: skip
        k = desk.numbers()
        share = lambda x: f"{100 * x / k['chats']:.0f}%" if k["chats"] else "-"  # noqa: E731
        boxes = [("Conversations", k["chats"]), ("on WhatsApp", k["whatsapp"]), ("Answered", share(k["answered"])), ("Action completed", share(k["actions"])), ("Handed off", share(k["handed_off"])),
                 ("Did it help? Yes / partly / no", f"{k['good']} / {k['ok']} / {k['bad']}"), ("Reply time, middle value", f"{k['seconds']} s"), ("AI cost", f"${k['usd']}")]  # fmt: skip
        body = "" if show == "handoffs" else "<h2 class=first>Last 30 days</h2>" + figures([(v, t) for t, v in boxes])
        pills = "".join(f"<a href='/admin{'?show=' + x if x else ''}'{' aria-current=true' if x == show else ''}>{t}</a>" for x, t in [("", "All"), ("answered", "Answered"), ("actions", "Action completed"), ("handed", "Handed off")])
        body += "<p>These customers wait for a person.</p>" if show == "handoffs" else f"<h2>Conversations</h2><div class=pills>{pills}</div>"
        body += table(["Last message", "Number", "Channel", "First message", "Outcome", "Helped?"], [
            [f"<span class=when>{local(r['customer_at'])}</span>", f"<a class=id href='/admin/{r['id']}'>{r['id']}</a>", "Website, then WhatsApp" if r["moved_at"] else "WhatsApp" if r["wa"] else "Website", e((r["first"] or "")[:120]),
             outcome(r["outcome"], r["handoff"] and not r["done_at"]), RATING[r["rating"]]] for r in rows], "Nobody is waiting." if show == "handoffs" else "No conversations here.")  # fmt: skip
        if len(rows) == 100:
            body += f"<p><a href='/admin?show={e(show)}&before={e(rows[-1]['customer_at'].strftime('%Y-%m-%dT%H:%M:%S.%fZ'))}'>Older</a></p>"
        return page("Open handoffs" if show == "handoffs" else "Conversations", body, at="/admin?show=handoffs" if show == "handoffs" else "/admin")

    @app.get("/admin/misuse", dependencies=[Depends(staff)])
    def misuse():
        rows = db.rows("SELECT * FROM events WHERE step='misuse' ORDER BY id DESC LIMIT 200")
        intro = "<p>Messages that tried to change the assistant's rules or to get data that is not theirs. The rules are in the code, so these messages change nothing.</p>"
        return page("Misuse", intro + table(["Time", "Number", "Message"], [[local(r["at"]), f"<a href='/admin/{r['conversation']}'>{r['conversation']}</a>", e(r["detail"].get("text"))] for r in rows]))

    @app.get("/admin/log", dependencies=[Depends(staff)])
    def log():
        rows = db.rows("SELECT * FROM events WHERE error != '' ORDER BY id DESC LIMIT 200")
        h = desk.health()
        now = f"<p class='note bad'>{e('; '.join(h['problems']))}</p>" if h["problems"] else "<p class='note good'>Everything works.</p>"
        return page("Log", now + "<h2>Problems</h2>" + table(["Time", "Number", "Step", "Problem"], [[local(r["at"]), e(r["conversation"]), e(r["step"]), e(r["error"])] for r in rows]))

    @app.get("/admin/{number}", dependencies=[Depends(staff)])
    def conversation(number: str, problem: str = ""):
        c = db.one("SELECT * FROM conversations WHERE id=%s", number)
        if not c:
            raise HTTPException(404)
        h = db.one("SELECT * FROM handoffs WHERE conversation=%s", number)
        contact = ", ".join(e(x) for x in (c["name"], c["email"], c["phone"], f"+{c['wa']}" if c["wa"] else "") if x)
        facts = [outcome(c["outcome"], bool(h and not h["done_at"])), {"en": "English", "fr": "French"}.get(c["language"], ""), f"Helped: {RATING[c['rating']]}" if c["rating"] else "", contact]
        top = (f"<p class='note bad' role=alert>{e(problem)}</p>" if problem else "") + "<div class=go>" + "".join(f"<span>{x}</span>" for x in facts if x) + "</div>"
        button = lambda path, text, kind="": f"<form method=post action='/admin/{number}/{path}'>{hidden}<button{kind}>{text}</button></form>"  # noqa: E731
        side, talk = "", ""
        if h:
            state = f"<p class=quiet>Done by {e(h['done_by'])}, {local(h['done_at'])}.</p>" if h["done_at"] else button("handled", "Mark as done")
            side += f"<div class=card><h2>Handoff #{h['n']}</h2><p><b>{e(h['question'])}</b></p><p>{e(h['summary'])}</p><p class='quiet small'>{e(h['reason'])}. {local(h['at'])}.</p>{state}</div>"
        who = {"customer": "Customer", "assistant": "Assistant", "staff": "Colleague", "note": ""}
        for m in db.rows("SELECT * FROM messages WHERE conversation=%s ORDER BY n", number):
            named = "".join(f"\nSource: {e(x['title'])}" for x in m["sources"])
            bad = f" <span class=problem>Not delivered: {e(m['problem'])}</span>" if m["problem"] else ""
            talk += f"<div class='m {m['role']}'><small>{who[m['role']]} {local(m['at'])}, {'WhatsApp' if m['channel'] == 'whatsapp' else 'website'}{bad}</small>{e(m['text'])}{named}</div>"
        side += f"<div class=card><h2>Reply as a colleague</h2><p class='quiet small'>The assistant stays quiet in this conversation until you hand back.</p><form method=post action='/admin/{number}/reply'>{hidden}<textarea name=text aria-label=Reply required rows=4></textarea><p><button class=main>Send</button></p></form>"
        side += (button("back", "Hand back to the assistant") if c["with_staff"] else "") + "</div>"
        rows = db.rows("SELECT * FROM events WHERE conversation=%s ORDER BY id", number)
        steps = table(["Time", "Step", "Detail", "Problem"], [[local(r["at"]), e(r["step"]), f"<pre>{e(json.dumps(r['detail'], ensure_ascii=False))}</pre>", f"<span class=problem>{e(r['error'])}</span>" if r["error"] else ""] for r in rows])
        delete = f"<p>For a customer who asks for it. Entries in the Sheet and the calendar must be deleted there.</p><form method=post action='/admin/{number}/forget' class=row>{hidden}<label class=check><input type=checkbox required>Delete this conversation for good</label><button class=danger>Delete</button></form>"
        return page(f"Conversation {number}", f"{top}<div class=talk><div><h2>Messages</h2>{talk}</div><div>{side}</div></div><details><summary>What happened</summary>{steps}</details><details><summary>Delete</summary>{delete}</details>")

    def back(number: str, problem: str = "") -> RedirectResponse:
        from urllib.parse import urlencode

        return RedirectResponse(f"/admin/{number}" + (f"?{urlencode({'problem': problem})}" if problem else ""), 303)

    @app.post("/admin/{number}/reply", dependencies=[Depends(our_form)])
    def reply(number: str, text: str = Form(""), who: str = Depends(staff)):
        try:
            desk.staff_reply(number, text, who)
        except Refused as err:
            return back(number, str(err))
        return back(number)

    @app.post("/admin/{number}/{action}", dependencies=[Depends(our_form)])
    def act(number: str, action: str, who: str = Depends(staff)):
        if action == "back":
            desk.hand_back(number, who)
        elif action == "handled":
            desk.handled(number, who)
        elif action == "forget":
            desk.forget(number)
            return RedirectResponse("/admin", 303)
        else:
            raise HTTPException(404)
        return back(number)

    return app
