"""Адаптеры CRM: общий интерфейс и две реализации (Битрикс24 и «в память» для демо)."""
from __future__ import annotations

import re
from typing import Protocol

import httpx

from .extract import Lead

URGENCY_RU = {"low": "не срочно", "normal": "обычная", "high": "срочно"}


class CRMError(Exception):
    pass


class CRM(Protocol):
    def create_lead(self, lead: Lead, source_text: str) -> str: ...


def build_fields(lead: Lead, source_text: str) -> dict:
    """Поля для crm.lead.add. PHONE - множественное поле: список {VALUE, VALUE_TYPE}."""
    comments = [f"Что нужно: {lead.need}"]
    if lead.deadline:
        comments.append(f"Срок: {lead.deadline}")
    if lead.budget:
        comments.append(f"Бюджет: {lead.budget}")
    comments.append(f"Срочность: {URGENCY_RU[lead.urgency]}")
    comments.append(f"Исходное сообщение: {source_text}")
    fields: dict = {
        "TITLE": f"Заявка из Telegram: {lead.need}"[:120],
        "PHONE": [{"VALUE": lead.phone, "VALUE_TYPE": "WORK"}],
        "COMMENTS": "\n".join(comments),
        "SOURCE_ID": "WEB",
    }
    if lead.name:
        fields["NAME"] = lead.name
    m = re.fullmatch(r"(\d[\d\s]*)\s*(?:₽|р|руб\w*)?\.?", (lead.budget or "").strip().lower())
    if m:  # сумму передаём, только если она однозначна
        fields["OPPORTUNITY"] = int(re.sub(r"\s", "", m.group(1)))
        fields["CURRENCY_ID"] = "RUB"
    return fields


class MemoryCRM:
    def __init__(self):
        self.leads: dict[str, dict] = {}

    def create_lead(self, lead: Lead, source_text: str) -> str:
        lead_id = str(len(self.leads) + 101)
        self.leads[lead_id] = build_fields(lead, source_text)
        return lead_id


class Bitrix24CRM:
    """crm.lead.add через входящий веб-хук: https://<портал>/rest/<id_пользователя>/<код>/"""

    def __init__(self, webhook_url: str, http: httpx.Client | None = None):
        self.url = webhook_url.rstrip("/") + "/crm.lead.add.json"
        self.http = http or httpx.Client(timeout=20)
        self.last_request: dict | None = None

    def create_lead(self, lead: Lead, source_text: str) -> str:
        body = {"fields": build_fields(lead, source_text), "params": {"REGISTER_SONET_EVENT": "Y"}}
        self.last_request = body
        try:
            r = self.http.post(self.url, json=body)
            data = r.json()
        except (httpx.HTTPError, ValueError) as e:
            raise CRMError(f"Битрикс24 недоступен: {e}") from e
        if not isinstance(data, dict) or "error" in data or not isinstance(data.get("result"), int):
            err = data.get("error_description") or data.get("error") if isinstance(data, dict) else None
            raise CRMError(f"Битрикс24 отказал: {err or r.status_code}")
        return str(data["result"])
