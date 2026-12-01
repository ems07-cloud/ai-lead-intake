"""Демонстрация без аккаунтов: модель и Битрикс24 заменены имитацией. Запуск: python demo.py"""
import json
import sys

import httpx

from ai_intake.crm import Bitrix24CRM
from ai_intake.extract import LLMError
from ai_intake.fake import FakeLLM
from ai_intake.service import IntakeService

HOOK = "https://example.bitrix24.ru/rest/1/demo_webhook_code/"

MSG_FULL = ("здравствуйте, нужна доставка 3 тонн щебня в Химки завтра, тел 8 999 000-12-34, "
            "зовут Игорь, бюджет 40 000 руб")

# Заранее заданные ответы «модели», по порядку обращений
REPLIES = [
    # 1. полная заявка
    json.dumps({"name": "Игорь", "phone": "8 999 000-12-34", "need": "доставка 3 тонн щебня в Химки",
                "deadline": "завтра", "budget": "40 000 руб", "urgency": "normal"}, ensure_ascii=False),
    # 2. без телефона, затем с телефоном
    json.dumps({"name": None, "phone": None, "need": "ремонт кровли на даче", "deadline": None,
                "budget": None, "urgency": "high"}, ensure_ascii=False),
    json.dumps({"name": "Анна", "phone": "89990001122", "need": "ремонт кровли на даче", "deadline": None,
                "budget": None, "urgency": "high"}, ensure_ascii=False),
    # 3. модель выдумала телефон
    json.dumps({"name": "Мария", "phone": "+7 999 000-55-66", "need": "сайт для кофейни",
                "deadline": None, "budget": None, "urgency": "low"}, ensure_ascii=False),
    # 5. мусор вместо JSON
    "Конечно! Вот данные заявки: клиент хочет что-то заказать.",
]


def bitrix_mock() -> httpx.Client:
    ids = iter(range(4821, 5000))

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"result": next(ids), "time": {"duration": 0.12}})
    return httpx.Client(transport=httpx.MockTransport(handler))


def run_scenarios():
    llm, crm = FakeLLM(REPLIES), Bitrix24CRM(HOOK, bitrix_mock())
    service = IntakeService(llm, crm)
    sent_to_crm: list[dict] = []
    orig = crm.create_lead

    def spy(lead, text):
        lead_id = orig(lead, text)
        sent_to_crm.append({"url": crm.url, "body": crm.last_request, "lead_id": lead_id})
        return lead_id
    crm.create_lead = spy

    script = [(1, MSG_FULL),
              (2, "нужен ремонт кровли на даче, срочно"),
              (2, "Анна, 89990001122"),
              (3, "хочу заказать сайт для кофейни, меня зовут Мария"),
              (1, MSG_FULL),                      # повтор той же заявки
              (4, "ну это... хочу заказать, перезвоните 8 999 000-77-88")]
    # для сценария 3 клиент после вопроса не отвечает; мусорный ответ достаётся последнему сообщению
    dialog = []
    for chat, text in script:
        res = service.handle(chat, text)
        dialog.append({"chat": chat, "client": text, "bot": res.client_reply,
                       "manager": res.manager_message, "kind": res.kind, "lead": res.lead})
    return dialog, llm.calls, sent_to_crm


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    dialog, calls, crm_requests = run_scenarios()
    for d in dialog:
        print(f"--- чат {d['chat']} [{d['kind']}]")
        print("Клиент:", d["client"])
        print("Бот:   ", d["bot"])
        if d["manager"]:
            print("Менеджеру:\n  " + d["manager"].replace("\n", "\n  "))
    print(f"\nОбращений к модели: {len(calls)}, запросов в CRM: {len(crm_requests)}")
    print("Последний запрос в CRM:")
    print(json.dumps(crm_requests[-1]["body"], ensure_ascii=False, indent=2))
