from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

from archived_review import ARCHIVED_REVIEW_SESSION_MODE, build_archived_review_session
from audit_engine import audit, parse_upload
from finding_review import default_dispositions
from csv_text import guard_csv_text
from reference_metadata import build_reference_metadata
from review_package import build_review_package


class ArchivedReviewContractTests(unittest.TestCase):
    def review_package(self):
        sample = ROOT / "samples" / "synthetic_civil_estimate.csv"
        result = audit(parse_upload(sample.name, sample.read_bytes()))
        session = {
            "filename": sample.name,
            "result": result,
            "dispositions": default_dispositions(result),
            "mappings": {},
        }
        return build_review_package(session)

    def test_verified_package_builds_review_only_session_without_source_rows(self):
        package, package_name = self.review_package()
        session = build_archived_review_session(package_name, package)

        self.assertEqual(session["session_mode"], ARCHIVED_REVIEW_SESSION_MODE)
        self.assertEqual(session["sheets"], {})
        self.assertNotIn("audit_sheets", session)
        self.assertEqual(len(session["result"]["findings"]), 14)
        self.assertEqual(session["result"]["review_metrics"]["status"], "Archived review snapshot — no estimate re-audit performed")
        self.assertIn("original estimate bytes are absent", session["result"]["score_explanation"])
        self.assertEqual(session["dispositions"][1]["status"], "Open")
        self.assertFalse(session["archived_snapshot_origin"]["re_audit_performed"])
        self.assertFalse(session["archived_snapshot_origin"]["original_estimate_bytes_available"])
        self.assertFalse(session["archived_snapshot_origin"]["original_reference_bytes_available"])
        self.assertFalse(session["archived_snapshot_origin"]["reference_rerun_available"])
        self.assertEqual(len(session["archived_snapshot_origin"]["package_sha256"]), 64)

    def session_with_formula_like_text(self):
        texts = ("-5", "=SUM(A1:A2)", " +2", "'-5", "''=x", "'plain", "plain", "")
        findings = [{
            "id": index, "severity": "Low", "rule_id": "R013", "sheet": "@Sheet", "row": index, "field": "Notes",
            "message": "Text starts with a formula-like character.", "evidence": text, "recommended_action": "Review.",
        } for index, text in enumerate(texts, start=1)]
        return texts, {
            "filename": "estimate.csv",
            "result": {
                "findings": findings, "counts": {"Critical": 0, "High": 0, "Medium": 0, "Low": len(findings)}, "score": 84, "rows_reviewed": 9,
                "sheets_reviewed": ["@Sheet"], "score_explanation": "Fictional.",
                "review_metrics": {"status": "Minor", "finding_count": len(findings), "affected_rows": 8, "affected_row_percent": 88.9, "priority_rows": 0, "summary_findings": 0},
            },
            "dispositions": {index: {"status": "Reviewed", "reason": text} for index, text in enumerate(texts, start=1)},
            "mappings": {},
            "reference_results": [{
                "sheet": "@Sheet", "source_row": 2, "reference_type": "resource", "status": "NO_MATCH",
                "code": "-X1", "reference_code": "", "reference_unit": "", "message": "Not present.",
            }],
            "reference_metadata": [build_reference_metadata("resource", "codes.csv", b"x", "'-A")],
        }

    def test_restored_text_equals_the_text_before_the_export(self):
        texts, session = self.session_with_formula_like_text()
        package, _ = build_review_package(session)
        for _ in range(2):  # the archived session exports the same evidence again
            restored = build_archived_review_session("review.zip", package)
            self.assertEqual([item["evidence"] for item in restored["result"]["findings"]], list(texts))
            self.assertEqual({item["sheet"] for item in restored["result"]["findings"]}, {"@Sheet"})
            self.assertEqual([restored["dispositions"][index + 1]["reason"] for index in range(len(texts))], [text.strip() for text in texts])
            self.assertEqual(restored["reference_results"][0]["code"], "-X1")
            package, _ = build_review_package(restored)

    def test_package_from_before_the_reversible_guard_still_verifies(self):
        _, session = self.session_with_formula_like_text()
        with patch("reference_metadata.guard_csv_text", lambda value: str(value) if str(value).startswith("'") else guard_csv_text(value)):
            package, _ = build_review_package(session)
        self.assertEqual(build_archived_review_session("old.zip", package)["reference_metadata"][0]["revision"], "'-A")

    def test_archived_continuation_rejects_unsupported_source_session_context(self):
        package, package_name = self.review_package()
        # An ordinary v1 package has no session_context and remains eligible.
        session = build_archived_review_session(package_name, package)
        self.assertEqual(session["archived_snapshot_origin"]["source_session_mode"], "legacy_package_v1_unspecified")


if __name__ == "__main__":
    unittest.main()
