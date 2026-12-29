"""Settings from config/ plus accounts and addresses from the environment."""

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[2]
REQUIRED = [
    "PUBLIC_URL", "ADMIN_PASSWORD", "SECRET_KEY", "DATABASE_URL", "ANTHROPIC_API_KEY", "SHOP_URL", "WIDGET_ORIGINS", "ORDER_API_URL", "ORDER_API_KEY",
    "WHATSAPP_NUMBER", "WHATSAPP_PHONE_ID", "WHATSAPP_TOKEN", "WHATSAPP_APP_SECRET", "WHATSAPP_VERIFY_TOKEN",
    "SLACK_BOT_TOKEN", "SLACK_CHANNEL", "GOOGLE_SERVICE_ACCOUNT_FILE", "GOOGLE_SHEET_ID", "GOOGLE_CALENDAR_ID",
]  # fmt: skip


def read_env_file(path: Path) -> dict:
    if not path.exists():
        return {}
    lines = (x for x in path.read_text().splitlines() if "=" in x and not x.lstrip().startswith("#"))
    pairs = (x.split("=", 1) for x in lines)
    return {k.strip(): v.strip().strip("'\"") for k, v in pairs if v.strip()}


@dataclass
class Settings:
    env: dict
    config: dict
    policies: dict[str, str]
    tz: ZoneInfo = field(init=False)

    def __post_init__(self):
        self.tz = ZoneInfo(self.config["timezone"])

    def get(self, name: str, default: str = "") -> str:
        return self.env.get(name) or default

    def missing(self) -> list[str]:
        return [k for k in REQUIRED if not self.get(k)]

    def text(self, name: str, language: str) -> str:
        return self.config["texts"][name][language]


def load(env: dict | None = None) -> Settings:
    env = {**read_env_file(ROOT / ".env"), **os.environ} if env is None else env
    folder = ROOT / "config"
    return Settings(env, json.loads((folder / "agent.json").read_text()), {p.stem: p.read_text() for p in sorted((folder / "policies").glob("*.md"))})
