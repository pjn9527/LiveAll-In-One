"""从直播间系统公告中识别星守护，不读取普通观众发言或徽章。"""
import re

from google.protobuf.empty_pb2 import Empty
from google.protobuf.message import DecodeError
from google.protobuf.unknown_fields import UnknownFieldSet

from util.models import StarGuardMessage


METHODS = {"WebcastRoomMessage", "WebcastCommonTextMessage", "WebcastNotifyMessage",
           "WebcastFansclubMessage", "WebcastSubscribeMessage", "WebcastSubscriptionMessage"}
_NOTICE = re.compile(
    r"(?:恭喜|祝贺)?\s*(?P<name>.{0,80}?)\s*(?:成功)?(?P<action>成为|开通|续费|续订)"
    r"(?:了)?(?:主播的|本直播间的)?\s*星守护(?:[！!。~～🎉\s]*|[，, ]*\d+\s*(?:天|月|个月)[！!。]*)"
)


def notice(texts, user="", uid="", number=""):
    for text in texts:
        if not isinstance(text, str) or "星守护" not in text:
            continue
        match = _NOTICE.fullmatch(text.strip())
        if not match:
            continue
        name = match["name"].strip()
        if re.search(r"[\{\}]|No\.\d|贡献用户", name):
            name = ""
        if not name and not user:
            name = "***"
        action = "续费星守护" if match["action"].startswith("续") else "成为星守护"
        return StarGuardMessage(user or name, uid, action, str(number or ""))
    return None


def _parts(raw, field):
    # 只取有定义的长度前缀字段，忽略图标、简介和其他嵌套内容。
    return [f.data for f in UnknownFieldSet(Empty.FromString(raw))
            if f.field_number == field and f.wire_type == 2]


def _part(raw, field):
    return next(iter(_parts(raw, field)), b"")


def _text(raw, field):
    return _part(raw, field).decode("utf-8", "ignore").strip()


def parse_notice(method, payload, read_user):
    if method not in METHODS or "星守护".encode() not in payload:
        return None
    try:
        common = _part(payload, 1)
        number = next((f.data for f in UnknownFieldSet(Empty.FromString(common))
                       if f.field_number == 2 and f.wire_type == 0), "")
        user = _part(common, 15)
        if method == "WebcastFansclubMessage":
            user = _part(payload, 4) or user
        rich = _part(common, 8)
        pattern = _text(rich, 2)
        pieces = []
        for piece in _parts(rich, 4):
            value = _part(_part(piece, 4), 1)
            if value:
                user = user or value
            pieces.append(_text(piece, 3))
        if not user and not pattern and method == "WebcastCommonTextMessage":
            pattern = _text(_part(payload, 2), 2)
        name, uid = read_user(user) if user else ("", "")
        texts = [_text(common, 7), _text(payload, 3 if method == "WebcastFansclubMessage" else 2),
                 pattern, "".join(pieces)]
        return notice(texts, name, uid, number)
    except (DecodeError, ValueError, TypeError):
        return None
