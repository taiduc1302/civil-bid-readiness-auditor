from __future__ import annotations

import csv
import io
import json
import sys
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from browser_form import SESSIONS, ServerTestCase, form_fields
from test_content_delta import CREW, FIELDS, HEAD, PIPE, ZERO_QUANTITY, ZERO_RATE, estimate

from archived_review import build_archived_review_session
from review_package import _write_member, build_review_package, integrity_manifest, verify_review_package


def members(data: bytes) -> dict[str, bytes]:
    with zipfile.ZipFile(io.BytesIO(data)) as book:
        return {name: book.read(name) for name in book.namelist()}


def repack(content: dict[str, bytes], version: int = 2) -> bytes:
    """Write a package with renewed hashes, as somebody who edits one would."""
    content = {name: data for name, data in content.items() if name != "integrity.json"}
    content["integrity.json"] = json.dumps(integrity_manifest(content, version)).encode()
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as book:
        for name in sorted(content):
            _write_member(book, name, content[name])
    return out.getvalue()


class LinesPackageTests(unittest.TestCase):
    def setUp(self):
        self.session = estimate(PIPE, ZERO_QUANTITY, "300,C10,,-5 as text,1,LS,-20,-20")
        self.data, self.filename = build_review_package(self.session, with_lines=True)

    def test_the_package_holds_every_audited_line(self):
        self.assertEqual(self.filename, "estimate_review_package_v2.zip")
        content = members(self.data)
        rows = list(csv.DictReader(io.StringIO(content["lines.csv"].decode())))
        self.assertEqual([row["row"] for row in rows], ["2", "3", "4"])
        self.assertEqual((rows[0]["bid_item"], rows[0]["description"], rows[0]["quantity"], rows[0]["rate"], rows[0]["amount"]), ("100", "Pipe", "120", "100", "12000"))
        self.assertEqual((rows[2]["description"], rows[2]["rate"]), ("'-5 as text", "'-20"))  # safe in a spreadsheet
        manifest = json.loads(content["manifest.json"])
        self.assertEqual(manifest["package_version"], 2)
        self.assertIs(manifest["contents"]["estimate_lines_included"], True)
        self.assertIs(manifest["contents"]["original_estimate_bytes_included"], False)
        self.assertIn(b"every audited estimate line with its quantity, rate and amount", content["README.txt"])

    def test_it_is_verified_and_deterministic(self):
        verified = verify_review_package(self.data)
        self.assertEqual((verified["package_version"], verified["snapshot_preview"]["line_total"]), (2, 3))
        self.assertEqual(build_review_package(self.session, with_lines=True)[0], self.data)

    def test_the_ordinary_package_stays_as_it_is(self):
        data, filename = build_review_package(self.session)
        self.assertEqual(filename, "estimate_review_package_v1.zip")
        content = members(data)
        self.assertNotIn("lines.csv", content)
        self.assertNotIn("estimate_lines_included", json.loads(content["manifest.json"])["contents"])
        self.assertEqual(verify_review_package(data)["package_version"], 1)

    def test_an_archived_review_keeps_the_lines_for_its_next_export(self):
        archived = build_archived_review_session("first.zip", self.data)
        self.assertNotIn("audit_sheets", archived)
        self.assertEqual(archived["estimate_lines"][2]["rate"], "-20")
        again = members(build_review_package(archived, with_lines=True)[0])
        self.assertEqual(again["lines.csv"], members(self.data)["lines.csv"])

    def test_a_review_without_lines_cannot_be_exported_with_them(self):
        archived = build_archived_review_session("first.zip", build_review_package(self.session)[0])
        with self.assertRaisesRegex(ValueError, "holds no estimate lines"):
            build_review_package(archived, with_lines=True)

    def test_edited_packages_are_refused_although_their_hashes_fit(self):
        good = members(self.data)
        manifest = json.loads(good["manifest.json"])
        lines = good["lines.csv"].decode()
        first = lines.split("\r\n")[1]

        def with_manifest(**changes):
            return {**good, "manifest.json": json.dumps({**manifest, **changes}).encode()}

        unmapped = {"estimate": {field: column for field, column in manifest["mappings"]["estimate"].items() if field != "amount"}}
        cases = {
            "a missing line": ({**good, "lines.csv": lines.replace(first + "\r\n", "").encode()}, "rows_reviewed"),
            "a repeated row": ({**good, "lines.csv": lines.replace("estimate,3,", "estimate,2,").encode()}, "more than once"),
            "a finding without its line": ({**good, "lines.csv": lines.replace("estimate,3,", "estimate,9,").encode()}, "not in lines.csv"),
            "a row that is no number": ({**good, "lines.csv": lines.replace("estimate,2,", "estimate,x,").encode()}, "row number"),
            "an unknown sheet": ({**good, "lines.csv": lines.replace("estimate,2,", "other,2,").encode()}, "sheet"),
            "a value without a mapped column": (with_manifest(mappings=unmapped), "mapped column"),
            "no mapping": (with_manifest(mappings={}), "mapping"),
            "a wrong flag": (with_manifest(contents={**manifest["contents"], "estimate_lines_included": False}), "estimate-line flag"),
        }
        for name, (content, message) in cases.items():
            with self.subTest(name):
                with self.assertRaisesRegex(ValueError, message):
                    verify_review_package(repack(content))
        self.assertTrue(verify_review_package(repack(good))["valid"])

    def test_version_and_members_belong_together(self):
        good, plain = members(self.data), members(build_review_package(self.session)[0])
        with self.assertRaisesRegex(ValueError, "missing required members: lines.csv"):
            verify_review_package(repack({name: data for name, data in good.items() if name != "lines.csv"}))
        with self.assertRaisesRegex(ValueError, "unexpected members: lines.csv"):
            verify_review_package(repack({**plain, "lines.csv": good["lines.csv"]}, version=1))
        with self.assertRaisesRegex(ValueError, "identity"):
            verify_review_package(repack(plain | {"lines.csv": good["lines.csv"]}, version=2))


class LinesPackagePageTests(ServerTestCase):
    def audit(self, *lines: str, name: str = "estimate.csv") -> str:
        _, page = self.upload("/prepare", {"estimate": (name, "\n".join((HEAD, *lines)).encode())})
        fields, _ = form_fields(page)
        self.assertEqual(fields[f"map__{Path(name).stem}__resource_code"], FIELDS["resource_code"])
        status, self.page = self.submit("/audit", fields)
        self.assertEqual(status, 200)
        return fields["token"]

    def package(self, token: str, lines: bool = True) -> bytes:
        status, headers, data = self.request("GET", f"/export/package?token={token}{'&lines=1' if lines else ''}")
        self.assertEqual(status, 200)
        self.assertIn(f"review_package_v{2 if lines else 1}.zip", headers["Content-Disposition"])
        return data

    def compare(self, earlier: bytes, later: bytes, path: str = "/compare-review-packages"):
        return self.upload(path, {"earlier_package": ("earlier.zip", earlier), "later_package": ("later.zip", later)})

    def test_two_versions_are_compared_by_content(self):
        earlier = self.package(self.audit(PIPE, ZERO_QUANTITY, ZERO_RATE))
        later = self.package(self.audit(CREW, "100,A10,MAT1,Pipe,130,M,100,13000", ZERO_QUANTITY, ZERO_RATE))
        SESSIONS.clear()
        status, page = self.compare(earlier, later)
        self.assertEqual(status, 200)
        self.assertIn("Lines are matched by content.", page)
        self.assertIn("Added 1 | Removed 0 | Changed 1 | Unchanged 2", page)
        self.assertIn("120 → 130", page)
        self.assertIn("Added 0 | Removed 0 | Evidence changed 0 | Review changed 0 | Both changed 0 | Unchanged 2", page)
        self.assertNotIn("Findings are matched by row number", page)
        self.assertEqual(SESSIONS, {})

    def test_packages_without_lines_are_compared_as_before(self):
        first, second = self.audit(ZERO_QUANTITY, ZERO_RATE), self.audit(PIPE, ZERO_QUANTITY, ZERO_RATE)
        for lines in ((False, False), (True, False), (False, True)):
            with self.subTest(lines=lines):
                status, page = self.compare(self.package(first, lines[0]), self.package(second, lines[1]))
                self.assertEqual(status, 200)
                self.assertIn("Findings are matched by row number.", page)
                self.assertIn("Download package with estimate lines", page)  # the way to the better comparison
                self.assertIn("Added 2 | Removed 2 |", page)

    def test_the_evidence_bundle_takes_packages_of_version_1_only(self):
        token = self.audit(ZERO_RATE)
        for lines in ((True, True), (True, False)):
            status, page = self.compare(self.package(token, lines[0]), self.package(token, lines[1]), "/export-review-delta")
            self.assertEqual(status, 400)
            self.assertIn("The evidence bundle takes review packages of version 1 only", page)
        status, _, _ = self.request("GET", f"/export/package?token={token}")
        self.assertEqual(status, 200)

    def test_the_results_page_says_what_the_package_with_lines_holds(self):
        token = self.audit(ZERO_RATE)
        self.assertIn(f"href='/export/package?token={token}&amp;lines=1'", self.page)
        self.assertIn("every audited line with its quantity, rate and amount", self.page)

    def test_an_archived_review_offers_the_lines_only_if_it_has_them(self):
        token = self.audit(ZERO_RATE)
        for lines in (True, False):
            with self.subTest(lines=lines):
                boundary = "----made-up"
                body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"archived_review_ack\"\r\n\r\nyes\r\n"
                        f"--{boundary}\r\nContent-Disposition: form-data; name=\"review_package\"; filename=\"a.zip\"\r\n"
                        "Content-Type: application/zip\r\n\r\n").encode() + self.package(token, lines) + f"\r\n--{boundary}--\r\n".encode()
                status, _, page = self.request("POST", "/continue-review-package", body, {"Content-Type": f'multipart/form-data; boundary="{boundary}"'})
                self.assertEqual(status, 200)
                self.assertEqual(b"&amp;lines=1" in page, lines)

    def test_cell_text_is_escaped_in_the_comparison(self):
        earlier = self.package(self.audit("1,A,X,<b>bold</b>,1,EA,2,2"))
        later = self.package(self.audit("1,A,X,<b>bold</b>,3,EA,2,6"))
        _, page = self.compare(earlier, later)
        self.assertIn("&lt;b&gt;bold&lt;/b&gt;", page)
        self.assertNotIn("<b>bold", page)


if __name__ == "__main__":
    unittest.main()
