"""与窗口和接收线路无关的单房间判断、锁定和事后核对。"""
from collections import OrderedDict, deque
from dataclasses import asdict, dataclass, field, replace
from typing import Optional

from util.models import ChatMessage, GiftMessage
from .book import Book
from .rules import FIXED, MIXED, FREE, Rule, RuleSet
from .words import Guess, suggest


@dataclass
class Combo:
    last: float
    rules: RuleSet
    ticket: Optional[int] = None
    count: int = 0


@dataclass(frozen=True)
class Forecast:
    no: int
    name: str
    gift: str
    received: float
    predicted: float
    text: str
    reason: str
    pending: bool
    mode: str = FREE
    program: str = ""
    matched: str = ""
    choices: tuple[str, ...] = ()
    manual: bool = False
    index: int = 1
    total: int = 1

    @property
    def needs_choice(self):
        return len(self.choices) > 1 and not self.manual

    @property
    def remaining(self):
        return 0 if self.needs_choice else self.total - self.index + 1

    @property
    def display(self):
        value = self.text or (f"{self.program} · 待补充" if self.mode == MIXED else "待补充")
        if self.total > 1:
            return f"{value}  {self.index}/{self.total}"
        if self.needs_choice:
            return f"{value} · 待选"
        return value


@dataclass(frozen=True)
class Line:
    at: float
    uid: str
    text: str
    echoed: bool


@dataclass
class Ticket:
    uid: str
    view: Forecast
    rule: Rule
    options: tuple[tuple[Rule, int], ...]
    guess: Guess = field(default_factory=Guess)
    lines: list = field(default_factory=list)
    weak_before_gift: bool = False


@dataclass(frozen=True)
class Round:
    at: float
    rows: tuple[Forecast, ...]
    locked: float = 0


class Engine:
    def __init__(self, book: Book, rule=RuleSet()):
        self.book = book
        self.rule = rule
        self.queue: dict[int, Ticket] = {}
        self.locked: Optional[Round] = None
        self.counter = self.chats = self.gifts = self.duplicates = 0
        self.last_at = 0
        self.recent = deque(maxlen=1200)
        self.echoes = deque(maxlen=400)
        self.combos: dict[tuple, Combo] = {}
        self.seen = OrderedDict()
        self.undo_stack = []

    @property
    def rule(self):
        return self._rule

    @rule.setter
    def rule(self, value):
        self._rule = RuleSet((value,)) if isinstance(value, Rule) else value

    def set_rule(self, rule, at):
        self.rule = rule
        self.book.write("rule", at, value=" / ".join(r.label() for r in self.rule.rules))

    def _duplicate(self, number, msg):
        if not number or number == "0":
            return False
        key = (msg.type, number)
        stage = (msg.repeat_end == 1, msg.count) if isinstance(msg, GiftMessage) else (True, 0)
        previous = self.seen.get(key)
        if previous and (previous[0] or stage <= previous):
            self.duplicates += 1
            return True
        self.seen[key] = stage
        if len(self.seen) > 12000:
            self.seen.popitem(last=False)
        return False

    def feed(self, number, msg, at):
        if not isinstance(msg, (ChatMessage, GiftMessage)) or self._duplicate(number, msg):
            return
        self.last_at = at
        uid = str(msg.user_id or "").strip()
        if uid in ("0", "-1"):
            uid = ""
        while self.recent and at - self.recent[0].at > 90:
            self.recent.popleft()
        if isinstance(msg, GiftMessage):
            self._gift(uid, msg, at)
        else:
            self.chats += 1
            if uid:
                self._chat(uid, msg.content, at)

    def _chat(self, uid, text, at):
        text = text.strip()
        if not text:
            return
        others = set()
        for line in reversed(self.echoes):
            if at - line.at > 12:
                break
            if line.text == text and uid != line.uid:
                others.add(line.uid)
        line = Line(at, uid, text, len(others) >= 2)
        self.echoes.append(line)
        waiting = [t for t in self.queue.values() if t.uid == uid and t.rule.mode != FIXED]
        if not waiting:
            self.recent.append(line)
        # 同一人多单时不把一句留言当作多个点播，保留原话供核实。
        for ticket in waiting:
            self._attach(ticket, line, at, ambiguous=len(waiting) > 1)

    def _attach(self, ticket, line, at, ambiguous=False):
        ticket.lines.append(line)
        if len(ticket.lines) > 32:
            del ticket.lines[0]
        guess = ticket.guess
        if ambiguous:
            guess = replace(guess, reason="同一人多单，待核实")
        else:
            proposed = suggest(line.text, guess, echoed=line.echoed)
            # 礼前只有普通短句时，取最近一条，礼后第一条候选也可替换它。
            if ticket.weak_before_gift and proposed == guess:
                candidate = suggest(line.text, Guess(), echoed=line.echoed)
                if candidate.strength == 1:
                    proposed = candidate
            if proposed != guess:
                ticket.weak_before_gift = proposed.strength == 1 and line.at < ticket.view.received
                guess = proposed
        if guess != ticket.guess:
            ticket.guess = guess
            self._predict(ticket, at)

    def _predict(self, ticket, at):
        rule, guess = ticket.rule, ticket.guess
        reason = guess.reason
        if rule.mode == FIXED:
            reason = "固定点播 · 礼物指定节目"
        elif rule.mode == MIXED:
            reason = "混合点播 · " + reason
        if ticket.view.manual:
            reason = "手动安排 · " + (rule.program if rule.mode == FIXED else guess.reason)
        ticket.view = replace(ticket.view, predicted=at, text=rule.prediction(guess.text),
                              mode=rule.mode, program=rule.program, matched=rule.label(), reason=reason)
        self._record(ticket, at)

    def _use_recent(self, ticket, at):
        if not ticket.uid or ticket.rule.mode == FIXED:
            return
        for line in self.recent:
            if line.uid == ticket.uid:
                self._attach(ticket, line, at)
        self._forget(ticket.uid)

    def _record(self, ticket, at):
        self.book.write("predict", at, **asdict(ticket.view))

    def _gift(self, uid, msg, at):
        # 仅合并尚未结束的同人同礼物连击。两个独立的结束包要保留两单。
        self.combos = {k: v for k, v in self.combos.items() if at - v.last <= 15}
        key = (uid, msg.gift_id or msg.gift)
        pending = msg.repeat_end == 0
        if pending and not uid:
            return
        combo = self.combos.get(key)
        if combo is None:
            self.gifts += 1
            combo = Combo(at, self.rule)
        combo.last = at
        if pending:
            self.combos[key] = combo
        else:
            self.combos.pop(key, None)
        # 数量递增只增加候选，绝不自动把已占位的节目改成别的节目。
        combo.count = max(combo.count, msg.count)
        options = combo.rules.matches(msg) if msg.count == combo.count else ()
        title = f"{msg.display_name} × {combo.count}"
        if combo.ticket is not None:
            ticket = self.queue.get(combo.ticket)
            if ticket is None:
                return  # 已核对的单子不能因迟到的结束包再次入队
            ticket.view = replace(ticket.view, gift=title, pending=pending)
            if options:
                self._set_options(ticket, options)
            self._record(ticket, at)
            return
        if not options:
            return
        self.counter += 1
        combo.ticket = self.counter
        guess = Guess() if uid else Guess("", "没有用户 ID，待核实")
        ticket = Ticket(uid, Forecast(self.counter, msg.user, title, at, at, "", "", pending),
                        options[0][0], options, guess)
        self.queue[ticket.view.no] = ticket
        self._set_options(ticket, options)
        self._predict(ticket, at)
        self._use_recent(ticket, at)

    def _set_options(self, ticket, options):
        # 相同节目有多个门槛时取可点的最大次数，不能把各个门槛相加。
        programs = {}
        for rule, capacity in options:
            key = rule.mode, rule.program
            if key not in programs or programs[key][1] < capacity:
                programs[key] = (rule, capacity)
        options = tuple(programs.values())
        ticket.options = options
        choices = ()
        if len(options) > 1 or options[0][1] > 1:
            choices = tuple(f"{r.label()}（最多 {n} 次）" for r, n in options)
        total = ticket.view.total
        if not ticket.view.manual:
            total = options[0][1] if len(options) == 1 else 1
        ticket.view = replace(ticket.view, choices=choices, total=total)

    def arrange(self, no, rule, times, at):
        """只按用户明确选择更改节目和次数，不移动队列位置。"""
        ticket = self.queue[no]
        if self.locked or ticket.view.index > 1:
            raise ValueError("本轮已锁定或已核对部分次数，不能再改变安排")
        if not 1 <= times <= dict(ticket.options).get(rule, 0):
            raise ValueError("本组礼物不满足所选节目或次数")
        was_fixed = ticket.rule.mode == FIXED
        ticket.rule = rule
        ticket.view = replace(ticket.view, manual=True, total=times)
        self._predict(ticket, at)
        if was_fixed:
            self._use_recent(ticket, at)

    def _forget(self, uid):
        self.recent = deque((line for line in self.recent if line.uid != uid), maxlen=1200)

    def snapshot(self, at):
        if self.locked:
            return self.locked
        return Round(at, tuple(t.view for t in self.queue.values()))

    def toggle_lock(self, at, displayed=None):
        if self.locked:
            self.locked = None
            self.book.write("unlock", at)
        elif self.queue:
            self.locked = replace(displayed or self.snapshot(at), locked=at)
            self.book.write("lock", at, rows=[asdict(p) for p in self.locked.rows])

    def review(self, snapshot, no, at, *, result="核对", order="对", content="对",
               actual_name="", actual_text="", note=""):
        head = snapshot.rows[0] if snapshot.rows else None
        target = next((p for p in snapshot.rows if p.no == no), None)
        if result == "漏单":
            no, target = None, None
        elif not target or no not in self.queue:
            raise ValueError("当前项目已不在队列中")
        elif result != "非点播":
            current = self.queue[no].view
            if target.index != current.index:
                raise ValueError("该次表演已核对，请查看最新进度")
            if current.pending and any(c.ticket == no and at - c.last <= 15 for c in self.combos.values()):
                raise ValueError("观众还在连击，请等本组数量确定后再核对")
            if current.needs_choice or target.needs_choice:
                raise ValueError("同组礼物可点不同节目，请先在「连击安排」中选定节目和次数")
        if result != "核对":
            order = content = "—"
        elif content == "对" and not target.text:
            raise ValueError("没有内容预测时不能判为正确")
        elif target != head and order == "对":
            raise ValueError("实际轮到的不是首位，无法标为顺序正确")
        removed = self.queue.get(no)
        if removed:
            if removed.view.index < removed.view.total and result != "非点播":
                view = replace(removed.view, index=removed.view.index + 1)
                self.queue[no] = replace(removed, view=view, lines=list(removed.lines))
            else:
                del self.queue[no]
                if removed.rule.mode != FIXED:
                    self._forget(removed.uid)
        self.undo_stack.append((removed, self.locked))
        self.locked = None
        self.book.write("review", at, head=asdict(head) if head else {}, target=asdict(target) if target else {},
                        captured=snapshot.at, locked=snapshot.locked, result=result, order=order, content=content,
                        actual_name=actual_name, actual_text=actual_text, note=note)

    def undo(self, at):
        if not self.undo_stack:
            return
        ticket, self.locked = self.undo_stack.pop()
        if ticket:
            self.queue[ticket.view.no] = ticket
            self.queue = dict(sorted(self.queue.items()))
        self.book.write("undo", at)
