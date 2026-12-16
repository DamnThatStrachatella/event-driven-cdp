"""Bounded rejection handling without parsing or executing rejected input."""

import io
import unittest
from email.message import Message
from unittest.mock import Mock, patch

from crm_core.local_http import Handler


class RejectionTests(unittest.TestCase):
    def handler(self, lengths=(), transfer=None, body=b"{}"):
        handler = object.__new__(Handler)
        handler.headers = Message()
        for length in lengths:
            handler.headers.add_header("Content-Length", str(length))
        if transfer:
            handler.headers["Transfer-Encoding"] = transfer
        handler.rfile = io.BytesIO(body)
        handler.send = Mock()
        return handler

    def test_rejection_drains_without_parsing(self):
        handler = self.handler([2])
        with patch("crm_core.local_http.json.loads", side_effect=AssertionError):
            handler.reject(403, "denied")
        self.assertEqual(handler.rfile.tell(), 2)
        self.assertTrue(handler.close_connection)
        handler.send.assert_called_once_with(403, {"error": "denied"})

    def test_oversized_bounded_body_is_drained(self):
        handler = self.handler([2049], body=b"x" * 2049)
        handler.reject(400, "too large")
        self.assertEqual(handler.rfile.tell(), 2049)

    def test_invalid_or_unbounded_lengths_are_not_read(self):
        for length in (65537, -1, "invalid", 0):
            with self.subTest(length=length):
                handler = self.handler([length])
                handler.reject(400, "invalid")
                self.assertEqual(handler.rfile.tell(), 0)

    def test_ambiguous_framing_is_not_read(self):
        for lengths, transfer in (([2, 2], None), ([2], "chunked"), ([], None)):
            with self.subTest(lengths=lengths, transfer=transfer):
                handler = self.handler(lengths, transfer)
                handler.reject(400, "ambiguous")
                self.assertEqual(handler.rfile.tell(), 0)
                self.assertTrue(handler.close_connection)

    def test_inclusive_drain_ceiling(self):
        handler = self.handler([65536], body=b"x" * 65536)
        handler.reject(400, "too large")
        self.assertEqual(handler.rfile.tell(), 65536)

    def test_read_timeout_still_sends_rejection(self):
        handler = self.handler([2])
        handler.rfile = Mock()
        handler.rfile.read.side_effect = TimeoutError
        handler.reject(403, "denied")
        handler.send.assert_called_once_with(403, {"error": "denied"})
