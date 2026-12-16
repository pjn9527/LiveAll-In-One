"""Windows 看播版入口。仅启动普通权限的桌面界面，不自动连接直播间。"""
import asyncio
import json
import os
from pathlib import Path
import shutil
import sys
import traceback

from util.paths import app_root, resource_root, use_viewer_home


def prepare(home):
    use_viewer_home(home)
    catalog = app_root() / "gift" / "gift_info.json"
    if not catalog.exists():
        catalog.parent.mkdir(parents=True, exist_ok=True)
        source = resource_root() / "gift" / catalog.name
        temp = catalog.with_suffix(f".{os.getpid()}.tmp")
        shutil.copyfile(source, temp)
        try:
            temp.rename(catalog)
        except FileExistsError:
            temp.unlink()  # 另一个实例已经完成初次初始化


async def _check_edge():
    from playwright.async_api import async_playwright
    from listener.like_session import _PAGE_LIKE
    async with async_playwright() as driver:
        browser = await driver.chromium.launch(channel="msedge", headless=True)
        try:
            context = await browser.new_context(offline=True)
            page = await context.new_page()
            await page.set_content("""<title>LiveAIO offline</title>
                <button aria-label="点赞" onclick="window.tests++">赞</button>
                <button onclick="window.wrong++">送礼物</button>
                <script>window.tests=0;window.wrong=0;</script>""")
            assert await page.title() == "LiveAIO offline"
            args = {"url": page.url, "mode": "button"}
            assert await page.evaluate(_PAGE_LIKE, args) == ""
            assert await page.evaluate(_PAGE_LIKE, dict(args, url="about:changed"))
            await page.evaluate("document.body.insertAdjacentHTML('beforeend','<button>点赞</button>')")
            assert await page.evaluate(_PAGE_LIKE, args)
            assert await page.evaluate("[window.tests, window.wrong]") == [1, 0]
            await page.set_content("""<video width="400" height="240" ondblclick="window.turns++"></video>
                <script>window.turns=0;const v=document.querySelector('video');
                Object.defineProperties(v,{paused:{value:false},readyState:{value:4}})</script>""")
            assert await page.evaluate(_PAGE_LIKE, dict(args, mode="video")) == ""
            assert await page.evaluate("window.turns") == 1
            return browser.version
        finally:
            await browser.close()


def _check_memo(page, qt):
    from util.models import FollowMessage, GiftMessage

    tab = page._open_wins["备忘录"]._main_tab
    bar = tab._scroll.verticalScrollBar()
    rose = GiftMessage("样例", "123", "玫瑰", 2001, 1, 1)
    page.on_message(rose)
    first = tab._list_lay.itemAt(0).widget()
    for i in range(24):
        page.on_message(FollowMessage(user=f"观众{i}"))
    for _ in range(3):
        qt.processEvents()
    assert bar.value() == bar.maximum() > 0
    bar.setValue(0)
    page.on_message(rose)
    page.on_message(FollowMessage(user="新观众"))
    page.on_message(rose)
    for _ in range(3):
        qt.processEvents()
    assert bar.value() == 0 and tab._latest.isEnabled() and first.count == 3
    tab._latest.click()
    assert bar.value() == bar.maximum() > 0
    assert tab._list_lay.itemAt(tab._list_lay.count() - 2).widget() is first
    tab.clear_all()


def _check(report):
    from PySide6.QtCore import QTimer, Qt
    from app_main import App, _load_app_icon, _warmup_background
    from gift.gift_info import all_gifts
    from listener import LiveProtobuf as pb
    from listener.edge_viewer import room_from_url
    from orderlab.dialogs import RuleDialog
    from orderlab.gift_picker import GiftPicker
    from pages.home_page import HomePage
    from pages.tools_page import ToolsPage
    from tools import get_tools, shutdown_all_tools
    from util.models import GiftMessage
    from util.overlay_capture import prepare_app_alpha_format

    _warmup_background()
    prepare_app_alpha_format()
    app = App(["LiveAIO"])
    def test():
        try:
            report["routes"] = list(app._win.get_page(HomePage)._idx_route)
            assert set(report["routes"]) == {"edge", "1", "2"}
            assert _load_app_icon() is not None
            report["catalog"] = len(all_gifts())
            assert report["catalog"] > 0
            assert room_from_url("https://live.douyin.com/123") == "123"
            page = app._win.get_page(ToolsPage)
            registered = {tool.name: tool for tool in get_tools()}
            report["tools"] = list(registered)
            for name in ("备忘录", "点播验证", "气氛组"):
                page._open_tool_deferred(registered[name])
            assert not page._open_wins["气氛组"].start_btn.isEnabled()
            _check_memo(page, app._qt)
            report["memo_follow"] = "ok"
            win = page._open_wins["点播验证"]
            win.example.click()
            assert win.displayed.rows[0].text == "林心然"
            assert win.displayed.rows[1].text == "唱歌" and len(win.displayed.rows[1].choices) == 2
            assert win.displayed.rows[2].text == "点舞 · 青花瓷"
            rules = RuleDialog(win.rule, win)
            assert rules.value() == win.rule
            picker = GiftPicker((), rules)
            report["gift_images"] = sum(not item.icon().pixmap(36, 36).isNull() for item, _ in picker.entries)
            assert report["gift_images"] >= 426
            picker.search.setText("玫瑰")
            rose = next(item for item, _ in picker.entries if item.data(Qt.UserRole) == "玫瑰")
            assert not rose.isHidden()
            rose.setSelected(True)
            assert "玫瑰" in picker.selected
            picker.sort.setCurrentIndex(2)
            picker.search.clear()
            prices = [picker.grid.item(i).data(Qt.UserRole + 1) for i in range(picker.grid.count())]
            assert prices == sorted(prices, reverse=True)
            assert rose.isSelected() and "玫瑰" in picker.selected
            report["price_sort"] = "ok"
            picker.close()
            rules.close()
            win.freeze.click()
            win.good.click()
            assert win.displayed.rows[0].no == 2
            win.back.click()
            assert win.displayed.rows[0].no == 1
            win.freeze.click()
            win.good.click()
            candidate = win.engine.queue[2]
            win.engine.arrange(2, candidate.options[0][0], 10, win.displayed.at)
            win.refresh()
            win.good.click()
            assert win.displayed.rows[0].index == 2 and win.displayed.rows[0].total == 10
            win.back.click()
            assert win.displayed.rows[0].index == 1
            report["multi_rule"] = "ok"
            page.set_room("123")
            message = pb.ChatMessage(content="写长乐未央")
            message.user.id = 123
            message.user.nickname = "样例"
            page.on_message(pb.parse_item("WebcastChatMessage", message.SerializeToString()))
            page.on_message(GiftMessage("样例", "123", "玫瑰", 2001, 10, 1))
            win.refresh()
            assert win.displayed.rows[0].text == "长乐未央"
            assert win.displayed.rows[0].remaining == 10
            win.complete.click()
            win.checked.click()
            assert win.done_table.rowCount() == 1 and win.displayed.rows[0].remaining == 9
            win.back.click()
            assert win.done_table.rowCount() == 0 and win.displayed.rows[0].remaining == 10
            win.count.click()
            report["order_counts"] = "ok"
            win.good.click()
            assert win.engine.book.path.is_file() and not win.engine.book.error
            report["orderlab"] = "ok"
            memo = page._open_wins["备忘录"]._main_tab._list_lay
            notice = pb.RoomMessage(text="恭喜 s*** 成为星守护")
            page.on_message(pb.parse_item("WebcastRoomMessage", notice.SerializeToString()))
            assert "成为星守护" in memo.itemAt(memo.count()-2).widget().label.text()
            assert len(win.engine.queue) == 1
            report["star_guard"] = "ok"
            report["edge_offline"] = asyncio.run(_check_edge())
            report["likes_offline"] = "ok"
            report["ok"] = True
        except Exception:
            report["error"] = traceback.format_exc()
        finally:
            app._qt.exit(0)

    QTimer.singleShot(120, test)
    app.run()
    shutdown_all_tools()


def main():
    for name in ("stdout", "stderr"):
        if getattr(sys, name) is None:
            setattr(sys, name, open(os.devnull, "w", encoding="utf-8"))
    if sys.argv[1:] == ["--self-test"]:
        home = Path.cwd() / f"LiveAIO-check-{os.getpid()}"
        home.mkdir()
        report = {"ok": False}
        try:
            prepare(home)
            _check(report)
        except Exception:
            report["error"] = traceback.format_exc()
        (home / "result.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        return 0 if report["ok"] else 1
    prepare(Path(os.environ["LOCALAPPDATA"]) / "LiveAIO" / "Viewer")
    from app_main import run_app
    return run_app()


if __name__ == "__main__":
    from multiprocessing import freeze_support
    freeze_support()
    sys.exit(main())
