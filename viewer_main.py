"""Windows / macOS 看播版入口。仅启动普通权限的桌面界面，不自动连接直播间。"""
import asyncio
import json
import os
from pathlib import Path
import shutil
import sys
import traceback

from util.paths import app_root, default_viewer_home, resource_root, use_viewer_home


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


async def _check_browser(channel):
    from playwright.async_api import async_playwright
    from listener.like_session import _PAGE_LIKE
    from listener.reply_session import _PREPARE_REPLY
    from util.playwright_bootstrap import launch_system_browser
    async with async_playwright() as driver:
        browser, actual = await launch_system_browser(driver, channel=channel, headless=True)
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
            await page.set_content("""<div id="chatInput"><div data-e2e="live-chatting">
                <div contenteditable="true" style="min-height:30px"></div>
                <button onclick="window.sent++">发送</button></div></div>
                <script>window.sent=0;</script>""")
            draft = dict(url=page.url, uid="123", ids=[], name="样例", body="试一下", ambiguous=False)
            result = await page.evaluate(_PREPARE_REPLY, draft)
            assert "未找到" in result, result
            assert await page.locator("[contenteditable]").inner_text() == ""
            await page.locator("[contenteditable]").fill("原有草稿")
            assert "未覆盖" in await page.evaluate(_PREPARE_REPLY, draft)
            assert await page.locator("[contenteditable]").inner_text() == "原有草稿"
            assert await page.evaluate("window.sent") == 0
            await page.set_content("""<div data-e2e="chat-message" data-message-id="101">
                <button id="reply">回复</button><button onclick="window.sent++">发送</button></div>
                <div id="chatInput"><div contenteditable="true" style="min-height:30px"></div></div>
                <script>window.sent=0; const box=document.querySelector('[contenteditable]');
                document.querySelector('#reply').onclick=()=> {
                    box.innerHTML='<span contenteditable="false" data-mention-id="123">@样例</span>';
                    box.focus();
                };</script>""")
            ambiguous = dict(draft, ambiguous=True, body="")
            assert "同名" in await page.evaluate(_PREPARE_REPLY, ambiguous)
            result = await page.evaluate(_PREPARE_REPLY, dict(ambiguous, ids=["101"]))
            assert "网页已选中" in result, result
            assert await page.evaluate("window.sent") == 0
            # 公屏使用虚拟列表，资料卡在行外弹出。选人后编辑器才提供账号 ID。
            await page.set_content("""<div class="webcast-chatroom___item">
                <span id="open">样例：</span><span>第一句</span></div>
                <div id="chatInput"><div contenteditable="true" data-slate-editor style="min-height:30px"></div>
                <button onclick="window.wrong++">发送</button></div>
                <div role="dialog" hidden><button data-e2e="live-followbutton" onclick="window.wrong++">关注</button>
                <div class="mention" id="mention"><svg aria-hidden="true" width="36" height="36"></svg></div>
                <div class="report" onclick="window.wrong++"><svg width="36" height="36"></svg></div>
                <div class="user_name"><h3>样例</h3></div></div>
                <script>window.wrong=0; window.mentions=0; const d=document.querySelector('[role=dialog]');
                document.getElementById('open').onclick=()=>setTimeout(()=>{d.hidden=false;},60);
                document.getElementById('mention').onclick=()=> {
                    window.mentions++;
                    d.hidden=true;
                    const box=document.querySelector('[contenteditable]');
                    box.innerHTML='<span class="atBlock" data-at-name="样例" data-at-uid="123" contenteditable="false">@样例</span>&#8203;';
                    box.focus();
                    getSelection().collapse(box.lastChild,1);
                };</script>""")
            result = await page.evaluate(_PREPARE_REPLY, dict(draft, chats=["第一句"]))
            assert "网页已选中" in result, result
            assert await page.locator("#chatInput [contenteditable=false]").count() == 1
            assert (await page.locator("#chatInput [contenteditable=true]").inner_text()).endswith("试一下")
            assert await page.evaluate("[window.mentions,window.wrong]") == [1,0]
            assert "未覆盖" in await page.evaluate(_PREPARE_REPLY, draft)
            await page.evaluate("""() => {
                document.querySelector('[contenteditable=true]').replaceChildren();
                const item=document.querySelector('.webcast-chatroom___item');
                item.lastElementChild.textContent='送出了 玫瑰 × 1';
                const list=document.createElement('div');
                list.className='webcast-chatroom___list';
                list.style='height:100px;overflow:auto';
                item.replaceWith(list);
                list.innerHTML='<div style="height:480px"></div><div class="webcast-chatroom___item">其他人：新弹幕</div>';
                list.scrollTop=list.scrollHeight;
                list.onscroll=()=>{if (list.scrollTop<80) list.prepend(item)};
            }""")
            gift = dict(draft, gifts=["玫瑰"])
            result = await page.evaluate(_PREPARE_REPLY, gift)
            assert "网页已选中" in result, result
            assert await page.evaluate("[window.mentions,window.wrong]") == [2,0]
            assert await page.locator(".webcast-chatroom___list").evaluate(
                "el=>el.scrollTop+el.clientHeight===el.scrollHeight")
            await page.evaluate("""() => {
                document.querySelector('[contenteditable=true]').replaceChildren();
                const list=document.querySelector('.webcast-chatroom___list');
                list.replaceWith(document.getElementById('open').parentElement);
            }""")
            mismatch = await page.evaluate(_PREPARE_REPLY, dict(gift, uid="124"))
            assert "账号不符" in mismatch, mismatch
            assert "试一下" not in await page.locator("#chatInput [contenteditable=true]").inner_text()
            await page.evaluate("""() => {
                document.querySelector('#chatInput [contenteditable=true]').replaceChildren();
                document.getElementById('mention').remove();
            }""")
            assert "同名" in await page.evaluate(_PREPARE_REPLY, dict(gift, ambiguous=True))
            assert await page.locator('[role=dialog]').is_hidden()
            result = await page.evaluate(_PREPARE_REPLY, gift)
            assert "已打开资料卡" in result, result
            assert await page.locator("#chatInput [contenteditable=true]").inner_text() == ""
            await page.evaluate("""() => {
                document.querySelector('[role=dialog]').hidden=true;
                document.querySelector('h3').textContent='其他观众';
                document.querySelector('[role=dialog]').insertAdjacentHTML('afterbegin',
                    '<button aria-label="@" onclick="window.wrong++"></button>');
            }""")
            assert "不符" in await page.evaluate(_PREPARE_REPLY, gift)
            assert await page.evaluate("window.wrong") == 0
            assert await page.locator("#chatInput [contenteditable=true]").inner_text() == ""
            return actual, browser.version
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


def _check(report, browser_mode="auto"):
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
            for name in ("备忘录", "点播验证", "气氛组", "弹幕便签"):
                page._open_tool_deferred(registered[name])
            notes = page._open_wins["弹幕便签"]
            assert len(notes.cards) == 6 and notes.cards[0].note.diamonds == 1956
            notes.search.setText("毕业")
            assert len(notes.cards) == 1
            card = notes.cards[0]
            assert card.chats.model().rowCount() == 16
            assert notes.panel.drop_tip.isVisible()
            card.gift_button.click()
            assert notes.details.table.rowCount() == 7
            notes.details.each.click()
            assert notes.details.table.rowCount() == 8
            notes.details.accept()
            card.edit.setText("测试节目")
            card.add.click()
            entry = notes.book.queue.pending[-1]
            assert entry.title == "测试节目" and entry.viewer is card.note
            notes.panel.change_state(entry, False)
            assert notes.book.queue.done[0] is entry
            notes.panel.undo.click()
            assert notes.book.queue.pending[-1] is entry
            notes.panel.manual.click()
            dialog = notes.panel.manual_dialog
            dialog.title.setText("临时加演")
            dialog.confirm.click()
            notes.refresh()
            added = notes.book.queue.pending[-1]
            assert added.manual and added.title == "临时加演" and added.viewer not in notes.book.notes.values()
            report["manual_entry"] = "ok"
            report["note_queue"] = "ok"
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
            message.user.display_id = "offline-handle"
            message.user.mystery_man = 1
            public = pb.parse_item("WebcastChatMessage", message.SerializeToString())
            assert public.user == "样例"
            message.user.is_anonymous = True
            assert pb.parse_item("WebcastChatMessage", message.SerializeToString()).user == "***"
            page.on_message(public)
            page.on_message(GiftMessage("样例", "123", "玫瑰", 2001, 10, 1))
            notes.refresh()
            assert len(notes.cards) == 1 and notes.cards[0].note.chats[0].text == "写长乐未央"
            assert not notes.book.queue.pending and not notes.book.queue.done
            report["gift_notes"] = "ok"
            notes.mark_now()
            events = [json.loads(line) for line in notes.audit.details.read_text("utf-8").splitlines()]
            assert events[-1]["事件"] == "手动标记"
            assert events[-2]["找回弹幕"] == 1 and events[-2]["数量"] == 10
            assert "写长乐未央" not in str(events) and "样例" not in str(events)
            assert "offline-handle" not in str(events)
            assert events[-3]["mystery_man"] == 1 and not events[-3]["匿名"]
            report["viewer_name_visibility"] = "ok"
            assert "先聊后送" in notes.audit.summary.read_text("utf-8-sig")
            report["note_audit"] = "ok"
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
            from util.models import GiftProgressMessage
            page.on_message(GiftProgressMessage(GiftMessage("***", "912", "节日新礼", 999997, 1, 0)))
            notes.refresh()
            pending = notes.book.notes["912"]
            assert len(notes.cards) == 2 and not pending.chats and pending.provisional_count == 1
            assert pending.diamonds is None and pending.gifts["节日新礼"] == 1
            page.on_message(GiftMessage("***", "912", "节日新礼", 999997, 3, 1, 5))
            notes.refresh()
            assert pending.diamonds == 15 and not pending.provisional_count and len(pending.history) == 1
            report["provisional_gifts"] = "ok"
            # UserSeq.ranksList[0].user.id = 123，名次 2，在线总人数为 8。
            ranks = pb.parse_item("WebcastRoomUserSeqMessage", bytes.fromhex("18 08 12 06 12 02 08 7b 18 02"))
            page.on_message(ranks)
            status = notes._by_viewer[notes.book.notes["123"]].presence
            assert status.listed and not notes._by_viewer[pending].presence.listed
            assert status.label == "在线榜可见 · 第 2 位"
            report["online_rank"] = "ok"
            assert status.elapsed.startswith("最后互动")
            notes.book.rank_at -= 31
            notes._presence_timer.timeout.emit()
            assert status.label == "状态未知"
            report["viewer_presence"] = "ok"
            card = notes._by_viewer[notes.book.notes["123"]]
            card.edit.setText("私下批注")
            card.reply_btn.click()
            assert card.reply_edit.isVisible() and not card.edit.isVisible()
            card.reply_edit.setText("第一条草稿")
            card.reply_cancel.click()
            assert card.edit.text() == "私下批注" and not notes.book.queue.pending
            channels = ("msedge", "chrome") if browser_mode == "both" else (browser_mode,)
            for channel in channels:
                actual, version = asyncio.run(_check_browser(channel))
                assert channel == "auto" or actual == channel
                report["edge_offline" if actual == "msedge" else "chrome_offline"] = version
            report["reply_draft_offline"] = "ok"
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
    if sys.argv[1:] == ["--notes-preview"]:
        # 独立预览工具本身，不加载看播账号或启动监听。
        from tempfile import TemporaryDirectory
        from PySide6.QtWidgets import QApplication
        with TemporaryDirectory(prefix="LiveAIO-notes-") as home:
            prepare(Path(home))
            from tools import NotesTool
            app = QApplication(["LiveAIO"])
            notes = NotesTool()
            notes.setWindowTitle("弹幕便签 · 手动排队预览 · LiveAIO")
            notes.show()
            return app.exec()
    if sys.argv[1:2] == ["--self-test"]:
        if len(sys.argv) > 3 or (len(sys.argv) == 3 and sys.argv[2] not in ("auto", "msedge", "chrome", "both")):
            return 2
        home = Path.cwd() / f"LiveAIO-check-{os.getpid()}"
        home.mkdir()
        report = {"ok": False}
        try:
            prepare(home)
            _check(report, sys.argv[2] if len(sys.argv) == 3 else "auto")
        except Exception:
            report["error"] = traceback.format_exc()
        (home / "result.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        return 0 if report["ok"] else 1
    prepare(default_viewer_home())
    from app_main import run_app
    return run_app()


if __name__ == "__main__":
    from multiprocessing import freeze_support
    freeze_support()
    sys.exit(main())
