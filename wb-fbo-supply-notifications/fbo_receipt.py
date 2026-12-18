"""Daily FBO delivery receipts. No write side effects."""
from datetime import date, datetime
from hashlib import sha256
from pathlib import Path
import re

import requests

from wb_report_delivery import BOT_USER_ID, PACHCA_API_BASE, verify_written_message

PREFIX = "pachca_fbo_supplies_sheet_"


def edition_attachment(md_path):
    md_path = Path(md_path)
    match = re.fullmatch(PREFIX + r"(\d{4}-\d{2}-\d{2})\.md", md_path.name)
    if not match:
        raise RuntimeError("Unexpected FBO attachment filename")
    day = date.fromisoformat(match[1])
    raw = md_path.read_bytes()
    return day, md_path.name, f"{PREFIX}{day}_{sha256(raw).hexdigest()[:24]}.md"


def attachment_verified(message, expected_name, expected_key):
    files = message.get("files")
    return isinstance(files, list) and len(files) == 1 and (
        files[0].get("name") == expected_name
        and str(files[0].get("key") or "").rsplit("/", 1)[-1] == expected_key
        and files[0].get("file_type") == "file"
        and isinstance(files[0].get("id"), int) and files[0]["id"] > 0
    )


def find_fbo_receipt(token, chat_id, content, day, timezone, expected_name, expected_key):
    params = {"chat_id": chat_id, "sort": "id", "order": "desc", "limit": 50}
    seen = set()
    candidates = []
    date_prefix = f"{PREFIX}{day}"
    for _ in range(10):
        res = requests.get(f"{PACHCA_API_BASE}/messages", params=params,
                           headers={"Authorization": f"Bearer {token}"}, timeout=30)
        res.raise_for_status()
        payload = res.json()
        if not isinstance(payload.get("data"), list):
            raise RuntimeError("Cannot verify FBO delivery history")
        crossed = False
        for row in payload["data"]:
            stamp = datetime.fromisoformat(row["created_at"].replace("Z", "+00:00"))
            if stamp.tzinfo is None:
                raise RuntimeError("Cannot verify the date of a Pachca message")
            local_day = stamp.astimezone(timezone).date()
            crossed |= local_day < day
            if row.get("user_id") != BOT_USER_ID:
                continue
            files = row.get("files") or []
            by_name = any(str(f.get("name") or "").startswith(date_prefix) for f in files)
            same_text = (row.get("content") or "").strip() == content
            if by_name or (local_day == day and same_text):
                candidates.append(row.get("id"))
        page = payload.get("meta", {}).get("paginate", {})
        cursor = page.get("next_page")
        if crossed or page.get("has_next") is False or (not cursor and len(payload["data"]) < 50):
            break
        if not cursor or cursor in seen:
            raise RuntimeError("Cannot finish checking FBO delivery history")
        seen.add(cursor)
        params["cursor"] = cursor
    else:
        raise RuntimeError("Too many Pachca pages to verify the FBO edition")
    if not candidates:
        return None
    if len(candidates) != 1 or not str(candidates[0]).isdigit():
        raise RuntimeError("Ambiguous same-day FBO receipts; holding without send")
    msg = verify_written_message(token, chat_id, candidates[0])
    if (str(msg.get("chat_id")) != str(chat_id)
            or (msg.get("content") or "").strip() != content
            or not attachment_verified(msg, expected_name, expected_key)):
        raise RuntimeError("Same-day FBO attachment not verified; holding without send")
    return candidates[0]
