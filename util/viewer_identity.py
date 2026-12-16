"""只用当前消息带来的标识关联观众。匿名编号仅在本次看播中有效。"""
from dataclasses import replace
from hashlib import blake2s
from secrets import token_bytes

from util.models import ChatMessage, FansclubMessage, FollowMessage, GiftMessage, GiftProgressMessage, LikeMessage, StarGuardMessage

_SALT = token_bytes(16)


def masked(name):
    return (not name or "*" in name or "＊" in name or name.endswith(" · 无标识")
            or name in ("匿名", "匿名用户", "神秘人", "神秘观众"))


def valid_id(value):
    text = str(value or "").strip()
    if (not text or text.casefold() in ("null", "none", "undefined", "unknown", "[object object]", "anonymous")
            or masked(text) or text.startswith("-") or not text.strip("0")):
        return ""
    return text


def viewer_key(id_str, numeric, webcast_uid="", sec_uid=""):
    uid = valid_id(id_str) or valid_id(numeric)
    if uid:
        return uid
    opaque = valid_id(webcast_uid) or valid_id(sec_uid)
    if not opaque:
        return ""
    # 备用标识仅作本机关联，不把主页标识传给工具或写入复盘。
    return "local:" + blake2s(opaque.encode(), key=_SALT, digest_size=16).hexdigest()


class RoomNames:
    def __init__(self):
        self.codes = {}
        self.counter = 0

    def reset(self):
        self.codes.clear()

    def label(self, msg):
        if isinstance(msg, GiftProgressMessage):
            return GiftProgressMessage(self.label(msg.gift))
        if not isinstance(msg, (ChatMessage, GiftMessage, LikeMessage, FollowMessage, FansclubMessage, StarGuardMessage)):
            return msg
        uid = valid_id(msg.user_id)
        name = msg.user or "***"
        if masked(name):
            if uid and uid not in self.codes:
                self.counter += 1
                self.codes[uid] = f"A{self.counter:02d}"
            name += " · " + self.codes.get(uid, "无标识")
        if uid == msg.user_id and name == msg.user:
            return msg
        return replace(msg, user_id=uid, user=name)
