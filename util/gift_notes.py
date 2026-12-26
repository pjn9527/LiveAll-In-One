"""弹幕便签的本场数据。只关联有标识的观众，不保存到磁盘。"""
from collections import OrderedDict
from dataclasses import dataclass, field
from time import monotonic, strftime

from util.models import ChatMessage, EmojiChatMessage, GiftMessage, GiftProgressMessage, LikeMessage, OnlineMessage
from util.viewer_identity import masked, valid_id

_UNGROUPED_SECONDS = 8
RANK_TTL = 30  # 超时只撤下可见标记，不据此判定离场。


@dataclass(frozen=True)
class Line:
    clock: str
    text: str
    count: int = 0  # 非零为送礼记录
    value: int | None = None
    estimated: bool = False
    provisional: bool = False
    gift_id: int = 0
    msg_id: str = field(default="", repr=False, compare=False)

    def gift_label(self):
        price = "价格未知" if self.value is None else f"{self.value:,} 钻"
        state = "暂记 · " if self.provisional else ""
        return f"{state}{self.text} × {self.count}  ·  {price}" + ("（参考价）" if self.estimated else "")


@dataclass(eq=False)
class Note:
    name: str
    color: int
    history: list[Line] = field(default_factory=list)
    chats: list[Line] = field(default_factory=list)
    gifts: dict[str, int] = field(default_factory=dict)
    diamonds: int | None = None
    incomplete: bool = False
    estimate: bool = False
    latest: int = 0
    remark: str = ""
    unidentified: bool = False
    provisional_count: int = 0
    provisional_value: int = 0
    provisional_missing: int = 0
    revisions: int = 0
    last_activity: float | None = None
    last_action: str = ""

    def touch(self, action, now):
        self.last_action = action
        self.last_activity = monotonic() if now is None else now

    def activity_text(self, now):
        if self.last_activity is None:
            return "暂无互动记录"
        seconds = max(0, int(now - self.last_activity))
        if seconds < 5:
            age = "刚刚"
        elif seconds < 60:
            age = f"{seconds} 秒前"
        elif seconds < 3600:
            age = f"{seconds // 60} 分钟前"
        else:
            age = f"{seconds // 3600} 小时前"
        return f"最后互动 {age}"

    @property
    def display_value(self):
        if self.diamonds is None and self.provisional_count == self.provisional_missing:
            return None
        return (self.diamonds or 0) + self.provisional_value

    @property
    def amount(self):
        value = self.display_value
        if value is None:
            return "暂记 · 缺价" if self.provisional_count else "价格未知"
        lower = self.incomplete or self.provisional_missing
        prefix = "≥ " if lower else "约 " if self.estimate and not self.provisional_count else ""
        return ("暂计 " if self.provisional_count else "") + f"{prefix}{value:,} 钻"

    def _provisional(self, line, sign):
        self.provisional_count += sign * line.count
        self.provisional_value += sign * (line.value or 0)
        if line.value is None:
            self.provisional_missing += sign * line.count

    def put_gift(self, line, index=None):
        """只在原位替换暂记项。结算钻数、暂记钻数分开维护。"""
        if index is None:
            index = len(self.history)
            self.history.append(line)
        else:
            old = self.history[index]
            assert old.provisional
            self._provisional(old, -1)
            self.gifts[old.text] -= old.count
            if not self.gifts[old.text] and line.text != old.text:
                del self.gifts[old.text]
            self.history[index] = line
            self.revisions += 1
        self.gifts[line.text] = self.gifts.get(line.text, 0) + line.count
        if line.provisional:
            self._provisional(line, 1)
        elif line.value is None:
            self.incomplete = True
        else:
            self.diamonds = (self.diamonds or 0) + line.value
            self.estimate |= line.estimated
        return index

    def add(self, line, seq):
        if line.count:
            return self.put_gift(line)
        self.history.append(line)
        self.chats.append(line)
        self.latest = seq

    def matches(self, query):
        return (not query or any(query in s.casefold() for s in (self.name, self.remark, *self.gifts))
                or any(query in line.text.casefold() for line in reversed(self.chats)))


@dataclass(eq=False)
class Guest:
    """只存在于队列的称呼，不参与送礼观众的身份关联。"""
    name: str
    color: int = 2


@dataclass(eq=False)
class Performance:
    viewer: Note | Guest
    title: str
    position: int = 0
    manual: bool = False


class ShowQueue:
    """每次排队都是独立的一次表演，与礼物排行、自动点播核对分开。"""
    def __init__(self):
        self.pending = []
        self.done = []

    def add(self, note, text, index=None, *, manual=False):
        entry = Performance(note, text.strip() or "节目待定", manual=manual)
        self.pending.insert(len(self.pending) if index is None else max(0, index), entry)
        return entry

    def move(self, entry, index):
        self.pending.remove(entry)
        self.pending.insert(max(0, index), entry)

    def finish(self, entry):
        entry.position = self.pending.index(entry)
        self.pending.remove(entry)
        self.done.insert(0, entry)

    def restore(self, entry):
        self.done.remove(entry)
        self.pending.insert(entry.position, entry)


@dataclass(frozen=True, slots=True)
class Receipt:
    """本条消息实际走过的处理分支，供本地诊断使用。"""
    action: str
    note: Note | None = None
    recovered: int = 0
    evicted: bool = False
    gift_index: int = -1


class GiftNotes:
    def __init__(self):
        self.notes = {}
        self.queue = ShowQueue()
        self.pending = OrderedDict()
        self.seen = {}
        self._name_owners = {}
        self.sequence = 0
        self._streaks = {}
        self.clear_ranks()

    def clear_ranks(self):
        self.rank_at = None
        self.board = OnlineMessage()

    def visible_on_board(self, now):
        """仅匹配最新一批在线榜 ID。榜单可以比观众首次送礼更早到。"""
        if self.rank_at is None or not 0 <= now - self.rank_at < RANK_TTL:
            return {}
        return {self.notes[uid]: self.board.positions.get(uid) for uid in self.board.ranked_ids if uid in self.notes}

    def receive(self, msg, clock=None):
        """兼容示例与只关心可见变化的调用者。"""
        receipt = self.apply(msg, clock)
        return receipt.note if receipt else None

    def reply_target(self, note):
        """仅在手动点击时按本场对象查找，永远不用排序序号或显示昵称充当账号。"""
        uid = next((k for k, n in self.notes.items() if n is note and isinstance(k, str)), "")
        if not uid:
            raise ValueError("无法核对观众标识，请在网页选人")
        name = note.name.strip()
        if masked(name) or masked(name.split(" · ")[0]):
            raise ValueError("昵称被遮挡，请在网页选人")
        # 网页有时只展示昵称和原话。尚未送礼的同名观众也要算在内。
        duplicate = self._name_owners.get(name, uid) != uid or any(
            n is not note and n.name.strip() == name for n in self.notes.values())
        ids = [line.msg_id for line in note.history[-32:] if line.msg_id]
        return uid, name, ids, duplicate

    def _seen(self, key):
        if key in self.seen:
            return True
        self.seen[key] = None
        if len(self.seen) > 10000:
            del self.seen[next(iter(self.seen))]
        return False

    def apply(self, msg, clock=None, *, now=None):
        """每条消息只处理一次。送礼前暂存最近 5,000 条可关联弹幕。"""
        sender = msg.gift if isinstance(msg, GiftProgressMessage) else msg
        if isinstance(sender, (GiftMessage, ChatMessage)):
            name = (sender.user or "").strip()
            if not masked(name):
                owner = valid_id(sender.user_id)
                if self._name_owners.setdefault(name, owner) != owner:
                    self._name_owners[name] = ""
        if isinstance(msg, OnlineMessage):
            self.rank_at = monotonic() if now is None else now
            self.board = msg
            return
        if isinstance(msg, (LikeMessage, EmojiChatMessage)):
            # 只更新已有便签，不建卡、不添加聊天行、不改变发言排序。
            note = self.notes.get(valid_id(msg.user_id))
            if note and isinstance(msg, LikeMessage) and msg.count > 0:
                note.touch("点赞", now)
            elif note and isinstance(msg, EmojiChatMessage) and (msg.emoji_id or msg.default_content):
                note.touch("表情弹幕", now)
            return
        if isinstance(msg, GiftProgressMessage):
            return self._gift(msg.gift, True, clock, now)
        if isinstance(msg, GiftMessage):
            return self._gift(msg, msg.repeat_end == 0, clock, now)
        if not isinstance(msg, ChatMessage):
            return
        if not msg.content.strip():
            return Receipt("空弹幕")
        uid = valid_id(msg.user_id)
        if not uid:
            return Receipt("无标识跳过")
        if msg.msg_id and msg.msg_id != "0" and self._seen(("chat", msg.msg_id)):
            return Receipt("重复跳过")
        self.sequence += 1
        line = Line(clock or strftime("%H:%M:%S"), msg.content, msg_id=valid_id(msg.msg_id))
        if uid not in self.notes:
            self.pending[self.sequence] = (uid, line)
            evicted = len(self.pending) > 5000
            if evicted:
                self.pending.popitem(last=False)
            return Receipt("暂存弹幕", evicted=evicted)
        note = self.notes[uid]
        note.name = msg.user or note.name
        note.add(line, self.sequence)
        note.touch("弹幕", now)
        return Receipt("追加弹幕", note)

    def _gift(self, msg, provisional, clock, now):
        if msg.count <= 0:
            return Receipt("数量异常")
        uid = valid_id(msg.user_id)
        group = valid_id(msg.group_id)
        mid = valid_id(msg.msg_id)
        gift = msg.gift_id or msg.display_name
        # 没有用户标识时，只有相同组号或同一消息号可以配对，绝不按昵称合并。
        owner = (uid, gift)
        series = group if uid or group else ("message", mid) if mid else None
        if mid:
            final_key = ("final", mid)
            if final_key in self.seen or self._seen(("step", mid, msg.count) if provisional else final_key):
                return Receipt("重复跳过")
        if group and ("closed", owner, group) in self.seen:
            return Receipt("重复跳过")
        now = monotonic() if now is None else now
        streaks = self._streaks.get(owner, {})
        match = series
        # 偶有一端缺组号，仅当同人同礼物只有一个候选时才尝试配对。
        if uid and series not in streaks and len(streaks) == 1:
            candidate = next(iter(streaks))
            if not candidate or (not group and not provisional):
                match = candidate
        active = streaks.get(match)
        if active and uid and (not group or not match):
            last, prior_note, prior_index, prior_mid = active
            reset = provisional and msg.count == 1 and prior_note.history[prior_index].count > 1
            if (not mid or mid != prior_mid) and (now - last > _UNGROUPED_SECONDS or reset):
                active = None
        if active:
            del streaks[match]
        if not provisional:
            final_group = group or (match if active and uid else "")
            if final_group:
                self._seen(("closed", owner, final_group))
            if not streaks:
                self._streaks.pop(owner, None)

        self.sequence += 1
        recovered = 0
        index = None
        if active:
            _, note, index, _ = active
        elif uid in self.notes:
            note = self.notes[uid]
        else:
            note = self.notes[uid or self.sequence] = Note(msg.user or "***", len(self.notes), unidentified=not uid)
            if uid:
                for seq in [i for i, (user, _) in self.pending.items() if user == uid]:
                    note.add(self.pending.pop(seq)[1], seq)
                    recovered += 1
        note.name = msg.user or note.name
        price = msg.unit_diamonds
        estimated = price is not None and msg.reported_unit_diamonds is None
        count = msg.count
        name = msg.display_name
        if active:
            old = note.history[index]
            clock = old.clock
            if provisional:
                count = max(count, old.count)
            if not msg.gift:
                name = old.text
            if msg.reported_unit_diamonds is None and old.value is not None and (not old.estimated or price is None):
                price, estimated = old.value // old.count, old.estimated
        line = Line(clock or strftime("%H:%M:%S"), name, count, price * count if price is not None else None,
                    estimated, provisional, msg.gift_id, mid or (old.msg_id if active else ""))
        # 仅结算或重复推送相同数量不会把最后互动时间推迟。
        if index is None or count > note.history[index].count:
            note.touch("送礼", now)
        index = note.put_gift(line, index)
        if provisional:
            if series is not None:
                self._streaks.setdefault(owner, {})[series] = (now, note, index, mid)
            return Receipt("连击过程", note, recovered, gift_index=index)
        first = len(note.history) - len(note.chats) == 1
        action = "无标识单列" if not uid else "首次送礼" if first else "累计礼物"
        return Receipt(action, note, recovered, gift_index=index)

    def ranked(self, sort):
        def order(note):
            if sort == 2:
                return -note.latest
            if sort == 3:
                return -len(note.chats)
            return (note.display_value is None, (note.display_value or 0) * (1 if sort else -1))
        return sorted(self.notes.values(), key=order)


def sample_notes(now=None):
    """虚构的一场才艺直播。示例也走真实的便签聚合和排序逻辑。"""
    book = GiftNotes()
    messages = []

    def viewer(uid, name, rows):
        for time, item in rows:
            if isinstance(item, str):
                msg = ChatMessage(name, uid, item)
            else:
                gift, count, price = item
                msg = GiftMessage(name, uid, gift, count=count, repeat_end=1, reported_unit_diamonds=price)
            messages.append(("20:" + time, msg))

    viewer("demo1", "橘子汽水", [
        ("00:12", "晚上好，今天来早啦"), ("00:28", "笔架换成木头的了？"),
        ("00:41", "看到新纸了"), ("00:55", "这个颜色真好看"),
        ("01:05", "昨天那幅已经装框了"), ("01:14", "挂在书桌旁边正好"),
        ("01:31", "今天也想留个纪念"), ("01:53", "等下我找一张参考图"),
        ("02:15", "今天也可以点毛笔字吗？"), ("03:04", "想给妹妹写一张毕业礼物"),
        ("04:20", ("跑车", 1, 1200)), ("04:33", "写「前程似锦」四个字吧"),
        ("04:36", ("小心心", 66, 1)), ("04:45", ("鲜花", 10, 10)),
        ("05:02", "落款写小雨，雨水的雨"), ("07:03", ("玫瑰", 99, 1)),
        ("05:23", ("可爱花束", 1, 199)), ("06:08", ("喝杯咖啡", 2, 99)),
        ("06:30", ("棒棒糖", 8, 9)), ("06:52", ("小心心", 22, 1)),
        ("07:13", "等等，改成「一路生花」"),
        ("08:24", "竖着写可以吗？"), ("09:32", "对，落款还是小雨"),
        ("12:10", "太好看了，已经截图啦！"),
    ])
    viewer("demo2", "山野来信", [
        ("03:20", "来听歌啦"), ("05:02", ("热气球", 2, 520)), ("06:15", "想点一首《晴天》"),
        ("07:36", "吉他版的，慢一点点"), ("11:20", "我还在，排到我叫一下呀"),
        ("15:19", "这首也好好听"),
    ])
    viewer("demo3", "月亮不打烊", [
        ("04:35", "刚刚那段舞叫什么呀"), ("05:48", ("万象烟花", 1, 688)),
        ("06:25", "想再看一次扇子舞！"), ("09:08", ("小心心", 20, 1)),
        ("13:41", "白色扇子那一段"),
    ])
    viewer("demo4", "小满", [
        ("02:25", "晚上好！"), ("04:51", "今天的背景很漂亮"),
        ("06:08", ("可爱花束", 2, 199)), ("08:32", "能写个「平安喜乐」吗"),
        ("09:40", "就用红纸吧"), ("12:12", "不用落款啦，谢谢"),
        ("16:25", "可以拿近一点让我截图吗"),
    ])
    viewer("demo5", "*** · A01", [
        ("06:22", ("喝杯咖啡", 1, 99)), ("08:17", "上一首歌叫什么名字？"),
        ("10:04", "找到了，谢谢大家"), ("12:48", ("喝杯咖啡", 1, 99)),
        ("14:22", "下一首可以唱《稻香》吗"),
    ])
    viewer("demo6", "小满", [("15:05", ("玫瑰", 52, 1))])
    # 示例固定在 20:16:57，和真实看播的时钟、榜单分离。
    now = monotonic() if now is None else now
    for clock, message in sorted(messages, key=lambda item: item[0]):
        age = (16 - int(clock[3:5])) * 60 + 57 - int(clock[6:])
        book.apply(message, clock, now=now-age)
    book.apply(OnlineMessage.from_rows(68, 200, [("demo2", 1, 1), ("demo4", 2, 2), ("demo1", 3, 3)]), now=now)
    book.queue.finish(book.queue.add(book.notes["demo1"], "题字「一路生花」· 落款小雨"))
    book.queue.add(book.notes["demo2"], "《晴天》· 吉他版")
    book.queue.add(book.notes["demo3"], "扇子舞 · 白扇")
    book.queue.add(book.notes["demo5"], "《稻香》")
    return book
