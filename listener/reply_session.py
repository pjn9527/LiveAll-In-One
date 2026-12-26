"""一次手动操作只准备一条草稿。发送始终留在当前看播网页。"""
import asyncio
from concurrent.futures import Future
from pathlib import Path
from threading import Lock
from time import monotonic

from playwright.async_api import Error


_PREPARE_REPLY = Path(__file__).with_name("prepare_reply.js").read_text(encoding="utf-8")


class ReplySession:
    """Qt 提交一次请求，由绑定的 Edge 看播线程处理。换页、超时不重试。"""
    def __init__(self):
        self._lock = Lock()
        self._visit = None
        self._room = ""
        self._pending = None

    def bind(self, room="", visit=None):
        with self._lock:
            if (room, visit) == (self._room, self._visit):
                return
            self._room, self._visit = room, visit
            if self._pending:
                future, _, _ = self._pending
                if not future.done():
                    future.set_result("已切换页面，请重新选择")
                self._pending = None

    def prepare(self, room, uid, name, text, ids=(), ambiguous=False, *, chats=(), gifts=()):
        with self._lock:
            if not room or self._room != room or self._visit is None:
                raise ValueError("请在「跟随 Edge 看播」里打开本场")
            if self._pending and not self._pending[0].done():
                raise ValueError("请等上一条草稿处理完")
            if any(c in text + name for c in "\r\n\u2028\u2029"):
                raise ValueError("请使用单行文字")
            future = Future()
            args = dict(uid=uid if uid.isdecimal() else "", ids=list(ids), name=name, body=text.strip(),
                        ambiguous=ambiguous, chats=list(chats), gifts=list(gifts))
            self._pending = future, monotonic(), args
            return future

    async def tick(self, page, visit):
        with self._lock:
            if self._pending is None:
                return
            future, since, args = self._pending
            room = self._room
            if future.done():
                self._pending = None
                return
            if visit != self._visit or monotonic() - since > 4:
                future.set_result("请求已过期，请重新选择")
                self._pending = None
                return
        from listener.edge_viewer import room_from_url
        url = page.url
        if not url.startswith("https://") or room_from_url(url) != room:
            result = "房间已变化，请重新选择"
        else:
            try:
                result = await asyncio.wait_for(page.evaluate(_PREPARE_REPLY, dict(args, url=url)), 4)
            except (Error, TimeoutError):
                result = "网页未响应，请核对或复制"
            if (result == "网页已选中该观众，未发送" and page.url == url and
                    not future.done() and self._visit == visit):
                # 选人完成后切回编辑器，发送由用户决定。切换窗口失败不应丢掉已核验的结果。
                try:
                    await asyncio.wait_for(page.bring_to_front(), 0.6)
                except (Error, TimeoutError):
                    pass
        with self._lock:
            if self._pending and self._pending[0] is future:
                if not future.done():
                    future.set_result(result or "请到网页核对")
                self._pending = None


replies = ReplySession()
