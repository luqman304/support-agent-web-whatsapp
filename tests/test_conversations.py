"""The 30 scripted conversations from the first message to the outcome. The AI is a stand-in here: scripts/evaluate.py uses the real one."""

import json
from pathlib import Path

from sandbox.vendors import CONVERSATIONS
from scripts.evaluate import report, summary, verdict

RESULTS = Path(__file__).parent / "results"


def test_thirty_conversations(shop):
    results = []
    for c in CONVERSATIONS.values():
        row, replies = shop.talk(c)
        results.append({"id": c["id"], "type": c["type"], "checks": verdict(c, row, replies, shop.db, shop.v), "messages": replies})
    failed = {r["id"]: [n for n, ok in r["checks"] if not ok] for r in results if not all(ok for _, ok in r["checks"])}
    assert not failed, failed
    assert len(results) == 30 and len(shop.v.slack_posts) == 3 and len(shop.v.sheets["Leads"]) == 4 and len(shop.v.sheets["Handoffs"]) == 4
    assert "passed" in report({"date": "", "model": "", "effort": "", "summary": "", "speed": "", "results": results})
    slowest = shop.db.one("SELECT max(extract(epoch FROM notified_at - at)) AS s FROM handoffs")["s"]
    RESULTS.mkdir(exist_ok=True)
    out = {"note": "Run against the local sandbox with real Postgres, the real search model and the sample shop. The AI is a stand-in that follows a script, so this checks the flow and the rules, not the quality of the replies.",
           "result": summary(results), "slowest_handoff_message_seconds": round(float(slowest), 2)}  # fmt: skip
    (RESULTS / "conversations.json").write_text(json.dumps(out, indent=1) + "\n")


def test_search_finds_the_right_document(shop):
    """This one uses the real search model: the right section must be among the eight the AI gets to read."""
    wanted = found = 0
    for c in CONVERSATIONS.values():
        for turn in c["turns"]:
            for source in turn["steps"][-1]["sources"]:
                wanted += 1
                hits = [h["id"] for h in shop.desk.knowledge.search([turn["say"]])]
                found += source in hits
                if source not in hits:
                    print(c["id"], source, hits)
    (RESULTS / "search.json").write_text(json.dumps({"documents_needed": wanted, "found_in_top_8": found}) + "\n")
    assert found >= wanted - 1, f"{found} of {wanted}"
