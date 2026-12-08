"""从进房响应与直播页读取房间状态和主播资料。"""

from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

from util.models import (
    ROOM_ENTER_STATUS_ENDED,
    ROOM_ENTER_STATUS_LIVING,
    RoomAnchor,
    RoomEnterStatusMessage,
    is_living_enter_status,
)

# URL / 路径片段：匹配网页与伴侣进房相关接口
_ENTER_PATH_RE = re.compile(r"/webcast/room/(?:web/)?enter", re.I)
_STATUS_IN_HTML_RE = re.compile(
    r'"status"\s*:\s*(?P<status>[24])\s*,\s*"status_str"\s*:\s*"\1"',
)


def is_room_enter_url(url: str) -> bool:
    return bool(url and _ENTER_PATH_RE.search(url))


def _as_int(v: Any, default: int = 0) -> int:
    try:
        if v is None:
            return default
        return int(v)
    except (TypeError, ValueError):
        return default


def _text(value: Any) -> str:
    return str(value).strip() if type(value) in (int, str) else ""


def _number(*values: Any) -> str:
    for value in values:
        text = _text(value)
        if text.isascii() and text.isdecimal() and text.strip("0"):
            return text
    return ""


def _account_value(profile: dict, *keys: str) -> str:
    for key in keys:
        value = _text(profile.get(key))
        if value and value != "0":
            return value
    return ""


def enter_request_room(url: str) -> str:
    query = parse_qs(urlsplit(url).query)
    return _number(*(query.get("web_rid", []) + query.get("webRid", [])))


def _room_details(room: dict, host: Any, room_status: int = 0) -> RoomEnterStatusMessage:
    owner = room.get("owner")
    profiles = [p for p in (owner, host) if isinstance(p, dict)]
    uid = _number(room.get("owner_user_id_str"), room.get("ownerUserIdStr"),
                  room.get("owner_user_id"), room.get("ownerUserId"))
    nickname = douyin_id = sec_uid = ""
    web_id = _number(room.get("web_rid"), room.get("webRid"))
    for profile in profiles:
        profile_uid = _number(profile.get("id_str"), profile.get("uid_str"), profile.get("idStr"),
                              profile.get("uidStr"), profile.get("id"), profile.get("uid"))
        profile_sec = _account_value(profile, "sec_uid", "secUid")
        if (uid and profile_uid and uid != profile_uid) or (sec_uid and profile_sec and sec_uid != profile_sec):
            continue
        uid = uid or profile_uid
        sec_uid = sec_uid or profile_sec
        nickname = nickname or _text(profile.get("nickname"))
        douyin_id = douyin_id or _account_value(profile, "unique_id", "uniqueId", "display_id", "displayId")
        web_id = web_id or _number(profile.get("web_rid"), profile.get("webRid"))
    return RoomEnterStatusMessage(
        status=_as_int(room.get("status"), _as_int(room.get("status_str") or room.get("statusStr"))),
        room_status=room_status,
        title=_text(room.get("title")),
        id_str=_number(room.get("id_str"), room.get("idStr"), room.get("id")),
        web_room_id=web_id,
        anchor=RoomAnchor(nickname, uid, douyin_id, sec_uid) if nickname or uid or douyin_id or sec_uid else None,
    )


def parse_room_enter_payload(
    payload: Any, expected_room: str = "", requested_room: str = "",
) -> RoomEnterStatusMessage | None:
    """
    从 enter 接口 JSON（dict / str / bytes）解析房间开播状态。
    成功时返回 RoomEnterStatusMessage；无法解析则返回 None。
    """
    if payload is None:
        return None
    if isinstance(payload, (bytes, bytearray)):
        try:
            payload = payload.decode("utf-8", errors="ignore")
        except Exception:
            return None
    if isinstance(payload, str):
        text = payload.strip()
        if not text:
            return None
        try:
            payload = json.loads(text)
        except Exception:
            return None
    if not isinstance(payload, dict):
        return None

    data = payload.get("data")
    if not isinstance(data, dict):
        return None

    room_status = _as_int(data.get("room_status"), 0)
    rooms = data.get("data", data.get("room"))
    candidates = [r for r in rooms if isinstance(r, dict)] if isinstance(rooms, list) else []
    if isinstance(rooms, dict):
        candidates = [rooms]
    if not candidates:
        if expected_room and requested_room and requested_room != expected_room:
            return None
        return RoomEnterStatusMessage(status=ROOM_ENTER_STATUS_ENDED, room_status=room_status)
    for room in candidates:
        # data.user 是单房间进房结果的主播，不能用于补全列表中的其他房间。
        host = data.get("user") if len(candidates) == 1 else None
        enter = _room_details(room, host, room_status)
        if len(candidates) == 1:
            enter.web_room_id = enter.web_room_id or _number(data.get("web_rid"), data.get("webRid"))
        if requested_room and enter.web_room_id and requested_room != enter.web_room_id:
            continue
        if len(candidates) == 1:
            enter.web_room_id = enter.web_room_id or requested_room
        if (not expected_room or expected_room in (enter.web_room_id, enter.id_str)
                or (not enter.web_room_id and len(candidates) == 1)):
            return enter
    return None


def describe_enter_status(status: int) -> str:
    if is_living_enter_status(status):
        return "开播中"
    if status == ROOM_ENTER_STATUS_ENDED:
        return "未开播/已结束"
    return f"未知状态({status})"


def _walk_for_room_status(obj: Any, depth: int = 0) -> RoomEnterStatusMessage | None:
    """从 SSR / RENDER_DATA 嵌套结构里找房间 status。"""
    if depth > 8 or obj is None:
        return None
    if isinstance(obj, dict):
        if "status" in obj and ("status_str" in obj or "id_str" in obj or "title" in obj):
            st = _as_int(obj.get("status"), _as_int(obj.get("status_str"), 0))
            if st in (ROOM_ENTER_STATUS_LIVING, ROOM_ENTER_STATUS_ENDED):
                return RoomEnterStatusMessage(
                    status=st,
                    room_status=_as_int(obj.get("room_status"), 0),
                    title=str(obj.get("title") or ""),
                    id_str=str(obj.get("id_str") or obj.get("id") or ""),
                )
        for v in obj.values():
            found = _walk_for_room_status(v, depth + 1)
            if found is not None:
                return found
    elif isinstance(obj, list):
        for v in obj[:20]:
            found = _walk_for_room_status(v, depth + 1)
            if found is not None:
                return found
    return None


def _rendered_room(obj: Any, depth: int = 0) -> RoomEnterStatusMessage | None:
    if depth > 10:
        return None
    if isinstance(obj, dict):
        store = obj.get("roomStore")
        info = store.get("roomInfo") if isinstance(store, dict) else None
        if isinstance(info, dict) and isinstance(info.get("room"), dict):
            result = _room_details(info["room"], info.get("anchor"))
            result.web_room_id = result.web_room_id or _number(info.get("webRid"), info.get("web_rid"))
            return result
        wrappers = ("state", "app", "initialState", "props", "pageProps")
        children = (v for k, v in obj.items() if k in wrappers or k.isdecimal())
    elif isinstance(obj, list):
        children = obj
    else:
        return None
    for child in children:
        found = _rendered_room(child, depth + 1)
        if found is not None:
            return found
    return None


def parse_render_data_text(raw: str) -> RoomEnterStatusMessage | None:
    """解析页面 #RENDER_DATA（常为 URL 编码 JSON）。"""
    if not raw:
        return None
    text = raw.strip()
    # 新版页面把当前房间放在 JSON 数据块中。只解码数据，不执行脚本。
    chunk = re.fullmatch(r"self\.__pace_f\.push\((\[.*\])\);?", text, re.S)
    if chunk:
        try:
            packet = json.loads(chunk[1])
            if not isinstance(packet, list) or len(packet) < 2 or not isinstance(packet[1], str):
                return None
            for line in packet[1].splitlines():
                _, _, data = line.partition(":")
                try:
                    found = _rendered_room(json.loads(data))
                except ValueError:
                    continue
                if found is not None:
                    return found
        except ValueError:
            pass
        return None
    for candidate in (text, unquote(text)):
        try:
            data = json.loads(candidate)
        except Exception:
            continue
        found = _rendered_room(data) or _walk_for_room_status(data)
        if found is not None:
            return found
        m = _STATUS_IN_HTML_RE.search(candidate)
        if m:
            return RoomEnterStatusMessage(status=int(m.group("status")))
    m = _STATUS_IN_HTML_RE.search(text)
    if m:
        return RoomEnterStatusMessage(status=int(m.group("status")))
    return None


async def rendered_room_from_page(page) -> RoomEnterStatusMessage | None:
    scripts = await page.evaluate("""() => Array.from(document.scripts)
        .filter(s => s.id === 'RENDER_DATA' || (s.textContent.includes('roomStore') &&
                                                s.textContent.includes('self.__pace_f.push')))
        .map(s => s.textContent)""")
    fallback = None
    for script in scripts or ():
        result = parse_render_data_text(script)
        if result and result.anchor:
            return result
        fallback = fallback or result
    return fallback


async def extract_room_status_from_page(page) -> RoomEnterStatusMessage | None:
    """
    enter 响应丢失时的兜底：读 RENDER_DATA / 页面文案。
    打包环境（系统 Chrome headless、无登录）更容易丢 XHR。
    """
    try:
        found = await rendered_room_from_page(page)
        if found is not None and found.status in (ROOM_ENTER_STATUS_LIVING, ROOM_ENTER_STATUS_ENDED):
            return found
    except Exception:
        pass

    try:
        html = await page.content()
        found = parse_render_data_text(html)
        if found is not None:
            return found
        if "直播已结束" in html or "直播结束" in html:
            return RoomEnterStatusMessage(status=ROOM_ENTER_STATUS_ENDED)
    except Exception:
        pass
    return None
