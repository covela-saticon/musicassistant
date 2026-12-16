"""Tests for the independent FSAPI client's safe identification and state parsing."""

import unittest
from unittest.mock import Mock

from frontier_silicon.fsapi import FrontierPowerClient, FrontierPowerError, parse_response


class FsapiTests(unittest.TestCase):
    def test_device_fields(self):
        session = Mock()
        url = "http://192.168.7.31:8080/dd.xml"
        for vendor, model, firmware in (
            ("Frontier Silicon Ltd", "", "ir-mmi-FS2026-0500-0792"),
            ("", "BLOCKC", "ir-mmi-FS2026-0500-0668"),
        ):
            self.assertIsNotNone(FrontierPowerClient.from_renderer(
                session, vendor, url, model=model, model_description=firmware
            ))
        self.assertIsNone(FrontierPowerClient.from_renderer(session, "Unrelated", url))
        self.assertIsNone(FrontierPowerClient.from_renderer(
            session, "Frontier Silicon", "http://8.8.8.8/dd.xml"
        ))

    def test_state(self):
        for state in (0, 1):
            payload = (
                f"<fsapiResponse><status>FS_OK</status><value><u8>{state}</u8>"
                "</value></fsapiResponse>"
            ).encode()
            self.assertEqual(parse_response(payload, read_state=True), bool(state))
        for payload in (b"<broken", b"<fsapiResponse><status>FS_FAIL</status></fsapiResponse>"):
            with self.assertRaises(FrontierPowerError):
                parse_response(payload, read_state=True)


if __name__ == "__main__":
    unittest.main()
