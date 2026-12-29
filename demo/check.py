"""Visits the running demo: python demo/check.py [address] [visitors]. Each visitor asks for an order from the phone of the customer who ordered it."""

import http.cookiejar
import json
import sys
import time
import urllib.parse
import urllib.request

SITE = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:10000").rstrip("/")


def visit() -> None:
    browser = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def get(path):
        return browser.open(SITE + path, timeout=60).read().decode()

    def send(path, data, kind):
        request = urllib.request.Request(SITE + path, data.encode(), {"Content-Type": kind, "Origin": SITE})
        return browser.open(request, timeout=60).read().decode()

    def post(path, **fields):
        return send(path, urllib.parse.urlencode(fields), "application/x-www-form-urlencoded")

    def wait_for(text, path):
        end = time.time() + 90
        while text not in get(path):
            assert time.time() < end, f"{text!r} did not appear on {path}"
            time.sleep(1)

    page = post("/demo/start", **{"as": "shop"})
    assert "All places" not in page, "the demo is full"
    send("/demo/phone", json.dumps({"text": "where is my order 70477"}), "application/json")
    wait_for("out for delivery", "/demo/phone/messages")


for n in range(int(sys.argv[2]) if len(sys.argv) > 2 else 1):
    start = time.time()
    visit()
    print(f"visitor {n + 1}: all as expected, {time.time() - start:.1f} s", flush=True)
