from __future__ import annotations

import io
import json
import sys
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

import package_preview
from audit_engine import audit, parse_upload
from finding_review import MAX_REVIEW_REASON_CHARS, default_dispositions, set_disposition
from package_preview import inspect_review_package_members, snapshot_preview_body
from reference_metadata import build_reference_metadata
from review_package import MAX_MEMBER_BYTES, build_review_package, integrity_manifest, verify_review_package


class PackagePreviewTests(unittest.TestCase):
    def session(self, filename="synthetic_civil_estimate.csv"):
        sample = ROOT / "samples" / "synthetic_civil_estimate.csv"
        result = audit(parse_upload(sample.name, sample.read_bytes()))
        return {
            "filename": filename,
            "result": result,
            "dispositions": default_dispositions(result),
            "mappings": {},
        }

    def rebuild(self, package: bytes, mutate):
        with zipfile.ZipFile(io.BytesIO(package), "r") as book:
            members = {name: book.read(name) for name in book.namelist() if name != "integrity.json"}
        mutate(members)
        members["integrity.json"] = (
            json.dumps(integrity_manifest(members), indent=2, sort_keys=True, ensure_ascii=False) + "\n"
        ).encode("utf-8")
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as book:
            for name in sorted(members):
                book.writestr(name, members[name])
        return output.getvalue()

    def test_verified_package_contains_read_only_bounded_snapshot(self):
        package, _ = build_review_package(self.session())
        verified = verify_review_package(package)
        preview = verified["snapshot_preview"]
        self.assertFalse(preview["session_restored"])
        self.assertEqual(preview["source_filename"], "synthetic_civil_estimate.csv")
        self.assertEqual(preview["finding_total"], 14)
        self.assertEqual(preview["reference_total"], 0)
        self.assertEqual(preview["review_status_counts"]["Open"], 14)

        bounded = inspect_review_package_members(package, {"valid": True}, row_limit=2)
        self.assertEqual(len(bounded["finding_rows"]), 2)
        self.assertTrue(bounded["findings_truncated"])
        self.assertEqual(bounded["finding_total"], 14)

    def test_preview_escapes_package_text_and_never_renders_member_html(self):
        package, _ = build_review_package(self.session("<script>alert(1)</script>.csv"))
        preview = verify_review_package(package)["snapshot_preview"]
        body = snapshot_preview_body(preview)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;.csv", body)
        self.assertNotIn("<script>alert(1)</script>.csv", body)
        self.assertIn("does not render package <code>summary.html</code>", body)
        self.assertIn("never exposes a session-restore action", body)
        self.assertNotIn("<form", body)
        self.assertNotIn("<iframe", body)

    def test_rehashed_manifest_with_relaxed_safety_is_rejected_semantically(self):
        package, _ = build_review_package(self.session())

        def mutate(members):
            manifest = json.loads(members["manifest.json"].decode("utf-8"))
            manifest["safety"]["bid_certified"] = True
            members["manifest.json"] = (
                json.dumps(manifest, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
            ).encode("utf-8")

        changed = self.rebuild(package, mutate)
        with self.assertRaisesRegex(ValueError, "safety state"):
            verify_review_package(changed)

    def test_rehashed_review_evidence_mismatch_is_rejected_semantically(self):
        package, _ = build_review_package(self.session())

        def mutate(members):
            text = members["review.csv"].decode("utf-8")
            members["review.csv"] = text.replace("Quantity is zero.", "Different finding evidence.", 1).encode("utf-8")

        changed = self.rebuild(package, mutate)
        with self.assertRaisesRegex(ValueError, "evidence does not match"):
            verify_review_package(changed)

    def test_rehashed_invalid_review_state_is_rejected_semantically(self):
        package, _ = build_review_package(self.session())

        def mutate(members):
            text = members["review.csv"].decode("utf-8")
            members["review.csv"] = text.replace(",Open,", ",Approve everything,", 1).encode("utf-8")

        changed = self.rebuild(package, mutate)
        with self.assertRaisesRegex(ValueError, "invalid review disposition"):
            verify_review_package(changed)

    def test_formula_like_reference_metadata_still_verifies(self):
        for text in ("-A", "=REV(1)", "+2", "@issue"):
            with self.subTest(text=text):
                session = self.session()
                session["reference_results"] = [{
                    "sheet": "synthetic_civil_estimate", "source_row": 2, "reference_type": "resource",
                    "status": "NO_MATCH", "code": "M-1", "reference_code": "", "reference_unit": "", "message": "Not present.",
                }]
                session["reference_metadata"] = [
                    build_reference_metadata("resource", f"{text}.csv", b"resource_code,unit\nEQ-1,HR\n", text)
                ]
                package, _ = build_review_package(session)
                verified = verify_review_package(package)
                self.assertEqual(verified["snapshot_preview"]["reference_metadata"][0]["revision"], text)

        def mutate(members):
            members["references.csv"] = members["references.csv"].replace(b"@issue,", b"@other,")

        with self.assertRaisesRegex(ValueError, "metadata does not match"):
            verify_review_package(self.rebuild(package, mutate))

    def test_rehashed_authority_claim_is_rejected(self):
        session = self.session()
        session["reference_results"] = [{
            "sheet": "s", "source_row": 2, "reference_type": "resource", "status": "NO_MATCH",
            "code": "M-1", "reference_code": "", "reference_unit": "", "message": "Not present.",
        }]
        session["reference_metadata"] = [build_reference_metadata("resource", "codes.csv", b"x", "A")]
        package, _ = build_review_package(session)

        def claim_everywhere(members):
            for name in ("manifest.json", "references.csv"):
                members[name] = members[name].replace(b"NOT_ESTABLISHED_BY_APP", b"ESTABLISHED_BY_APP")

        def claim_without_metadata(members):
            manifest = json.loads(members["manifest.json"])
            manifest["reference_metadata"] = []
            members["manifest.json"] = json.dumps(manifest).encode()
            members["references.csv"] = members["references.csv"].replace(b"NOT_ESTABLISHED_BY_APP", b"APPROVED")

        for mutate in (claim_everywhere, claim_without_metadata):
            with self.subTest(mutate=mutate.__name__):
                with self.assertRaisesRegex(ValueError, "claims reference authority"):
                    verify_review_package(self.rebuild(package, mutate))

    def test_row_count_is_bounded_when_verifying_and_when_exporting(self):
        package, _ = build_review_package(self.session())
        with patch("package_preview.MAX_PACKAGE_ROWS", 14):
            self.assertTrue(verify_review_package(package)["valid"])
        with patch("package_preview.MAX_PACKAGE_ROWS", 13):
            with self.assertRaisesRegex(ValueError, "more than 13 rows"):
                verify_review_package(package)
        with patch("review_package.MAX_PACKAGE_ROWS", 13):
            with self.assertRaisesRegex(ValueError, "cannot be exported.*more than 13 rows"):
                build_review_package(self.session())

    def test_row_limit_is_out_of_reach_for_files_within_the_size_limit(self):
        """The limit stops crafted files of tiny rows; no real audit may meet it before the 25 MB of a member."""
        row = {"sheet": "S", "row": "2", "field": "unit", "message": "Unit is blank.", "evidence": "", "id": "1",
               "severity": "Medium", "rule_id": "R007", "recommended_action": "Enter or verify the unit.",
               "review_status": "Open", "review_reason": ""}  # the shortest texts of any rule
        for fields in (package_preview._FINDING_FIELDS, package_preview._REVIEW_FIELDS):
            size = len(",".join(row[field] for field in fields)) + 2
            self.assertGreater(size * package_preview.MAX_PACKAGE_ROWS, MAX_MEMBER_BYTES)

    def test_longest_accepted_review_reason_still_verifies(self):
        session = self.session()
        reason = "=" + "x" * (MAX_REVIEW_REASON_CHARS - 1)
        set_disposition(session["dispositions"], 1, "Reviewed", reason)
        package, _ = build_review_package(session)
        self.assertTrue(verify_review_package(package)["valid"])

    def test_package_that_could_not_be_verified_is_not_exported(self):
        session = self.session()
        session["result"]["findings"][0]["evidence"] = "x" * 140_000
        with self.assertRaisesRegex(ValueError, "cannot be exported.*findings.csv.*longer than"):
            build_review_package(session)

        with patch("review_package.MAX_MEMBER_BYTES", 500):
            with self.assertRaisesRegex(ValueError, "cannot be exported.*verification limit"):
                build_review_package(self.session())
        with patch("review_package.MAX_TOTAL_UNCOMPRESSED_BYTES", 500):
            with self.assertRaisesRegex(ValueError, "cannot be exported.*uncompressed verification limit"):
                build_review_package(self.session())

    def test_preview_requires_prior_integrity_result(self):
        package, _ = build_review_package(self.session())
        with self.assertRaisesRegex(ValueError, "successful integrity result"):
            inspect_review_package_members(package, {"valid": False})
        with self.assertRaisesRegex(ValueError, "row limit"):
            inspect_review_package_members(package, {"valid": True}, row_limit=0)


if __name__ == "__main__":
    unittest.main()
