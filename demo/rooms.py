"""A public demo in which every visitor gets a private copy of the app, with the sample data. It disappears after a while.

So visitors can use every button, also upload and approve, and nobody sees what others do. The app itself does not know that it is a demo.
"""

import html
import logging
import re
import secrets
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from urllib.parse import parse_qs

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse


@dataclass
class Room:
    app: Callable  # the ASGI app of this visitor
    tick: Callable[[], object]  # does the background work once, returns something true if there was any
    close: Callable[[], None]
    used: float = field(default_factory=time.monotonic)


@dataclass
class Page:
    title: str
    summary: str
    entries: dict[str, str]  # key: text on the button
    try_this: list[str]
    real: list[str]
    stand_in: list[str]
    code: str  # address of the source code
    accent: str = "#0d5c63"


CSS = """:root{--ink:#1c2630;--soft:#5a6875;--line:#dbe1e7;--back:#f6f7f9;--card:#fff;--main:ACCENT;--main-ink:#fff;color-scheme:light}@media (prefers-color-scheme:dark){:root{--ink:#e7ecf0;--soft:#a2b0bc;--line:#33404b;--back:#12181d;--card:#1b242b;color-scheme:dark}}
*{box-sizing:border-box}body{margin:0;font:17px/1.6 system-ui,-apple-system,"Segoe UI",sans-serif;color:var(--ink);background:var(--back)}main{max-width:760px;margin:0 auto;padding:9vh 20px 60px}h1{font-size:2rem;line-height:1.2;margin:0 0 12px}h2{font-size:1.05rem;margin:0 0 8px}p{margin:0 0 16px}.soft{color:var(--soft)}
form{display:flex;flex-wrap:wrap;gap:10px;margin:24px 0 10px}button{font:inherit;font-weight:600;padding:12px 20px;border-radius:9px;border:1px solid var(--main);background:var(--main);color:var(--main-ink);cursor:pointer}button+button{background:var(--card);color:var(--ink);border-color:var(--line)}button:hover{filter:brightness(1.08)}button:disabled{opacity:.6}
:focus-visible{outline:3px solid var(--main);outline-offset:2px}.boxes{display:grid;grid-template-columns:repeat(auto-fit,minmax(280px,1fr));gap:14px;margin:26px 0}.boxes section:first-child{grid-column:1/-1}.boxes section{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:18px 20px}ul{margin:0;padding-left:20px}li{margin-bottom:6px}a{color:inherit}.note{background:#fff3df;color:#8a4b00;padding:10px 14px;border-radius:9px}"""
SCRIPT = "document.querySelector('form').addEventListener('submit',()=>setTimeout(()=>{document.querySelectorAll('button').forEach(b=>b.disabled=true);document.querySelector('#wait').textContent='Preparing your private copy. This takes a few seconds, or up to a minute if nobody was here for a while.'},0))"


class Rooms:
    def __init__(self, page: Page, build: Callable[[str], tuple[Room, str, dict[str, str]]], secure: bool, most: int = 6, minutes: int = 30, patience: float = 60):
        """`build(entry)` makes a room and returns it with the first path to open and cookies to set, for example a sign-in. `patience`: how long a visitor waits while the demo starts."""
        self.page, self.build, self.secure, self.most, self.seconds, self.patience = page, build, secure, most, minutes * 60, patience
        self.rooms: dict[str, Room] = {}
        self.lock, self.stop, self.ready = threading.Lock(), threading.Event(), threading.Event()

    # ---- rooms ----
    def _start(self, entry: str):
        """A new room, or None if every place is taken by somebody who is active."""
        with self.lock:
            while len(self.rooms) >= self.most:
                oldest = min(self.rooms, key=lambda k: self.rooms[k].used)
                if time.monotonic() - self.rooms[oldest].used < 300:
                    return None
                self._close(oldest)
            room, path, cookies = self.build(entry)
            token = secrets.token_urlsafe(24)
            self.rooms[token] = room
        return token, path, cookies

    def _close(self, token: str) -> None:
        room = self.rooms.pop(token)
        try:
            room.close()
        except Exception as e:
            logging.warning("closing a room: %s: %s", type(e).__name__, e)

    def work(self) -> None:
        """One thread does the background work of all rooms and removes those that nobody uses any more."""
        while not self.stop.is_set():
            busy = False
            for token, room in list(self.rooms.items()):
                if time.monotonic() - room.used > self.seconds:
                    with self.lock:
                        if token in self.rooms:
                            self._close(token)
                    continue
                try:
                    busy = bool(room.tick()) or busy
                except Exception as e:
                    logging.warning("room: %s: %s", type(e).__name__, e)
            self.stop.wait(0.05 if busy else 0.7)

    # ---- web ----
    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":
            while True:
                message = await receive()
                if message["type"] == "lifespan.startup":
                    threading.Thread(target=self.work, daemon=True).start()
                    await send({"type": "lifespan.startup.complete"})
                else:
                    self.stop.set()
                    for token in list(self.rooms):
                        self._close(token)
                    await send({"type": "lifespan.shutdown.complete"})
                    return
        if scope["type"] != "http":
            return
        request = Request(scope, receive)
        path, room = request.url.path, self.rooms.get(request.cookies.get("room", ""))
        if path == "/demo/health":
            response = JSONResponse({"status": "ok" if self.ready.is_set() else "starting"})
        elif path == "/demo" or (not room and path == "/"):
            response = self._landing()
        elif path == "/demo/start" and request.method == "POST":
            entry = parse_qs((await request.body()).decode()).get("as", [""])[0]
            if entry not in self.page.entries:
                response = self._landing()
            elif not await run_in_threadpool(self.ready.wait, self.patience):
                response = self._landing("The demo is still starting. Please try again in a few seconds.")
            elif not (made := await run_in_threadpool(self._start, entry)):
                response = self._landing("All places in the demo are taken at the moment. Please try again in a few minutes.")
            else:
                token, first, cookies = made
                response = RedirectResponse(first, 303)
                for name, value in {"room": token, **cookies}.items():
                    response.set_cookie(name, value, httponly=True, samesite="lax", secure=self.secure)
        elif room:
            room.used = time.monotonic()
            return await room.app(scope, receive, send)
        elif "/api/" in path:
            response = JSONResponse({"error": "Your copy of the demo has ended. Open the start page to get a new one."}, 401)
        else:
            response = RedirectResponse("/demo", 303)
        await response(scope, receive, send)

    def _landing(self, note: str = "") -> HTMLResponse:
        p, e = self.page, html.escape
        points = lambda items: "<ul>" + "".join(f"<li>{e(x)}</li>" for x in items) + "</ul>"  # noqa: E731
        buttons = "".join(f"<button name=as value='{e(k)}'>{e(t)}</button>" for k, t in p.entries.items())
        body = f"""<!doctype html><html lang=en><head><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1"><title>{e(p.title)}</title><meta name=description content="{e(p.summary)}"><style>{CSS.replace("ACCENT", p.accent)}</style></head><body><main>
<h1>{e(p.title)}</h1><p>{e(p.summary)}</p>{f'<p class=note role=alert>{e(note)}</p>' if note else ''}<form method=post action=/demo/start>{buttons}</form><p id=wait class=soft role=status>You get a private copy with sample data. It is deleted after {self.seconds // 60} minutes without use, or earlier when the demo is full.</p>
<div class=boxes><section><h2>Try this</h2>{points(p.try_this)}</section><section><h2>Real in this demo</h2>{points(p.real)}</section><section><h2>Replaced by a stand-in</h2>{points(p.stand_in)}</section></div>
<p><a href="{e(p.code)}">Source code, tests and measured results</a></p></main><script>{SCRIPT}</script></body></html>"""  # fmt: skip
        return HTMLResponse(re.sub(r"\n+", "\n", body), headers={"cache-control": "no-store"})
