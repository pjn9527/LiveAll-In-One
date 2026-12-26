"""跟随助手自己打开的 Edge 窗口及其中当前可见的直播标签页。"""
import asyncio
import re
from dataclasses import replace
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from playwright.async_api import Error, async_playwright

from listener.LiveProtobuf import try_parse_viewer_frame as try_parse_frame
from listener.like_session import likes
from listener.reply_session import replies
from util.models import ControlMessage, CONTROL_STATUS_FINISH
from util.playwright_bootstrap import close_playwright
from util.room_enter import enter_request_room, parse_room_enter_payload, rendered_room_from_page


def room_from_url(url: str) -> str:
    try:
        parts = urlsplit(url)
        host = parts.hostname
    except ValueError:
        return ""
    if parts.scheme not in ("http", "https") or host not in ("live.douyin.com", "www.douyin.com", "douyin.com"):
        return ""
    path = parts.path.strip("/")
    if host == "live.douyin.com":
        match = re.fullmatch(r"([0-9]+)", path)
    else:
        match = re.fullmatch(r"(?:[^/]+/)?live/([0-9]+)", path)
    if match:
        return match[1]
    query = parse_qs(parts.query)
    for key in ("webRid", "web_rid", "live_room_id"):
        for value in query.get(key, []):
            if re.fullmatch(r"[0-9]+", value):
                return value
    return ""


class FollowedTabs:
    def __init__(self, on_room, on_message, support=None, reply=None):
        self.on_room = on_room
        self.on_message = on_message
        self.support = support
        self.reply = reply
        self.ended = set()
        self.active = None
        self.reported_room = None
        self.reported_anchor = None
        self.rooms = {}  # page -> (房间号, 切房次数)，排除换房前仍在收尾的消息
        self.room_details = {}
        self.focus_sessions = {}

    def _sync_room(self, page):
        room = room_from_url(page.url)
        previous, generation = self.rooms[page]
        if previous != room:
            generation += 1
            self.ended.discard(page)
            self.rooms[page] = room, generation
            self.room_details.pop(page, None)
        if page is self.active:
            for service in (self.support, self.reply):
                if service:
                    service.bind(room if page not in self.ended else "", (id(page), generation))
        if page is self.active and self.reported_room != room:
            self.reported_room = room
            self.reported_anchor = None
            self.on_room(room)
        details = self.room_details.get(page)
        if page is self.active and details and self.reported_anchor != details.anchor:
            self.reported_anchor = details.anchor
            self.on_message(details)
        return room, generation

    def _accept_details(self, page, visit, details, *, fallback=False):
        if not details or not details.anchor or page not in self.rooms or self._sync_room(page) != visit:
            return
        room, _ = visit
        if not room or (details.web_room_id and room not in (details.web_room_id, details.id_str)):
            return
        previous = self.room_details.get(page)
        anchor = details.anchor
        if previous:
            anchor = anchor.updated(previous.anchor) if fallback else previous.anchor.updated(anchor)
        self.room_details[page] = replace(details, anchor=anchor)
        self._sync_room(page)

    def attach(self, page):
        self.rooms[page] = ("", 0)
        if self.active is None:
            self.active = page
        self._sync_room(page)

        def navigated(frame):
            if page in self.rooms and frame == page.main_frame:
                if self.support and page is self.active:
                    self.support.stop("页面已切换，已停止")
                if self.reply and page is self.active:
                    self.reply.bind()
                self.ended.discard(page)
                self._sync_room(page)

        async def enter_requested(request):
            url = urlsplit(request.url)
            if (page not in self.rooms or url.hostname not in ("live.douyin.com", "www.douyin.com")
                    or url.path.rstrip("/") not in ("/webcast/room/web/enter", "/webcast/room/enter")):
                return
            visit = self._sync_room(page)
            room = visit[0]
            requested_room = enter_request_room(request.url)
            if not room:
                return
            try:
                if request.frame != page.main_frame:
                    return
                response = await request.response()
                if not response or not response.ok:
                    return
                details = parse_room_enter_payload(await response.body(), room, requested_room)
                if details and room in (details.web_room_id, details.id_str):
                    self._accept_details(page, visit, details)
            except Error:
                pass  # 换页或关页会取消正在读取的响应。

        async def document_loaded(*_):
            if page not in self.rooms:
                return
            visit = self._sync_room(page)
            if visit[0]:
                try:
                    details = await rendered_room_from_page(page)
                    self._accept_details(page, visit, details, fallback=True)
                except Error:
                    pass

        def websocket(ws):
            if page not in self.rooms or "/push/v2/" not in ws.url:
                return
            room, generation = self._sync_room(page)
            if not room:
                return

            def received(raw):
                if self.active is not page or page not in self.rooms or self._sync_room(page) != (room, generation):
                    return
                _, messages = try_parse_frame(raw)
                for message in messages:
                    if isinstance(message, ControlMessage) and message.status == CONTROL_STATUS_FINISH:
                        self.ended.add(page)
                        for service in (self.support, self.reply):
                            if service:
                                service.bind()
                    self.on_message(message)

            ws.on("framereceived", received)

        def closed(_):
            self.ended.discard(page)
            self.rooms.pop(page, None)
            self.room_details.pop(page, None)
            self.focus_sessions.pop(page, None)
            if self.active is page:
                for service in (self.support, self.reply):
                    if service:
                        service.bind()
                self.active = None

        page.on("framenavigated", navigated)
        page.on("request", enter_requested)
        page.on("domcontentloaded", document_loaded)
        page.on("websocket", websocket)
        page.on("close", closed)

    async def _visibility(self, page):
        try:
            if page not in self.focus_sessions:
                # Playwright 默认给每个标签模拟焦点。恢复 Edge 原生焦点才能区分前后台。
                session = await page.context.new_cdp_session(page)
                await session.send("Emulation.setFocusEmulationEnabled", {"enabled": False})
                if page not in self.rooms:
                    return 0
                self.focus_sessions[page] = session
            return await asyncio.wait_for(page.evaluate(
                "() => document.hidden ? 0 : (document.hasFocus() ? 2 : 1)"
            ), timeout=1)
        except (Error, TimeoutError):
            return 0

    async def select_visible(self, pages):
        if not pages:
            return
        if len(pages) == 1:
            selected = pages[0]
        else:
            ranks = await asyncio.gather(*(self._visibility(page) for page in pages))
            selected = max(zip(ranks, pages), key=lambda item: (item[0], item[1] is self.active))[1]
        if selected in self.rooms:
            self.active = selected
            self._sync_room(selected)


async def follow_rooms(state_file, on_room, on_message, *, initial_room=""):
    driver = await async_playwright().start()
    browser = context = None
    try:
        try:
            browser = await driver.chromium.launch(channel="msedge", headless=False)
        except Error as exc:
            raise RuntimeError("无法打开 Microsoft Edge，请检查 Edge 是否可用后重试。") from exc
        options = {"no_viewport": True}
        if state_file and Path(state_file).is_file():
            options["storage_state"] = state_file
        context = await browser.new_context(**options)
        tabs = FollowedTabs(on_room, on_message, likes, replies)
        context.on("page", tabs.attach)
        page = await context.new_page()
        try:
            room = initial_room if re.fullmatch(r"[0-9]{1,20}", initial_room) else ""
            await page.goto("https://live.douyin.com/" + room, wait_until="commit", timeout=15000)
        except Error:
            # 浏览器保留自己的网络错误页，用户可刷新或在地址栏直接进入直播间。
            pass
        while browser.is_connected() and context.pages:
            await tabs.select_visible(context.pages)
            active = tabs.active
            if active in tabs.rooms:
                visit = (id(active), tabs.rooms[active][1])
                if likes.status().running:
                    await likes.tick(active, visit)
                await replies.tick(active, visit)
            await asyncio.sleep(0.35)
    finally:
        replies.bind()
        likes.bind()
        await close_playwright(driver, browser=browser, context=context)
