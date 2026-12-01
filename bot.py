"""Тонкая обёртка aiogram 3: вся логика - в ai_intake.service."""
import asyncio

from aiogram import Bot, Dispatcher
from aiogram.filters import CommandStart
from aiogram.types import Message

from ai_intake.config import load
from ai_intake.crm import Bitrix24CRM
from ai_intake.extract import OpenAICompatClient
from ai_intake.service import IntakeService

dp = Dispatcher()
service: IntakeService
manager_chat_id: int


@dp.message(CommandStart())
async def start(m: Message):
    await m.answer("Здравствуйте! Опишите, что вам нужно, и оставьте телефон - передам менеджеру.")


@dp.message()
async def on_text(m: Message):
    if not m.text:
        return
    res = await asyncio.to_thread(service.handle, m.chat.id, m.text)   # модель и CRM - блокирующие вызовы
    await m.answer(res.client_reply)
    if res.manager_message:
        await m.bot.send_message(manager_chat_id, res.manager_message)


async def main():
    global service, manager_chat_id
    cfg = load()
    manager_chat_id = cfg.manager_chat_id
    service = IntakeService(OpenAICompatClient(cfg.llm_base_url, cfg.llm_api_key, cfg.llm_model),
                            Bitrix24CRM(cfg.bitrix_webhook_url), cfg.db_path)
    await dp.start_polling(Bot(cfg.bot_token))


if __name__ == "__main__":
    asyncio.run(main())
