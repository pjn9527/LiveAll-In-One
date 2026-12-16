"""从同一送礼者的原话提取候选文本，不使用外部服务或字典纠错。"""
import re
from dataclasses import dataclass

_PREFIX = re.compile(
    r"^(?:(?:主播|老师|姐姐|哥哥|小哥|小姐姐)[，, ]*)?(?:麻烦|可以|能不能|请)?"
    r"(?:帮我|给我|帮忙|为我|我想要?|我要|想)?"
    r"(?:写(?:一下|一幅|一个|两个字|个|下|上|的是|字)?|点播|点歌|点一首|点个|点首|点一支|"
    r"唱(?:一首|首|一下)?|来一首|来首|跳(?:一支|一个|个)|名字(?:叫|是)|点(?=[^赞击名]))"
    r"[\s:：，,]*"
)
_TRAIL = re.compile(r"(?:[，, ]*(?:谢谢(?:主播|老师|啦|你)?|感谢|辛苦了|可以吗|好吗|麻烦了|拜托了))+$")
_FILLER = re.compile(
    r"^(?:[0-9]{1,2}|6+|8{3,}|[哈啊嘿嘻呵哦嗯哇好呀啦呢嗷诶唉噢嘤]+|笑死我了|"
    r"谢谢.*|感谢.*|太棒了|好听.*|好看.*|好厉害.*|漂亮|真棒|加油.*|来了|早上好|晚上好|"
    r"支持.*|收到|没错|是的|对的?|可以的?|辛苦.*|点赞.*|我也[要想].*|我也是|我在|在的?|"
    r"到我了吗|排到我了吗|还有多久|轮到谁了|送了|已送.*|刷了.*|点歌|点播|写字|求求了|"
    r"(?:\[[^]]{1,15}])+)$", re.I
)
_REPLACE = re.compile(r"^(?:(?:把|那个|是))?(.{1,8}?)(?:改成|换成|改为|换为)(.+)$")
_NEW = re.compile(r"^(?:还是|麻烦|帮我|请)?(?:改成|改为|换成|换为|改一下|重写)[，,：:\s]*(.+)$")


@dataclass(frozen=True)
class Guess:
    text: str = ""
    reason: str = "等本人留言"
    strength: int = 0


def _strip(text):
    return text.strip(" \t\r\n《》「」“”‘’\"。！!，,~～")


def suggest(raw: str, previous: Guess, *, echoed=False) -> Guess:
    """明确指令优先。短句只做弱推测，普通闲聊不覆盖已有判断。"""
    text = _strip(_TRAIL.sub("", raw.strip("。！!~～ ")))
    if not text or text.startswith(("@", "回复@")) or _FILLER.fullmatch(text):
        return previous
    if echoed:
        return previous if previous.text else Guess("", "多人重复，待核实")
    change = _NEW.fullmatch(text)
    if change:
        value = _strip(change[1])
        return Guess(value, "本人更改", 3) if value else previous
    change = _REPLACE.fullmatch(text)
    if change:
        old, new = map(_strip, change.groups())
        if old and new and previous.text.count(old) == 1:
            return Guess(previous.text.replace(old, new, 1), "本人改字", 3)
        return Guess(previous.text, "改字待核实", previous.strength)
    title = re.search(r"《([^》]+)》", raw)
    prefix = _PREFIX.match(text)
    if title or prefix:
        value = _strip(title[1] if title else text[prefix.end():])
        if value and value not in {"什么", "什么歌", "什么字", "一首歌", "一个字", "多少钱", "几个字"}:
            if previous.strength >= 2:
                return previous if value == previous.text else Guess(previous.text, "出现多个点播，待核实", previous.strength)
            return Guess(value, "明确点播", 2)
        return previous
    if (not previous.text and len(text) <= 32 and not re.search(r"[？?@]|https?://|怎么|能否|多少|吗$", text)
            and re.search(r"[\w\u3400-\u9fff]", text)):
        return Guess(text, "本人原话推测", 1)
    return previous
