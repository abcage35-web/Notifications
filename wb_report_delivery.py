# Shared destination gate for both WB reports. The established test room's ID
# is documented in PROJECT_CONTEXT.md. No production fallback is allowed.
import os
import re

import requests


PACHCA_API_BASE = "https://api.pachca.com/api/shared/v1"
TEST_CHAT_ID = "39363429"
TEST_CHAT_NAME = "новая беседа"
BOT_USER_ID = 721634


def verify_test_chat(token):
    chat_id = os.getenv("PACHCA_CHAT_ID", TEST_CHAT_ID).strip()
    if chat_id != TEST_CHAT_ID:
        raise RuntimeError("Отправка отчётов WB разрешена только в тестовый «Новая беседа»")
    profile = read_api(token, "/profile")
    if profile.get("id") != BOT_USER_ID or profile.get("bot") is not True:
        raise RuntimeError("API Пачки не подтвердил штатного бота")
    data = read_api(token, f"/chats/{chat_id}")
    name = " ".join(str(data.get("name") or "").casefold().split())
    if (str(data.get("id")) != TEST_CHAT_ID or name != TEST_CHAT_NAME
            or data.get("archived") is not False or data.get("personal") is not False
            or data.get("public") is not False):
        raise RuntimeError("API Пачки не подтвердил закрытую тестовую «Новая беседа»")
    return chat_id

def read_api(token, route, params=None):
    response = requests.get(
        f"{PACHCA_API_BASE}{route}",
        headers={"Authorization": f"Bearer {token}"},
        params=params,
        timeout=30,
    )
    response.raise_for_status()
    return response.json()["data"]


def find_same_message(token, chat_id, content):
    rows = read_api(token, "/messages", {"chat_id": chat_id, "limit": 20})
    if not isinstance(rows, list):
        raise RuntimeError("Не удалось безопасно проверить последние сообщения Пачки")
    for row in rows:
        if row.get("user_id") == BOT_USER_ID and (row.get("content") or "").strip() == content:
            return row.get("id")
    return None


def verify_written_message(token, chat_id, message_id):
    if not str(message_id).isdigit():
        raise RuntimeError("Пачка не вернула ID отправленного сообщения")
    message = read_api(token, f"/messages/{message_id}")
    if (str(message.get("id")) != str(message_id) or
            str(chat_id) not in {str(message.get("chat_id")), str(message.get("root_chat_id"))} or
            message.get("user_id") != BOT_USER_ID):
        raise RuntimeError("Контрольное чтение Пачки не подтвердило автора и чат сообщения")
    return message


def unping(text):
    """Keep responsible staff readable in tests without notifying them."""
    text = re.sub(r"<@(\d+)>", r"сотрудник #\1", text)
    return re.sub(r"(?<![\w.])@([\w.-]+)", r"\1", text)
