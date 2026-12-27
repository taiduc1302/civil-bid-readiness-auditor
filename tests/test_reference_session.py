from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

from audit_engine import InputError
from reference_session import _source_operational_fields, validate_operational_submission, validate_reference_submission


class ReferenceSessionSheetScopeTests(unittest.TestCase):
    def session(self):
        """The audited sheet maps no codes; only the excluded sheet does."""
        return {
            "result": {"findings": []},
            "audit_sheets": {"Included": [{"Item": "Pipe", "__source_row": "2"}]},
            "mappings": {
                "Included": {"description": "Item"},
                "Excluded": {
                    "description": "Item", "activity": "Act", "resource_code": "Res", "crew_code": "Crew",
                },
            },
        }

    def test_codes_mapped_only_on_an_excluded_sheet_do_not_count(self):
        for upload, message in (
            ({"activity_reference": ("a.csv", b"activity_code,unit\nEXC,BCY\n")}, "no Activity field is mapped"),
            ({"resource_reference": ("r.csv", b"resource_code,unit\nEQ-1,HR\n")}, "no Resource Code field is mapped"),
        ):
            with self.subTest(upload=list(upload)):
                with self.assertRaisesRegex(InputError, message):
                    validate_reference_submission(self.session(), upload)

    def test_operational_fields_come_from_audited_sheets_only(self):
        session = self.session()
        self.assertEqual(_source_operational_fields(session), ())
        with self.assertRaisesRegex(InputError, "explicitly mapped in the audited estimate"):
            validate_operational_submission(session, ("o.csv", b"activity_code,crew_code\nEXC,CR-1\n"))
        session["audit_sheets"]["Excluded"] = [{"Item": "Dig", "Act": "EXC", "Crew": "CR-1", "__source_row": "2"}]
        self.assertEqual(_source_operational_fields(session), ("crew_code",))


if __name__ == "__main__":
    unittest.main()
