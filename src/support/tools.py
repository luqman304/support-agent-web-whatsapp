"""What the assistant can do. Every rule that protects a customer is here in code. The model can ask, it cannot decide."""

import hashlib
import re
from datetime import date, datetime, timedelta

import psycopg

from . import db as database
from . import slots
from .services import ServiceError

EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
PHONE = re.compile(r"\+?\d(?:[\s.\-()]*\d){8,14}")
OFFER_PERSON = "Offer to pass the question to a colleague."


def digits(s: str) -> str:
    """The last nine digits, so 06 39 98 00 12 and +33 6 39 98 00 12 are the same number."""
    return re.sub(r"\D", "", s)[-9:]


def contact_in(texts: list[str]) -> str:
    """The last email address or phone number a customer wrote."""
    for t in reversed(texts):
        found = EMAIL.findall(t) or PHONE.findall(EMAIL.sub("", t))
        if found:
            return found[-1].strip()
    return ""


class Tools:
    """The tools for one conversation, during one reply."""

    def __init__(self, desk, conversation: dict, said: list[str]):
        self.d, self.c, self.said, self.outcome = desk, conversation, said, ""

    def __call__(self, name: str, given: dict) -> tuple[dict, bool]:
        action = getattr(self, "do_" + name, None)
        error = ""
        try:
            out, ok = action(**given) if action else ({"instruction": "This tool does not exist."}, False)
        except ServiceError as e:
            out, ok, error = {"available": False, "instruction": f"Say that this is not available at the moment and do not guess. {OFFER_PERSON}"}, False, str(e)
            self.d.alert(name, f"The assistant could not use {name}: {error}")
        except TypeError as e:
            out, ok, error = {"instruction": "Some details are missing or wrong."}, False, str(e)
        shown = {k: v for k, v in out.items() if k != "found_documents"}
        self.d.note(self.c["id"], f"tool: {name}", {"given": given, "result": shown, "done": ok}, error)
        return out, ok

    def _wrote(self, contact: str) -> bool:
        """A contact detail counts only if the customer wrote it. The model cannot make one up."""
        text = " ".join(self.said).lower()
        if "@" in contact:
            return contact.lower() in EMAIL.findall(text)
        return len(digits(contact)) == 9 and any(digits(p) == digits(contact) for p in [*PHONE.findall(text), self.c["wa"]])

    def _save(self, **fields) -> None:
        if not fields:
            return
        sets = ", ".join(f"{k}=%s" for k in fields)
        self.d.db.rows(f"UPDATE conversations SET {sets} WHERE id=%s", *fields.values(), self.c["id"])
        self.c |= fields

    # ---- documents ----
    def do_search_shop(self, query: str):
        found = self.d.knowledge.search([query])
        return {"documents": [{"id": f["id"], "text": f["text"]} for f in found], "found_documents": found}, True

    # ---- orders ----
    def do_lookup_order(self, order_number: str, contact: str):
        since, limit = self.d.now() - timedelta(hours=1), self.d.s.config["limits"]["wrong_details_per_hour"]
        # Counted per visitor, not per chat, so opening new chats does not give more tries.
        tries = "SELECT count(*) AS n FROM events e JOIN conversations c ON c.id = e.conversation WHERE e.step = 'wrong order details' AND e.at > %s AND c.client = %s"
        if self.d.db.one(tries, since, self.c["client"])["n"] >= limit:
            return {"found": False, "instruction": f"Too many tries. Say that orders cannot be looked up in this chat for the next hour. {OFFER_PERSON}"}, False
        number, contact = re.sub(r"\D", "", order_number), contact.strip() or self.c["wa"]
        if not number or not ("@" in contact or len(digits(contact)) == 9):
            return {"found": False, "instruction": "Ask for the order number and the email address or phone number used for the order."}, False
        if not self._wrote(contact):
            return {"found": False, "instruction": "Ask the customer to write the email address or phone number used for the order."}, False
        o = self.d.shop.order(number)
        right = o and (o["email"].lower() == contact.lower() if "@" in contact else digits(o["phone"]) == digits(contact))
        if not right:  # the same answer for an unknown number and for wrong details, so nobody can test which orders exist
            self.d.note(self.c["id"], "wrong order details", {"order": number})
            return {"found": False, "instruction": f"Say that no order was found with these details and ask to check both. {OFFER_PERSON}"}, False
        self.outcome = self.outcome or "action completed"
        hidden = {"customer", "email", "phone"}
        return {"found": True} | {k: v for k, v in o.items() if k not in hidden}, True

    # ---- leads ----
    def do_save_lead(self, email: str, name: str | None, product_id: str, wants: str, agreed: bool):
        email = email.strip().lower()
        if not agreed:
            return {"saved": False, "instruction": "Ask first whether the customer agrees to receive this email."}, False
        if not EMAIL.fullmatch(email) or not self._wrote(email):
            return {"saved": False, "instruction": "Ask the customer to write their email address."}, False
        product = self.d.db.one("SELECT id FROM chunks WHERE id LIKE 'Product › %%' AND text LIKE %s", f"Product id: {product_id.replace('%', '')}.%")
        if not product:
            return {"saved": False, "instruction": "Unknown product id. Use the id from the documents."}, False
        product_name, now = product["id"].removeprefix("Product › "), self.d.now()
        with self.d.db.transaction() as t:
            t.execute("SELECT pg_advisory_xact_lock(7204)")
            if not t.execute("SELECT 1 FROM leads WHERE email=%s AND product=%s AND kind=%s", (email, product_name, wants)).fetchone():
                n = database.next_number(t, "leads")
                t.execute("INSERT INTO leads VALUES (%s,%s,%s,%s,%s,%s,%s)", (n, self.c["id"], now, email, name or "", product_name, wants))
                row = [n, now.astimezone(self.d.s.tz).strftime("%Y-%m-%d %H:%M"), email, name or "", product_name, wants, self.c["id"]]
                database.enqueue(t, now, f"lead:{n}", "sheet", {"tab": "Leads", "row": n + 1, "values": row})
        self._save(email=email, **({"name": name} if name else {}))
        self.outcome = self.outcome or "action completed"
        extra = {"discount_code": self.d.s.config["discount_code"], "worth": self.d.s.config["discount"]} if wants == "discount" else {}
        return {"saved": True, "product": product_name} | extra, True

    # ---- calls ----
    def _free(self, first: date, last: date) -> list[datetime]:
        c, tz, now = self.d.s.config, self.d.s.tz, self.d.now()
        minutes = c["booking"]["minutes"]
        possible = list(slots.candidates(c, tz, now, minutes, first, last))
        if not possible:
            return []
        end = possible[-1] + timedelta(minutes=minutes)
        taken = self.d.google.busy(possible[0], end)
        mine = self.d.db.rows("SELECT start_at FROM calls WHERE start_at BETWEEN %s AND %s", possible[0] - timedelta(hours=1), end)
        taken += [(r["start_at"], r["start_at"] + timedelta(minutes=minutes)) for r in mine]
        return [p for p in possible if not any(slots.overlaps(p, p + timedelta(minutes=minutes), a, b) for a, b in taken)]

    def do_call_times(self, date: str | None, time: str | None, part_of_day: str):
        today, ahead = self.d.now().astimezone(self.d.s.tz).date(), self.d.s.config["booking"]["days_ahead"]
        try:
            day = datetime.fromisoformat(date).date() if date else None
            wanted = datetime.fromisoformat(f"{day or today}T{time}").replace(tzinfo=self.d.s.tz) if time else None
        except ValueError:
            return {"instruction": "Give the date as YYYY-MM-DD and the time as HH:MM."}, False
        low, high = slots.PARTS.get(part_of_day, slots.PARTS["any"])
        fits = lambda free: [f for f in free if low <= f.hour < high]  # noqa: E731
        note, free = "", fits(self._free(day or today, day or today + timedelta(days=ahead)))
        if day and not free:
            free, note = fits(self._free(day, day + timedelta(days=ahead))), "Nothing is free on that day. These are the next times."
        if not free:
            return {"times": [], "instruction": f"Say that no time is free. {OFFER_PERSON}"}, False
        chosen = slots.choose(free, wanted, 3)
        return {"times": [{"slot_id": f.isoformat(), "en": slots.spoken(f, "en"), "fr": slots.spoken(f, "fr")} for f in chosen], "note": note}, True

    def do_book_call(self, slot_id: str, name: str, phone: str, topic: str):
        phone = phone.strip() or self.c["wa"]
        if not name.strip() or not self._wrote(phone):
            return {"booked": False, "instruction": "Ask for the name and the phone number to call."}, False
        try:
            start = datetime.fromisoformat(slot_id)
        except ValueError:
            return {"booked": False, "instruction": "Use a slot_id exactly as returned by call_times."}, False
        label = {"en": slots.spoken(start.astimezone(self.d.s.tz), "en"), "fr": slots.spoken(start.astimezone(self.d.s.tz), "fr")}
        have = self.d.db.one("SELECT conversation FROM calls WHERE start_at=%s", start)
        if have and have["conversation"] == self.c["id"]:  # the same request again, for example after a restart
            return {"booked": True, "time": label}, True
        day = start.astimezone(self.d.s.tz).date()
        event = hashlib.sha256(f"{self.c['id']}{slot_id}".encode()).hexdigest()[:32]
        if have or start not in self._free(day, day):
            return {"booked": False, "instruction": "This time is gone. Call call_times again and offer other times."}, False
        try:
            self.d.db.rows("INSERT INTO calls VALUES (%s,%s,%s,%s,%s,%s)", start, self.c["id"], event, name, phone, topic)
        except psycopg.errors.UniqueViolation:  # someone else was faster by a second
            return {"booked": False, "instruction": "This time is gone. Call call_times again and offer other times."}, False
        end = start + timedelta(minutes=self.d.s.config["booking"]["minutes"])
        body = {
            "id": event, "summary": f"Call with {name}: {topic}"[:200], "description": f"Phone: {phone}\nChat: {self.d.link(self.c['id'])}",
            "start": {"dateTime": start.isoformat()}, "end": {"dateTime": end.isoformat()},
        }  # fmt: skip
        try:
            self.d.google.insert(body)
        except ServiceError:
            self.d.db.rows("DELETE FROM calls WHERE start_at=%s", start)
            with self.d.db.transaction() as t:  # it may have arrived all the same, so take it out again
                database.enqueue(t, self.d.now(), f"remove:{event}:{self.d.now().isoformat()}", "calendar", {"remove": event})
            raise
        self._save(name=name, phone=phone)
        self.outcome = self.outcome or "action completed"
        return {"booked": True, "time": label}, True

    # ---- people ----
    def do_hand_off(self, reason: str, summary: str, question: str, name: str | None, contact: str | None):
        contact = (contact or "").strip()
        if contact and not self._wrote(contact):
            contact = ""
        contact = contact or contact_in(self.said) or self.c["email"] or self.c["phone"] or (f"+{self.c['wa']}" if self.c["wa"] else "")
        asked = self.d.db.one("SELECT 1 AS x FROM events WHERE conversation=%s AND step='asked for contact'", self.c["id"])
        if not contact and not asked:
            self.d.note(self.c["id"], "asked for contact")
            return {"passed_on": False, "instruction": "Ask for an email address or phone number, so that a colleague can answer. If the customer does not want to give one, call hand_off again."}, False
        self.d.hand_off(self.c["id"], reason, summary, question, contact)
        self._save(**({"name": name} if name else {}), **({("email" if "@" in contact else "phone"): contact} if contact else {}))
        self.outcome = "handed off"
        return {"passed_on": True, "promise": self.d.s.config["handoff_promise"], "contact": contact or "none, the colleague answers in this chat"}, True
