"""本机便签诊断。对实际处理结果做计数，写盘只用本段内的代号。"""
import json
import re
from collections import Counter
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from util.models import ChatMessage, GiftProgressMessage
from util.viewer_identity import masked, valid_id


def _time():
    return datetime.now().isoformat(timespec="milliseconds", sep=" ")


def _alias(name):
    # RoomNames 对匿名用户追加了本场编号，先还原遮蔽标志，不保存显示名。
    base = re.sub(r" · (?:A\d+|无标识)$", "", name or "")
    return "" if masked(base) else name


class NoteAudit:
    """一个打开的便签窗口、一个房间、一段连续观察。"""

    def __init__(self, directory: Path, room: str):
        self.directory = directory
        self.started = _time()
        self.room = room if room.isascii() and room.isdigit() else "未提供数字房间号"
        stem = datetime.now().strftime("%Y%m%d_%H%M%S_%f_") + uuid4().hex[:8]
        self.summary = directory / (stem + ".txt")
        self.details = directory / (stem + ".jsonl")
        self.counts = Counter()
        self._users = {}
        self._aliases = {}
        self._first_user = {}
        self._collisions = set()
        self._masked_users = set()
        self._cards = {}
        self._owners = {}
        self._combos = {}
        self._last_rank_at = None
        self._rank_gap = 0.0
        self._marks = []
        self._buffer = []
        self.error = ""
        self.stopped = ""
        self._append("开始")

    def _append(self, event, **fields):
        self.counts["记录"] += 1
        if len(self._buffer) >= 8192:
            # 磁盘不可用时不让等待写入的明细无限占用内存，摘要继续计数。
            self.counts["未写明细"] += 1
            return
        self._buffer.append({"序": self.counts["记录"], "时间": _time(), "事件": event, **fields})

    def mark(self):
        self._append("手动标记")
        self._marks.append(f"{_time()}  第 {self.counts['记录']} 条")

    def record_reply(self, result):
        # 仅保留本机操作结果分类，不写观众、回复正文、页面内容。
        if result.startswith("网页已选中"):
            key = "核实提及"
        elif result.startswith("已打开资料卡"):
            key = "手动点提及"
            self.counts["身份待核对" if "身份待核对" in result else "无提及按钮"] += 1
        elif result.startswith("网页已有草稿"):
            key = "保留原稿"
        elif result.startswith("近期公屏未找到"):
            key = "未找到公屏记录"
        else:
            key = "待检查"
        self.counts[key] += 1

    def record_ranks(self, size, matched, now):
        """只统计榜单推送间隔和匹配人数，不记录榜上观众或互动明细。"""
        if self.stopped:
            return
        if self._last_rank_at is not None:
            self._rank_gap = max(self._rank_gap, now-self._last_rank_at)
        self._last_rank_at = now
        self.counts["榜单次数"] += 1
        self.counts["有榜单标识"] += int(size > 0)
        self.counts["榜单最多"] = max(size, self.counts["榜单最多"])
        self.counts["匹配最多"] = max(matched, self.counts["匹配最多"])

    def record(self, message, receipt):
        if self.stopped:
            return
        source = message.gift if isinstance(message, GiftProgressMessage) else message
        chat = isinstance(source, ChatMessage)
        kind = "弹幕" if chat else "礼物"
        action, note = receipt.action, receipt.note
        totals = self.counts
        totals[action] += 1
        if chat:
            totals["收到弹幕"] += 1
        uid = valid_id(source.user_id)
        user = self._users.setdefault(uid, len(self._users)+1) if uid else None
        name = _alias(source.user)
        alias = self._aliases.setdefault(name, len(self._aliases)+1) if name else None
        data = {"类型": kind, "观众": user, "昵称编号": alias, "匿名": not name,
                "有消息号": bool(source.msg_id and source.msg_id != "0")}
        # “匿名”沿用旧日志的显示口径。区分收到的字段和本机显示，不能用星号推断房间设置。
        origin = "缺失" if not uid else "备用标识" if uid.startswith("local:") else "用户ID"
        data["标识来源"] = origin
        totals[origin] += 1
        fields = source.viewer_fields
        if fields is not None:
            nickname = "缺失" if not fields.has_nickname else "已遮挡" if fields.masked_nickname else "未遮挡"
            state = fields.mystery_state if fields.mystery_state in (0, 1, 2) else "其他"
            data.update(原昵称状态=nickname, 有可用抖音号=fields.has_display_id,
                        匿名标志=fields.anonymous, mystery_man=state)
            totals["字段诊断"] += 1
            totals["原昵称" + nickname] += 1
            totals["有抖音号"] += int(fields.has_display_id)
            totals["匿名标志"] += int(fields.anonymous)
            totals[f"状态{state}"] += 1
            if nickname == "未遮挡" and not name:
                totals["本机遮挡"] += 1
        if not name:
            totals["匿名消息"] += 1
            if user:
                self._masked_users.add(user)
        elif user:
            first = self._first_user.setdefault(alias, user)
            if first != user and alias not in self._collisions:
                self._collisions.add(alias)
                data["同名另一观众"] = first
        if not data["有消息号"]:
            totals["无消息号"] += 1
        if action == "重复跳过":
            totals["重复" + kind] += 1
        if receipt.evicted:
            data["淘汰最早弹幕"] = True
            totals["淘汰"] += 1
        if note:
            card = note.color + 1  # 顺序创建，排序和搜索不会改变编号。
            data.update(便签=card, 已关联弹幕=len(note.chats))
            if user:
                if self._owners.setdefault(card, user) != user:
                    totals["便签混用"] += 1
                    data["便签混用"] = True
                if self._cards.setdefault(user, card) != card:
                    totals["关联变化"] += 1
                    data["便签变化"] = True
            if receipt.recovered:
                totals["找回人数"] += 1
                totals["找回弹幕"] += receipt.recovered
                data["找回弹幕"] = receipt.recovered
        if not chat:
            self._gift(source, user, action, note, receipt.gift_index, data)
        self._append(action, **data)

    def _gift(self, gift, user, action, note, index, data):
        totals = self.counts
        data.update(礼物编号=gift.gift_id, 礼物=gift.display_name, 数量=gift.count, 结束标志=gift.repeat_end)
        if not note:
            return
        # 只写卡内序号，不记录平台的组号。结算可能更新更早的行。
        key = (note.color, index)
        amount = note.history[index]
        data.update(卡内序号=index+1, 有连击组号=bool(valid_id(gift.group_id)),
                    本笔钻数=amount.value, 使用参考价=amount.estimated, 便签累计钻数=note.diamonds,
                    暂记=amount.provisional, 显示件数=amount.count)
        if action == "连击过程":
            if not user:
                totals["无标识过程"] += 1
            self._combos[key] = amount.count
            return
        totals["计入笔数"] += 1
        totals["计入件数"] += gift.count
        totals["多件笔数"] += int(gift.count > 1)
        totals["缺价"] += int(amount.value is None)
        totals["参考价"] += int(amount.estimated)
        previous = self._combos.pop(key, None)
        if previous is not None:
            totals["过程后计入"] += 1
            data["此前过程最大件数"] = previous
            if previous > gift.count:
                totals["数量回落"] += 1
                data["数量回落"] = True

    def text(self):
        c = self.counts
        lines = [
            "LiveAIO  ·  弹幕便签实测",
            f"房间 {self.room}    开始 {self.started}    更新 {_time()}    {self.stopped or '记录中'}",
            "",
            f"同名    {len(self._collisions)} 组非匿名昵称对应多个观众标识",
            f"关联    同一标识换卡 {c['关联变化']} 次，不同标识共用便签 {c['便签混用']} 次",
            f"在线榜    收到 {c['榜单次数']} 次，其中 {c['有榜单标识']} 次有可用标识，单次最多 {c['榜单最多']} 个标识，最多匹配 {c['匹配最多']} 位送礼观众，最大间隔 {self._rank_gap:.1f} 秒",
            f"@ 回复草稿    网页选中观众 {c['核实提及']} 次，需手动点 @ {c['手动点提及']} 次，待检查 {c['待检查']} 次。助手不发送。",
            f"@ 未完成原因    已有草稿 {c['保留原稿']} 次，未找到近期记录 {c['未找到公屏记录']} 次，资料卡身份待核对 {c['身份待核对']} 次，未识别提及按钮 {c['无提及按钮']} 次",
            f"标识来源（按消息）    用户 ID {c['用户ID']} 条，备用标识 {c['备用标识']} 条，缺失 {c['缺失']} 条",
            f"原消息字段    共检查 {c['字段诊断']} 条，其中 {c['有抖音号']} 条带可用抖音号，匿名标志 {c['匿名标志']} 条",
            f"mystery_man    状态 0 共 {c['状态0']} 条，状态 1 共 {c['状态1']} 条，状态 2 共 {c['状态2']} 条，其他 {c['状态其他']} 条",
            f"原昵称    未遮挡 {c['原昵称未遮挡']} 条，已遮挡 {c['原昵称已遮挡']} 条，缺失 {c['原昵称缺失']} 条。原昵称未遮挡但本机遮挡 {c['本机遮挡']} 条",
            f"显示名被遮挡或缺失    {c['匿名消息']} 条消息，其中可区分 {len(self._masked_users)} 个本场标识",
            f"无标识    跳过 {c['无标识跳过']} 条弹幕，单列 {c['无标识单列']} 笔礼物",
            f"弹幕    收到 {c['收到弹幕']} 条，直接关联 {c['追加弹幕']} 条，暂存 {c['暂存弹幕']} 条，空白 {c['空弹幕']} 条",
            f"先聊后送    {c['找回人数']} 位观众送礼时共找回 {c['找回弹幕']} 条弹幕，暂存超限淘汰 {c['淘汰']} 条",
            f"已结算礼物    计入 {c['计入笔数']} 笔共 {c['计入件数']} 件，多件 {c['多件笔数']} 笔，数量异常 {c['数量异常']} 笔",
            f"暂记礼物    {len(self._combos)} 笔共 {sum(self._combos.values())} 件，已显示在便签里，未算入已结算件数",
            f"钻数    {c['参考价']} 笔采用参考价，{c['缺价']} 笔缺价",
            f"去重    忽略重复弹幕 {c['重复弹幕']} 条、重复礼物 {c['重复礼物']} 笔，{c['无消息号']} 条消息无消息号",
            f"连击    收到 {c['连击过程']} 条未结算消息，其中 {c['无标识过程']} 条无观众标识",
            f"需核对    过程后计入 {c['过程后计入']} 笔，数量回落 {c['数量回落']} 笔，暂未见后续计入 {len(self._combos)} 组",
            f"明细    {self.details.name}    缓冲区超限未写入 {c['未写明细']} 条",
            "",
            "只统计本机便签收到的消息。无组号时按同人同礼物短时间内的消息估算，暂记不等于平台结算。",
            "观众、昵称及便签分别用编号表示。无标识时不按昵称关联。",
        ]
        if self._marks:
            lines.extend(["", "手动标记", *self._marks])
        return "\n".join(lines) + "\n"

    def flush(self, stop=""):
        """定时批量追加。写入出错时保留缓冲并反馈到界面，便签继续工作。"""
        if stop and not self.stopped:
            self.stopped = stop
            self._append("结束", 原因=stop)
            self._users.clear()
            self._aliases.clear()
        if not self._buffer and not self.error:
            return
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
            if self._buffer:
                lines = "".join(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n"
                                for row in self._buffer)
                with self.details.open("a", encoding="utf-8", errors="replace") as out:
                    out.write(lines)
                self._buffer.clear()
            temp = self.summary.with_suffix(".tmp")
            temp.write_text(self.text(), encoding="utf-8-sig")
            temp.replace(self.summary)
            self.error = ""
        except OSError as exc:
            self.error = type(exc).__name__
