"""显式执行 python tests/check_viewer_browsers.py [msedge|chrome]。

真实浏览器 + 本机回环 WebSocket。只使用虚构消息、隔离的临时用户目录和模拟登录态。
"""
import argparse
import asyncio
import gzip
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

from playwright.async_api import async_playwright
from wsproto import ConnectionType, WSConnection
from wsproto.events import AcceptConnection, BytesMessage, CloseConnection, Request

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from listener import LiveProtobuf as pb
from listener.edge_viewer import FollowedTabs, room_from_url


def packet(room):
    user = pb.User(id=int(room), nickname="示例观众")
    gift = pb.GiftMessage(user=user, repeatEnd=1, comboCount=3)
    gift.gift.name = "示例礼物"
    response = pb.LiveResponse()
    for kind, event in (("Chat", pb.ChatMessage(user=user, content="试排一首")), ("Gift", gift)):
        response.messagesList.add(method=f"Webcast{kind}Message", payload=event.SerializeToString())
    return pb.PushFrame(payload=gzip.compress(response.SerializeToString())).SerializeToString()


async def serve_frame(reader, writer):
    ws = WSConnection(ConnectionType.SERVER)
    try:
        data = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 3)
        if data.startswith((b"GET /111 ", b"GET /222 ")):
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nConnection: close\r\n\r\n<p>Demo</p>")
        elif data.startswith((b"GET /push/v2/111 ", b"GET /push/v2/222 ")):
            ws.receive_data(data)
            for event in ws.events():
                if isinstance(event, Request):
                    room = event.target.rsplit("/", 1)[-1]
                    writer.write(ws.send(AcceptConnection()))
                    writer.write(ws.send(BytesMessage(data=packet(room))))
                    writer.write(ws.send(CloseConnection(code=1000)))
        else:
            writer.write(b"HTTP/1.1 404 Not Found\r\nConnection: close\r\n\r\n")
        await writer.drain()
    except (asyncio.TimeoutError, asyncio.IncompleteReadError):
        pass
    finally:
        writer.close()
        await writer.wait_closed()


async def receive(page, url):
    # 即使后台页应被丢弃，也先确认浏览器实收，避免因未收到数据导致误通过。
    frame = asyncio.get_running_loop().create_future()
    page.once("websocket", lambda ws: ws.once("framereceived", lambda data: frame.set_result(data)))
    await page.evaluate("url => { window.socket = new WebSocket(url); }", url)
    await asyncio.wait_for(frame, 5)


async def check_tabs(browser, origin):
    state = {"cookies": [], "origins": [{"origin": origin, "localStorage": [
        {"name": "session", "value": "fixture"}]}]}
    context = await browser.new_context(storage_state=state, service_workers="block")
    rooms, messages = [], []
    tabs = FollowedTabs(rooms.append, messages.append)
    context.on("page", tabs.attach)
    # 浏览器只打开回环地址。仅在解析房间号时把本机页面地址映射为直播 URL。
    def local_room(url):
        return room_from_url(url.replace(origin + "/", "https://live.douyin.com/", 1))

    with patch("listener.edge_viewer.room_from_url", local_room):
        pages = {}
        for room in ("111", "222"):
            page = pages[room] = await context.new_page()
            await page.goto(f"{origin}/{room}")
            assert await page.evaluate("localStorage.getItem('session')") == "fixture"

        for active in ("111", "222", "111"):
            await pages[active].bring_to_front()
            await tabs.select_visible(context.pages)
            assert tabs.active is pages[active], f"未切换至 {active}"
            messages.clear()
            for room, page in pages.items():
                await receive(page, f"{origin.replace('http:', 'ws:')}/push/v2/{room}")
            assert [(m.type, m.user_id) for m in messages] == [("chat", active), ("gift", active)]
            assert messages[0].content == "试排一首"
            assert (messages[1].gift, messages[1].count) == ("示例礼物", 3)
        assert [room for room in rooms if room] == ["111", "222", "111"]
        await context.close()


async def check(channel):
    with tempfile.TemporaryDirectory(prefix="LiveAIO-browser-check-") as tmp, patch.dict(
            os.environ, {"TMP": tmp, "TEMP": tmp, "TMPDIR": tmp}):
        async with async_playwright() as driver:
            browser = await driver.chromium.launch(channel=channel, headless=True)
            try:
                version = browser.version
                profiles = list(Path(tmp).glob("*profile-*"))
                assert len(profiles) == 1 and profiles[0].is_dir(), f"未找到独立会话 {profiles}"
                async with await asyncio.start_server(serve_frame, "127.0.0.1", 0) as server:
                    port = server.sockets[0].getsockname()[1]
                    await asyncio.wait_for(check_tabs(browser, f"http://127.0.0.1:{port}"), 12)
            finally:
                await browser.close()
    assert not browser.is_connected() and not profiles[0].exists() and not Path(tmp).exists()
    print(f"{channel} {version}: PASS storage, tabs, WebSocket chat/gifts, background filtering, profile cleanup")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("channel", nargs="?", choices=("msedge", "chrome"))
    channel = parser.parse_args().channel
    for target in ([channel] if channel else ["msedge", "chrome"]):
        asyncio.run(check(target))
