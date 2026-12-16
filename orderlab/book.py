"""逐次保存预测和核对事件。复盘、统计和导出共用同一组有效记录。"""
import csv
import json
from datetime import datetime
from pathlib import Path
from uuid import uuid4


def time_label(ts: float, date=False) -> str:
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S" if date else "%H:%M:%S")


class Book:
    def __init__(self, root: Path | None, room: str, now: float, demo=False):
        stamp = datetime.fromtimestamp(now).strftime("%Y%m%d_%H%M%S")
        label = "demo" if demo else (room if room.isascii() and room.isdigit() else "room")
        self.path = root / f"{stamp}_{label}_{uuid4().hex[:6]}.jsonl" if root else None
        self.error = ""
        self.pending = []
        self.results = []
        self.write("session", now, room=room, demo=demo, version=1)

    def write(self, kind, at, **fields):
        event = dict(kind=kind, at=at, **fields)
        encoded = json.dumps(event, ensure_ascii=False)
        if kind == "review":
            self.results.append(json.loads(encoded))  # 与从磁盘读回的候选列表保持一致
        elif kind == "undo" and self.results:
            self.results.pop()
        if self.path:
            self.pending.append(encoded + "\n")
            self.flush()

    def flush(self):
        if not self.pending:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as out:
                out.writelines(self.pending)
            self.pending.clear()
            self.error = ""
        except OSError as exc:
            self.error = f"未能写入本地记录 · {exc.strerror or exc}"


def read_book(path):
    rows, versions = [], []
    with path.open(encoding="utf-8") as src:
        for line in src:
            try:
                event = json.loads(line)
            except ValueError:
                continue  # 意外关机可能留下半行
            if not isinstance(event, dict):
                continue
            kind = event.get("kind")
            if kind == "review":
                rows.append(event)
            elif kind == "undo" and rows:
                rows.pop()
            elif kind in ("predict", "lock", "unlock", "rule"):
                versions.append(event)
    return rows, versions


def summary(rows):
    def label(key):
        known = [r[key] for r in rows if r[key] in ("对", "错")
                 and not (key == "content" and r["target"].get("manual"))]
        return f"{known.count('对')}/{len(known)}" if known else "—"
    missed = sum(r["result"] == "漏单" for r in rows)
    extra = sum(r["result"] == "非点播" for r in rows)
    return f"顺序 {label('order')}    内容 {label('content')}    漏单 {missed}    误报 {extra}"


COLUMNS = ("核对时间", "结果", "顺序", "内容", "预测首位", "首位内容", "实际轮到", "该单预测",
           "实际内容", "礼物", "预测时间", "锁定时间", "备注", "命中规则", "手动安排", "本次/总次数")


def review_values(row):
    head, target = row["head"], row["target"]
    def identity(p):
        return f"#{p['no']} {p['name']}" if p else ""
    def stamp(ts):
        return time_label(ts, True) if ts else ""
    return (stamp(row["at"]), row["result"], row["order"], row["content"], identity(head),
            head.get("text", ""), identity(target) if target else row["actual_name"],
            target.get("text", ""), row["actual_text"], target.get("gift", ""),
            stamp(target.get("predicted")), stamp(row.get("locked")), row["note"],
            target.get("matched", ""), "是" if target.get("manual") else "",
            f"第 {target.get('index', 1)} / {target.get('total', 1)} 次" if target else "")


def export_csv(path, rows):
    def safe(value):
        # 观众原话作为纯文本写入 Excel，避免被当成公式。
        return "'" + value if value.lstrip().startswith(("=", "+", "-", "@")) else value
    with Path(path).open("w", encoding="utf-8-sig", newline="") as out:
        writer = csv.writer(out)
        writer.writerow(COLUMNS)
        for row in rows:
            writer.writerow([safe(v) for v in review_values(row)])
