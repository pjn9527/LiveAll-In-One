"""礼物目录的查询与直播消息更新（gift_info.json + icon/）。"""
import json
import os
from functools import lru_cache

from util.json_file import json_write_lock, write_json
from util.log_util import get_tagged_logger
from util.paths import app_root, resource_root

logger = get_tagged_logger("礼物表", __name__)
_DIR  = str(app_root() / "gift")
_JSON = os.path.join(_DIR, "gift_info.json")
_ICON = str(resource_root() / "gift" / "icon")


def _unsigned(value: object, maximum: int) -> int | None:
    if isinstance(value, str) and 0 < len(value) <= 20 and value.isascii() and value.isdecimal():
        value = int(value)
    return value if type(value) is int and 0 <= value <= maximum else None


def parse_diamonds(value: object) -> int | None:
    """单个礼物的钻石数，区分明确的零和缺失的价格。"""
    return _unsigned(value, 2**32 - 1)


def parse_gift_id(value: object) -> int:
    return _unsigned(value, 2**64 - 1) or 0


class _Catalog:
    def __init__(self, entries: dict):
        self.entries = entries
        self.by_id: dict[int, str] = {}
        self.by_name: dict[str, str | None] = {}
        for key, info in entries.items():
            if not isinstance(info, dict):
                continue
            name = self.name_for(key)
            self.by_name[name] = key if name not in self.by_name else None
            if gift_id := parse_gift_id(info.get("gift_id")):
                self.by_id[gift_id] = key

    def name_for(self, key: str) -> str:
        name = self.entries[key].get("name")
        return name if isinstance(name, str) and name else key

    def updated(self, name: str, gift_id: int, price: int | None) -> dict | None:
        key = self.by_id.get(gift_id)
        if key is None:
            if not name:
                return None
            # 兼容用户自己补录的、已有名称但缺 ID 的条目。
            by_name = self.by_name.get(name)
            if by_name is not None and not parse_gift_id(self.entries[by_name].get("gift_id")):
                key = by_name
        old = self.entries[key] if key is not None else {}
        old_name = self.name_for(key) if key is not None else ""
        name = name or old_name
        if (key is not None and name == old_name and parse_gift_id(old.get("gift_id")) == gift_id
                and (price is None or parse_diamonds(old.get("price")) == price)):
            return None
        target = key if name == old_name else name
        # 名称相同的不同 ID 各自保存，name 字段保留真实礼物名。
        while target != key and target in self.entries:
            target += f" [{gift_id}]"
        entry = {**old, "price": old.get("price") if price is None else price, "gift_id": gift_id}
        if target != name or "name" in entry:
            entry["name"] = name
        result = self.entries.copy()
        if key is not None and key != target:
            del result[key]
        result[target] = entry
        return result


def _read(path: str) -> _Catalog:
    try:
        with open(path, encoding="utf-8-sig") as f:
            entries = json.load(f)
    except FileNotFoundError:
        entries = {}
    if not isinstance(entries, dict):
        raise ValueError("礼物表的顶层应为 JSON 对象")
    return _Catalog(entries)


@lru_cache(maxsize=1)
def _cached(path: str, stamp: tuple[int, int, int]) -> _Catalog:
    return _read(path)


def _load() -> _Catalog:
    try:
        stat = os.stat(_JSON)
        return _cached(_JSON, (stat.st_mtime_ns, stat.st_size, stat.st_ino))
    except (OSError, ValueError):
        return _Catalog({})


def reload():
    _cached.cache_clear()
    _load()


def _save(entries: dict) -> None:
    write_json(_JSON, entries)


def observe_gift(name: str, gift_id: int, reported_price: int | None) -> bool:
    """按消息中的 ID 记录礼物。单价缺失时保留已有价格。"""
    gift_id = parse_gift_id(gift_id)
    if not gift_id:
        return False
    name = name.strip() if isinstance(name, str) else ""
    price = parse_diamonds(reported_price)
    if _load().updated(name, gift_id, price) is None:
        return False

    try:
        with json_write_lock(_JSON):
            # 在锁内重读磁盘，合并其他助手实例已经写入的记录。
            entries = _read(_JSON).updated(name, gift_id, price)
            if entries is None:
                return False
            _save(entries)
            _cached.cache_clear()
            return True
    except (OSError, ValueError) as exc:
        logger.warning("无法更新 %s（礼物 ID %s）: %s", _JSON, gift_id, exc)
        return False


def get_diamonds(gift_name: str, gift_id: int = 0) -> int | None:
    catalog = _load()
    key = catalog.by_id.get(gift_id, catalog.by_name.get(gift_name))
    entry = catalog.entries.get(key)
    # 活动礼物可能与旧礼物同名。已知两个编号不同，不能借用旧单价。
    if entry and gift_id and parse_gift_id(entry.get("gift_id")) not in (0, gift_id):
        return None
    return parse_diamonds(entry.get("price")) if entry else None


def get_gift_name(gift_id: int) -> str | None:
    catalog = _load()
    key = catalog.by_id.get(gift_id)
    return catalog.name_for(key) if key is not None else None


def get_gift_id(gift_name: str) -> int | None:
    catalog = _load()
    key = catalog.by_name.get(gift_name)
    if key is None:
        return None
    return parse_gift_id(catalog.entries[key].get("gift_id")) or None


_ICON_EXTS = (".webp", ".png", ".jpg", ".jpeg", ".gif")


def get_icon_path(gift_name: str) -> str | None:
    for ext in _ICON_EXTS:
        path = os.path.join(_ICON, f"{gift_name}{ext}")
        if os.path.isfile(path):
            return path
    return None


def icon_exists(gift_name: str) -> bool:
    return get_icon_path(gift_name) is not None


def all_gifts() -> dict[str, dict]:
    return {key: info.copy() for key, info in _load().entries.items() if isinstance(info, dict)}
