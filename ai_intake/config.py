import os
import tomllib
from dataclasses import dataclass


@dataclass
class Settings:
    bot_token: str
    manager_chat_id: int
    llm_base_url: str
    llm_api_key: str
    llm_model: str
    bitrix_webhook_url: str
    db_path: str = "intake.sqlite3"


def load(path: str = "config.toml") -> Settings:
    with open(path, "rb") as f:
        d = tomllib.load(f)
    env = os.environ.get
    return Settings(
        bot_token=env("BOT_TOKEN", d["bot_token"]), manager_chat_id=int(d["manager_chat_id"]),
        llm_base_url=d["llm"]["base_url"], llm_api_key=env("LLM_API_KEY", d["llm"]["api_key"]),
        llm_model=d["llm"]["model"], bitrix_webhook_url=env("B24_WEBHOOK_URL", d["bitrix24"]["webhook_url"]),
        db_path=d.get("db_path", "intake.sqlite3"))
