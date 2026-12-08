"""按识别到的房间号保存主播最近一次公开的账号资料。"""
import json
from dataclasses import asdict

from util.json_file import json_write_lock, write_json
from util.log_util import get_tagged_logger
from util.models import RoomAnchor
from util.paths import room_anchors_file

logger = get_tagged_logger("主播记录", __name__)


def record_anchor(room: str, latest: RoomAnchor) -> RoomAnchor:
    path = room_anchors_file()
    try:
        with json_write_lock(path):
            try:
                entries = json.loads(path.read_text(encoding="utf-8-sig"))
            except FileNotFoundError:
                entries = {}
            if not isinstance(entries, dict):
                raise ValueError("主播记录应是按房间号索引的 JSON 对象")
            entry = entries.get(room, {})
            if not isinstance(entry, dict):
                raise ValueError(f"房间 {room} 的记录不是 JSON 对象")
            prior = RoomAnchor(**{k: v for k, v in entry.items()
                                 if k in RoomAnchor.__dataclass_fields__ and isinstance(v, str)})
            merged = prior.updated(latest)
            if merged != prior:
                entries[room] = {**entry, **asdict(merged)}
                write_json(path, entries)
            return merged
    except (OSError, ValueError) as exc:
        logger.warning("无法写入主播记录 %s，%s", path, exc)
        return latest
