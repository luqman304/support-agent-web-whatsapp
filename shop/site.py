"""The demo storefront: catalogue and policy pages, with the chat widget. No cart: the shop only exists to show the assistant.

Run: AGENT_URL=http://127.0.0.1:8030 uvicorn shop.site:app --port 8032
"""

import html
import json
import os
import re
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse

from .pictures import picture

ROOT = Path(__file__).resolve().parents[1]
PRODUCTS = {p["id"]: p for p in json.loads((ROOT / "shop" / "products.json").read_text())}
POLICIES = {p.stem: p.read_text() for p in sorted((ROOT / "config" / "policies").glob("*.md"))}
NOTE = "Sample shop. Rocaille, its products and its customers are fictional."
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
e = html.escape

STYLE = """:root{--ink:#22302a;--moss:#2f6b4f;--sand:#f4efe6;--soft:#5a675f;--line:#e2dccf}*{box-sizing:border-box}body{margin:0;font:17px/1.6 Georgia,serif;color:var(--ink);background:#fff}
.sample{font:14px/1.5 system-ui,sans-serif;background:#fff3cd;color:#5c4300;padding:7px 24px}.sample a{color:inherit;font-weight:600}header{background:var(--sand)}.in{max-width:1120px;margin:0 auto;padding:0 24px}header .in{display:flex;flex-wrap:wrap;align-items:center;gap:6px 30px;padding-top:16px;padding-bottom:16px}
header a{color:var(--ink);text-decoration:none}.brand{font-size:27px;font-weight:700;letter-spacing:-.01em}nav{font:16px system-ui,sans-serif;display:flex;flex-wrap:wrap;gap:4px 22px}nav a:hover{text-decoration:underline}
main.in{padding-top:36px;padding-bottom:56px;min-height:60vh}h1{font-size:clamp(28px,4vw,40px);line-height:1.15;margin:0 0 10px;letter-spacing:-.01em}.lead{font-size:19px;color:var(--soft);margin:0 0 28px;max-width:60ch}h2{font-size:21px;margin:28px 0 6px}.text{max-width:70ch}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(236px,1fr));gap:22px}.card{border:1px solid var(--line);border-radius:12px;overflow:hidden;text-decoration:none;color:inherit;display:flex;flex-direction:column;transition:box-shadow .15s}.card:hover{box-shadow:0 6px 20px #22302a1f}.card svg{display:block;width:100%}.card div{padding:14px 16px 16px;flex:1;display:flex;flex-direction:column}.card b{font-size:19px;line-height:1.3}.card p{margin:4px 0 12px;font-size:16px;line-height:1.5}
.price{font:16px system-ui,sans-serif;margin-top:auto;display:flex;justify-content:space-between;gap:10px}.price strong{font-weight:650}.in-stock{color:var(--moss)}.out{color:#9a3412;font-weight:600}
.item{display:grid;grid-template-columns:minmax(0,1.1fr) minmax(0,1fr);gap:40px;align-items:start}.item svg{width:100%;border-radius:14px;display:block}.item .price{justify-content:flex-start;font-size:20px;margin:18px 0;gap:18px}.item ul{padding-left:20px}@media (max-width:760px){.item{grid-template-columns:minmax(0,1fr);gap:20px}}
.back{font:15px system-ui,sans-serif;color:var(--moss)}footer{background:var(--sand);font:15px system-ui,sans-serif}footer .in{display:flex;flex-wrap:wrap;gap:8px 22px;padding-top:24px;padding-bottom:90px}footer a{color:var(--ink)}:focus-visible{outline:3px solid var(--moss);outline-offset:2px}"""


def title(policy: str) -> str:
    return re.search(r"^# (.+)$", POLICIES[policy], re.M)[1]


def page(heading: str, body: str) -> HTMLResponse:
    links = "".join(f"<a href='/policies/{k}'>{e(title(k))}</a>" for k in POLICIES)
    agent = os.environ.get("AGENT_URL", "http://127.0.0.1:8030").rstrip("/")
    return HTMLResponse(f"""<!doctype html><html lang=en><head><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'><title>{e(heading)} | Rocaille</title><link rel=icon href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'%3E%3Crect width='32' height='32' rx='8' fill='%232f6b4f'/%3E%3Cpath d='M5 25 16 8l11 17z' fill='white'/%3E%3C/svg%3E"><style>{STYLE}</style></head>
<body><div class=sample>{NOTE}</div><header><div class=in><a class=brand href='/'>Rocaille</a><nav><a href='/'>All products</a><a href='/policies/shipping'>Shipping</a><a href='/policies/returns'>Returns</a></nav></div></header>
<main class=in>{body}</main><footer><div class=in>{links}</div></footer><script src='{e(agent)}/widget.js' defer></script></body></html>""")


def price(p: dict) -> str:
    stock = "<span class=in-stock>In stock</span>" if p["stock"] else "<span class=out>Out of stock</span>"
    return f"<span class=price><strong>{p['price']:.2f} €</strong>{stock}</span>"


@app.get("/")
def home():
    cards = "".join(f"<a class=card href='/products/{p['id']}'>{picture(p['id'])}<div><b>{e(p['name'])}</b><p>{e(p['description'])}</p>{price(p)}</div></a>" for p in PRODUCTS.values())
    return page("Gear for walking and sleeping outside", f"<h1>Gear for walking and sleeping outside</h1><p class=lead>Not sure what fits, or waiting for a parcel? Ask with the Help button.</p><div class=grid>{cards}</div>")


@app.get("/products/{product}")
def product_page(product: str):
    if product not in PRODUCTS:
        raise HTTPException(404)
    p = PRODUCTS[product]
    facts = "".join(f"<li>{e(x)}</li>" for x in re.split(r"(?<=\.)\s+(?=[A-Z])", p["details"]))
    return page(p["name"], f"<p><a class=back href='/'>All products</a></p><div class=item>{picture(product)}<div><h1>{e(p['name'])}</h1><p class=lead style='margin:0'>{e(p['description'])}</p>{price(p)}<ul>{facts}</ul></div></div>")


@app.get("/policies/{policy}")
def policy_page(policy: str):
    if policy not in POLICIES:
        raise HTTPException(404)
    parts = re.split(r"^## ", POLICIES[policy], flags=re.M)[1:]
    return page(title(policy), f"<h1>{e(title(policy))}</h1><div class=text>" + "".join(f"<h2>{e(p.partition(chr(10))[0])}</h2><p>{e(p.partition(chr(10))[2].strip())}</p>" for p in parts) + "</div>")


@app.get("/api/products")
def products():
    return list(PRODUCTS.values())
