"""A local server and a form filled in as a browser would send it, for tests of whole pages."""
from __future__ import annotations

import http.client
import sys
import threading
import unittest
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlencode

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

from server import Handler, SESSIONS, ThreadingHTTPServer


class _Fields(HTMLParser):
    """Collect hidden inputs, ticked boxes and the choice of every select."""

    def __init__(self) -> None:
        super().__init__()
        self.values: dict[str, str] = {}
        self.options: dict[str, dict[str, str]] = {}
        self._select = ""
        self._option: str | None = None

    def handle_starttag(self, tag, attrs):
        given = dict(attrs)
        name = given.get("name") or ""
        if tag == "input" and (given.get("type") == "hidden" or (given.get("type") == "checkbox" and "checked" in given)):
            self.values[name] = given.get("value") or ""
        elif tag == "select":
            self._select = name
            self.options[name] = {}
        elif tag == "option" and self._select:
            self._option = given.get("value") or ""
            self.options[self._select][self._option] = ""
            if "selected" in given or self._select not in self.values:
                self.values[self._select] = self._option

    def handle_endtag(self, tag):
        if tag == "option":
            self._option = None
        elif tag == "select":
            self._select = ""

    def handle_data(self, data):
        if self._select and self._option is not None:
            self.options[self._select][self._option] += data


def form_fields(page: str) -> tuple[dict[str, str], dict[str, dict[str, str]]]:
    """What a browser sends if nothing is changed, and the options of every select."""
    fields = _Fields()
    fields.feed(page)
    return fields.values, fields.options


class ServerTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.thread.join()
        cls.httpd.server_close()

    def setUp(self):
        SESSIONS.clear()

    def request(self, method: str, path: str, body: bytes = b"", headers: dict[str, str] | None = None):
        conn = http.client.HTTPConnection("127.0.0.1", self.httpd.server_address[1], timeout=10)
        try:
            conn.request(method, path, body=body, headers={"Content-Length": str(len(body)), **(headers or {})})
            response = conn.getresponse()
            return response.status, dict(response.getheaders()), response.read()
        finally:
            conn.close()

    def upload(self, path: str, files: dict[str, tuple[str, bytes]]) -> tuple[int, str]:
        boundary = "----made-up-boundary"
        body = b"".join(
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"{field}\"; filename=\"{name}\"\r\n"
            f"Content-Type: application/octet-stream\r\n\r\n".encode() + data + b"\r\n"
            for field, (name, data) in files.items()
        ) + f"--{boundary}--\r\n".encode()
        status, _, page = self.request("POST", path, body, {"Content-Type": f'multipart/form-data; boundary="{boundary}"'})
        return status, page.decode()

    def submit(self, path: str, fields: dict[str, str]) -> tuple[int, str]:
        status, _, page = self.request("POST", path, urlencode(fields).encode(), {"Content-Type": "application/x-www-form-urlencoded"})
        return status, page.decode()
