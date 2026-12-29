from __future__ import annotations

import html
import http.client
import re
import socket
import sys
import threading
import time
import unittest
from pathlib import Path
from urllib.parse import urlencode

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

from server import Handler, SESSIONS, ThreadingHTTPServer, _loopback_authority, _loopback_origin


class ServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        cls.port = cls.httpd.server_address[1]

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.thread.join()
        cls.httpd.server_close()

    def request(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request(method, path, body=body, headers=headers or {})
        response = conn.getresponse()
        payload = response.read()
        status, response_headers = response.status, dict(response.getheaders())
        conn.close()
        return status, response_headers, payload

    def test_home_sample_audit_and_exports(self):
        status, _, body = self.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn(b"Local, deterministic", body)
        status, _, body = self.request("POST", "/sample", b"", {"Content-Length": "0"})
        self.assertEqual(status, 200)
        token = re.search(rb"name='token' value='([^']+)'", body).group(1).decode()
        mappings = {"token": token}
        for field, header in {"description": "Description", "quantity": "Quantity", "unit": "Unit", "rate": "Rate", "amount": "Amount", "category": "Category", "markup_pct": "Markup %", "margin_pct": "Margin %"}.items():
            mappings[f"map__synthetic_civil_estimate__{field}"] = header
        encoded = urlencode(mappings).encode()
        status, _, body = self.request("POST", "/audit", encoded, {"Content-Type": "application/x-www-form-urlencoded", "Content-Length": str(len(encoded))})
        self.assertEqual(status, 200)
        self.assertIn(b"Review-status score", body)
        status, headers, csv_data = self.request("GET", f"/export/findings?token={token}")
        self.assertEqual(status, 200)
        self.assertIn("text/csv", headers["Content-Type"])
        self.assertIn(b"R011", csv_data)
        status, _, html_data = self.request("GET", f"/export/summary?token={token}")
        self.assertEqual(status, 200)
        self.assertIn(b"Required human review", html_data)

    def test_uploaded_csv_and_repeated_sessions(self):
        boundary = "----local-audit-boundary"
        payload = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"estimate\"; filename=\"simple.csv\"\r\nContent-Type: text/csv\r\n\r\nDescription,Quantity,Unit,Rate,Amount\nPipe,2,EA,10,20\n\r\n--{boundary}--\r\n").encode()
        headers = {"Content-Type": f'multipart/form-data; boundary="{boundary}"', "Content-Length": str(len(payload))}
        status, _, body = self.request("POST", "/prepare", payload, headers)
        self.assertEqual(status, 200)
        self.assertIn(b"Sheet: simple", body)
        second_status, _, second_body = self.request("POST", "/sample", b"", {"Content-Length": "0"})
        self.assertEqual(second_status, 200)
        self.assertIn(b"Sheet: synthetic_civil_estimate", second_body)

    def test_blank_choice_on_the_mapping_page_switches_an_optional_column_off(self):
        def run(amount_choice):
            _, _, page = self.request("POST", "/sample", b"", {"Content-Length": "0"})
            page = page.decode()
            fields = {"token": re.search(r"name='token' value='([^']+)'", page).group(1), "include__synthetic_civil_estimate": "1"}
            # Submit every select exactly as a browser does, blank choices included.
            for name, options in re.findall(r"<select name='(map__[^']+)'>(.*?)</select>", page, re.S):
                selected = re.search(r"<option value='([^']*)' selected>", options)
                fields[name] = selected.group(1) if selected else ""
            self.assertEqual(fields["map__synthetic_civil_estimate__amount"], "Amount")
            if amount_choice is not None:
                fields["map__synthetic_civil_estimate__amount"] = amount_choice
            encoded = urlencode(fields).encode()
            status, _, _ = self.request("POST", "/audit", encoded, {"Content-Type": "application/x-www-form-urlencoded", "Content-Length": str(len(encoded))})
            self.assertEqual(status, 200)
            session = SESSIONS[fields["token"]]
            return {item["rule_id"] for item in session["result"]["findings"]}, session["mappings"]["synthetic_civil_estimate"]

        rules, mapping = run(None)
        self.assertIn("R011", rules)
        self.assertEqual(mapping["amount"], "Amount")
        rules, mapping = run("")
        self.assertNotIn("R011", rules)
        self.assertNotIn("amount", mapping)

    def test_malformed_multipart_returns_safe_error(self):
        payload = b"not a multipart payload"
        status, _, body = self.request("POST", "/prepare", payload, {"Content-Type": "text/plain", "Content-Length": str(len(payload))})
        self.assertEqual(status, 400)
        self.assertIn(b"multipart form data", body)

    def test_answer_to_an_upload_that_is_not_read_arrives(self):
        """Closing the socket over unread data resets it, and the browser shows its own error page."""
        payload = b"x" * 3_000_000
        for origin, expected in (({}, 400), ({"Origin": "http://evil.example"}, 403)):
            with self.subTest(expected=expected):
                headers = {"Content-Type": "text/plain", "Content-Length": str(len(payload)), **origin}
                self.assertEqual(self.request("POST", "/prepare", payload, headers)[0], expected)

    def test_answer_reaches_a_client_that_pauses_during_the_upload(self):
        head = f"POST /prepare HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\nContent-Type: text/plain\r\nContent-Length: 2000000\r\n\r\n"
        with socket.create_connection(("127.0.0.1", self.port), timeout=5) as client:
            client.sendall(head.encode() + b"x" * 1_000_000)
            time.sleep(1.3)
            client.sendall(b"x" * 500_000)
            time.sleep(0.2)
            client.sendall(b"x" * 500_000)
            self.assertIn(b" 400 ", client.recv(100))

    def test_loopback_authority_and_origin_validation(self):
        self.assertTrue(_loopback_authority("localhost"))
        self.assertTrue(_loopback_authority("127.0.0.1:8000"))
        self.assertTrue(_loopback_authority("[::1]:8000"))
        self.assertTrue(_loopback_origin("http://localhost:8000"))
        self.assertTrue(_loopback_origin("https://127.0.0.1:8443"))
        self.assertFalse(_loopback_authority("127.0.0.1.evil.example"))
        self.assertFalse(_loopback_authority("example.com"))
        self.assertFalse(_loopback_origin("https://example.com"))
        self.assertFalse(_loopback_origin("null"))

    def test_foreign_host_is_rejected_before_state_mutation(self):
        before = set(SESSIONS)
        status, _, body = self.request(
            "POST",
            "/sample",
            b"",
            {"Host": "example.com", "Content-Length": "0"},
        )
        self.assertEqual(status, 403)
        self.assertIn(b"local-only auditor", body)
        self.assertEqual(set(SESSIONS), before)

    def test_cross_site_browser_metadata_is_rejected(self):
        local_host = f"127.0.0.1:{self.port}"
        status, _, _ = self.request(
            "GET",
            "/",
            headers={
                "Host": local_host,
                "Origin": "https://example.com",
                "Sec-Fetch-Site": "cross-site",
            },
        )
        self.assertEqual(status, 403)

        status, _, _ = self.request(
            "GET",
            "/",
            headers={
                "Host": local_host,
                "Sec-Fetch-Site": "cross-site",
            },
        )
        self.assertEqual(status, 403)

    def test_ordinary_loopback_browser_metadata_is_allowed(self):
        local_host = f"localhost:{self.port}"
        status, _, body = self.request(
            "GET",
            "/",
            headers={
                "Host": local_host,
                "Origin": f"http://localhost:{self.port}",
                "Sec-Fetch-Site": "same-origin",
            },
        )
        self.assertEqual(status, 200)
        self.assertIn(b"Local, deterministic", body)

    def test_cover_sheet_can_be_excluded(self):
        token = "cover-sheet-test"
        SESSIONS[token] = {"filename": "book.xlsx", "created": time.monotonic(), "sheets": {
            "Cover": [{"Title": "Synthetic bid cover", "__source_row": "1"}],
            "Estimate": [{"Description": "Pipe", "Quantity": "2", "Unit": "EA", "Rate": "10", "Amount": "20", "__source_row": "2"}],
        }}
        form = urlencode({
            "token": token, "include__Estimate": "1", "map__Estimate__description": "Description", "map__Estimate__quantity": "Quantity", "map__Estimate__unit": "Unit", "map__Estimate__rate": "Rate", "map__Estimate__amount": "Amount",
        }).encode()
        status, _, body = self.request("POST", "/audit", form, {"Content-Type": "application/x-www-form-urlencoded", "Content-Length": str(len(form))})
        self.assertEqual(status, 200)
        self.assertIn(b"Rows reviewed:</strong> 1", body)

    def test_the_page_says_how_many_item_totals_were_compared(self):
        def page(rows):
            token = "totals-test"
            columns = ("Item", "Activity", "Description", "Quantity", "Unit", "Rate", "Amount")
            SESSIONS[token] = {"filename": "e.csv", "created": time.monotonic(), "sheets": {
                "E": [{**dict(zip(columns, row.split("|"))), "__source_row": str(n)} for n, row in enumerate(rows, 2)],
            }}
            fields = {f"map__E__{name}": column for name, column in zip(("bid_item", "activity", "description", "quantity", "unit", "rate", "amount"), columns)}
            form = urlencode({"token": token, "include__E": "1", **fields}).encode()
            return self.request("POST", "/audit", form, {"Content-Type": "application/x-www-form-urlencoded", "Content-Length": str(len(form))})[2]

        lines = ["1||Pipe|1|M|20|20", "1|A|Lay pipe|2|M|10|20", "2||Curb|1|M|5|5", "2|B|Place curb|1|M||"]
        self.assertIn(b"Item totals compared with their lines:</strong> 1 of 2. An item is left out if", page(lines))
        self.assertIn(b"Item totals compared with their lines:</strong> 1 of 1.</p>", page(lines[:2]))
        self.assertNotIn(b"Item totals compared", page(["||Pipe|1|M|20|20"]))

    def mapping_form(self, text):
        """Upload a CSV and return what a browser submits from the untouched mapping page."""
        boundary = "----mapping-form"
        payload = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"estimate\"; filename=\"e.csv\"\r\nContent-Type: text/csv\r\n\r\n{text}\r\n--{boundary}--\r\n").encode()
        headers = {"Content-Type": f'multipart/form-data; boundary="{boundary}"', "Content-Length": str(len(payload))}
        return self.untouched(html.unescape(self.request("POST", "/prepare", payload, headers)[2].decode()))

    @staticmethod
    def untouched(page):
        """What a browser submits from a mapping page on which nothing was changed."""
        fields = {"token": re.search(r"name='token' value='([^']+)'", page).group(1)}
        for name, options in re.findall(r"<select name='(map__[^']+)'>(.*?)</select>", page, re.S):
            selected = re.search(r"<option value='([^']*)' selected>", options)
            fields[name] = selected.group(1) if selected else ""
        fields.update((name, "1") for name in re.findall(r"name='(include__[^']+)' value='1' checked>", page))
        return fields

    def run_audit(self, fields):
        encoded = urlencode(fields).encode()
        status, _, body = self.request("POST", "/audit", encoded, {"Content-Type": "application/x-www-form-urlencoded", "Content-Length": str(len(encoded))})
        return status, html.unescape(body.decode())

    def test_a_sheet_that_waits_for_a_choice_is_not_audited_without_a_tick(self):
        rows = "10,1,EXC,Labor,Dig,5,HR,9\n20,2,EXC,Labor,Dig,8,HR,9"
        for header, field, columns in (
            ("Bid Item,Bid Item,Activity,Resource Type,Description,Quantity,Unit,Rate", "bid_item", ("Bid Item (column 1)", "Bid Item (column 2)")),
            ("Bid Item,Activity,Activity,Resource Type,Description,Quantity,Unit,Rate", "activity", ("Activity (column 2)", "Activity (column 3)")),
            ("Bid Item,Activity,Resource Type,Resource Type,Description,Quantity,Unit,Rate", "resource_type", ("Resource Type (column 3)", "Resource Type (column 4)")),
        ):
            with self.subTest(field=field):
                fields = self.mapping_form(f"{header}\n{rows}")
                self.assertNotIn("include__e", fields)
                self.assertEqual(fields[f"map__e__{field}"], "")
                status, body = self.run_audit(fields)
                self.assertEqual(status, 400)
                self.assertIn(f"{field}: {', '.join(columns)}", body)
                self.assertIn("tick 'Include this sheet in the audit'", body)
                self.assertNotIn("result", SESSIONS[fields["token"]])
                # The choice alone is enough, and a tick without it says that no column applies.
                self.assertEqual(self.run_audit({**fields, f"map__e__{field}": columns[0]})[0], 200)
                self.assertEqual(self.run_audit({**fields, "include__e": "1"})[0], 200)

    def test_with_several_sheets_only_ticked_ones_are_audited(self):
        row = {"Description": "Pipe", "Quantity": "2", "Unit": "EA", "Rate": "10", "__source_row": "2"}
        token = "no-sheet-ticked-test"
        SESSIONS[token] = {"filename": "book.xlsx", "created": time.monotonic(), "sheets": {"Estimate": [row], "Alternate": [row]}}
        fields = {"token": token}
        for sheet in ("Estimate", "Alternate"):
            fields.update({f"map__{sheet}__{name.casefold()}": name for name in ("Description", "Quantity", "Unit", "Rate")})
        status, body = self.run_audit(fields)
        self.assertEqual(status, 400)
        self.assertIn("Select at least one sheet", body)
        self.assertNotIn("result", SESSIONS[token])
        self.assertEqual(self.run_audit({**fields, "include__Estimate": "1"})[0], 200)
        self.assertEqual(SESSIONS[token]["result"]["sheets_reviewed"], ["Estimate"])

    def test_a_refused_audit_brings_the_mapping_page_back_with_the_choices(self):
        cover = {"Example Road": "Tender", "__source_row": "2"}
        row = {"Description": "Pipe", "Quantity": "2", "Unit": "EA", "Unit Cost": "10", "Amount": "99", "__source_row": "2"}
        token = "refused-audit-test"
        SESSIONS[token] = {"filename": "book.xlsx", "created": time.monotonic(), "sheets": {"Cover": [cover], "Estimate": [row]}}
        # No sheet is preselected, because the app does not know "Unit Cost". The reviewer maps it,
        # switches the amount off and overlooks the box.
        chosen = {"description": "Description", "quantity": "Quantity", "unit": "Unit", "rate": "Unit Cost", "amount": ""}
        status, body = self.run_audit({"token": token, **{f"map__Estimate__{field}": column for field, column in chosen.items()}})
        self.assertEqual(status, 400)
        self.assertIn("Select at least one sheet", body)
        self.assertIn("<form action='/audit'", body)
        again = self.untouched(body)
        self.assertEqual({field: again[f"map__Estimate__{field}"] for field in chosen}, chosen)
        self.assertEqual([name for name in again if name.startswith("include__")], ["include__Estimate"])
        self.assertEqual(self.run_audit(again)[0], 200)
        self.assertEqual(SESSIONS[token]["result"]["sheets_reviewed"], ["Estimate"])
        self.assertEqual(SESSIONS[token]["result"]["findings"], [])

        # Boxes that were ticked stay as they are.
        again.pop("include__Estimate")
        status, body = self.run_audit({**again, "include__Cover": "1"})
        self.assertEqual(status, 400)
        self.assertIn("could not be mapped: Cover: description, quantity, unit, rate", body)
        self.assertEqual([name for name in self.untouched(body) if name.startswith("include__")], ["include__Cover"])

    def test_after_a_refused_audit_only_what_is_still_open_is_asked_again(self):
        row = {"Item": "1", "Work": "Pipe", "Quantity": "2", "Unit": "EA", "Rate": "10", "Price": "11", "__source_row": "2"}
        token = "asked-again-test"
        SESSIONS[token] = {"filename": "book.xlsx", "created": time.monotonic(), "sheets": {"Base": [row], "Options": [row]}}
        fields = {"token": token}
        for sheet in ("Base", "Options"):
            fields.update({f"map__{sheet}__{field}": column for field, column in {"description": "Work", "quantity": "Quantity", "unit": "Unit"}.items()})
        status, body = self.run_audit({**fields, "map__Base__rate": "Price"})
        self.assertEqual(status, 400)
        self.assertEqual(body.count("Your choice is needed"), 1)  # on the sheet Options
        self.assertNotIn("Check the description", body)
        self.assertEqual([name for name in self.untouched(body) if name.startswith("include__")], ["include__Base"])

    def test_a_column_name_with_a_line_break_is_read(self):
        """Excel cells hold such names; browsers send the line break as CR LF, whatever the page held."""
        fields = self.mapping_form('"Item\nDescription",Quantity,Unit,"Unit\nPrice"\nPipe,2,EA,10')
        self.assertIn("include__e", fields)
        status, _ = self.run_audit({name: re.sub(r"\r?\n", "\r\n", value) for name, value in fields.items()})
        self.assertEqual(status, 200)
        self.assertEqual(SESSIONS[fields["token"]]["result"]["findings"], [])

    def test_expired_export_returns_safe_error(self):
        status, _, body = self.request("GET", "/export/findings?token=not-a-session")
        self.assertEqual(status, 404)
        self.assertIn(b"no longer available", body)


if __name__ == "__main__":
    unittest.main()
