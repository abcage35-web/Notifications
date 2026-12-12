import io
import unittest
from unittest.mock import patch

import build_wb_articles_marketer_report as report
import marketer_assignments as assignments


class MarketerAssignmentsTest(unittest.TestCase):
    def test_report_loads_marketers_without_fbo_builder(self):
        self.assertIs(report.load_marketer_by_article, assignments.load_marketer_by_article)

    def test_csv_overrides_known_tag_and_reads_marketer_column_only(self):
        csv_bytes = (
            "article,x,y,manager,marketer\n"
            "101,,, @account_manager , @actual_marketer \n"
            "102,,,@manager_only,\n"
            "103,,,@manager_only\n"
            "not_a_sku,,,@manager,@marketer\n"
            "104,,,@manager,No_tag\n"
        ).encode("utf-8-sig")
        with patch.object(assignments, "MARKETER_BY_ARTICLE", {"101": "@old", "105": "@fallback"}), \
             patch.object(assignments, "urlopen", return_value=io.BytesIO(csv_bytes)) as request:
            self.assertEqual(report.load_marketer_by_article(), {"101": "@actual_marketer", "105": "@fallback"})
        self.assertEqual(request.call_args.args[0].full_url, assignments.MARKETER_CSV_URL)
        self.assertEqual(request.call_args.kwargs["timeout"], 30)

    def test_strict_source_failure_is_not_masked(self):
        err = OSError("fixture offline")
        with patch.object(assignments, "STRICT_SOURCE_LOADING", True), \
             patch.object(assignments, "urlopen", side_effect=err):
            with self.assertRaises(RuntimeError) as problem:
                report.load_marketer_by_article()
        self.assertIs(problem.exception.__cause__, err)

    def test_non_strict_failure_retains_only_known_fallback(self):
        fallback = {"101": "@fallback"}
        with patch.object(assignments, "STRICT_SOURCE_LOADING", False), \
             patch.object(assignments, "MARKETER_BY_ARTICLE", fallback), \
             patch.object(assignments, "urlopen", side_effect=OSError("fixture offline")):
            result = report.load_marketer_by_article()
        self.assertEqual(result, fallback)
        self.assertIsNot(result, fallback)
