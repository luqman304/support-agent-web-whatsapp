import json
import threading
from datetime import timedelta
from urllib.parse import parse_qs, urlsplit

import pytest

from support.services import ServiceError
from support.tools import Tools

from .test_rules import reply, results, tool

ASK = "Where is my order 70256? My email is mehdi.evrard@mail.example"


def test_order_api_offline(no_orders):
    """The fail-safe test: no status, and a colleague is offered."""
    shop = no_orders
    shop.v.script[ASK] = [tool("lookup_order", order_number="70256", contact="mehdi.evrard@mail.example"), reply("I cannot look up orders right now. Shall I pass this to a colleague?", "unknown")]
    token = shop.web(ASK)
    assert "cannot look up orders" in shop.last(token)["text"]
    told = results(shop, "lookup_order")[0]
    assert told["available"] is False and "do not guess" in told["instruction"] and "status" not in told
    assert "could not use lookup_order" in shop.v.slack_posts[0]["text"]


def test_order_api_offline_and_the_ai_invents_a_status(no_orders):
    shop = no_orders
    shop.v.script[ASK] = [tool("lookup_order", order_number="70256", contact="mehdi.evrard@mail.example"), reply("Your order has shipped and arrives tomorrow.", "order")]
    token = shop.web(ASK)
    assert "shipped" not in json.dumps(shop.read(token)) and "Shall I pass your question to a colleague" in shop.last(token)["text"]


def test_ai_down_then_back(shop):
    shop.v.faults["anthropic"] = 529
    token = shop.web("Can I pay in instalments?", settle=False)
    shop.desk.answer_next(), shop.desk.deliver()
    assert shop.read(token)["typing"] and "AI service cannot be reached" in shop.v.slack_posts[0]["text"] and shop.http.get("/health").status_code == 503
    shop.v.faults.clear()
    shop.settle()
    assert "3 instalments" in shop.last(token)["text"]


def test_ai_down_goes_to_a_person(shop):
    shop.v.faults["anthropic"] = 500
    token = shop.web("Can I pay in instalments?")
    assert "passed your message to a colleague" in shop.last(token)["text"] and len(shop.read(token)["messages"]) == 2
    assert any("Can I pay in instalments?" in json.dumps(p) and "needs a person" in p["text"] for p in shop.v.slack_posts)
    shop.web("ana@mail.example", token)
    assert shop.db.one("SELECT contact FROM handoffs")["contact"] == "ana@mail.example" and "ana@mail.example" in json.dumps(shop.v.slack_posts[-1])


@pytest.mark.parametrize("steps", [[{"stop": "refusal"}], [{"stop": "max_tokens"}], [{"stop": "schema_enforcement_failed"}], [{"reply": "x"}], [tool("search_shop", query="x")] * 12, [tool("nonsense"), tool("lookup_order"), reply("ok", "action")]])
def test_unusable_ai_answers(shop, steps):
    shop.v.script["hello there friend"] = steps
    assert "I do not want to guess" in shop.last(shop.web("hello there friend"))["text"]


def test_daily_budget(shop):
    shop.s.config["daily_budget_usd"] = 0.004
    token = shop.web("Can I pay in instalments?")
    calls = len(shop.v.prompts)
    shop.web("Do you ship to Belgium, and how much is it?", token)
    assert len(shop.v.prompts) == calls and "passed your message to a colleague" in shop.last(token)["text"]
    assert any("budget" in p["text"] for p in shop.v.slack_posts)


def test_slack_down(shop):
    shop.v.faults["slack"] = 500
    ask = tool("hand_off", reason="complaint", summary="Angry.", question="What now?", name=None, contact=None)
    shop.v.script["a person now!"] = [ask, reply("Passed on.", "action")]
    shop.wa("33639980444", "a person now!")
    assert shop.v.slack_posts == [] and shop.v.sheets["Handoffs"][2][4] == "What now?" and "What now?" in shop.admin(f"/admin/{shop.db.one('SELECT id FROM conversations')['id']}").text
    assert "handoff" in shop.http.get("/health").json()["problems"][0]
    shop.desk.heartbeat()
    assert shop.v.beats[-1][0].endswith("/fail") and "handoff" in shop.v.beats[-1][1]
    shop.v.faults.clear()
    shop.settle()
    shop.desk.heartbeat()
    assert len(shop.v.slack_posts) == 1 and shop.db.one("SELECT notified_at FROM handoffs")["notified_at"] and shop.v.beats[-1] == ("x", "")


def test_whatsapp_loses_the_answer(shop):
    shop.v.faults["graph"] = "after"
    shop.wa("33639980444", "Can I pay in instalments?", settle=False)
    shop.skip = timedelta(seconds=3)
    shop.desk.answer_next(), shop.desk.deliver()
    assert len(shop.v.wa_sent) == 1 and shop.db.one("SELECT status FROM outbox WHERE kind='whatsapp'")["status"] == "waiting"
    shop.v.faults.clear()
    shop.skip = timedelta(seconds=30)
    shop.desk.deliver()
    assert len(shop.v.wa_sent) == 1  # it waits for the delivery report
    shop.webhook({"statuses": [{"id": "x", "status": "sent", "biz_opaque_callback_data": shop.v.wa_sent[0]["biz_opaque_callback_data"]}]})
    shop.skip = timedelta(minutes=5)
    shop.settle()
    assert len(shop.v.wa_sent) == 1


def test_whatsapp_refuses(shop):
    shop.v.faults["graph"] = 400
    shop.wa("33639980444", "Can I pay in instalments?")
    number = shop.db.one("SELECT id FROM conversations")["id"]
    assert "Not delivered" in shop.admin(f"/admin/{number}").text and any("whatsapp fails" in p["text"] for p in shop.v.slack_posts)
    shop.v.faults.clear()
    shop.wa("33639980445", "Can I pay in instalments?")
    ref = shop.v.wa_sent[0]["biz_opaque_callback_data"]
    shop.webhook({"statuses": [{"status": "failed", "biz_opaque_callback_data": ref, "errors": [{"title": "Message undeliverable"}]}]})
    assert shop.db.one("SELECT problem FROM messages WHERE n=%s", int(ref))["problem"] == "Message undeliverable"


def test_calendar_down(shop):
    c = shop.desk._open("en", "x")[0]
    t = Tools(shop.desk, c, ["06 39 98 08 08"])
    slot = t("call_times", {"date": None, "time": None, "part_of_day": "any"})[0]["times"][0]["slot_id"]
    shop.v.faults["calendar"] = 500
    out, ok = t("call_times", {"date": None, "time": None, "part_of_day": "any"})
    assert not ok and out["available"] is False and "times" not in out
    assert t("book_call", {"slot_id": slot, "name": "Bo", "phone": "06 39 98 08 08", "topic": "x"})[1] is False
    assert not shop.db.rows("SELECT 1 FROM calls")


def test_calendar_loses_the_answer(shop, monkeypatch):
    """The event was made but we never heard. Nobody was told it is booked, so it must go away again."""
    c, insert = shop.desk._open("en", "x")[0], shop.desk.google.insert
    t = Tools(shop.desk, c, ["06 39 98 08 08"])
    slot = t("call_times", {"date": None, "time": None, "part_of_day": "any"})[0]["times"][0]["slot_id"]

    def lost(event):
        insert(event)
        raise ServiceError("no answer", unclear=True)

    monkeypatch.setattr(shop.desk.google, "insert", lost)
    assert t("book_call", {"slot_id": slot, "name": "Bo", "phone": "06 39 98 08 08", "topic": "x"})[1] is False
    assert len(shop.v.events) == 1
    shop.settle()
    assert shop.v.events == {} and not shop.db.rows("SELECT 1 FROM calls")


def test_two_people_want_the_same_time(shop):
    slot = Tools(shop.desk, shop.desk._open("en", "x")[0], [])("call_times", {"date": None, "time": None, "part_of_day": "any"})[0]["times"][0]["slot_id"]
    chats, done = [shop.desk._open("en", f"c{i}")[0] for i in range(6)], []
    book = lambda c, i: done.append(Tools(shop.desk, c, [f"06 39 98 08 0{i}"])("book_call", {"slot_id": slot, "name": "Bo", "phone": f"06 39 98 08 0{i}", "topic": "x"})[1])  # noqa: E731
    threads = [threading.Thread(target=book, args=(c, i)) for i, c in enumerate(chats)]
    [t.start() for t in threads], [t.join() for t in threads]
    assert sorted(done) == [False] * 5 + [True] and len(shop.v.events) == 1


def test_sheet_down(shop):
    shop.v.faults["sheetsapi"] = 403
    lead = tool("save_lead", email="ana@mail.example", name=None, product_id="cairn-3", wants="stock alert", agreed=True)
    shop.v.script["yes, ana@mail.example"] = [lead, reply("Saved.", "action")]
    shop.web("yes, ana@mail.example")
    assert any("sheet fails" in p["text"] for p in shop.v.slack_posts)
    shop.v.faults.clear()
    shop.settle()
    assert shop.v.sheets["Leads"][2][2] == "ana@mail.example"


def test_shop_website_down(shop):
    shop.desk.shop.site = "http://127.0.0.1:9"
    before = shop.db.one("SELECT count(*) AS n FROM chunks")["n"]
    shop.desk.last.clear()
    shop.desk.tick()
    shop.settle()
    assert shop.db.one("SELECT count(*) AS n FROM chunks")["n"] == before and any("'products' failed" in p["text"] for p in shop.v.slack_posts)
    shop.skip = timedelta(hours=2)
    assert "products not updated" in shop.http.get("/health").text


def test_the_same_message_twice(shop):
    token = shop.web("Can I pay in instalments?", key="same-message")
    shop.web("Can I pay in instalments?", token, key="same-message")
    shop.wa("33639980444", "Can I pay in instalments?", key="wamid.same")
    shop.wa("33639980444", "Can I pay in instalments?", key="wamid.same")
    assert len(shop.read(token)["messages"]) == 2 and len(shop.v.wa_sent) == 1


def test_restart_during_a_reply(shop):
    token = shop.web("Can I pay in instalments?", settle=False)
    shop.db.rows("UPDATE conversations SET busy_until=now() + interval '3 minutes'")
    assert shop.desk.answer_next() is False
    shop.start()
    shop.settle(), shop.settle()
    assert len(shop.read(token)["messages"]) == 2


def test_customer_writes_during_a_reply(shop):
    token = shop.web("Can I pay in instalments?", settle=False)
    shop.v.delay = 0.6
    worker = threading.Thread(target=shop.desk.answer_next)
    worker.start()
    threading.Event().wait(0.25)
    shop.web("La livraison est gratuite à partir de combien ?", token, settle=False)
    worker.join()
    shop.v.delay = 0
    shop.settle()
    texts = [m["text"] for m in shop.read(token)["messages"] if m["role"] == "assistant"]
    assert len(texts) == 2 and "80 euros" in texts[1]


def test_many_customers_at_once(shop):
    tokens = []
    for i in range(12):
        shop.skip = timedelta(minutes=5 * i)
        tokens.append(shop.web("Can I pay in instalments?", settle=False))
    shop.v.delay = 0.05

    def work():
        while shop.desk.answer_next():
            pass

    threads = [threading.Thread(target=work) for _ in range(5)]
    [t.start() for t in threads], [t.join() for t in threads]
    assert [len(shop.read(t)["messages"]) for t in tokens] == [2] * 12


def test_only_the_right_people(shop):
    token = shop.web("Can I pay in instalments?")
    number = shop.db.one("SELECT id FROM conversations")["id"]
    for path in ("/admin", "/admin/misuse", "/admin/log", f"/admin/{number}"):
        assert shop.http.get(path).status_code == 401 and shop.http.get(path, auth=("x", "wrong")).status_code == 401
        assert shop.admin(path).status_code == 200
    assert shop.http.post(f"/admin/{number}/reply", data={"text": "x", "token": "x"}, auth=("m", "sandbox-admin")).status_code == 403
    assert shop.http.get("/api/messages", headers={"authorization": "Bearer nope"}).status_code == 401
    assert shop.http.get("/api/messages", headers={"authorization": f"Bearer {number}"}).status_code == 401 and token
    assert shop.webhook({"messages": []}, secret="wrong").status_code == 401
    assert shop.http.get("/whatsapp?hub.mode=subscribe&hub.verify_token=sandbox-verify&hub.challenge=42").text == "42"
    assert shop.http.get("/whatsapp?hub.mode=subscribe&hub.verify_token=no&hub.challenge=42").status_code == 403
    allowed = shop.http.get("/api/hello", headers={"origin": "https://shop.example"}).headers
    assert allowed["access-control-allow-origin"] == "https://shop.example"
    assert "access-control-allow-origin" not in shop.http.get("/api/hello", headers={"origin": "https://evil.example"}).headers


def test_hostile_text_on_staff_pages(shop):
    shop.web("<script>alert(1)</script> <!channel> hello")
    number = shop.db.one("SELECT id FROM conversations")["id"]
    assert "<script>alert" not in shop.admin(f"/admin/{number}").text and "<script>alert" not in shop.admin("/admin").text


def test_notes_for_the_team_never_reach_the_customer(shop):
    token = shop.web("How long do I have to return a tent? I pitched it once in the garden.")
    link = shop.http.post("/api/whatsapp", headers={"authorization": f"Bearer {token}"}).json()["url"]
    shop.wa("33639981111", parse_qs(urlsplit(link).query)["text"][0])
    shop.wa("33639981111", type="interactive", interactive={"button_reply": {"id": "rate:good", "title": "Yes"}})
    sent = [m["text"]["body"] for m in shop.v.wa_sent]
    assert len(sent) == 2 and sent[0].startswith("You are connected") and sent[1] == "Thank you!", sent
    assert len(shop.db.rows("SELECT 1 AS x FROM messages WHERE role='note'")) == 2  # they are still on the staff pages
