"""Clients for the shop, WhatsApp, Slack, Google Calendar and Google Sheets."""

import json
import threading
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

import httpx
import jwt


class ServiceError(Exception):
    def __init__(self, message: str, status: int = 0, unclear: bool = False):
        super().__init__(message)
        self.status, self.unclear = status, unclear  # unclear: no answer came back, so the work may or may not be done


def call(client: httpx.Client, method: str, url: str, *, tries: int = 2, ok=(200, 201, 202, 204), **kw) -> httpx.Response:
    for attempt in range(1, tries + 1):
        try:
            r = client.request(method, url, **kw)
        except httpx.HTTPError as e:
            error = ServiceError(f"no answer ({type(e).__name__})", unclear=not isinstance(e, httpx.ConnectError | httpx.ConnectTimeout))
        else:
            if r.status_code in ok:
                return r
            error = ServiceError(f"HTTP {r.status_code}: {r.text[:300]}", r.status_code)
            if r.status_code < 500 and r.status_code != 429:
                raise error
        if attempt < tries:
            time.sleep(0.3 * attempt)
    raise error


class Shop:
    """The client's shop. For Shopify or WooCommerce, only this class changes: it must return the same fields."""

    def __init__(self, s):
        self.orders, self.site = s.get("ORDER_API_URL").rstrip("/"), (s.get("SHOP_API_URL") or s.get("SHOP_URL")).rstrip("/")
        self.headers = {"Authorization": f"Bearer {s.get('ORDER_API_KEY')}"}
        self.http = httpx.Client(timeout=httpx.Timeout(5, connect=2))

    def order(self, number: str) -> dict | None:
        try:
            return call(self.http, "GET", f"{self.orders}/orders/{quote(number, safe='')}", headers=self.headers).json()
        except ServiceError as e:
            if e.status == 404:
                return None
            raise

    def products(self) -> list[dict]:
        return call(self.http, "GET", f"{self.site}/api/products").json()


class WhatsApp:
    def __init__(self, s):
        self.url = f"{s.get('WHATSAPP_URL', 'https://graph.facebook.com/v23.0')}/{s.get('WHATSAPP_PHONE_ID')}/messages"
        self.headers = {"Authorization": f"Bearer {s.get('WHATSAPP_TOKEN')}"}
        self.http = httpx.Client(timeout=15)

    def send(self, to: str, text: str, ref: str, buttons: list | None = None) -> None:
        """`ref` comes back in the delivery report, so a send whose answer was lost can be recognised."""
        body = {"messaging_product": "whatsapp", "recipient_type": "individual", "to": to, "biz_opaque_callback_data": ref}
        if buttons:
            choices = [{"type": "reply", "reply": {"id": k, "title": v}} for k, v in buttons]
            body |= {"type": "interactive", "interactive": {"type": "button", "body": {"text": text}, "action": {"buttons": choices}}}
        else:
            body |= {"type": "text", "text": {"body": text[:4096], "preview_url": False}}
        call(self.http, "POST", self.url, tries=1, headers=self.headers, json=body)


class Slack:
    def __init__(self, s):
        self.url, self.channel = s.get("SLACK_URL", "https://slack.com") + "/api/chat.postMessage", s.get("SLACK_CHANNEL")
        self.headers = {"Authorization": f"Bearer {s.get('SLACK_BOT_TOKEN')}"}
        self.http = httpx.Client(timeout=10)

    def post(self, text: str, blocks: list | None = None) -> None:
        body = {"channel": self.channel, "text": text, "unfurl_links": False} | ({"blocks": blocks} if blocks else {})
        r = call(self.http, "POST", self.url, tries=1, headers=self.headers, json=body).json()
        if not r.get("ok"):  # Slack answers 200 even when it refuses
            raise ServiceError(f"Slack: {r.get('error')}")


class Google:
    """Service account access. The client shares only the calendar and the sheet this system needs."""

    SCOPES = "https://www.googleapis.com/auth/calendar https://www.googleapis.com/auth/spreadsheets"
    TABS = {"Leads": ["Number", "Date", "Email", "Name", "Product", "Wants", "Conversation"],
            "Handoffs": ["Number", "Date", "Reason", "Contact", "Question", "Summary", "Conversation"]}  # fmt: skip

    def __init__(self, s):
        self.account = json.loads(Path(s.get("GOOGLE_SERVICE_ACCOUNT_FILE")).read_text())
        self.calendar = s.get("GOOGLE_CALENDAR_ID")
        self.calendar_url = s.get("GOOGLE_CALENDAR_URL", "https://www.googleapis.com/calendar/v3")
        self.sheet_url = f"{s.get('GOOGLE_SHEETS_URL', 'https://sheets.googleapis.com/v4')}/spreadsheets/{s.get('GOOGLE_SHEET_ID')}"
        self.http = httpx.Client(timeout=httpx.Timeout(6, connect=2))
        self.lock, self.token, self.expires, self.ready = threading.Lock(), "", 0.0, False

    def _headers(self) -> dict:
        with self.lock:
            if time.time() > self.expires - 60:
                now, uri = int(time.time()), self.account["token_uri"]
                claim = {"iss": self.account["client_email"], "scope": self.SCOPES, "aud": uri, "iat": now, "exp": now + 3600}
                form = {"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": jwt.encode(claim, self.account["private_key"], algorithm="RS256")}
                body = call(self.http, "POST", uri, data=form).json()
                self.token, self.expires = body["access_token"], time.time() + body["expires_in"]
            return {"Authorization": f"Bearer {self.token}"}

    def busy(self, start: datetime, end: datetime) -> list[tuple[datetime, datetime]]:
        body = {"timeMin": start.isoformat(), "timeMax": end.isoformat(), "items": [{"id": self.calendar}]}
        found = call(self.http, "POST", f"{self.calendar_url}/freeBusy", headers=self._headers(), json=body).json()["calendars"].get(self.calendar, {"errors": [{"reason": "missing"}]})
        if found.get("errors"):  # Google answers 200 with an error per calendar, for example when it is no longer shared
            raise ServiceError(f"calendar not readable: {found['errors'][0].get('reason')}")
        return [(datetime.fromisoformat(b["start"]), datetime.fromisoformat(b["end"])) for b in found["busy"]]

    def _events(self) -> str:
        return f"{self.calendar_url}/calendars/{quote(self.calendar, safe='')}/events"

    def insert(self, event: dict) -> None:
        """We choose the event id, so repeating a request whose answer was lost cannot create a second event."""
        try:
            call(self.http, "POST", self._events(), headers=self._headers(), json=event)
        except ServiceError as e:
            if e.status != 409:
                raise

    def remove(self, event_id: str) -> None:
        call(self.http, "DELETE", f"{self._events()}/{event_id}", ok=(200, 204, 404, 410), headers=self._headers())

    def write(self, tab: str, row: int, values: list) -> None:
        """Always the same row for the same record, so writing twice changes nothing. RAW: customer text can never run as a formula."""
        if not self.ready:
            have = call(self.http, "GET", self.sheet_url, headers=self._headers(), params={"fields": "sheets.properties.title"}).json()
            titles = {x["properties"]["title"] for x in have.get("sheets", [])}
            new = [{"addSheet": {"properties": {"title": t}}} for t in self.TABS if t not in titles]
            if new:
                call(self.http, "POST", self.sheet_url + ":batchUpdate", headers=self._headers(), json={"requests": new})
            for name, columns in self.TABS.items():
                self._put(name, 1, columns)
            self.ready = True
        self._put(tab, row, values)

    def _put(self, tab: str, row: int, values: list) -> None:
        cells = f"{tab}!A{row}"
        body = {"range": cells, "majorDimension": "ROWS", "values": [values]}
        call(self.http, "PUT", f"{self.sheet_url}/values/{cells}", headers=self._headers(), params={"valueInputOption": "RAW"}, json=body)
