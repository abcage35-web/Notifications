# Shared destination gate for both WB reports. The established test room's ID
# is documented in PROJECT_CONTEXT.md. No production fallback is allowed.
import os
import re

import requests


PACHCA_API_BASE = "https://api.pachca.com/api/shared/v1"
TEST_CHAT_ID = "39363429"
TEST_CHAT_NAME = "новая беседа"


def verify_test_chat(token):
    chat_id = os.getenv("PACHCA_CHAT_ID", TEST_CHAT_ID).strip()
    if chat_id != TEST_CHAT_ID:
        raise RuntimeError("Отправка отчётов WB разрешена только в тестовый «Новая беседа»")
    response = requests.get(
        f"{PACHCA_API_BASE}/chats/{chat_id}",
        headers={"Authorization": f"Bearer {token}"},
        timeout=30,
    )
    response.raise_for_status()
    data = response.json().get("data") or {}
    name = " ".join(str(data.get("name") or "").casefold().split())
    if (str(data.get("id")) != TEST_CHAT_ID or name != TEST_CHAT_NAME
            or data.get("archived") is not False or data.get("personal") is not False
            or data.get("public") is not False):
        raise RuntimeError("API Пачки не подтвердил закрытую тестовую «Новая беседа»")
    return chat_id

def unping(text):
    """Keep responsible staff readable in tests without notifying them."""
    text = re.sub(r"<@(\d+)>", r"сотрудник #\1", text)
    return re.sub(r"(?<![\w.])@([\w.-]+)", r"\1", text)
