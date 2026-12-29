"""The shop's order API. It runs on its own, so that it can be switched off to show what the assistant does then.

Run: ORDER_API_KEY=... uvicorn shop.orders_api:app --port 8031
"""

import json
import os
import secrets
from datetime import date, timedelta
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException

ORDERS = {o["number"]: o for o in json.loads((Path(__file__).parent / "orders.json").read_text())}
app = FastAPI(title="Rocaille order API (sample data)")


def working_days(start: date, days: int) -> date:
    while days:
        start += timedelta(days=1)
        days -= start.weekday() < 5
    return start


def view(o: dict, today: date) -> dict:
    """Dates move with the calendar, so the sample orders always look recent."""
    placed = today - timedelta(days=o["placed_days_ago"])
    out = {k: o[k] for k in ("number", "status", "customer", "email", "phone", "items", "total")} | {"currency": "EUR", "placed_on": placed.isoformat()}
    if o["status"] == "processing":
        return out | {"expected_delivery": working_days(today, 4).isoformat()}
    out |= {"carrier": o["carrier"], "tracking_number": o["tracking"], "tracking_url": f"https://track.colis-alpin.example/{o['tracking']}"}
    if o["status"] == "shipped":
        return out | {"expected_delivery": working_days(today, 2).isoformat()}
    if o["status"] == "out for delivery":
        return out | {"expected_delivery": today.isoformat()}
    delivered = min(working_days(placed, 3), today)
    if o["status"] == "delivered":
        return out | {"delivered_on": delivered.isoformat()}
    received = min(delivered + timedelta(days=9), today)
    return out | {"delivered_on": delivered.isoformat(), "return_received_on": received.isoformat(), "refunded_on": min(working_days(received, 4), today).isoformat()}


@app.get("/orders/{number}")
def order(number: str, authorization: str = Header("")):
    key = os.environ.get("ORDER_API_KEY", "")
    if not key or not secrets.compare_digest(authorization.encode(), f"Bearer {key}".encode()):
        raise HTTPException(401, "wrong key")
    if number not in ORDERS:
        raise HTTPException(404, "no such order")
    return view(ORDERS[number], date.today())


@app.get("/health")
def health():
    return {"status": "ok", "orders": len(ORDERS)}
