#!/usr/bin/env python3
import json
import mimetypes
import os
import re
import subprocess
import sys
from pathlib import Path

import requests


ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent))
from wb_report_delivery import PACHCA_API_BASE, find_same_message, unping, verify_test_chat, verify_written_message


def required_env(name):
    value = os.getenv(name)
    if not value:
        raise RuntimeError(f"{name} is required")
    return value


def build_report():
    try:
        completed = subprocess.run(
            [sys.executable, str(ROOT / "build_action_report.py")],
            cwd=ROOT,
            text=True,
            capture_output=True,
            check=True,
        )
    except subprocess.CalledProcessError as exc:
        # Do not echo report data or service responses in this public runner.
        frames = re.findall(r'File ".*?([\\/][^\\/"]+\.py)", line (\d+), in (\w+)', exc.stderr or "")
        own = [f"{name[1:]}:{line} ({fn})" for name, line, fn in frames
               if name[1:] in {"build_action_report.py", "build_sheet_supplies_md.py", "custom_wb_fbo_supplies.py"}]
        raise RuntimeError("Ошибка построения отчёта WB: " + " → ".join(own[-5:])) from None
    return json.loads(completed.stdout)


def upload_file(token, file_path):
    headers = {"Authorization": f"Bearer {token}"}
    upload_response = requests.post(f"{PACHCA_API_BASE}/uploads", headers=headers, timeout=30)
    upload_response.raise_for_status()
    upload = upload_response.json()

    file_name = file_path.name
    file_key = upload["key"].replace("${filename}", file_name)
    fields = {key: value for key, value in upload.items() if key != "direct_url"}
    fields["key"] = file_key
    content_type = mimetypes.guess_type(file_name)[0] or "text/markdown"

    multipart = [(key, (None, str(value))) for key, value in fields.items()]
    with file_path.open("rb") as file_handle:
        multipart.append(("file", (file_name, file_handle, content_type)))
        s3_response = requests.post(upload["direct_url"], files=multipart, timeout=60)
    s3_response.raise_for_status()

    return {
        "key": file_key,
        "name": file_name,
        "file_type": "file",
        "size": file_path.stat().st_size,
    }


def send_message(token, entity_type, entity_id, content, files=None):
    payload = {
        "message": {
            "entity_type": entity_type,
            "entity_id": int(entity_id),
            "content": content,
        }
    }
    if files:
        payload["message"]["files"] = files
    response = requests.post(
        f"{PACHCA_API_BASE}/messages",
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        json=payload,
        timeout=30,
    )
    response.raise_for_status()
    data = response.json()
    return data.get("data", {}).get("id") or data.get("id")


def main():
    token = required_env("PACHCA_TOKEN")
    chat_id = verify_test_chat(token)
    report = build_report()

    if int(report.get("items") or 0) == 0:
        print(
            json.dumps(
                {
                    "status": "skipped",
                    "reason": "no_actions",
                    "items": 0,
                    "base_items": report.get("base_items"),
                    "stock_snapshot": report.get("stock_snapshot"),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return

    md_path = Path(report["md"])
    message_path = Path(report["message"])

    content = unping(message_path.read_text(encoding="utf-8").strip())
    previous = find_same_message(token, chat_id, content)
    if previous:
        verify_written_message(token, chat_id, previous)
        print(json.dumps({"status": "already_delivered", "message_id": previous}, ensure_ascii=False))
        return
    file_payload = upload_file(token, md_path)
    message_id = send_message(token, "discussion", chat_id, content, [file_payload])
    verify_written_message(token, chat_id, message_id)

    print(
        json.dumps(
            {
                "message_id": message_id,
            },
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
