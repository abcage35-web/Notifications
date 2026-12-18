from datetime import date, timedelta, timezone
from types import SimpleNamespace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, main
from unittest.mock import patch

import fbo_receipt as f

D = date(2026, 12, 17)
TZ = timezone(timedelta(hours=4))
CONTENT = "**ВЧЕРА и СЕГОДНЯ:**"
NAME = "pachca_fbo_supplies_sheet_2026-12-17.md"
KEY = "pachca_fbo_supplies_sheet_2026-12-17_123.md"


def file(key=KEY):
    return dict(name=NAME, key=f"attaches/files/1/abc/{key}", file_type="file", id=42)


def row(stamp="2026-12-17T05:01:00Z", author=f.BOT_USER_ID, files=(), text=CONTENT):
    return dict(id=123, user_id=author, chat_id=39363429, content=text,
                created_at=stamp, files=list(files))


def response(rows, more=False, cursor=None):
    return SimpleNamespace(raise_for_status=lambda: None,
        json=lambda: {"data": rows, "meta": {"paginate": {"has_next": more,"next_page": cursor}}})


def find():
    return f.find_fbo_receipt("fixture", "39363429", CONTENT, D, TZ, NAME, KEY)


class DailyReceiptTests(TestCase):
    def check(self, rows, result=None, error=False, verified=None):
        with patch.object(f.requests,"get",return_value=response(rows)), patch.object(f,"verify_written_message",return_value=verified):
            if error:
                with self.assertRaises(RuntimeError):
                    find()
            else:
                self.assertEqual(find(), result)

    def test_dec_12_identical_summary_does_not_suppress_dec_17(self):
        self.check([row(stamp="2026-12-12T05:01:00Z")])

    def test_verified_attachment_skips_replay(self):
        r = row(files=[file()])
        self.check([r], result=123, verified=r)

    def test_same_day_missing_file_holds(self):
        r = row()
        self.check([r], error=True, verified=r)

    def test_same_day_changed_file_holds_even_if_summary_changed(self):
        r = row(files=[file(KEY.replace("_123","_456"))], text="changed")
        self.check([r], error=True, verified=r)

    def test_same_name_wrong_key_holds(self):
        r = row(files=[file("unverified.md")])
        self.check([r], error=True, verified=r)

    def test_foreign_author_does_not_suppress(self):
        self.check([row(author=999,files=[file()])])

    def test_local_midnight_counts_previous_utc_date(self):
        r = row(stamp="2026-12-16T22:01:00Z",files=[file()])
        self.check([r],result=123,verified=r)

    def test_cursor_reads_earlier_same_day_receipt(self):
        r = row(files=[file()])
        with patch.object(f.requests,"get",side_effect=[response([row(author=999)],True,"next"),response([r])]),patch.object(f,"verify_written_message",return_value=r):
            self.assertEqual(find(),123)

    def test_distinct_days_or_bytes_have_distinct_names(self):
        with TemporaryDirectory() as tmp:
            a = Path(tmp) / "pachca_fbo_supplies_sheet_2026-12-16.md"
            b = Path(tmp) / "pachca_fbo_supplies_sheet_2026-12-17.md"
            a.write_bytes(b"aa")
            b.write_bytes(b"aa")
            self.assertNotEqual(f.edition_attachment(a)[1],f.edition_attachment(b)[1])
            before = f.edition_attachment(b)
            b.write_bytes(b"bb")
            self.assertNotEqual(before[2], f.edition_attachment(b)[2])

if __name__ == "__main__":
    main()
