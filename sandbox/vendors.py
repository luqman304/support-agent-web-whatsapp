"""Local stand-in for WhatsApp, Slack, Google and the AI, used by the tests and the sandbox. Never part of a client deployment.

It copies each service's request format and can break any of them: faults["slack"] = 401 | 500 | "after" (does the work, then the answer is lost).
"""

import copy
import json
import re
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from demo.simple_agent import next_step

CONVERSATIONS = {c["id"]: c for c in json.loads((Path(__file__).resolve().parents[1] / "tests" / "conversations.json").read_text())}


class Vendors:
    def __init__(self, port: int = 0, like: "Vendors | None" = None):
        """`like`: starts with everything another stand-in has received so far, and without the scripted conversations."""
        self.key = like.key if like else rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.lock = threading.Lock()
        self.usage = {"input_tokens": 1500, "output_tokens": 120, "cache_read_input_tokens": 2000, "cache_creation_input_tokens": 0}
        self.reset()
        if like:
            with like.lock:
                self.events, self.sheets, self.slack_posts, self.wa_sent = copy.deepcopy((like.events, like.sheets, like.slack_posts, like.wa_sent))
            self.script = {}
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def handle_any(self):
                raw = self.rfile.read(int(self.headers.get("content-length") or 0))
                parts = urlsplit(self.path)
                name, _, rest = parts.path.lstrip("/").partition("/")
                fault = outer.faults.get(name)
                if isinstance(fault, int):
                    return self.answer(fault, {"error": {"message": "Injected fault"}})
                with outer.lock:
                    status, body = getattr(outer, name)(self.command, rest, parse_qs(parts.query), raw, self.headers)
                if fault == "after":
                    self.close_connection = True
                    return self.connection.close()
                self.answer(status, body)

            def answer(self, status, body):
                data = b"" if status == 204 else json.dumps(body).encode()
                self.send_response(status)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = do_PUT = do_DELETE = handle_any

            def handle(self):
                try:
                    super().handle()
                except (OSError, ValueError):
                    pass

            def log_message(self, *_):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    def reset(self):
        self.events, self.sheets, self.slack_posts, self.wa_sent, self.prompts, self.beats = {}, {}, [], [], [], []
        self.faults, self.script, self.delay = {}, {t["say"]: t["steps"] for c in CONVERSATIONS.values() for t in c["turns"]}, 0

    def env(self, folder: Path) -> dict:
        """Settings that point the service at this stand-in."""
        pem = self.key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
        (folder / "google.json").write_text(json.dumps({"client_email": "support@sandbox.example", "private_key": pem, "token_uri": f"{self.url}/token"}))
        return {
            "ANTHROPIC_URL": f"{self.url}/anthropic", "ANTHROPIC_API_KEY": "sandbox-anthropic", "WHATSAPP_URL": f"{self.url}/graph", "WHATSAPP_NUMBER": "33639980000", "WHATSAPP_PHONE_ID": "555",
            "WHATSAPP_TOKEN": "sandbox-wa", "WHATSAPP_APP_SECRET": "sandbox-app", "WHATSAPP_VERIFY_TOKEN": "sandbox-verify", "SLACK_URL": f"{self.url}/slack", "SLACK_BOT_TOKEN": "sandbox-slack", "SLACK_CHANNEL": "C1",
            "GOOGLE_SERVICE_ACCOUNT_FILE": str(folder / "google.json"), "GOOGLE_CALENDAR_URL": f"{self.url}/calendar", "GOOGLE_SHEETS_URL": f"{self.url}/sheetsapi", "GOOGLE_SHEET_ID": "s1", "GOOGLE_CALENDAR_ID": "calls@shop",
            "HEARTBEAT_URL": f"{self.url}/heartbeat/x", "SECRET_KEY": "sandbox-secret", "ADMIN_PASSWORD": "sandbox-admin", "ORDER_API_KEY": "sandbox-orders",
        }  # fmt: skip

    # ---- Google ----
    def token(self, method, path, query, raw, headers):
        jwt.decode(parse_qs(raw.decode())["assertion"][0], self.key.public_key(), algorithms=["RS256"], audience=f"{self.url}/token")
        return 200, {"access_token": "sandbox-google", "expires_in": 3600}

    def calendar(self, method, path, query, raw, headers):
        if headers.get("authorization") != "Bearer sandbox-google":
            return 401, {"error": {"message": "Invalid Credentials"}}
        body, at = json.loads(raw) if raw else {}, datetime.fromisoformat
        if path == "freeBusy":
            low, high = at(body["timeMin"]), at(body["timeMax"])
            hits = [e for e in self.events.values() if at(e["start"]["dateTime"]) < high and at(e["end"]["dateTime"]) > low]
            return 200, {"calendars": {body["items"][0]["id"]: {"busy": [{"start": e["start"]["dateTime"], "end": e["end"]["dateTime"]} for e in hits]}}}
        event_id = unquote(path).split("/events")[1].strip("/")
        if method == "POST":
            if body["id"] in self.events:
                return 409, {"error": {"message": "The requested identifier already exists."}}
            if not re.fullmatch(r"[0-9a-v]{5,1024}", body["id"]):
                return 400, {"error": {"message": "Invalid resource id value."}}
            self.events[body["id"]] = body
            return 200, body
        return (204, None) if self.events.pop(event_id, None) else (410, {"error": {"message": "Resource has been deleted"}})

    def sheetsapi(self, method, path, query, raw, headers):
        if headers.get("authorization") != "Bearer sandbox-google":
            return 401, {"error": {"message": "Invalid Credentials"}}
        if path.endswith(":batchUpdate"):
            for r in json.loads(raw)["requests"]:
                self.sheets[r["addSheet"]["properties"]["title"]] = {}
            return 200, {}
        if "/values/" in path:
            tab, row = re.fullmatch(r"(\w+)!A(\d+)", unquote(path.split("/values/")[1])).groups()
            assert query["valueInputOption"] == ["RAW"]
            self.sheets[tab][int(row)] = json.loads(raw)["values"][0]
            return 200, {}
        return 200, {"sheets": [{"properties": {"title": t}} for t in self.sheets]}

    # ---- messages ----
    def slack(self, method, path, query, raw, headers):
        if headers.get("authorization") != "Bearer sandbox-slack":
            return 200, {"ok": False, "error": "invalid_auth"}
        self.slack_posts.append(json.loads(raw) | {"at": time.time()})
        return 200, {"ok": True, "ts": str(len(self.slack_posts))}

    def graph(self, method, path, query, raw, headers):
        if headers.get("authorization") != "Bearer sandbox-wa" or path != "555/messages":
            return 401, {"error": {"code": 190, "message": "Invalid OAuth access token"}}
        body = json.loads(raw)
        if body["type"] == "interactive" and any(len(b["reply"]["title"]) > 20 for b in body["interactive"]["action"]["buttons"]):
            return 400, {"error": {"code": 131009, "message": "Button title too long"}}
        self.wa_sent.append(body)
        return 200, {"messages": [{"id": f"wamid.out{len(self.wa_sent)}"}]}

    def heartbeat(self, method, path, query, raw, headers):
        self.beats.append((path, raw.decode()))
        return 200, {}

    # ---- AI ----
    def anthropic(self, method, path, query, raw, headers):
        if headers.get("authorization") != "Bearer sandbox-anthropic":
            return 401, {"type": "error", "error": {"type": "authentication_error", "message": "invalid key"}}
        body = json.loads(raw)
        self.prompts.append(body)
        for key in ("temperature", "top_p", "top_k", "tool_choice"):
            if key in body:
                return 400, {"type": "error", "error": {"type": "invalid_request_error", "message": f"{key} is not supported"}}
        time.sleep(self.delay)
        messages = body["messages"]
        start = max(i for i, m in enumerate(messages) if isinstance(m["content"], str) and "<customer_message>" in m["content"])
        said = re.findall(r"<customer_message>(.*?)</customer_message>", messages[start]["content"], re.S)[-1]
        turn = sum(m["role"] == "assistant" for m in messages[start:])
        steps = self.script.get(said) or [next_step(messages)]
        step = steps[min(turn, len(steps) - 1)]
        if "stop" in step:
            return 200, self._message(body, step["stop"], [{"type": "text", "text": "{"}])
        if "tool" in step:
            return 200, self._message(body, "tool_use", [{"type": "tool_use", "id": f"toolu_{len(self.prompts)}", "name": step["tool"], "input": self._fill(step["input"], messages)}])
        return 200, self._message(body, "end_turn", [{"type": "text", "text": json.dumps(self._fill(step, messages), ensure_ascii=False)}])

    def _message(self, body, stop, content):
        return {"id": f"msg_{len(self.prompts)}", "type": "message", "role": "assistant", "model": body["model"], "content": content, "stop_reason": stop, "stop_sequence": None,
                "usage": self.usage}  # fmt: skip

    @staticmethod
    def _fill(step, messages):
        """{status} and the like are filled from the last tool result, so a wrong tool result gives a wrong reply."""
        last = messages[-1]["content"]
        facts = json.loads(last[0]["content"]) if isinstance(last, list) else {}
        if facts.get("times"):
            facts |= {"slot": facts["times"][0]["slot_id"], "time_en": facts["times"][0]["en"]}
        put = lambda v: re.sub(r"\{(\w+)\}", lambda m: str(facts.get(m[1], m[0])), v) if isinstance(v, str) else v  # noqa: E731
        return {k: put(v) for k, v in step.items()}
