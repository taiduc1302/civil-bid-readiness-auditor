from __future__ import annotations

import copy
import csv
import io
import json
import re
import sys
import unittest
import zipfile
from itertools import product
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

from archived_review import build_archived_review_session
from audit_engine import RULE_SEVERITY, audit, parse_upload
from finding_review import default_dispositions
from review_delta import compare_review_packages
from reference_metadata import build_reference_metadata
from reference_session import validate_reference_submission
from review_delta_export import (
    _finding_csv,
    _metadata_csv,
    _reference_csv,
    build_review_delta_export,
    delta_export_integrity,
    delta_export_manifest,
    verify_review_delta_export,
)
from review_delta_verification import verification_page_body
from review_package import build_review_package


def _json_bytes(value):
    return (json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8")


class ReviewDeltaVerificationSemanticTests(unittest.TestCase):
    def reference_check(self, code, status):
        listed = status == "MATCH"
        return {
            "sheet": "Estimate", "source_row": 2, "reference_type": "resource", "status": status, "code": code,
            "reference_code": code if listed else "", "reference_unit": "EA" if listed else "", "message": "Fictional check.",
        }

    def bundle(self):
        sample = ROOT / "samples" / "synthetic_civil_estimate.csv"
        result = audit(parse_upload(sample.name, sample.read_bytes()))
        earlier = {
            "filename": sample.name,
            "result": result,
            "dispositions": default_dispositions(result),
            "mappings": {},
        }
        earlier["reference_results"] = [self.reference_check("M-1", "NO_MATCH"), self.reference_check("M-2", "MATCH")]
        earlier["reference_metadata"] = [build_reference_metadata("resource", "codes.csv", b"one", "A")]
        later = copy.deepcopy(earlier)
        later["dispositions"][1] = {"status": "Reviewed", "reason": "Checked."}
        later["reference_results"][0] = self.reference_check("M-1", "MATCH")
        later["reference_results"].append(self.reference_check("M-3", "MATCH"))
        later["reference_metadata"] = [build_reference_metadata("resource", "codes.csv", b"two", "B")]
        comparison = compare_review_packages(
            "earlier.zip", build_review_package(earlier)[0],
            "later.zip", build_review_package(later)[0],
        )
        return build_review_delta_export(comparison)[0]

    def members(self):
        with zipfile.ZipFile(io.BytesIO(self.bundle())) as book:
            return {name: book.read(name) for name in book.namelist()}

    def make_rehashed_zip(self, members):
        members = dict(members)
        members.pop("integrity.json", None)
        members["integrity.json"] = _json_bytes(delta_export_integrity(members))
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as book:
            for name, payload in members.items():
                book.writestr(name, payload)
        return output.getvalue()

    def test_rehashed_summary_counts_cannot_disagree_with_change_rows(self):
        members = self.members()
        comparison = json.loads(members["review_delta.json"])
        comparison["finding_counts"]["UNCHANGED"] += 1
        members["review_delta.json"] = _json_bytes(comparison)
        members["manifest.json"] = _json_bytes(delta_export_manifest(comparison))
        with self.assertRaisesRegex(ValueError, "finding_counts do not match"):
            verify_review_delta_export(self.make_rehashed_zip(members))

    def test_rehashed_duplicate_finding_anchor_fails_before_csv_agreement(self):
        members = self.members()
        comparison = json.loads(members["review_delta.json"])
        duplicate = copy.deepcopy(comparison["finding_changes"][0])
        comparison["finding_changes"].append(duplicate)
        comparison["finding_counts"][duplicate["change_type"]] += 1
        members["review_delta.json"] = _json_bytes(comparison)
        members["manifest.json"] = _json_bytes(delta_export_manifest(comparison))
        with self.assertRaisesRegex(ValueError, "duplicate finding anchor"):
            verify_review_delta_export(self.make_rehashed_zip(members))

    def test_rehashed_unknown_change_type_fails_closed(self):
        members = self.members()
        comparison = json.loads(members["review_delta.json"])
        comparison["finding_changes"][0]["change_type"] = "BETTER"
        members["review_delta.json"] = _json_bytes(comparison)
        members["manifest.json"] = _json_bytes(delta_export_manifest(comparison))
        with self.assertRaisesRegex(ValueError, "unsupported finding change type"):
            verify_review_delta_export(self.make_rehashed_zip(members))

    def rewritten(self, mutate):
        """Change the comparison and regenerate every dependent member and hash consistently."""
        members = self.members()
        comparison = json.loads(members["review_delta.json"])
        mutate(comparison)
        for counts, rows in (
            ("finding_counts", "finding_changes"),
            ("reference_counts", "reference_changes"),
            ("reference_metadata_counts", "reference_metadata_changes"),
        ):
            comparison[counts] = {key: 0 for key in comparison[counts]}
            for row in comparison[rows]:
                comparison[counts][row["change_type"]] += 1
        members["review_delta.json"] = _json_bytes(comparison)
        members["manifest.json"] = _json_bytes(delta_export_manifest(comparison))
        members["finding_changes.csv"] = _finding_csv(comparison)
        members["reference_changes.csv"] = _reference_csv(comparison)
        members["reference_metadata_changes.csv"] = _metadata_csv(comparison)
        return self.make_rehashed_zip(members)

    def test_rewriting_without_a_change_still_verifies(self):
        self.assertTrue(verify_review_delta_export(self.rewritten(lambda comparison: None))["valid"])

    def test_review_states_the_app_never_writes_are_refused(self):
        for state, words in (
            ({"status": "Approved", "reason": ""}, "Unsupported review status"),
            ({"status": "Suppressed", "reason": " "}, "require a review reason"),
        ):
            for sides in (("before_review", "after_review"), ("before_review",), ("after_review",)):
                def mutate(comparison):
                    row = next(item for item in comparison["finding_changes"] if item["change_type"] == "UNCHANGED")
                    for side in sides:
                        row[side] = dict(state)
                    if len(sides) == 1:
                        row["change_type"] = "REVIEW_CHANGED"
                        row["review_fields_changed"] = [
                            key for key in ("status", "reason") if row["before_review"][key] != row["after_review"][key]]
                with self.subTest(state=state, sides=sides):
                    with self.assertRaisesRegex(ValueError, words):
                        verify_review_delta_export(self.rewritten(mutate))

    def test_evidence_values_the_app_never_writes_are_refused(self):
        for rows, field, value in (
            ("finding_changes", "severity", "Harmless"),
            ("reference_changes", "status", "APPROVED"),
            ("reference_metadata_changes", "authority_status", "APPROVED_BY_OWNER"),
        ):
            def mutate(comparison):
                both = [item for item in comparison[rows] if item["before"] and item["after"]]
                row = min(both, key=lambda item: item["change_type"] != "UNCHANGED")
                row["before"][field] = row["after"][field] = value
            with self.subTest(field=field):
                with self.assertRaisesRegex(ValueError, f"unsupported {field}"):
                    verify_review_delta_export(self.rewritten(mutate))

    def test_numbers_hashes_rules_and_modes_the_app_never_writes_are_refused(self):
        def evidence(rows, field, value, sides=("before", "after")):
            def mutate(comparison):
                row = next(item for item in comparison[rows] if item["before"] and item["after"])
                for side in sides:
                    row[side][field] = value
                if field in row.get("anchor", {}):
                    row["anchor"][field] = value
            return mutate

        for name, mutate in (
            ("rule_id", evidence("finding_changes", "rule_id", "R999")),
            ("row", evidence("finding_changes", "row", -3)),
            ("id", evidence("finding_changes", "id", 0)),
            ("source_row", evidence("reference_changes", "source_row", "two")),
            ("source_row", evidence("reference_changes", "source_row", "0")),
            ("size_bytes", evidence("reference_metadata_changes", "size_bytes", -5)),
            ("sha256", evidence("reference_metadata_changes", "sha256", "APPROVED BY OWNER", ("before",))),
            ("source_session_mode", lambda comparison: comparison["later"].update(source_session_mode="OWNER_APPROVED_FINAL")),
        ):
            with self.subTest(name=name):
                with self.assertRaisesRegex(ValueError, f"unsupported {name}"):
                    verify_review_delta_export(self.rewritten(mutate))

    def test_one_package_cannot_differ_from_itself(self):
        def same_package(comparison):
            comparison["later"]["package_sha256"] = comparison["earlier"]["package_sha256"]
            comparison["same_package_sha256"] = True

        def only_the_lineage_differs(comparison):
            same_package(comparison)
            for rows in ("finding_changes", "reference_changes", "reference_metadata_changes"):
                comparison[rows] = [item for item in comparison[rows] if item["change_type"] == "UNCHANGED"]
            comparison["later"]["rows_reviewed"] += 1

        for mutate in (same_package, only_the_lineage_differs):
            with self.subTest(mutate=mutate.__name__):
                with self.assertRaisesRegex(ValueError, "same package"):
                    verify_review_delta_export(self.rewritten(mutate))

        def same_reference_file(comparison):
            row = comparison["reference_metadata_changes"][0]
            row["after"]["sha256"] = row["before"]["sha256"]
            row["after"]["size_bytes"] = row["before"]["size_bytes"] + 1
            row["fields_changed"] = ["revision", "size_bytes"]

        with self.assertRaisesRegex(ValueError, "same reference file"):
            verify_review_delta_export(self.rewritten(same_reference_file))

    @staticmethod
    def set_reference_check(comparison, code, before=None, after=None):
        """Change one check of the comparison and classify the row again."""
        row = next(item for item in comparison["reference_changes"] if item["anchor"]["code"] == code)
        for side, values in (("before", before), ("after", after)):
            if values:
                row[side] = {**(row[side] or row["before"]), **values}
        row["fields_changed"] = [
            field for field in ("status", "reference_code", "reference_unit", "message") if row["before"][field] != row["after"][field]]
        row["change_type"] = "CHANGED" if row["fields_changed"] else "UNCHANGED"

    @staticmethod
    def use_one_reference_file(comparison):
        row = comparison["reference_metadata_changes"][0]
        row.update(after=dict(row["before"]), change_type="UNCHANGED", fields_changed=[])

    def test_one_reference_file_says_one_thing_about_a_code(self):
        listed = {"status": "MATCH", "reference_code": "M-1", "reference_unit": "EA"}

        def the_code_appears(comparison):  # M-1 is NO_MATCH before and MATCH after
            self.use_one_reference_file(comparison)

        def the_unit_changes(comparison):
            self.use_one_reference_file(comparison)
            self.set_reference_check(comparison, "M-1", before=listed, after={"reference_unit": "BCY"})

        def two_rows_disagree(comparison):  # both in the later package
            self.set_reference_check(comparison, "M-1", after={"reference_unit": "BCY"})
            row = next(item for item in comparison["reference_changes"] if item["anchor"]["code"] == "M-3")
            row["anchor"].update(source_row="3", code="m-1")
            row["after"].update(source_row="3", code="m-1", reference_code="M-1")

        for mutate in (the_code_appears, the_unit_changes, two_rows_disagree):
            with self.subTest(mutate=mutate.__name__):
                with self.assertRaisesRegex(ValueError, "same reference file say two things"):
                    verify_review_delta_export(self.rewritten(mutate))

        # Earlier versions did not accept spaces around the column name, and lost an apostrophe before a formula sign.
        for earlier_unit, unit in (("", "EA"), ("-", "'-")):
            def an_earlier_version_read_another_unit(comparison):
                self.use_one_reference_file(comparison)
                self.set_reference_check(comparison, "M-1", before={**listed, "reference_unit": earlier_unit}, after={"reference_unit": unit})

            with self.subTest(unit=unit):
                self.assertTrue(verify_review_delta_export(self.rewritten(an_earlier_version_read_another_unit))["valid"])

        def an_earlier_version_lost_the_apostrophe_of_a_code(comparison):  # -5 is not listed, '-5 is
            self.use_one_reference_file(comparison)
            self.set_reference_check(comparison, "M-1", before={"code": "-5"}, after={"code": "-5", "reference_code": "-5"})
            next(item for item in comparison["reference_changes"] if item["anchor"]["code"] == "M-1")["anchor"]["code"] = "-5"

        self.assertTrue(verify_review_delta_export(self.rewritten(an_earlier_version_lost_the_apostrophe_of_a_code))["valid"])

    def test_one_reference_file_has_one_size_in_both_roles(self):
        def use_the_file_for_activities_too(size_change):
            def mutate(comparison):
                resource = comparison["reference_metadata_changes"][0]
                activity = {**resource["after"], "role": "activity", "size_bytes": resource["after"]["size_bytes"] + size_change}
                comparison["reference_metadata_changes"].insert(0, {
                    **resource, "role": "activity", "change_type": "ADDED", "before": None, "after": activity,
                    "fields_changed": ["filename", "revision", "size_bytes", "sha256", "authority_status"],
                })
            return mutate

        self.assertTrue(verify_review_delta_export(self.rewritten(use_the_file_for_activities_too(0)))["valid"])
        with self.assertRaisesRegex(ValueError, "same reference file two sizes"):
            verify_review_delta_export(self.rewritten(use_the_file_for_activities_too(1)))

    def test_findings_are_numbered_and_name_reviewed_rows_only(self):
        def same_number(comparison):
            for item in comparison["finding_changes"]:
                item["before"]["id"] = item["after"]["id"] = 1

        def a_gap(comparison):
            last = max(comparison["finding_changes"], key=lambda item: item["after"]["id"])
            last["after"]["id"] += 1

        for mutate in (same_number, a_gap):
            with self.subTest(mutate=mutate.__name__):
                with self.assertRaisesRegex(ValueError, "finding IDs"):
                    verify_review_delta_export(self.rewritten(mutate))

        for side in ("earlier", "later"):
            for rows in (0, 2):  # the findings of the sample name more than two rows
                with self.subTest(side=side, rows=rows):
                    with self.assertRaisesRegex(ValueError, f"{side} rows_reviewed"):
                        verify_review_delta_export(self.rewritten(lambda comparison: comparison[side].update(rows_reviewed=rows)))

        def no_findings_and_no_rows(comparison):
            comparison["finding_changes"] = comparison["reference_changes"] = []
            comparison["later"]["rows_reviewed"] = 0

        with self.assertRaisesRegex(ValueError, "later rows_reviewed"):
            verify_review_delta_export(self.rewritten(no_findings_and_no_rows))

    def test_a_rule_cannot_have_the_severity_of_another(self):
        def understate(comparison):
            row = next(item for item in comparison["finding_changes"] if item["before"]["severity"] == "High")
            row["before"]["severity"] = row["after"]["severity"] = "Low"

        with self.assertRaisesRegex(ValueError, "severity"):
            verify_review_delta_export(self.rewritten(understate))

    def test_a_check_names_the_reference_code_that_its_status_implies(self):
        for values in (
            {"status": "MATCH", "reference_code": "M-9", "reference_unit": "EA"},
            {"status": "MATCH", "reference_code": "", "reference_unit": ""},
            {"status": "UNIT_MISMATCH", "reference_code": "M-9", "reference_unit": "EA"},
            {"status": "NO_MATCH", "reference_code": "M-2", "reference_unit": ""},
            {"status": "NOT_CHECKED", "reference_code": "", "reference_unit": "EA"},
        ):
            with self.subTest(values=values):
                with self.assertRaisesRegex(ValueError, "does not fit its status"):
                    verify_review_delta_export(self.rewritten(
                        lambda comparison: self.set_reference_check(comparison, "M-2", before=values, after=values)))

    def test_deltas_between_packages_that_the_app_writes_are_never_refused(self):
        header = "Bid Item,Activity,Resource Code,Description,Quantity,Unit,Rate\n"
        rows = ["10,EXC,EQ-1,Dig,5,HR,9", "10,EXC,eq-1,Dig,8,DAY,9", "10,EXC,N/A,Dig all,0,BCY,1", "20,NO,#REF!,,x,HR,1", "20,PIP,0,=Pipe,1,,1"]
        activities, resources = b"activity_code,unit\nEXC,BCY\nPIP,\n", b"resource_code,unit\nEQ-1,HR\n"
        both = b"activity_code,resource_code,unit\nEXC,EQ-1,HR\nPIP,EQ-2,M\n"

        def package(rows, **references):
            sheets = parse_upload("estimate.csv", (header + "\n".join(rows)).encode())
            mappings = {"estimate": {
                "bid_item": "Bid Item", "activity": "Activity", "resource_code": "Resource Code",
                "description": "Description", "quantity": "Quantity", "unit": "Unit", "rate": "Rate"}}
            result = audit(sheets, mappings)
            session = {
                "filename": "estimate.csv", "result": result, "dispositions": default_dispositions(result),
                "mappings": mappings, "audit_sheets": sheets}
            if references:
                files = {f"{role}_reference": (f"{role}.csv", data) for role, data in references.items()}
                session.update(validate_reference_submission(session, files))
            return build_review_package(session)[0]

        packages = {
            "first": package(rows, activity=activities, resource=resources),
            "other estimate": package([*rows[1:], "30,EXC,EQ-2,New,1,HR,1"], activity=activities, resource=resources),
            "other reference": package(rows, activity=activities, resource=b"resource_code,unit\nEQ-1,DAY\n0,LS\n"),
            "one file for both roles": package(rows, activity=both, resource=both),
            "no reference": package(rows),
        }
        continued = build_archived_review_session("first.zip", packages["first"])
        continued["dispositions"][1] = {"status": "Reviewed", "reason": "Checked."}
        packages["continued review"] = build_review_package(continued)[0]
        for earlier, later in product(packages, repeat=2):
            with self.subTest(earlier=earlier, later=later):
                comparison = compare_review_packages("a.zip", packages[earlier], "b.zip", packages[later])
                self.assertTrue(verify_review_delta_export(build_review_delta_export(comparison)[0])["valid"])

    def test_a_package_compared_with_itself_verifies(self):
        sample = ROOT / "samples" / "synthetic_civil_estimate.csv"
        result = audit(parse_upload(sample.name, sample.read_bytes()))
        package = build_review_package(
            {"filename": sample.name, "result": result, "dispositions": default_dispositions(result), "mappings": {}})[0]
        bundle = build_review_delta_export(compare_review_packages("a.zip", package, "copy of a.zip", package))[0]
        self.assertTrue(verify_review_delta_export(bundle)["valid"])

    def test_known_rules_and_severities_are_those_of_the_catalogue_and_the_audit(self):
        with (ROOT / "product" / "rules_catalogue.csv").open(encoding="utf-8", newline="") as handle:
            self.assertEqual([(row["rule_id"], row["severity"]) for row in csv.DictReader(handle)], list(RULE_SEVERITY.items()))
        source = (ROOT / "app" / "audit_engine_hardened.py").read_text(encoding="utf-8")
        self.assertEqual({rule: severity for severity, rule in re.findall(r'add\("(\w+)", "(R\d+)"', source)}, RULE_SEVERITY)

    def test_changed_rows_cannot_be_relabelled(self):
        def hide(kind, changed_key):
            def mutate(comparison):
                row = next(item for item in comparison[kind] if item["change_type"] not in ("UNCHANGED", "ADDED", "REMOVED"))
                row["change_type"] = "UNCHANGED"
                row[changed_key] = []
            return mutate

        def wrong_field_list(comparison):
            row = next(item for item in comparison["finding_changes"] if item["change_type"] == "REVIEW_CHANGED")
            row["review_fields_changed"] = ["status"]

        def added_as_removed(comparison):
            comparison["reference_changes"][-1]["change_type"] = "REMOVED"

        for name, mutate in {
            "finding": hide("finding_changes", "review_fields_changed"),
            "reference": hide("reference_changes", "fields_changed"),
            "metadata": hide("reference_metadata_changes", "fields_changed"),
            "field list": wrong_field_list,
            "added": added_as_removed,
        }.items():
            with self.subTest(name=name):
                with self.assertRaisesRegex(ValueError, "does not match its before/after evidence"):
                    verify_review_delta_export(self.rewritten(mutate))

    def test_row_evidence_must_belong_to_its_anchor(self):
        def move_finding(comparison):
            comparison["finding_changes"][0]["anchor"]["row"] = 9999

        def move_reference(comparison):
            comparison["reference_changes"][0]["anchor"]["code"] = "OTHER"

        for mutate in (move_finding, move_reference):
            with self.subTest(mutate=mutate.__name__):
                with self.assertRaisesRegex(ValueError, "does not belong to its anchor"):
                    verify_review_delta_export(self.rewritten(mutate))

    def test_unknown_or_missing_fields_are_rejected_at_every_level(self):
        def path(*keys):
            def mutate(comparison):
                target = comparison
                for key in keys:
                    target = target[key]
                target["original_review_packages"] = "UEsDBA=="
            return mutate

        targets = {
            "top": path(),
            "lineage": path("earlier"),
            "finding row": path("finding_changes", 0),
            "finding anchor": path("finding_changes", 0, "anchor"),
            "finding evidence": path("finding_changes", 0, "before"),
            "finding review": path("finding_changes", 0, "after_review"),
            "reference row": path("reference_changes", 0),
            "reference evidence": path("reference_changes", 0, "after"),
            "metadata row": path("reference_metadata_changes", 0),
            "metadata evidence": path("reference_metadata_changes", 0, "after"),
            "empty lineage": lambda comparison: comparison.update(later={}),
        }
        for name, mutate in targets.items():
            with self.subTest(name=name):
                with self.assertRaisesRegex(ValueError, "unsupported or missing fields"):
                    verify_review_delta_export(self.rewritten(mutate))

    def test_lineage_values_and_flags_are_checked(self):
        for change, message in (
            ({"package_sha256": "abc"}, "package_sha256"),
            ({"package_version": True}, "package_version"),
            ({"rows_reviewed": -1}, "rows_reviewed"),
            ({"package_format": "other"}, "package_format"),
            ({"source_filename": "other.csv"}, "same_source_filename"),
        ):
            with self.subTest(change=change):
                with self.assertRaisesRegex(ValueError, message):
                    verify_review_delta_export(self.rewritten(lambda comparison: comparison["later"].update(change)))

    def test_counts_must_be_integers(self):
        members = self.members()
        comparison = json.loads(members["review_delta.json"])
        self.assertEqual(comparison["finding_counts"]["REVIEW_CHANGED"], 1)
        comparison["finding_counts"]["REVIEW_CHANGED"] = True
        members["review_delta.json"] = _json_bytes(comparison)
        members["manifest.json"] = _json_bytes(delta_export_manifest(comparison))
        with self.assertRaisesRegex(ValueError, "finding_counts"):
            verify_review_delta_export(self.make_rehashed_zip(members))

    def test_bundle_beyond_the_verifier_limits_is_not_exported(self):
        comparison = json.loads(self.members()["review_delta.json"])
        for limit, message in (
            ("MAX_DELTA_MEMBER_BYTES", "cannot be exported.*member"),
            ("MAX_DELTA_TOTAL_UNCOMPRESSED_BYTES", "cannot be exported.*uncompressed"),
            ("MAX_DELTA_EXPORT_BYTES", "cannot be exported.*50 MB"),
        ):
            with self.subTest(limit=limit), patch(f"review_delta_export.{limit}", 1000):
                with self.assertRaisesRegex(ValueError, message):
                    build_review_delta_export(comparison)

    def test_verified_preview_limits_every_text_cell(self):
        def long_names(comparison):
            comparison["later"]["package_filename"] = "&" * 200_000
            row = next(item for item in comparison["finding_changes"] if item["change_type"] != "UNCHANGED")
            row["anchor"]["sheet"] = row["before"]["sheet"] = row["after"]["sheet"] = "<" * 200_000

        result = verify_review_delta_export(self.rewritten(long_names))
        page = verification_page_body(result)
        self.assertLess(len(page), 60_000)
        self.assertIn("&amp;" * 499 + "…", page)

    def test_duplicate_json_keys_are_rejected(self):
        members = self.members()
        text = members["review_delta.json"].decode("utf-8")
        members["review_delta.json"] = text.replace(
            '"correctness_inferred": false', '"correctness_inferred": true,\n  "correctness_inferred": false', 1
        ).encode("utf-8")
        with self.assertRaisesRegex(ValueError, "repeats the key correctness_inferred"):
            verify_review_delta_export(self.make_rehashed_zip(members))

    def test_boolean_versions_and_extreme_nesting_are_rejected(self):
        members = self.members()
        members["manifest.json"] = members["manifest.json"].replace(b'"export_version": 1', b'"export_version": true')
        with self.assertRaisesRegex(ValueError, "manifest"):
            verify_review_delta_export(self.make_rehashed_zip(members))

        for replacement in (
            lambda data: data.replace(b'"integrity_version": 1', b'"integrity_version": true'),
            lambda data: b"[" * 200_000 + b"]" * 200_000,
        ):
            members = self.members()
            output = io.BytesIO()
            with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as book:
                for name, payload in members.items():
                    book.writestr(name, replacement(payload) if name == "integrity.json" else payload)
            with self.assertRaisesRegex(ValueError, "integrity"):
                verify_review_delta_export(output.getvalue())


if __name__ == "__main__":
    unittest.main()
