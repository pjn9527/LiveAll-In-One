"""助手打开的 Edge 窗口内，仅由用户在当前房间启动的一次操作。"""
import asyncio
import random
import time
from dataclasses import dataclass, replace
from threading import Lock

from playwright.async_api import Error


# 在一次页面操作内核对地址、可见性和控件。找不到或存在歧义就停止，不盲点坐标。
_PAGE_LIKE = r"""
({url, mode}) => {
    if (document.hidden || location.href !== url) return '页面已切换';
    const visible = el => {
        const r = el.getBoundingClientRect(), s = getComputedStyle(el);
        if (r.width < 8 || r.height < 8 || s.visibility !== 'visible' || Number(s.opacity) === 0) return false;
        const center = document.elementFromPoint(r.left + r.width/2, r.top + r.height/2);
        return center && el.contains(center);
    };
    const blocked = [...document.querySelectorAll('dialog[open],[aria-modal="true"],[role="dialog"]')];
    if (blocked.some(visible)) return '出现弹窗，已停止';
    if (mode === 'video') {
        const players = [...document.querySelectorAll('video')].filter(v =>
            !v.paused && !v.ended && v.readyState >= 2 && v.clientWidth >= 240 && v.clientHeight >= 150 && visible(v));
        if (players.length !== 1) return '未找到唯一可见且正在播放的直播画面';
        const v = players[0];
        if (v.closest('a, button, [role="button"], [contenteditable]')) return '画面上有其他操作控件';
        v.dispatchEvent(new MouseEvent('dblclick', {bubbles:true, cancelable:true, detail:2, view:window}));
        return '';
    }
    const names = /^(?:点赞|给主播点赞|为主播点赞|直播点赞|给直播间点赞)(?:\s*[（(].{1,12}[）)])?$/;
    const tags = /^(?:live(?:-room)?-)?(?:like|digg)-(?:button|btn)$/;
    const buttons = new Set();
    for (const el of document.querySelectorAll('button,[role="button"],[aria-label*="赞"],[title*="赞"],[data-e2e],[data-testid]')) {
        const labelled = ['aria-label','title'].some(k => names.test((el.getAttribute(k)||'').trim()));
        const tagged = ['data-e2e','data-testid'].some(k => tags.test(el.getAttribute(k)||''));
        const text = el.matches('button,[role="button"]') && names.test((el.textContent || '').trim());
        if (!(tagged || labelled || text)) continue;
        const btn = el.closest('button,[role="button"]') || el;
        if (!(btn instanceof HTMLElement) || !visible(btn) ||
            btn.closest('a,form,[role="dialog"],[aria-disabled="true"],[disabled],[contenteditable]')) continue;
        const content = [btn.title,btn.getAttribute('aria-label'),btn.innerText].join(' ');
        if (/取消|已赞|赠送|礼物|支付|购买|充值|钻|评论|关注/.test(content)) continue;
        buttons.add(btn);
    }
    if (buttons.size !== 1) return buttons.size ? '页面上有多个点赞按钮' : '没有找到明确可见的直播点赞按钮';
    [...buttons][0].click();
    return '';
}
"""


@dataclass(frozen=True)
class LikeStatus:
    room: str = ""
    limit: int = 0
    sent: int = 0
    running: bool = False
    due: float = 0
    message: str = "等待 Edge 看播"


class LikeSession:
    """Qt 发起或停止，只有当前看播线程有权操作页面。"""
    def __init__(self):
        self._lock = Lock()
        self._status = LikeStatus()
        self._visit = None
        self._run = 0

    def status(self):
        with self._lock:
            return self._status

    def bind(self, room="", visit=None):
        with self._lock:
            if self._visit == visit and room == self._status.room:
                return
            self._run += 1
            self._visit = visit
            reason = "已切换页面，本次已停止" if self._status.running else "等待手动开始" if room else "等待 Edge 看播"
            self._status = replace(self._status, room=room, running=False, due=0, message=reason)

    def start(self, room, limit, slow, high, mode="button"):
        if not (1 <= limit <= 99999 and 1 <= slow <= high <= 3600 and mode in ("button", "video")):
            raise ValueError("请检查本次上限、间隔范围和点赞方式")
        with self._lock:
            if self._status.running:
                raise ValueError("本次点赞已在进行中")
            if not room or self._status.room != room or self._visit is None:
                raise ValueError("房间已变化，请确认当前房间后再开始")
            self._run += 1
            self._interval = slow, high
            self._mode = mode
            self._status = LikeStatus(room, limit, 0, True, time.monotonic() + random.uniform(slow, high), "进行中")

    def stop(self, reason="已手动停止"):
        with self._lock:
            if self._status.running:
                self._run += 1
                self._status = replace(self._status, running=False, message=reason, due=0)

    async def tick(self, page, visit):
        with self._lock:
            state = self._status
            if (not state.running or self._visit != visit or time.monotonic() < state.due
                    or state.sent >= state.limit):
                return
            run, mode = self._run, self._mode
            self._status = replace(state, due=float("inf"))
        try:
            from listener.edge_viewer import room_from_url
            url = page.url
            if not url.startswith("https://") or room_from_url(url) != state.room:
                problem = "房间已变化"
            else:
                problem = await asyncio.wait_for(page.evaluate(_PAGE_LIKE, {"url": url, "mode": mode}), timeout=2)
        except (Error, TimeoutError):
            problem = "页面没有响应，已停止"
        with self._lock:
            if run != self._run:
                return
            if problem != "":
                self._status = replace(state, running=False, due=0, message=problem or "无法确认操作，已停止")
                return
            sent = state.sent + 1
            more = sent < state.limit
            self._status = replace(state, sent=sent, running=more,
                                   due=time.monotonic() + random.uniform(*self._interval) if more else 0,
                                   message="进行中" if more else "达到本次上限，已停止")


likes = LikeSession()
