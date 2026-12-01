"""Имитация языковой модели для тестов и демо: заранее заданные ответы, запоминает, что у неё спросили."""


class FakeLLM:
    def __init__(self, replies: list):
        self.replies = list(replies)      # строка - ответ модели; исключение - сбой
        self.calls: list[dict] = []       # что ушло в модель и что вернулось

    def complete(self, system: str, user: str) -> str:
        reply = self.replies.pop(0)
        self.calls.append({"system": system, "user": user,
                           "reply": repr(reply) if isinstance(reply, Exception) else reply})
        if isinstance(reply, Exception):
            raise reply
        return reply
