"""Проверки без живых сервисов: модель и Битрикс24 заменены имитацией."""
import json

import httpx
import pytest

from ai_intake.crm import Bitrix24CRM, CRMError, MemoryCRM
from ai_intake.extract import LLMError, OpenAICompatClient, grounded, normalize_phone, parse_reply
from ai_intake.fake import FakeLLM
from ai_intake.service import IntakeService

TEXT = "здравствуйте, нужна доставка 3 тонн щебня в Химки завтра, тел 8 999 000-12-34, зовут Игорь"


def reply(**kw) -> str:
    data = {"name": "Игорь", "phone": "8 999 000-12-34", "need": "доставка 3 тонн щебня в Химки",
            "deadline": "завтра", "budget": None, "urgency": "normal"}
    data.update(kw)
    return json.dumps(data, ensure_ascii=False)


def make(replies, crm=None):
    llm, crm = FakeLLM(replies), crm or MemoryCRM()
    return IntakeService(llm, crm), llm, crm


# --- проверка ответа модели ---

def test_phone_normalized():
    for raw, expected in [("8 (999) 000-12-34", "+79990001234"), ("+7 999 000-12-34", "+79990001234"),
                          ("9990001234", "+79990001234"), ("12345", None), ("", None)]:
        assert normalize_phone(raw) == expected


def test_good_reply_parsed():
    lead = parse_reply(reply(), TEXT)
    assert (lead.name, lead.phone, lead.deadline) == ("Игорь", "+79990001234", "завтра")
    assert lead.missing == [] and lead.dropped == []


def test_invented_phone_dropped():
    lead = parse_reply(reply(phone="+7 999 000-55-66"), TEXT)
    assert lead.phone is None and "phone" in lead.dropped and lead.missing == ["phone"]


def test_invented_text_fields_dropped():
    lead = parse_reply(reply(name="Пётр", budget="100 000 руб"), TEXT)
    assert lead.name is None and lead.budget is None
    assert set(lead.dropped) == {"name", "budget"}


def test_grounded_allows_inflection_but_not_other_numbers():
    assert grounded("доставка щебня", TEXT)
    assert not grounded("доставка 5 тонн щебня", TEXT)


def test_json_in_code_fence_is_accepted():
    assert parse_reply("```json\n" + reply() + "\n```", TEXT).phone == "+79990001234"


def test_garbage_rejected():
    for raw in ["Конечно! Вот данные", "[1, 2]", '{"need": 5}', '{"phone": 123}']:
        with pytest.raises(ValueError):
            parse_reply(raw, TEXT)


def test_unknown_urgency_falls_back_to_normal():
    assert parse_reply(reply(urgency="ASAP!!!"), TEXT).urgency == "normal"


# --- сервис ---

def test_complete_request_creates_lead_and_summary():
    svc, _, crm = make([reply()])
    res = svc.handle(1, TEXT)
    assert res.kind == "created" and len(crm.leads) == 1
    assert "+79990001234" in res.manager_message and res.lead_id in res.manager_message


def test_missing_phone_asks_then_combines_messages():
    svc, llm, crm = make([reply(phone=None), reply()])
    first = svc.handle(1, "нужна доставка 3 тонн щебня в Химки завтра")
    assert first.kind == "ask" and "телефон" in first.client_reply and not crm.leads
    second = svc.handle(1, "Игорь, 8 999 000-12-34")
    assert second.kind == "created"
    assert "доставка 3 тонн" in llm.calls[1]["user"] and "8 999 000-12-34" in llm.calls[1]["user"]


def test_missing_need_asks_what_is_needed():
    svc, _, _ = make([reply(need=None)])
    assert "что именно" in svc.handle(1, TEXT).client_reply


def test_repeat_does_not_create_duplicate():
    svc, llm, crm = make([reply()])
    first = svc.handle(1, TEXT)
    again = svc.handle(1, TEXT.upper())
    assert again.kind == "duplicate" and again.lead_id == first.lead_id
    assert len(crm.leads) == 1 and len(llm.calls) == 1


def test_garbage_reply_goes_to_manager_as_is():
    svc, _, crm = make(["Извините, не могу помочь"])
    res = svc.handle(1, TEXT)
    assert res.kind == "fallback" and TEXT in res.manager_message and "не разобрана" in res.manager_message
    assert not crm.leads


def test_model_down_does_not_lose_request():
    svc, _, _ = make([LLMError("503")])
    res = svc.handle(1, TEXT)
    assert res.kind == "fallback" and TEXT in res.manager_message


# --- адаптеры и клиент модели ---

def bitrix(handler):
    return Bitrix24CRM("https://example.bitrix24.ru/rest/1/code/", httpx.Client(transport=httpx.MockTransport(handler)))


def test_bitrix_request_format():
    seen = {}

    def handler(req: httpx.Request):
        seen["url"], seen["body"] = str(req.url), json.loads(req.content)
        return httpx.Response(200, json={"result": 77, "time": {}})
    svc, _, _ = make([reply(budget="40 000 руб")], bitrix(handler))
    res = svc.handle(1, TEXT + ", бюджет 40 000 руб")
    f = seen["body"]["fields"]
    assert seen["url"] == "https://example.bitrix24.ru/rest/1/code/crm.lead.add.json"
    assert f["PHONE"] == [{"VALUE": "+79990001234", "VALUE_TYPE": "WORK"}]
    assert f["NAME"] == "Игорь" and f["OPPORTUNITY"] == 40000 and f["CURRENCY_ID"] == "RUB"
    assert res.lead_id == "77"


def test_bitrix_error_keeps_request_and_allows_retry():
    state = {"ok": False}

    def handler(req):
        return httpx.Response(200, json={"result": 5}) if state["ok"] else httpx.Response(
            401, json={"error": "INVALID_CREDENTIALS", "error_description": "bad webhook"})
    svc, _, _ = make([reply(), reply()], bitrix(handler))
    res = svc.handle(1, TEXT)
    assert res.kind == "crm_failed" and "bad webhook" in res.manager_message
    state["ok"] = True
    assert svc.handle(1, TEXT).kind == "created"   # неудача не записана как «уже принято»


def test_bitrix_unreachable_raises_crm_error():
    def handler(req):
        raise httpx.ConnectError("нет сети")
    with pytest.raises(CRMError):
        bitrix(handler).create_lead(parse_reply(reply(), TEXT), TEXT)


def test_openai_compatible_client_request_and_errors():
    seen = {}

    def handler(req: httpx.Request):
        seen["url"], seen["auth"], seen["body"] = str(req.url), req.headers["authorization"], json.loads(req.content)
        return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}]})
    c = OpenAICompatClient("https://llm.example.ru/v1/", "key", "m1", httpx.Client(transport=httpx.MockTransport(handler)))
    assert c.complete("sys", "text") == "{}"
    assert seen["url"] == "https://llm.example.ru/v1/chat/completions" and seen["auth"] == "Bearer key"
    assert seen["body"]["messages"][1] == {"role": "user", "content": "text"}
    bad = OpenAICompatClient("https://llm.example.ru/v1", "k", "m", httpx.Client(
        transport=httpx.MockTransport(lambda r: httpx.Response(503))))
    with pytest.raises(LLMError):
        bad.complete("s", "t")
