"""直播间消息数据类型（基于当前抖音 Webcast 实际样本）"""

from dataclasses import dataclass, field
from typing import Any, Literal

from gift.gift_info import get_diamonds, get_gift_name, parse_diamonds, parse_gift_id

# ─── /webcast/room/web/enter（及伴侣 room/enter）房间 status ───
# 实测：开播 = 2，未开播/已结束 = 4
ROOM_ENTER_STATUS_LIVING = 2
ROOM_ENTER_STATUS_ENDED = 4

# ─── WebcastControlMessage.status（WS 控制帧，与 enter 不是同一套枚举）───
CONTROL_STATUS_FINISH = 3  # 直播结束


def is_living_enter_status(status: int) -> bool:
    return status == ROOM_ENTER_STATUS_LIVING


def is_ended_enter_status(status: int) -> bool:
    return status == ROOM_ENTER_STATUS_ENDED


@dataclass(frozen=True, slots=True)
class ViewerFields:
    """便签诊断只需解析前的字段状态，不携带原昵称或抖音号。"""
    has_nickname: bool
    masked_nickname: bool
    has_display_id: bool
    anonymous: bool
    mystery_state: int  # 0、1、2，其他值统一记为 -1

    @property
    def protect_name(self) -> bool:
        # mystery_man 是整数。状态 1 也见于非匿名消息，仅在有可用抖音号
        # 且原昵称完整时采用原昵称。显式匿名、未知状态一律保留遮挡。
        if self.anonymous:
            return True
        if self.mystery_state == 0:
            return False
        return not (self.mystery_state == 1 and self.has_display_id
                    and self.has_nickname and not self.masked_nickname)


@dataclass
class ChatMessage:
    type:    Literal["chat"] = field(default="chat", init=False)
    user:    str = ""
    user_id: str = ""
    content: str = ""
    msg_id: str = field(default="", repr=False, compare=False)
    viewer_fields: ViewerFields | None = field(default=None, repr=False, compare=False)


@dataclass
class GiftMessage:
    type:       Literal["gift"] = field(default="gift", init=False)
    user:       str = ""
    user_id:    str = ""
    gift:       str = ""
    gift_id:    int = 0
    count:      int = 1
    repeat_end: int = -1   # 1=连击结束  0=中间帧  -1=未知
    reported_unit_diamonds: int | None = None
    msg_id: str = field(default="", repr=False, compare=False)
    group_id: str = field(default="", repr=False, compare=False)
    viewer_fields: ViewerFields | None = field(default=None, repr=False, compare=False)

    def __post_init__(self):
        self.gift_id = parse_gift_id(self.gift_id)
        self.reported_unit_diamonds = parse_diamonds(self.reported_unit_diamonds)

    @property
    def unit_diamonds(self) -> int | None:
        if self.reported_unit_diamonds is not None:
            return self.reported_unit_diamonds
        return get_diamonds(self.gift, self.gift_id)

    @property
    def display_name(self) -> str:
        if self.gift:
            return self.gift
        if self.gift_id:
            return get_gift_name(self.gift_id) or f"礼物 #{self.gift_id}"
        return "未知礼物"


@dataclass
class GiftProgressMessage:
    """尚未收到结束标志的礼物，可暂记但不能当作已结算。"""
    gift: GiftMessage
    type: Literal["gift_progress"] = field(default="gift_progress", init=False)


@dataclass
class LikeMessage:
    type:    Literal["like"] = field(default="like", init=False)
    user:    str = ""
    user_id: str = ""
    count:   int = 1


@dataclass
class EnterMessage:
    type:    Literal["enter"] = field(default="enter", init=False)
    user:    str = ""
    user_id: str = ""


@dataclass
class FollowMessage:
    type:    Literal["follow"] = field(default="follow", init=False)
    user:    str = ""
    user_id: str = ""
    action: int = 0
    share_type: int = 0
    share_target: str = ""
    follow_count: int = 0


@dataclass(frozen=True, slots=True)
class BoardPosition:
    rank: int | None
    row: int

    @property
    def label(self):
        return f"第 {self.rank} 位" if self.rank else f"本批第 {self.row} 位"


@dataclass
class OnlineMessage:
    type:    Literal["online"] = field(default="online", init=False)
    current: int = 0
    total:   int = 0
    # WebcastRoomUserSeqMessage 的本次榜单，只包含可用标识，不是全员名单。
    ranked_ids: frozenset[str] = field(default_factory=frozenset, repr=False)
    positions: dict[str, BoardPosition] = field(default_factory=dict, repr=False)

    @classmethod
    def from_rows(cls, current, total, rows):
        """保留上游原始顺序，过滤、去重和便签排序都不能改变榜单名次。"""
        positions = {}
        for uid, rank, row in rows:
            if not uid or type(row) is not int or row <= 0:
                continue
            if isinstance(rank, str) and rank.isascii() and rank.isdecimal() and len(rank) <= 10:
                rank = int(rank)
            if type(rank) is not int or not 0 < rank <= 2**31-1:
                rank = None
            old = positions.get(uid)
            if old is None or (rank and old.rank is None):
                positions[uid] = BoardPosition(rank, old.row if old else row)
        return cls(current, total, frozenset(positions), positions)


@dataclass
class FansclubMessage:
    type:    Literal["fansclub"] = field(default="fansclub", init=False)
    user:    str = ""
    user_id: str = ""
    content: str = ""


@dataclass
class StarGuardMessage:
    """直播间的开通或续费公告。与送礼结算分开处理。"""
    type: Literal["star_guard"] = field(default="star_guard", init=False)
    user: str = ""
    user_id: str = field(default="", repr=False)
    action: str = "成为星守护"
    msg_id: str = field(default="", repr=False, compare=False)


@dataclass
class EmojiChatMessage:
    type:           Literal["emoji"] = field(default="emoji", init=False)
    user:           str = ""
    user_id:        str = ""
    emoji_id:       str = ""
    default_content: str = ""


@dataclass
class RoomStatsMessage:
    type:         Literal["room_stats"] = field(default="room_stats", init=False)
    display_long: str = ""
    display_short: str = ""
    display_middle: str = ""
    display_value: int = 0
    total: int = 0
    display_type: int = 0


@dataclass
class RoomRankMessage:
    type:   Literal["rank"] = field(default="rank", init=False)
    ranks:  list[Any] = field(default_factory=list)


@dataclass
class ControlMessage:
    """WS WebcastControlMessage；status 见 CONTROL_STATUS_FINISH 等。"""

    type:   Literal["control"] = field(default="control", init=False)
    status: int = 0  # CONTROL_STATUS_FINISH(3)=直播已结束


@dataclass(frozen=True)
class RoomAnchor:
    nickname: str = ""
    uid: str = ""
    douyin_id: str = ""
    sec_uid: str = ""

    def updated(self, latest: "RoomAnchor") -> "RoomAnchor":
        for previous, current in ((self.uid, latest.uid), (self.sec_uid, latest.sec_uid),
                                  (self.douyin_id, latest.douyin_id)):
            if previous and current:
                if previous != current:
                    return latest
                break
        return RoomAnchor(latest.nickname or self.nickname, latest.uid or self.uid,
                          latest.douyin_id or self.douyin_id, latest.sec_uid or self.sec_uid)

    def display_text(self) -> str:
        fields = [("主播", self.nickname), ("主播 UID", self.uid), ("抖音号", self.douyin_id)]
        if not self.uid and not self.douyin_id:
            fields.append(("主页 ID", self.sec_uid))
        return " · ".join(f"{label} {value}" for label, value in fields if value)


@dataclass
class RoomEnterStatusMessage:
    """
    进房接口返回的开播状态（webcast/room/web/enter 等）。
    status: ROOM_ENTER_STATUS_LIVING(2) / ROOM_ENTER_STATUS_ENDED(4)
    """

    type:        Literal["room_enter"] = field(default="room_enter", init=False)
    status:      int = 0
    room_status: int = 0
    title:       str = ""
    id_str:      str = ""
    web_room_id: str = ""
    anchor:      RoomAnchor | None = None


@dataclass
class ChatLikeMessage:
    type: Literal["chat_like"] = field(default="chat_like", init=False)
    common: bytes = b""
    ext: bytes = b""


@dataclass
class GiftSortMessage:
    type: Literal["gift_sort"] = field(default="gift_sort", init=False)
    scene: int = 0
    sort_type: str = ""


@dataclass
class InRoomBannerMessage:
    type: Literal["in_room_banner"] = field(default="in_room_banner", init=False)
    banner_type: int = 0
    data: str = ""


@dataclass
class InteractEffectMessage:
    type: Literal["interact_effect"] = field(default="interact_effect", init=False)
    effect_id: int = 0
    value: str = ""
    value_type: str = ""
    width: int = 0
    height: int = 0
    duration: int = 0
    extra_json: str = ""


@dataclass
class RanklistHourEntranceMessage:
    type: Literal["ranklist_hour_entrance"] = field(default="ranklist_hour_entrance", init=False)
    detail: bytes = b""


@dataclass
class RoomCommentTopicMessage:
    type: Literal["room_comment_topic"] = field(default="room_comment_topic", init=False)
    icon_url: str = ""
    topic_type: int = 0
    ext: bytes = b""


@dataclass
class RoomMessage:
    type: Literal["room_message"] = field(default="room_message", init=False)
    text: str = ""
    source: str = ""
    room_data: bytes = b""
    ext: bytes = b""


LiveMessage = (
    ChatMessage
    | GiftMessage
    | GiftProgressMessage
    | LikeMessage
    | EnterMessage
    | FollowMessage
    | OnlineMessage
    | FansclubMessage
    | StarGuardMessage
    | EmojiChatMessage
    | RoomStatsMessage
    | RoomRankMessage
    | ControlMessage
    | RoomEnterStatusMessage
    | ChatLikeMessage
    | GiftSortMessage
    | InRoomBannerMessage
    | InteractEffectMessage
    | RanklistHourEntranceMessage
    | RoomCommentTopicMessage
    | RoomMessage
)
