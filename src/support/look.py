"""The frame around all staff pages: sign-in, navigation, tables and style."""

import base64
import binascii
import hashlib
import hmac
import html
import re
import time
from contextvars import ContextVar
from pathlib import Path

from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

CSS = Path(__file__).with_name("style.css").read_text()
HERE: ContextVar[tuple[str, str]] = ContextVar("here", default=("", "/"))  # who is signed in, and the address of this page
HOURS = 12
TRIES, PAUSE = 10, 900  # wrong passwords from one address, seconds


def e(value) -> str:
    return html.escape(str(value if value is not None else ""))


class SignInNeeded(Exception):
    pass


class Look:
    """Everyone on the team shares one password. The name they type is recorded with each decision."""

    def __init__(self, app: FastAPI, brand: str, password: str, secure: bool, sample: str = ""):
        self.brand, self.password, self.secure, self.sample = brand, password, secure, sample
        self.key = hashlib.sha256(b"sign-in " + password.encode()).digest()  # a new password signs everybody out
        self.wrong: dict[str, list[float]] = {}
        app.add_middleware(Remember, look=self)
        app.add_exception_handler(SignInNeeded, lambda request, _: self.sign_in_page(str(request.url).removeprefix(str(request.base_url).rstrip("/")) if request.method == "GET" else "/"))

        @app.post("/sign-in")
        def sign_in(request: Request, name: str = Form("", max_length=200), password: str = Form("", max_length=500), to: str = Form("/", max_length=500)):
            name, address = name.strip()[:60], request.client.host if request.client else "?"
            to = to if to.startswith("/") and not to.startswith(("//", "/\\")) else "/"
            if self.locked(address):
                return self.sign_in_page(to, "Too many wrong passwords. Please try again in 15 minutes.", name, 429)
            if not name or not self.right(password, address):
                return self.sign_in_page(to, "This password is not right." if name else "Please type your name.", name)
            answer = RedirectResponse(to, 303)
            answer.set_cookie("staff", self.ticket(name), max_age=HOURS * 3600, httponly=True, samesite="lax", secure=self.secure)
            return answer

        @app.get("/sign-in")
        def sign_in_address():
            return RedirectResponse("/", 303)

        @app.post("/sign-out")
        def sign_out():
            answer = RedirectResponse("/", 303)
            answer.delete_cookie("staff")
            return answer

    # ---- who is it ----
    def locked(self, address: str) -> bool:
        return len([t for t in self.wrong.get(address, []) if t > time.time() - PAUSE]) >= TRIES

    def right(self, password: str, address: str) -> bool:
        if hmac.compare_digest(password.encode(), self.password.encode()):
            return True
        if len(self.wrong) > 5000:
            self.wrong.clear()
        self.wrong[address] = [t for t in self.wrong.get(address, []) if t > time.time() - PAUSE] + [time.time()]
        return False

    def ticket(self, name: str) -> str:
        text = f"{base64.urlsafe_b64encode(name.encode()).decode()}.{int(time.time()) + HOURS * 3600}"
        return f"{text}.{hmac.new(self.key, text.encode(), hashlib.sha256).hexdigest()}"

    def who(self, request: Request) -> str:
        """The name from the cookie, or from a user name and password sent with the request, for scripts."""
        text, _, sign = request.cookies.get("staff", "").rpartition(".")
        if text and hmac.compare_digest(sign.encode(), hmac.new(self.key, text.encode(), hashlib.sha256).hexdigest().encode()):
            name, _, until = text.partition(".")
            if int(until) > time.time():
                return base64.urlsafe_b64decode(name).decode()
        kind, _, value = request.headers.get("authorization", "").partition(" ")
        address = request.client.host if request.client else "?"
        if kind.lower() == "basic" and not self.locked(address):
            try:
                name, _, password = base64.b64decode(value).decode().partition(":")
            except (binascii.Error, UnicodeDecodeError):
                return ""
            return (name[:60] or "staff") if self.right(password, address) else ""
        return ""

    def staff(self) -> str:
        """For Depends(): the name of the person, or the sign-in page."""
        if not (name := HERE.get()[0]):
            raise SignInNeeded
        return name

    # ---- pages ----
    def frame(self, title: str, inside: str, status: int, script: str = "") -> HTMLResponse:
        icon = f"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'%3E%3Crect width='32' height='32' rx='8' fill='%23445'/%3E%3Ctext x='16' y='23' font-size='19' font-family='sans-serif' font-weight='700' fill='white' text-anchor='middle'%3E{e(self.brand[:1])}%3C/text%3E%3C/svg%3E"
        links = re.sub(r"\[([^\]]+)\]\((/[\w/-]*)\)", r"<a href='\2'>\1</a>", e(self.sample))  # [text](/page) in the note becomes a link
        sample = f"<div class=sample>{links}</div>" if self.sample else ""
        return HTMLResponse(f"""<!doctype html><html lang=en><head><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1"><title>{e(title)} | {e(self.brand)}</title><link rel=icon href="{icon}"><style>{CSS}</style></head>
<body>{inside.replace("<!--sample-->", sample, 1)}{f"<script>{script}</script>" if script else ""}</body></html>""", status, headers={"cache-control": "no-store", "x-frame-options": "DENY", "referrer-policy": "same-origin"})  # fmt: skip

    def page(self, title: str, body: str, links: list[tuple[str, str]], status: int = 200, at: str = "", notes: str = "", script: str = "") -> HTMLResponse:
        """`links`: address and text of the navigation. `at`: the one to highlight, otherwise the closest to this address."""
        name, path = HERE.get()
        at = at or max((u for u, _ in links if path == u or path.startswith(u.rstrip("/") + "/")), key=len, default="")
        nav = "".join(f"<a href='{e(u)}'{' aria-current=page' if u == at else ''}>{t}</a>" for u, t in links)
        return self.frame(title, f"""<header class=bar><strong>{e(self.brand)}</strong><nav>{nav}</nav><form method=post action=/sign-out class=who><span>{e(name)}</span><button class=link>Sign out</button></form></header><!--sample-->
<main>{notes}<h1>{e(title)}</h1>{body}</main>""", status, script)  # fmt: skip

    def sign_in_page(self, to: str = "/", problem: str = "", name: str = "", status: int = 401) -> HTMLResponse:
        note = f"<p class='note bad' role=alert>{e(problem)}</p>" if problem else ""
        return self.frame("Sign in", f"""<!--sample--><main class=narrow><h1>{e(self.brand)}</h1><div class=card>{note}<form method=post action=/sign-in><input type=hidden name=to value="{e(to)}">
<label>Your name<input name=name required maxlength=60 autocomplete=name value="{e(name)}"{'' if name else ' autofocus'}></label><label>Password<input name=password type=password required autocomplete=current-password{' autofocus' if name else ''}></label>
<button class=main>Sign in</button></form></div><p class="quiet small">Your name is saved with every decision you make here.</p></main>""", status)  # fmt: skip


class Remember:
    """Keeps the name and the address of the current request where the pages can find them."""

    def __init__(self, app, look: Look):
        self.app, self.look = app, look

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            HERE.set((self.look.who(Request(scope)), scope["path"]))
        await self.app(scope, receive, send)


def tag(text, kind: str = "") -> str:
    """A small label. kind: good, bad, warn or nothing."""
    return f"<span class='tag {kind}'>{e(text)}</span>" if text else ""


def table(columns: list[str], rows: list[list], empty: str = "Nothing here yet.") -> str:
    """Cells are HTML. A column that starts with '#' holds numbers. On a phone, every row becomes a card."""
    if not rows:
        return f"<p class='card quiet'>{empty}</p>"
    names = [(c.lstrip("#"), " class=n" if c.startswith("#") else "") for c in columns]
    head = "".join(f"<th{k}>{c}</th>" for c, k in names)
    body = "".join("<tr>" + "".join(f"<td{k} data-l='{e(c)}'>{v}</td>" for (c, k), v in zip(names, r, strict=True)) + "</tr>" for r in rows)
    return f"<div class=wrap><table class=cards><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>"


def figures(items: list[tuple]) -> str:
    return "<div class=figures>" + "".join(f"<div><b>{e(v)}</b>{e(t)}</div>" for v, t in items) + "</div>"
