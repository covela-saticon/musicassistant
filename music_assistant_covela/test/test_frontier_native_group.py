"""Regression tests for the isolated native group probe."""

from __future__ import annotations

import unittest
from unittest.mock import AsyncMock

from music_assistant.providers.frontier_native_group.fsapi import (
    ATTACHED_CLIENTS,
    GROUP_ID,
    GROUP_NAME,
    GROUP_STATE,
    METADATA_NODES,
    ReadOnlyFSAPI,
    Snapshot,
    group_summary,
    parse_value,
)


def xml(tag, value):
    return f"<fsapiResponse><status>FS_OK</status><value><{tag}>{value}</{tag}></value></fsapiResponse>".encode()


class NativeGroupTests(unittest.IsolatedAsyncioTestCase):
    def test_types_and_unknown(self):
        self.assertEqual(parse_value(xml("e8", 2)), 2)
        self.assertEqual(parse_value(xml("u8", 0)), 0)
        self.assertEqual(parse_value(xml("u32", 237000)), 237000)
        self.assertEqual(parse_value(xml("c8", "")), "")
        self.assertEqual(parse_value(xml("c8", "Lied &amp; Titel")), "Lied & Titel")
        self.assertIsNone(parse_value(xml("u8", 256)))
        self.assertIsNone(parse_value(xml("u32", -1)))
        self.assertIsNone(parse_value(b"<fsapiResponse><status>FS_FAIL</status></fsapiResponse>"))
        self.assertIsNone(parse_value(b"<!DOCTYPE x><fsapiResponse/>"))
        self.assertIsNone(parse_value(b"x" * 17000))

    async def test_group_read(self):
        reader = ReadOnlyFSAPI(None, "192.168.7.10")
        data = {
            GROUP_STATE: 2, GROUP_ID: "group1", GROUP_NAME: "Unten",
            ATTACHED_CLIENTS: 1, **{node: "" for node in METADATA_NODES},
            "play.info.duration": 172000, "play.position": 0,
        }
        reader.get = AsyncMock(side_effect=lambda node: data[node])
        sample = await reader.snapshot("Wohnzimmer")
        self.assertEqual(sample.role, 2)
        self.assertEqual(sample.metadata["play.info.duration"], 172000)
        self.assertEqual(sample.metadata["play.position"], 0)

    async def test_ungrouped_device_not_probed(self):
        reader = ReadOnlyFSAPI(None, "192.168.7.10")
        reader.get = AsyncMock(return_value=0)
        sample = await reader.snapshot("Wohnzimmer")
        self.assertEqual(sample.role, 0)
        reader.get.assert_awaited_once_with(GROUP_STATE)

    async def test_role_change_discarded(self):
        reader = ReadOnlyFSAPI(None, "192.168.7.10")
        reader.get = AsyncMock(side_effect=[2, "g1", "Group", 1, *([None] * 8), 1])
        self.assertIsNone((await reader.snapshot("A")).role)

    async def test_reject_write_or_unknown_node(self):
        reader = ReadOnlyFSAPI(None, "192.168.7.10")
        with self.assertRaises(ValueError):
            await reader.get("multiroom.group.create")
        with self.assertRaises(ValueError):
            ReadOnlyFSAPI(None, "127.0.0.1")

    def test_metadata_comparison_and_cover_redaction(self):
        leader = Snapshot("A", "g1", "Group", 2, 1, {
            "play.info.name": "Title", "play.info.duration": 172000,
            "play.info.graphicUri": "http://host/example?token=redacted",
        })
        client = Snapshot("B", "g1", "Group", 1, None, {
            "play.info.name": "Playing from A", "play.info.duration": 0,
            "play.info.graphicUri": None,
        })
        group = group_summary([leader, client])[0]
        self.assertEqual(group["server"], "A")
        self.assertEqual(group["detected_clients"], 1)
        self.assertFalse(group["members"][1]["same_as_server"]["play.info.duration"])
        self.assertIsNone(group["members"][1]["same_as_server"]["play.info.graphicUri"])
        self.assertNotIn("token=", str(group))
        self.assertIsNone(group_summary([client])[0]["server"])
        self.assertIsNone(group_summary([leader, client, leader])[0]["server"])


if __name__ == "__main__":
    unittest.main()
