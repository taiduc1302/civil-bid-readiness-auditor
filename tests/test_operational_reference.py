from __future__ import annotations

import hashlib
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

from operational_reference import (
    build_activity_operational_index,
    build_operational_reference_metadata,
    parse_operational_reference_csv,
    validate_operational_export_rows,
    validate_operational_fields,
)


class OperationalReferenceTests(unittest.TestCase):
    def index(self):
        return build_activity_operational_index([
            {"activity_code": "STM300", "crew_code": "CR-PIPE", "production_rate": "5.0", "historical_cost": "999"},
            {"activity_code": "EXC", "crew_code": "CR-EARTH", "production_rate": "12", "historical_cost": "123"},
        ])

    def test_exact_explicit_operational_match(self):
        result = validate_operational_fields("STM300", "cr-pipe", "5.00", self.index())
        self.assertEqual(result["status"], "MATCH")

    def test_missing_source_operational_fields_are_not_filled(self):
        result = validate_operational_fields("STM300", "", "", self.index())
        self.assertEqual(result["status"], "NOT_CHECKED")
        self.assertEqual(result["crew_code"], "")
        self.assertEqual(result["production_rate"], "")
        self.assertIn("nothing was inferred", result["message"])

    def test_crew_mismatch_is_evidence_only(self):
        result = validate_operational_fields("STM300", "OTHER-CREW", "5", self.index())
        self.assertEqual(result["status"], "CREW_MISMATCH")
        self.assertEqual(result["reference_crew_code"], "CR-PIPE")

    def test_production_mismatch_is_evidence_only(self):
        result = validate_operational_fields("STM300", "CR-PIPE", "6", self.index())
        self.assertEqual(result["status"], "PRODUCTION_MISMATCH")
        self.assertEqual(result["reference_production_rate"], "5.0")

    def test_both_mismatches_are_explicit(self):
        result = validate_operational_fields("STM300", "OTHER", "6", self.index())
        self.assertEqual(result["status"], "CREW_AND_PRODUCTION_MISMATCH")

    def test_nonfinite_or_nonnumeric_production_is_invalid_not_repaired(self):
        for value in ("NaN", "Infinity", "five"):
            with self.subTest(value=value):
                result = validate_operational_fields("STM300", "CR-PIPE", value, self.index())
                self.assertEqual(result["status"], "INVALID_PRODUCTION_RATE")
                self.assertEqual(result["production_rate"], value)

    def test_open_quote_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "could not be read"):
            parse_operational_reference_csv(b'activity_code,crew_code\n"EXC,CR-EARTH\nSTM300,CR-PIPE\n')

    def test_two_columns_for_one_field_are_rejected(self):
        for header in ("Activity Code,Crew Code,Crew Code ", "Activity Code,activity code ,Crew Code",
                       "Activity Code,Production Rate,production rate", "activity_code,crew_code,Crew Code",
                       "Activity Code,Prod Rate,Production Rate"):
            with self.subTest(header=header):
                with self.assertRaisesRegex(ValueError, "more than one"):
                    parse_operational_reference_csv((header + "\n" + "EXC,C-1,C-2\n").encode())

    def test_spaces_around_header_names_are_accepted(self):
        rows, available = parse_operational_reference_csv(
            b"Activity Code , Crew Code, Production Rate\nEXC,CR-EARTH,12\n"
        )
        self.assertEqual(available, ("crew_code", "production_rate"))
        self.assertEqual(rows, [{"activity_code": "EXC", "crew_code": "CR-EARTH", "production_rate": "12"}])

    def test_unknown_activity_fails_closed(self):
        result = validate_operational_fields("UNKNOWN", "CR-X", "1", self.index())
        self.assertEqual(result["status"], "NO_MATCH")

    def test_duplicate_activity_reference_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "Duplicate activity reference code"):
            build_activity_operational_index([
                {"activity_code": "EXC", "crew_code": "A", "production_rate": "1"},
                {"activity_code": "exc", "crew_code": "B", "production_rate": "2"},
            ])

    def test_historical_cost_fields_are_ignored(self):
        index = self.index()
        self.assertEqual(set(index["stm300"]), {"activity_code", "crew_code", "production_rate"})

    def test_row_linkage_is_preserved_and_source_not_mutated(self):
        rows = [{
            "Activity Code": "EXC",
            "Crew Code": "CR-EARTH",
            "Production Rate": "12",
            "__sheet": "Resources",
            "__source_row": "42",
        }]
        original = dict(rows[0])
        results = validate_operational_export_rows(rows, self.index())
        self.assertEqual(rows[0], original)
        self.assertEqual(results[0]["sheet"], "Resources")
        self.assertEqual(results[0]["source_row"], 42)
        self.assertEqual(results[0]["status"], "MATCH")

    def test_operational_csv_parser_is_explicit_and_ignores_cost(self):
        payload = (
            "Activity Code,Crew Code,Prod Rate,Historical Cost\n"
            "EXC,CR-EARTH,12,999\n"
            "STM300,CR-PIPE,5,123\n"
        ).encode()
        rows, fields = parse_operational_reference_csv(payload)
        self.assertEqual(fields, ("crew_code", "production_rate"))
        self.assertEqual(rows[0], {
            "activity_code": "EXC",
            "crew_code": "CR-EARTH",
            "production_rate": "12",
        })
        self.assertNotIn("Historical Cost", rows[0])

    def test_operational_csv_requires_activity_and_explicit_operational_field(self):
        with self.assertRaisesRegex(ValueError, "Activity Code"):
            parse_operational_reference_csv(b"Crew Code,Production Rate\nCR-X,1\n")
        with self.assertRaisesRegex(ValueError, "Crew Code and/or Production Rate"):
            parse_operational_reference_csv(b"Activity Code,Unit\nEXC,BCY\n")
        with self.assertRaisesRegex(ValueError, "no explicit Crew Code or Production Rate"):
            parse_operational_reference_csv(b"Activity Code,Crew Code\nEXC,\n")

    def test_operational_metadata_records_bytes_without_authority_claim(self):
        payload = b"activity_code,crew_code\nEXC,CR-EARTH\n"
        metadata = build_operational_reference_metadata("ops.csv", payload, "Rev B")
        self.assertEqual(metadata["role"], "operational_activity")
        self.assertEqual(metadata["filename"], "ops.csv")
        self.assertEqual(metadata["revision"], "Rev B")
        self.assertEqual(metadata["size_bytes"], len(payload))
        self.assertEqual(metadata["sha256"], hashlib.sha256(payload).hexdigest())
        self.assertEqual(metadata["authority_status"], "NOT_ESTABLISHED_BY_APP")


if __name__ == "__main__":
    unittest.main()
