import contextlib
import io
import os
import unittest
from datetime import date
from unittest import mock

import send_pachca_report as sender
import build_action_report as actions
from wb_report_delivery import unping, verify_test_chat, TEST_CHAT_ID


class StockSnapshotGuardTest(unittest.TestCase):
    def test_loads_stock_snapshot_from_raw_wb_stock(self):
        db = mock.Mock()
        db.query.return_value = [
            {"date": "2026-07-17", "total_fbo": 170_812, "positive_skus": 302, "account_count": 4}
        ]

        snapshot = actions.fbo.load_valid_wb_stock_snapshot(db, date(2026, 7, 17))

        sql = db.query.call_args.args[0]
        self.assertIn("mp.wb_core__stocks", sql)
        self.assertIn("account_id IN (1, 2, 10, 11)", sql)
        self.assertIn("SUM(COALESCE(fbo_amount, 0))", sql)
        self.assertNotIn("mp.mp_core__realtime_stocks_data", sql)
        self.assertEqual(snapshot["date"], date(2026, 7, 17))

    def test_fallback_when_latest_day_misses_one_cabinet(self):
        db = mock.Mock()
        db.query.return_value = [
            {"date": "2026-12-11", "total_fbo": 49_000, "positive_skus": 240, "account_count": 3},
            {"date": "2026-12-10", "total_fbo": 55_000, "positive_skus": 260, "account_count": 4},
        ]
        snapshot = actions.fbo.load_valid_wb_stock_snapshot(db, date(2026, 12, 11))
        self.assertEqual(snapshot["date"], date(2026, 12, 10))
        self.assertEqual(snapshot["fallback_reason"], "latest_snapshot_incomplete")

    def test_rejects_incomplete_snapshot_without_fallback(self):
        db = mock.Mock()
        db.query.return_value = [
            {"date": "2026-12-11", "total_fbo": 49_000, "positive_skus": 240, "account_count": 3},
        ]
        with self.assertRaisesRegex(RuntimeError, "всем четырём кабинетам"):
            actions.fbo.load_valid_wb_stock_snapshot(db, date(2026, 12, 11))

    def test_sku_query_pins_same_source_scope_and_date(self):
        sql = actions.fbo.wb_stock_by_sku_sql(date(2026, 12, 11), ["2345", "2345", "1234", "unsafe"])
        self.assertIn("mp.wb_core__stocks", sql)
        self.assertIn("account_id IN (1, 2, 10, 11)", sql)
        self.assertIn("date_at = DATE('2026-12-11')", sql)
        self.assertIn("sku IN (1234,2345)", sql)
        self.assertIn("warehouse_id IN (-999999, -999998)", sql)
        self.assertNotIn("unsafe", sql)

    def test_campaign_lookup_uses_ordinary_read_only_sql(self):
        db = mock.Mock()
        db.query.return_value = [{"sku": "123", "rk_count": 1, "paused_count": 1}]
        result = actions.fbo.load_rk_by_article(db, {"123"})
        sql = db.query.call_args.args[0]
        self.assertTrue(sql.lstrip().startswith("SELECT "))
        self.assertNotIn("REPLACE(", sql)
        self.assertIn("REGEXP_LIKE", sql)
        self.assertEqual(result["123"]["rk_paused_count"], 1)
        self.assertTrue(result["123"]["rk_created"])

    def test_uses_current_healthy_snapshot(self):
        snapshot = actions.fbo.choose_wb_stock_snapshot(
            [
                {"date": "2026-07-13", "total_fbo": 200_000, "positive_skus": 300},
                {"date": "2026-07-12", "total_fbo": 210_000, "positive_skus": 310},
            ],
            date(2026, 7, 13),
        )
        self.assertEqual(snapshot["date"], date(2026, 7, 13))
        self.assertFalse(snapshot["fallback_used"])

    def test_falls_back_from_empty_current_snapshot(self):
        snapshot = actions.fbo.choose_wb_stock_snapshot(
            [
                {"date": "2026-07-13", "total_fbo": 0, "positive_skus": 0},
                {"date": "2026-07-12", "total_fbo": 207_335, "positive_skus": 316},
            ],
            date(2026, 7, 13),
        )
        self.assertEqual(snapshot["date"], date(2026, 7, 12))
        self.assertTrue(snapshot["fallback_used"])
        self.assertEqual(snapshot["fallback_reason"], "latest_snapshot_empty")

    def test_falls_back_from_partial_anomalous_snapshot(self):
        snapshot = actions.fbo.choose_wb_stock_snapshot(
            [
                {"date": "2026-07-13", "total_fbo": 10_000, "positive_skus": 20},
                {"date": "2026-07-12", "total_fbo": 207_335, "positive_skus": 316},
            ],
            date(2026, 7, 13),
        )
        self.assertEqual(snapshot["date"], date(2026, 7, 12))
        self.assertEqual(snapshot["fallback_reason"], "latest_snapshot_anomalous_drop")

    def test_rejects_stale_snapshot(self):
        with self.assertRaisesRegex(RuntimeError, "Нет свежего валидного среза"):
            actions.fbo.choose_wb_stock_snapshot(
                [{"date": "2026-07-10", "total_fbo": 200_000, "positive_skus": 300}],
                date(2026, 7, 13),
            )

    def test_rejects_all_empty_snapshots(self):
        with self.assertRaisesRegex(RuntimeError, "Все доступные срезы"):
            actions.fbo.choose_wb_stock_snapshot(
                [{"date": "2026-07-13", "total_fbo": 0, "positive_skus": 0}],
                date(2026, 7, 13),
            )


class PachcaSendGuardTest(unittest.TestCase):
    def test_does_not_upload_or_send_empty_action_report(self):
        empty_report = {
            "items": 0,
            "base_items": 286,
            "stock_snapshot": {"date": "2026-07-13", "total_fbo": 200_000},
        }
        output = io.StringIO()
        with (
            mock.patch.dict(os.environ, {"PACHCA_TOKEN": "token", "PACHCA_CHAT_ID": TEST_CHAT_ID}),
            mock.patch.object(sender, "verify_test_chat", return_value=TEST_CHAT_ID),
            mock.patch.object(sender, "build_report", return_value=empty_report),
            mock.patch.object(sender, "upload_file") as upload_file,
            mock.patch.object(sender, "send_message") as send_message,
            contextlib.redirect_stdout(output),
        ):
            sender.main()

        upload_file.assert_not_called()
        send_message.assert_not_called()
        self.assertIn('"status": "skipped"', output.getvalue())


    def test_test_message_has_no_staff_mentions(self):
        self.assertEqual(unping("@tester / <@123> / test@example.com"), "tester / сотрудник #123 / test@example.com")

    def test_rejects_old_chat_before_api(self):
        with mock.patch.dict(os.environ, {"PACHCA_CHAT_ID": "36815841"}):
            with mock.patch("wb_report_delivery.requests.get") as get:
                with self.assertRaisesRegex(RuntimeError, "разрешена только"):
                    verify_test_chat("mock")
        get.assert_not_called()

    def test_verifies_exact_private_test_room(self):
        with mock.patch.dict(os.environ, {"PACHCA_CHAT_ID": TEST_CHAT_ID}):
            with mock.patch("wb_report_delivery.requests.get") as get:
                card = {"id": int(TEST_CHAT_ID), "name": "Новая беседа", "personal": False,
                        "archived": False, "public": False}
                def response(url, **_):
                    if url.endswith("/profile"):
                        return mock.Mock(**{"json.return_value": {"data": {"id": 721634, "bot": True}}})
                    return mock.Mock(**{"json.return_value": {"data": card}})
                get.side_effect = response
                self.assertEqual(verify_test_chat("mock"), TEST_CHAT_ID)
                card["name"] = "РК/цены"
                with self.assertRaisesRegex(RuntimeError, "не подтвердил"):
                    verify_test_chat("mock")

    def test_unknown_review_metrics_do_not_trigger_bzo(self):
        self.assertFalse(actions.is_bzo_action({"fbo": 55, "nm_feedbacks": 1, "orders_7d": 1}))
        self.assertTrue(actions.is_bzo_action({
            "fbo": 55, "nm_feedbacks": 1, "orders_7d": 1, "feedback_points": 0,
            "card_metrics_verified": True,
        }))

    def test_order_queries_keep_datetime_index_available(self):
        db = mock.Mock()
        db.query.return_value = []
        actions.fbo.load_orders_7d_by_article(db, {"123"})
        sql = db.query.call_args.args[0]
        self.assertIn("order_date >=", sql)
        self.assertNotIn("DATE(order_date)", sql)
        actions.load_orders_3d_excluding_today(db, {"123"})
        sql = db.query.call_args.args[0]
        self.assertIn("order_date <", sql)
        self.assertNotIn("DATE(order_date)", sql)


    def test_reports_do_not_render_marketer_tags(self):
        row = {"article": "12345", "fbo": 55, "name": "Товар", "category": "Гантели",
               "manager": "Менеджер", "marketer": "@marketing_example"}
        for block in (
            actions.message_item_line("create_rk", row),
            actions.message_item_line("check_rk", row),
            actions.message_item_line("disable_rk", row),
            actions.table_row("create_rk", row),
            "\n".join(actions.check_rk_message_lines([row])),
        ):
            self.assertNotIn("marketing_example", block)
        self.assertIn("Гантели", "\n".join(actions.check_rk_message_lines([row])))
        self.assertIn("Менеджер", actions.table_row("create_rk", row))


    def test_combined_stock_and_turnover(self):
        both = {"fbo": 1, "fbs": 1}
        self.assertEqual(actions.fbo.stock_fbo_fbs(both), "1 + 1 = 2")
        self.assertEqual(actions.fbo.turnover_days(both, 3), 2)
        self.assertIsNone(actions.fbo.turnover_days(both, 0))
        self.assertIn("fbs_current", actions.fbo.wb_stock_by_sku_sql(date(2026, 12, 11)))

    def test_drr_periods_are_aligned_and_displayed_in_order(self):
        db = mock.Mock()
        db.query.side_effect = [
            [{"sku": "123", "spent_yesterday": 100, "spent_3d": 300}],
            [{"sku": "123", "revenue_yesterday": 1000, "revenue_3d": 2000, "orders_3d": 3}],
        ]
        row = actions.fbo.load_closed_ad_metrics(db, {"123"})["123"]
        self.assertEqual(row["drr_yesterday"], 10)
        self.assertEqual(row["drr_3d_excl_today"], 15)
        self.assertEqual(actions.fbo.closed_ad_values(row), ("100 ₽", "10,0%", "300 ₽", "15,0%"))
        self.assertIsNone(actions.fbo.drr_percent(100, 0))
        rendered = actions.message_item_line("disable_rk", {**row, "article": "123", "name": "Товар", "fbo": 1, "fbs": 1})
        labels = actions.fbo.CLOSED_AD_LABELS
        self.assertEqual(sorted(rendered.index(name) for name in labels), [rendered.index(name) for name in labels])
        self.assertIn("FBO + FBS: `1 + 1 = 2`", rendered)


if __name__ == "__main__":
    unittest.main()
