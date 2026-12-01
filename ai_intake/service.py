"""Логика приёма заявки. Не знает про Telegram: принимает текст, возвращает ответы."""
from __future__ import annotations

import hashlib
import re
import sqlite3
from dataclasses import dataclass

from .crm import CRM, CRMError, URGENCY_RU
from .extract import SYSTEM_PROMPT, Lead, LLMError, parse_reply

QUESTIONS = {
    "phone": "Оставьте, пожалуйста, номер телефона, чтобы менеджер мог перезвонить.",
    "need": "Уточните, пожалуйста, что именно вам нужно.",
}


@dataclass
class Result:
    kind: str                 # created | ask | duplicate | fallback | crm_failed
    client_reply: str
    manager_message: str | None = None
    lead_id: str | None = None
    lead: Lead | None = None


def summary(lead: Lead, lead_id: str | None) -> str:
    lines = [f"Новая заявка №{lead_id}" if lead_id else "Новая заявка",
             f"Имя: {lead.name or '—'}", f"Телефон: {lead.phone}", f"Что нужно: {lead.need}",
             f"Срок: {lead.deadline or '—'}", f"Бюджет: {lead.budget or '—'}",
             f"Срочность: {URGENCY_RU[lead.urgency]}"]
    return "\n".join(lines)


class IntakeService:
    def __init__(self, llm, crm: CRM, db_path: str = ":memory:"):
        self.llm, self.crm = llm, crm
        self.db = sqlite3.connect(db_path, check_same_thread=False)
        self.db.execute("CREATE TABLE IF NOT EXISTS seen (key TEXT PRIMARY KEY, lead_id TEXT)")
        self.pending: dict[int, str] = {}   # chat_id -> уже полученная часть заявки

    @staticmethod
    def _key(chat_id: int, text: str) -> str:
        norm = re.sub(r"\W+", " ", text.lower()).strip()
        return hashlib.sha256(f"{chat_id}|{norm}".encode()).hexdigest()

    def handle(self, chat_id: int, text: str) -> Result:
        full = f"{self.pending[chat_id]} {text}" if chat_id in self.pending else text
        key = self._key(chat_id, full)
        row = self.db.execute("SELECT lead_id FROM seen WHERE key=?", (key,)).fetchone()
        if row:
            return Result("duplicate", "Эту заявку мы уже приняли, менеджер свяжется с вами.", lead_id=row[0])
        try:
            lead = parse_reply(self.llm.complete(SYSTEM_PROMPT, full), full)
        except (LLMError, ValueError) as e:
            self.pending.pop(chat_id, None)
            self._remember(key, None)
            return Result("fallback", "Заявку приняли, менеджер свяжется с вами в ближайшее время.",
                          f"⚠ Заявка не разобрана автоматически ({e}). Текст как есть:\n{full}")
        if lead.missing:
            self.pending[chat_id] = full
            return Result("ask", QUESTIONS[lead.missing[0]], lead=lead)
        self.pending.pop(chat_id, None)
        try:
            lead_id = self.crm.create_lead(lead, full)
        except CRMError as e:
            return Result("crm_failed", "Заявку приняли, менеджер свяжется с вами.",
                          f"⚠ CRM не приняла заявку ({e}). Данные:\n{summary(lead, None)}", lead=lead)
        self._remember(key, lead_id)
        return Result("created", "Спасибо! Заявка принята, менеджер скоро свяжется с вами.",
                      summary(lead, lead_id), lead_id, lead)

    def _remember(self, key: str, lead_id: str | None) -> None:
        self.db.execute("INSERT OR IGNORE INTO seen VALUES (?, ?)", (key, lead_id))
        self.db.commit()
