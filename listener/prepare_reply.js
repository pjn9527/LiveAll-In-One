// 仅在用户点击「带到网页」时运行一次。通过网页自己的控件选人，绝不键入 @昵称。
async ({url, uid, ids = [], name, body, ambiguous, chats = [], gifts = []}) => {
    const strip = s => String(s || '').replace(/[\u200b\ufeff]/g, '').trim();
    const text = el => strip(el?.textContent);
    const all = (root, selector) => [...root.querySelectorAll(selector)];
    const visible = el => {
        if (!el?.isConnected || el.closest('[hidden],[inert],[aria-hidden="true"]')) return false;
        const r = el.getBoundingClientRect(), style = getComputedStyle(el);
        return r.width > 0 && r.height > 0 && r.right > 0 && r.bottom > 0 &&
            r.top < innerHeight && r.left < innerWidth && style.visibility === 'visible' && style.opacity !== '0';
    };
    const current = () => location.href === url && !document.hidden;
    if (!uid) return '没有可核对的账号 ID，未选择';
    if (!current()) return '请先显示对应的直播页';
    const box = '#chatInput,[data-e2e="live-chatting"],[data-e2e="live-chat-input"]';
    const blocked = '[role="search"],[aria-disabled="true"],[disabled],[readonly],[data-e2e*="search"]';
    const editable = '[contenteditable="true"],[contenteditable="plaintext-only"],textarea,input[type="text"]';
    const fields = all(document, editable).filter(el => visible(el) && el.closest(box) &&
        !el.closest(blocked) && !el.parentElement?.closest('[contenteditable="true"]'));
    if (fields.length !== 1) return '请展开直播聊天区';
    const editor = fields[0];
    const valid = () => current() && visible(editor) && !editor.closest(blocked);
    const value = () => editor.isContentEditable ? text(editor) : strip(editor.value);
    const chipSelector = '[data-mention-id],[data-at-uid],[data-at-user-id],[data-mention],[contenteditable="false"],' +
        '[data-e2e*="mention"],[data-slate-void="true"]';
    const empty = () => !value() && !editor.querySelector(chipSelector + ',img,video,svg');
    if (!empty()) return '网页已有草稿，未覆盖';
    const deadline = performance.now() + 3550;
    const ready = () => valid() && performance.now() < deadline;
    const delay = ms => new Promise(resolve => setTimeout(resolve, ms));
    async function waitFor(find, limit) {
        const end = Math.min(deadline, performance.now() + limit);
        while (ready() && performance.now() < end) {
            const found = find();
            if (found) return found;
            await delay(45);
        }
        return null;
    }

    const accountAttrs = ['data-user-id','data-uid','data-userid','data-id-str','data-mention-id','data-at-uid','data-at-user-id'];
    const accountIds = el => el ? accountAttrs.map(k => el.getAttribute(k)).filter(Boolean) : [];
    const conflict = el => accountIds(el).some(id => id !== uid);
    const match = el => !!uid && accountIds(el).includes(uid);
    const safe = el => visible(el) && !el.closest(blocked + ',a,form,[role="link"]');
    const atAction = el => safe(el) && [el.getAttribute('aria-label'),el.title,el.getAttribute('data-e2e'),
        text(el)].some(t => /^(?:@|@TA|@他|@她|提及|mention|at-user|回复|回复评论)$/i.test(strip(t)));
    const nickname = '[data-e2e="chat-message-user"],[data-e2e="gift-sender"],' +
        '[class*="webcast-chatroom___nickname"],.webcast-chatroom___user-name';
    const sameName = el => text(el) === name || text(el).replace(/\s*[：:]$/, '') === name;
    const rowSelector = '[data-e2e="chat-message"],.webcast-chatroom___item,[data-e2e="gift-message"]';
    function findRow() {
        let fallback, manual;
        for (const row of all(document, rowSelector).reverse()) {
            if (!visible(row)) continue;
            const sender = row.querySelector(nickname) || all(row, 'span').find(el =>
                sameName(el) && (/[：:]$/.test(text(el)) || /^[：:]/.test(text(el.nextSibling))));
            if (conflict(row) || conflict(sender) || (sender && !sameName(sender))) continue;
            const byMsg = ['data-message-id','data-msg-id','data-id'].some(k => {
                const id = row.getAttribute(k);
                return id && ids.includes(id);
            });
            const strong = byMsg || match(row) || match(sender);
            if (strong) {
                const action = all(row, 'button,[role="button"]').find(atAction);
                if (action || (sender && safe(sender))) return {action, sender};
            }
            if (fallback || ambiguous || !sender || !safe(sender)) continue;
            // 只比较发送者节点之后的内容。绝不把观众正文里提到的人当成发送者。
            const r = document.createRange();
            r.selectNodeContents(row);
            r.setStartAfter(sender);
            const rest = strip(r.toString()).replace(/^[：:]\s*/, '');
            const gift = rest.match(/^送出(?:了)?\s*(.*?)\s*(?:[×xX]\s*\d+)?$/);
            if (chats.some(s => strip(s) === rest) || (gift && gifts.includes(strip(gift[1]))))
                fallback = {sender};
            // 仅命中昵称时，必须由原生编辑器提供用户 ID 才可继续。
            else if (!manual) manual = {sender, manual:true};
        }
        return fallback || manual;
    }

    // 直播页的原生资料卡使用独立的 .mention / .report 控件。
    // 绝不按图形或相邻位置猜测。工具提示、子图标、关注和举报均不能充当 @。
    function cardAction(card) {
        const candidates = all(card, '.mention,[data-e2e="mention"],[data-e2e="at-user"],button,[role="button"],[aria-label],[title]')
            .filter(el => safe(el) && !el.closest('h1,h2,h3,h4,h5,h6,[role="heading"],.report,[data-e2e*="report"],[data-e2e*="follow"]') &&
                !el.querySelector('.report,[data-e2e*="report"],[data-e2e*="follow"]') &&
                !/举报|关注|发送|私信|送礼/.test([text(el),el.title,el.getAttribute('aria-label')].join(' ')) &&
                ((el.matches('.mention') && el.querySelector('svg') && !el.closest('button:not(.mention)')) ||
                  (el.matches('button,[role="button"],[data-e2e="mention"],[data-e2e="at-user"]') && atAction(el))));
        const unique = candidates.filter(el => !candidates.some(other => el !== other && other.contains(el)));
        return unique.length === 1 ? unique[0] : null;
    }

    const dialogs = () => all(document,'[role="dialog"],[data-e2e="user-card"],[data-e2e="user-profile-card"]').filter(visible);
    const title = card => card.querySelector('h1,h2,h3,h4,h5,h6,[role="heading"],[data-e2e="user-name"]');
    // 直播聊天是虚拟列表，已滚出屏幕的行会从 DOM 移除。短暂回查已加载的记录，
    // 结束后恢复原位置（本来跟随最新时回到底部）。用户开始滚动或编辑就让出控制。
    let list, savedTop, followLatest, interrupted = false;
    const interrupt = () => { interrupted = true; };
    const events = ['wheel','pointerdown','keydown','touchstart'];
    async function locate() {
        const row = findRow();
        if (row || ambiguous) return row;
        const lists = all(document, '.webcast-chatroom___list').filter(el =>
            visible(el) && el.querySelector(rowSelector) && el.clientHeight > 50 && el.scrollHeight > el.clientHeight);
        if (lists.length !== 1) return;
        list = lists[0];
        savedTop = list.scrollTop;
        followLatest = list.scrollHeight - list.clientHeight - savedTop < 6;
        for (const type of events) document.addEventListener(type, interrupt, {passive:true,capture:true});
        // 从最新一页向上查找，少量重叠防止长弹幕恰在分页边缘。
        const until = performance.now() + 1350;
        const step = Math.max(48, Math.floor(list.clientHeight * .85));
        let top = list.scrollHeight-list.clientHeight;
        if (followLatest) top = Math.max(0, top-step);
        for (let i=0; i<28 && ready() && !interrupted && empty() && performance.now()<until; i++) {
            list.scrollTo({top,behavior:'instant'});
            await delay(55);
            if (!ready() || interrupted || !empty() || !list.isConnected) return;
            const found = findRow();
            if (found) return found;
            if (!top) break;
            top = Math.max(0, top-step);
        }
    }
    try {
        const row = await locate();
        if (interrupted || !ready() || !empty()) return '网页有变化，已停止选人';
        if (!row) {
            if (ambiguous) return '同名无法核对，请在网页选人';
            return '近期公屏未找到该观众，等待新互动再试';
        }
        let action = row.action;
        if (!action) {
            const prior = new Set(dialogs());
            if (!safe(row.sender) || !sameName(row.sender)) return '弹幕已更新，请再试一次';
            row.sender.click();
            const card = await waitFor(() => dialogs().find(d => !prior.has(d) && text(title(d))), 1250);
            if (interrupted || !ready() || !empty()) return '网页有变化，请检查输入框';
            if (!card) return '未打开资料卡，请在网页点昵称';
            const targetCard = () => visible(card) && text(title(card)) === name && !conflict(card) && !conflict(title(card));
            if (!targetCard()) return '资料卡与便签不符，未选择';
            if (row.manual && !match(card) && !match(title(card)) &&
                !(card.querySelector('.mention') && editor.matches('[data-slate-editor]')))
                return '已打开资料卡，身份待核对，请点 @';
            action = await waitFor(() => targetCard() && cardAction(card), 530);
            if (!action || !targetCard() || !safe(action) || !card.contains(action))
                return '已打开资料卡，未找到可用的 @';
        }
        if (interrupted || !ready() || !empty() || !safe(action)) return '网页有变化，请检查输入框';
        action.click();
    } finally {
        if (list) {
            for (const type of events) document.removeEventListener(type, interrupt, true);
            if (!interrupted && current() && list.isConnected)
                list.scrollTo({top:followLatest ? list.scrollHeight : savedTop,behavior:'instant'});
        }
    }
    // 网页编辑器实际生成 .atBlock[data-at-uid]。ID 是长整数字符串，不能转为 Number。
    const at = '@'+name;
    const identified = '[data-at-uid],[data-at-user-id],[data-mention-id]';
    function selected() {
        const tokens = all(editor, identified);
        if (tokens.length !== 1) return false;
        const el = tokens[0];
        return match(el) && !conflict(el) && visible(el) &&
            (!el.hasAttribute('data-at-name') || strip(el.getAttribute('data-at-name')) === name) &&
            (text(el) === at || (el.matches('.atBlock[contenteditable="false"]') && !text(el)));
    }
    if (!await waitFor(selected, 850)) {
        const token = editor.querySelector(identified);
        if (valid() && token && conflict(token)) return '网页选中的账号不符，请清除，勿发送';
        return '网页未生成可核对的 @ 标签，未填正文';
    }
    if (body) {
        if (!ready() || value() !== at) return '网页草稿已变化，未追加正文';
        editor.focus({preventScroll:true});
        if (!ready() || !selected() || document.activeElement !== editor || value() !== at)
            return '已选人，请在网页填写正文';
        // 编辑器通常把光标置于末尾零宽字符。避免覆盖选区、插到标签前或替换标签。
        const selection = getSelection();
        const token = editor.querySelector(identified);
        if (!selection.rangeCount || !selection.isCollapsed || !editor.contains(selection.focusNode) ||
            token.contains(selection.focusNode) ||
            selection.getRangeAt(0).comparePoint(token, 0) !== -1) {
            const end = document.createRange();
            end.setStartAfter(token);
            end.collapse(true);
            selection.removeAllRanges();
            selection.addRange(end);
        }
        if (!document.execCommand('insertText', false, ' '+body)) return '已选人，请在网页填写正文';
        await delay(100);
        if (!valid() || !selected() || value() !== at+' '+body)
            return '请核对网页的 @ 和正文，未发送';
    }
    return '网页已选中该观众，未发送';
}
