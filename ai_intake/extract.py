"""Разбор заявки языковой моделью и строгая проверка её ответа."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

import httpx

SYSTEM_PROMPT = (
    "Ты помощник по приёму заявок. Из сообщения клиента извлеки данные и верни ТОЛЬКО JSON без пояснений "
    'с ключами: "name" (имя клиента), "phone" (телефон), "need" (что нужно), "deadline" (срок), '
    '"budget" (бюджет), "urgency" ("low", "normal" или "high"). Если данных нет в тексте - null. '
    "Ничего не выдумывай: значения берутся только из сообщения."
)
TEXT_FIELDS = ("name", "need", "deadline", "budget")
URGENCY = {"low", "normal", "high"}


class LLMError(Exception):
    """Модель недоступна или ответила ошибкой."""


class OpenAICompatClient:
    """Любой сервис с OpenAI-совместимым API: адрес, ключ и модель берутся из настроек."""

    def __init__(self, base_url: str, api_key: str, model: str, http: httpx.Client | None = None):
        self.url = base_url.rstrip("/") + "/chat/completions"
        self.api_key, self.model = api_key, model
        self.http = http or httpx.Client(timeout=30)

    def complete(self, system: str, user: str) -> str:
        body = {"model": self.model, "temperature": 0,
                "response_format": {"type": "json_object"},
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
        try:
            r = self.http.post(self.url, json=body, headers={"Authorization": f"Bearer {self.api_key}"})
            r.raise_for_status()
            return r.json()["choices"][0]["message"]["content"]
        except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError) as e:
            raise LLMError(str(e)) from e


@dataclass
class Lead:
    name: str | None = None
    phone: str | None = None
    need: str | None = None
    deadline: str | None = None
    budget: str | None = None
    urgency: str = "normal"
    dropped: list[str] = field(default_factory=list)  # поля, отброшенные как выдуманные

    @property
    def missing(self) -> list[str]:
        """Чего не хватает для создания заявки: считает код, а не модель."""
        return [k for k in ("phone", "need") if not getattr(self, k)]


def normalize_phone(raw: str) -> str | None:
    digits = re.sub(r"\D", "", raw)
    if len(digits) == 11 and digits[0] in "78":
        digits = digits[1:]
    if len(digits) != 10:
        return None
    return f"+7{digits}"


def _tokens(s: str) -> list[str]:
    return re.findall(r"\w+", s.lower().replace("ё", "е"))


def grounded(value: str, source: str) -> bool:
    """Значение должно встречаться в тексте клиента: числа точно, слова - по началу слова (5 букв)."""
    src = _tokens(source)
    toks = _tokens(value)
    if not toks:
        return False
    for t in toks:
        if t.isdigit():
            ok = t in src
        else:
            ok = any(s[:5] == t[:5] for s in src if not s.isdigit())
        if not ok:
            return False
    return True


def parse_reply(raw: str, source: str) -> Lead:
    """Превращает ответ модели в Lead. Мусор вместо JSON -> ValueError."""
    text = re.sub(r"^```(?:json)?|```$", "", raw.strip(), flags=re.M).strip()
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        raise ValueError("ответ модели - не JSON") from e
    if not isinstance(data, dict):
        raise ValueError("ответ модели - не объект JSON")
    lead = Lead()
    for key in TEXT_FIELDS:
        v = data.get(key)
        if v is None or v == "":
            continue
        if not isinstance(v, str):
            raise ValueError(f"поле {key} должно быть строкой")
        if grounded(v, source):
            setattr(lead, key, v.strip())
        else:
            lead.dropped.append(key)
    v = data.get("phone")
    if isinstance(v, str) and v.strip():
        phone = normalize_phone(v)
        if phone and phone[2:] in re.sub(r"\D", "", source):
            lead.phone = phone
        else:
            lead.dropped.append("phone")
    elif v not in (None, ""):
        raise ValueError("поле phone должно быть строкой")
    if data.get("urgency") in URGENCY:
        lead.urgency = data["urgency"]
    return lead
