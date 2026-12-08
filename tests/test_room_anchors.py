import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch
from urllib.parse import quote

from app_main import ListenerThread
from util.models import RoomAnchor, RoomEnterStatusMessage
from util.room_anchors import record_anchor
from util.room_enter import extract_room_status_from_page, parse_render_data_text, parse_room_enter_payload


class AnchorParsingTests(unittest.TestCase):
    def test_room_account_fields_and_conflicting_user(self):
        room = {"id_str": "888", "status": 2, "owner_user_id_str": "9876543210123456789",
                "owner": {"nickname": "主播甲", "unique_id": "author_a", "web_rid": "123"}}
        data = {"data": {"data": [room], "user": {"id": 15, "nickname": "其他人", "sec_uid": "other"}}}
        msg = parse_room_enter_payload(json.dumps(data).encode(), "123", "123")
        self.assertEqual((msg.web_room_id, msg.id_str), ("123", "888"))
        self.assertEqual(msg.anchor, RoomAnchor("主播甲", "9876543210123456789", "author_a"))
        self.assertIsNone(parse_room_enter_payload(data, "999", "123"))
        self.assertEqual(parse_room_enter_payload(data, "888", "123").anchor, msg.anchor)
        self.assertIsNone(parse_room_enter_payload(data, "123", "999"))

    def test_single_room_host_and_partial_results(self):
        data = {"data": {"data": [{"status": 2, "id": 888}],
                         "user": {"nickname": "主播乙", "id": 42, "display_id": "show42", "sec_uid": "profile42"}}}
        self.assertEqual(parse_room_enter_payload(data, "123", "123").anchor,
                         RoomAnchor("主播乙", "42", "show42", "profile42"))
        del data["data"]["user"]
        data["user"] = {"nickname": "登录观众"}
        self.assertIsNone(parse_room_enter_payload(data).anchor)
        data["data"]["data"] = [{"status": 2, "web_rid": "111"}, {"status": 2, "web_rid": "222",
                                "owner": {"nickname": "正确房间"}}]
        self.assertEqual(parse_room_enter_payload(data, "222", "222").anchor.nickname, "正确房间")

    def test_structured_render_data_and_page_chunks(self):
        state = {"state": {"roomStore": {"roomInfo": {
            "room": {"id_str": "888", "status": 2}, "anchor": {"nickname": "主播甲", "secUid": "profileA"}
        }}, "userStore": {"user": {"nickname": "观众"}}}}
        encoded = quote(json.dumps(state))
        chunk = "self.__pace_f.push(" + json.dumps([1, "4:" + json.dumps([None, None, None, state]) + "\n"]) + ");"
        for raw in (encoded, chunk):
            with self.subTest(raw=raw[:15]):
                self.assertEqual(parse_render_data_text(raw).anchor, RoomAnchor("主播甲", sec_uid="profileA"))
        generic = {"recommendations": [{"status": 2, "title": "推荐房间", "owner": {"nickname": "其他主播"}}]}
        self.assertIsNone(parse_render_data_text(json.dumps(generic)).anchor)

    def test_anchor_without_status_does_not_override_page_status(self):
        state = {"state": {"roomStore": {"roomInfo": {"room": {}, "anchor": {"nickname": "甲"}}}}}
        page = Mock(evaluate=AsyncMock(return_value=[json.dumps(state)]),
                    content=AsyncMock(return_value="<html>直播已结束</html>"))
        self.assertEqual(asyncio.run(extract_room_status_from_page(page)).status, 4)


class AnchorRecordingTests(unittest.TestCase):
    def setUp(self):
        with tempfile.NamedTemporaryFile(delete=False, suffix=".json") as f:
            self.path = Path(f.name)
            f.write(b"{}")
        self.addCleanup(self.path.unlink, missing_ok=True)
        self.enterContext(patch("util.room_anchors.room_anchors_file", return_value=self.path))

    def test_manual_room_partial_updates_rename_and_replacement(self):
        listener = ListenerThread("123", route="2", state_file="unused")
        def send(room, anchor):
            listener._on_message(RoomEnterStatusMessage(web_room_id=room, anchor=anchor))
        send("123", RoomAnchor("甲", "12", "handle"))
        send("123", RoomAnchor("新昵称", "12"))
        send("999", RoomAnchor("其他房间", "99"))
        saved = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(saved, {"123": {"nickname": "新昵称", "uid": "12", "douyin_id": "handle", "sec_uid": ""}})
        send("123", RoomAnchor(uid="13"))
        saved = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(saved["123"]["uid"], "13")
        self.assertEqual((saved["123"]["nickname"], saved["123"]["douyin_id"]), ("", ""))

    def test_missing_data_and_failed_save(self):
        listener = ListenerThread("123", route="1", state_file="unused")
        listener._on_message(RoomEnterStatusMessage(id_str="888", title="节目标题"))
        self.assertEqual(self.path.read_bytes(), b"{}")
        self.path.write_bytes(b"{")
        latest = RoomAnchor(nickname="甲")
        with self.assertLogs("util.room_anchors", level="WARNING"):
            self.assertEqual(record_anchor("123", latest), latest)
        self.assertEqual(self.path.read_bytes(), b"{")
