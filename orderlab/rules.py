"""一间直播间的一张节目单。匹配与界面中的试算使用同一套逻辑。"""
from dataclasses import dataclass

from gift.gift_info import get_gift_id

FREE = "free"
FIXED = "fixed"
MIXED = "mixed"
MODE_NAMES = {FIXED: "固定点播", FREE: "自由点播", MIXED: "混合点播"}
ALL_GIFTS = "全部礼物"


@dataclass(frozen=True)
class Rule:
    gifts: tuple[str, ...] = ()
    count: int = 1
    diamonds: int = 0
    mode: str = FREE
    program: str = ""

    def __post_init__(self):
        if self.mode not in MODE_NAMES:
            raise ValueError("请选择点播方式")
        if self.mode != FREE and not self.program.strip():
            raise ValueError("请填写节目名" if self.mode == FIXED else "请填写节目类别")
        if self.count < 1 or self.diamonds < 0:
            raise ValueError("礼物数量至少为 1，钻数不能为负")

    def label(self):
        parts = ["、".join(self.gifts) or ALL_GIFTS, f"≥ {self.count} 个"]
        if self.diamonds:
            parts.append(f"合计 ≥ {self.diamonds} 钻")
        parts.append(MODE_NAMES[self.mode])
        if self.program:
            parts.append(self.program)
        return " · ".join(parts)

    def prediction(self, detail):
        if self.mode == FIXED:
            return self.program
        if self.mode == MIXED and detail:
            return f"{self.program} · {detail}"
        return detail

    def capacity(self, gift):
        """按数量和总钻推算最多能点几次，仅作选择上限。"""
        units = self.count
        if self.diamonds:
            price = gift.unit_diamonds or 0
            if not price:
                return 0
            units = max(units, (self.diamonds + price - 1) // price)
        return gift.count // units


@dataclass(frozen=True)
class RuleSet:
    rules: tuple[Rule, ...] = (Rule(),)

    def __post_init__(self):
        if not self.rules:
            raise ValueError("请至少保留一条规则")
        seen = {}
        for i, rule in enumerate(self.rules, 1):
            for gift in rule.gifts or (ALL_GIFTS,):
                key = (gift, rule.count, rule.diamonds)
                if key in seen:
                    raise ValueError(f"第 {seen[key]} 行与第 {i} 行的「{gift}」门槛重复，请调整数量或钻数")
                seen[key] = i

    @classmethod
    def from_config(cls, value):
        # 老版本直接存单个条件，沿用原有门槛并按自由点播读取。
        rows = value.get("rules", [value])
        return cls(tuple(Rule(
            gifts=tuple(dict.fromkeys(str(g).strip() for g in r.get("gifts", ()) if str(g).strip())),
            count=int(r.get("count", 1)),
            diamonds=int(r.get("diamonds", 0)),
            mode=r.get("mode", FREE),
            program=r.get("program", "").strip(),
        ) for r in rows))

    def label(self):
        if len(self.rules) == 1:
            return self.rules[0].label()
        counts = [f"{name[:2]} {n}" for mode, name in MODE_NAMES.items()
                  if (n := sum(rule.mode == mode for rule in self.rules))]
        return f"{len(self.rules)} 条规则  ·  " + "    ".join(counts)

    def matches(self, gift):
        keys = {gift.display_name}
        number = gift.gift_id or get_gift_id(gift.gift)
        if number:
            keys.add(str(number))
        named = [rule for rule in self.rules if keys.intersection(rule.gifts)]
        # 列出的礼物即使数量不够，也不能被「全部礼物」提前加入队列。
        candidates = named or [rule for rule in self.rules if not rule.gifts]
        options = [(rule, rule.capacity(gift)) for rule in candidates]
        return tuple(sorted((pair for pair in options if pair[1]), key=lambda p: (p[0].count, p[0].diamonds)))
