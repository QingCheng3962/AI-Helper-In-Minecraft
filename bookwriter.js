// SPDX-License-Identifier: Apache-2.0
// 變更說明：僅以伺服器回傳且內容吻合的書籍確認寫入，失敗保留續寫位置。
'use strict';

// Document -> in-game "book and quill" (书与笔) writer.
//
// Given a list of pages this module acquires a writable book, puts it in the
// main hand and sends the `edit_book` packet, then optionally drops the book.
// It is deliberately UI/engine agnostic so it can be unit-tested: the caller
// passes the mineflayer `bot`, a logger and a `sendChat` callback.

const HOTBAR0 = 36; // first hotbar slot of the player inventory window

function sleep(ms) {
    return new Promise((resolve) => setTimeout(resolve, ms));
}

function writableBookId(bot) {
    try {
        const byName = (bot.registry && bot.registry.itemsByName) || {};
        const entry = byName['writable_book'] || byName['book_and_quill'];
        return entry ? entry.id : undefined;
    } catch (e) {
        return undefined;
    }
}

function gameIsCreative(bot) {
    return !!(bot && bot.game && bot.game.gameMode === 'creative');
}

// --- Book content inspection ------------------------------------------------
// A writable book that already holds text was written by an earlier run (or by
// hand). Writing into it again would overwrite the previous volume, so those
// must never be handed out as "blank books".

function pageTextOf(value) {
    if (typeof value === 'string') return value;
    if (!value || typeof value !== 'object') {
        try {
            return componentText(unwrapNbt(value));
        } catch (e) {
            return '';
        }
    }
    if (typeof value.content === 'string') return value.content;
    if (typeof value.content !== 'undefined') {
        try {
            return componentText(unwrapNbt(value.content));
        } catch (e) {
            return '';
        }
    }
    try {
        return componentText(unwrapNbt(value));
    } catch (e) {
        return '';
    }
}

/** Pages stored in a book and quill item, or null when it cannot be read. */
function writableBookPages(bot, item) {
    try {
        const id = writableBookId(bot);
        if (id == null || !item || item.type !== id) return null;
        if (bot.supportFeature('itemsWithComponents')) {
            const name = 'writable_book_content';
            const component = (item.componentMap && (item.componentMap.get(name) || item.componentMap.get('minecraft:' + name)))
                || (item.components || []).find((c) => c.type === name || c.type === 'minecraft:' + name);
            if (!component) return [];
            const data = component.data || {};
            return (data.pages || []).map((p) => pageTextOf(p));
        }
        const data = unwrapNbt(item.nbt);
        if (!data || data.pages == null) return [];
        return (data.pages || []).map((p) => (typeof p === 'string' ? p : pageTextOf(p)));
    } catch (e) {
        return null;
    }
}

/** Blank (never written) book and quill slots, and the already-written ones. */
function scanBooks(bot, exclude) {
    const id = writableBookId(bot);
    const result = { blank: [], filled: [] };
    if (id == null || !bot.inventory) return result;
    const slots = [];
    for (let i = 9; i <= 44; i++) slots.push(i);
    if (!bot.supportFeature('doesntHaveOffHandSlot')) slots.push(45);
    for (const slot of slots) {
        if (exclude && exclude.has(slot)) continue;
        const item = bot.inventory.slots[slot];
        if (!item || item.type !== id) continue;
        const pages = writableBookPages(bot, item);
        if (pages && pages.length) result.filled.push(slot);
        else result.blank.push(slot);
    }
    return result;
}

function findBookSlot(bot, exclude) {
    const scan = scanBooks(bot, exclude);
    return scan.blank.length ? scan.blank[0] : -1;
}

async function createBookInCreative(bot) {
    const id = writableBookId(bot);
    if (id == null) return -1;
    let slot = -1;
    for (let i = 36; i <= 44 && slot < 0; i++) {
        if (bot.inventory && !bot.inventory.slots[i]) slot = i;
    }
    for (let i = 9; i <= 35 && slot < 0; i++) {
        if (bot.inventory && !bot.inventory.slots[i]) slot = i;
    }
    if (slot < 0) return -1;
    const Item = require('prismarine-item')(bot.registry);
    await bot.creative.setInventorySlot(slot, new Item(id, 1));
    return slot;
}

// Move the book into hotbar slot 0 and select it. This guarantees the book is
// both in the main hand (hand=0) *and* in hotbar slot 0, so the write works
// regardless of how the server reads the packet's first field.
async function holdBookInMainHand(bot, sourceSlot) {
    const id = writableBookId(bot);
    if (sourceSlot !== HOTBAR0) {
        try {
            await bot.moveSlotItem(sourceSlot, HOTBAR0);
        } catch (e) {
            const item = bot.inventory && bot.inventory.slots[sourceSlot];
            if (!item) throw new Error('背包中未找到书与笔');
            await bot.equip(item, 'hand');
        }
    }
    if (typeof bot.setQuickBarSlot === 'function') bot.setQuickBarSlot(0);
    await sleep(200);
    const held = bot.heldItem;
    if (!held || (id != null && held.type !== id)) {
        throw new Error('未能在主手持有书与笔');
    }
    return held;
}

function writePagesToHeldBook(bot, pages, title) {
    if (bot.supportFeature('editBookIsPluginChannel')) {
        throw new Error('当前游戏版本过旧（< 1.13），暂不支持写入书与笔。');
    }
    const signing = title != null;
    if (bot.supportFeature('editBookPacketUsesNbt')) {
        // 1.13 - 1.17: the packet carries the whole book item.
        const Item = require('prismarine-item')(bot.registry);
        const id = writableBookId(bot);
        const book = new Item(id, 1);
        const value = {
            pages: {
                type: 'list',
                value: {
                    type: 'string',
                    value: pages.map((p) => signing ? JSON.stringify({ text: String(p) }) : String(p))
                }
            }
        };
        if (signing) {
            value.title = { type: 'string', value: String(title) };
            value.author = { type: 'string', value: String(bot.username || '') };
        }
        book.nbt = { type: 'compound', name: '', value };
        bot._client.write('edit_book', {
            new_book: Item.toNotch(book), signing, hand: 0
        });
    } else if (signing) {
        // 1.18+: providing the title signs the book into a written book.
        bot._client.write('edit_book', { hand: 0, pages, title: String(title) });
    } else {
        // 1.18+: hand + plain-text pages; omitting the title keeps it unsigned.
        bot._client.write('edit_book', { hand: 0, pages });
    }
}

// Decode protocol wrappers without changing whitespace, newlines or Unicode.
function unwrapNbt(value, depth = 0) {
    if (depth > 64) throw new Error('Book data too deeply nested');
    if (Array.isArray(value)) return value.map((v) => unwrapNbt(v, depth + 1));
    if (!value || typeof value !== 'object') return value;
    if (value.type === 'list') return unwrapNbt(value.value.value, depth + 1);
    if (value.type && Object.hasOwn(value, 'value')) return unwrapNbt(value.value, depth + 1);
    return Object.fromEntries(Object.entries(value).map(([k, v]) => [k, unwrapNbt(v, depth + 1)]));
}

function componentText(value, depth = 0) {
    if (depth > 64) throw new Error('Book text too deeply nested');
    if (typeof value === 'string') return value;
    if (Array.isArray(value)) return value.map((v) => componentText(v, depth + 1)).join('');
    if (!value || typeof value !== 'object'
        || ['translate', 'score', 'selector', 'keybind', 'nbt'].some((k) => Object.hasOwn(value, k))) {
        throw new Error('Unsupported book text');
    }
    if (value.text !== undefined && typeof value.text !== 'string') throw new Error('Invalid book text');
    if (value.extra !== undefined && !Array.isArray(value.extra)) throw new Error('Invalid book extras');
    if (value.text === undefined && value.extra === undefined) throw new Error('Missing book text');
    return (value.text || '') + (value.extra || []).map((v) => componentText(v, depth + 1)).join('');
}

// 读出书里实际存的页/标题/作者。不同版本与服务端的暴露方式不同：
// 1.20.5+ 用 components，1.20.4 及更早用 NBT，个别服务端两者都不回传。
function bookInfoOf(bot, item) {
    if (!item) return null;
    const candidates = [];
    const fromComponents = (list, name) => {
        if (!list) return null;
        try {
            if (typeof list.get === 'function') {
                const got = list.get(name) || list.get('minecraft:' + name);
                if (got) return got;
            }
            if (typeof list.find === 'function') {
                return list.find((c) => c && (c.type === name || c.type === 'minecraft:' + name)) || null;
            }
            const byKey = list[name] || list['minecraft:' + name];
            return byKey || null;
        } catch (e) {
            return null;
        }
    };
    for (const name of ['written_book_content', 'writable_book_content']) {
        const comp = fromComponents(item.componentMap, name) || fromComponents(item.components, name);
        if (comp && comp.data) candidates.push({ signed: name === 'written_book_content', data: comp.data });
    }
    if (item.nbt) {
        try {
            const data = unwrapNbt(item.nbt);
            if (data && data.pages) candidates.push({ signed: data.title != null, data });
        } catch (e) { /* ignore */ }
    }
    if (!candidates.length) return null;
    const chosen = candidates[0];
    const data = chosen.data;
    const pages = (data.pages || []).map((p) => {
        const value = (p && typeof p === 'object' && p.content !== undefined) ? p.content : p;
        if (typeof value === 'string') {
            if (chosen.signed) {
                try { return componentText(JSON.parse(value)); } catch (e) { return value; }
            }
            return value;
        }
        return pageTextOf(value);
    });
    const title = data.rawTitle !== undefined ? data.rawTitle : data.title;
    return { pages, title, author: data.author, signed: chosen.signed };
}

function bookMatches(bot, item, pages, title) {
    try {
        const signing = title != null;
        const id = signing ? (bot.registry.itemsByName.written_book || {}).id : writableBookId(bot);
        if (id == null || !item || item.type !== id || !(item.count > 0)) return false;
        const info = bookInfoOf(bot, item);
        // 服务端只回「槽位里已经是成书」却不带页面内容时（1.20.4 服务端常见），
        // 只能凭「书已经变成成书」认这次签名写入；未签名的书仍要求内容吻合。
        if (!info) return signing;
        if (info.pages.length !== pages.length) return false;
        if (!info.pages.every((p, i) => typeof p === 'string' && p === pages[i])) return false;
        if (!signing) return true;
        if (info.title != null && info.title !== String(title)) return false;
        if (info.author != null && String(info.author) && String(info.author) !== String(bot.username || '')) return false;
        return true;
    } catch (e) {
        return false; // Unknown or malformed formats cannot confirm a write.
    }
}

async function confirmBook(bot, pages, title, send) {
    const heldSlot = HOTBAR0 + (bot.quickBarSlot || 0);
    const inventory = bot.inventory;
    const client = bot._client;
    const Item = require('prismarine-item')(bot.registry);
    let applied = false;
    let echoed = false;   // 服务端有没有针对这个槽位发过物品更新
    const sameHeld = () => bot.inventory === inventory && HOTBAR0 + (bot.quickBarSlot || 0) === heldSlot;
    // 先按服务端原始字段判断（不解码），失败再退回 prismarine-item 解码。
    // 1.20.4 服务端回传的成书带客户端不认识的组件时，Item.fromNotch 会抛错，
    // 只走解码那条路就会出现「写好了却判未确认」。
    const check = (raw) => {
        try {
            if (!raw) { applied = false; return; }
            const plain = {
                type: raw.itemId !== undefined ? raw.itemId : raw.type,
                count: raw.count,
                nbt: raw.nbt,
                components: raw.components,
                componentMap: raw.componentMap
            };
            if (sameHeld() && bookMatches(bot, plain, pages, title)) { applied = true; return; }
        } catch (e) { /* 落到下面的解码路径 */ }
        try {
            applied = sameHeld() && bookMatches(bot, Item.fromNotch(raw), pages, title);
        } catch (e) { applied = false; }
    };
    // Observe server packets, never locally emitted inventory events.
    // windowId 在不同服务端/版本上可能是 0、-1 或开着的容器窗口，只要槽位对就认。
    const handlers = {
        set_slot: (p) => { if (Number(p.slot) === heldSlot) { echoed = true; check(p.item); } },
        window_items: (p) => { if (p.items) { if (p.items[heldSlot]) echoed = true; check(p.items[heldSlot]); } },
        set_player_inventory: (p) => {
            if (Number(p.slotId) === heldSlot) { echoed = true; check(p.contents); }
        }
    };
    try {
        for (const [event, handler] of Object.entries(handlers)) client.on(event, handler);
        await send();
        for (let i = 0; i < 30 && !applied; i++) {
            await sleep(100);
        }
        // 以「手持槽位的实际物品」为最终依据：edit_book 成功后服务端会把书与笔变成
        // 成书，这一步是本地不会自己发生的（我们从不本地改写手持槽）。
        // 回执（applied/echoed）只作为日志线索，避免个别服务端不回传导致的假失败。
        return sameHeld() && bookMatches(bot, bot.heldItem, pages, title);
    } finally {
        for (const [event, handler] of Object.entries(handlers)) client.removeListener(event, handler);
    }
}

async function writePagesAndConfirm(bot, pages, title) {
    return confirmBook(bot, pages, title, () => writePagesToHeldBook(bot, pages, title));
}

// Creative-only last resort (pre-1.20.5): write the page data straight into the
// held slot. Works even if the server ignores `edit_book`. When ``title`` is
// given the item becomes a signed written book (成书).
async function setBookNbtInCreative(bot, pages, title) {
    if (!gameIsCreative(bot) || bot.supportFeature('itemsWithComponents')) return false;
    try {
        const Item = require('prismarine-item')(bot.registry);
        const byName = bot.registry.itemsByName || {};
        const signing = title != null;
        const id = signing
            ? (byName['written_book'] || {}).id
            : writableBookId(bot);
        if (id == null) return false;
        const heldSlot = HOTBAR0 + (bot.quickBarSlot || 0);
        const value = {
            pages: {
                type: 'list',
                value: {
                    type: 'string',
                    value: pages.map((p) => signing ? JSON.stringify({ text: String(p) }) : String(p))
                }
            }
        };
        if (signing) {
            value.title = { type: 'string', value: String(title) };
            value.author = { type: 'string', value: String(bot.username || '') };
        }
        const nbt = { type: 'compound', name: '', value };
        return await confirmBook(bot, pages, title,
            () => bot.creative.setInventorySlot(heldSlot, new Item(id, 1, null, nbt)));
    } catch (e) {
        return false;
    }
}

async function tossByPacket(bot, slot) {
    // Raw vanilla "drop item stack" action: works even when clickWindow is
    // filtered by an anti-cheat or the client never opened a window.
    if (!bot._client || typeof bot._client.write !== 'function') return false;
    bot._client.write('block_dig', {
        status: 4, location: { x: 0, y: 0, z: 0 }, face: 0, sequence: 0
    });
    return true;
}

/**
 * Drop the book that was just written. Returns true once the slot is empty.
 *
 * Several servers/anti-cheats ignore `window_click`, which is what
 * `bot.tossStack` uses, so the drop silently did nothing and books piled up.
 * Here we verify the slot after every attempt and fall back to the raw
 * `block_dig` drop packet.
 */
async function dropBook(bot, slot, logger, label) {
    const slotHasItem = () => {
        const it = bot.inventory && bot.inventory.slots[slot];
        return !!(it && it.count > 0);
    };
    for (let attempt = 1; attempt <= 3; attempt++) {
        const item = (bot.inventory && bot.inventory.slots[slot]) || bot.heldItem;
        if (!item) return true;
        try {
            if (attempt === 1 && typeof bot.tossStack === 'function') {
                if (item.slot == null) {
                    try { item.slot = slot; } catch (e) { /* 只读对象：退回 toss */ }
                }
                await bot.tossStack(item);
            } else if (attempt === 2 && typeof bot.toss === 'function') {
                await bot.toss(item.type, null, item.count || 1);
            } else {
                await tossByPacket(bot, slot);
            }
        } catch (e) {
            logger.error(`丢出${label}失败（第 ${attempt} 次）: ` + (e && e.message ? e.message : e));
        }
        await sleep(400);
        if (!slotHasItem()) {
            logger.log('info', `已丢出${label}。`);
            return true;
        }
        if (item) {
            const left = bot.inventory && bot.inventory.slots[slot];
            if (!left) return true;
            // 槽位里换成了别的东西（不是刚写好的那本书）说明书已经出去了；
            // 注意签过名的书是 written_book，与书与笔的 id 不同，所以比 item.type。
            if (left.type !== item.type) return true;
        }
    }
    if (slotHasItem()) {
        logger.log('warn', `丢出${label}失败：槽位 ${slot} 里还是书，服务器可能拦截了丢弃动作。`);
        return false;
    }
    return true;
}

// --- Clear a book and quill -------------------------------------------------
function writeClearToHeldBook(bot) {
    if (bot.supportFeature('editBookIsPluginChannel')) {
        throw new Error('当前游戏版本过旧（< 1.13），暂不支持清空书与笔。');
    }
    if (bot.supportFeature('editBookPacketUsesNbt')) {
        // 1.13 - 1.17: the packet carries the whole book item.
        const Item = require('prismarine-item')(bot.registry);
        const id = writableBookId(bot);
        const book = new Item(id, 1);
        book.nbt = {
            type: 'compound',
            name: '',
            value: { pages: { type: 'list', value: { type: 'string', value: [] } } }
        };
        bot._client.write('edit_book', {
            new_book: Item.toNotch(book), signing: false, hand: 0
        });
    } else {
        // 1.18+: an empty page list wipes the book (still a book and quill).
        bot._client.write('edit_book', { hand: 0, pages: [] });
    }
}

async function clearHeldBookAndConfirm(bot) {
    const heldSlot = HOTBAR0 + (bot.quickBarSlot || 0);
    const event = `updateSlot:${heldSlot}`;
    let applied = false;
    const handler = () => { applied = true; };
    try { bot.inventory.on(event, handler); } catch (e) { /* ignore */ }
    try {
        writeClearToHeldBook(bot);
        for (let i = 0; i < 12 && !applied; i++) {
            await sleep(100);
        }
    } finally {
        try { bot.inventory.removeListener(event, handler); } catch (e) { /* ignore */ }
    }
    return applied;
}

// Creative fallback: replace the held book with a brand-new (empty) one. A
// fresh item has no page data, so it works on every version.
async function clearBookInCreative(bot) {
    if (!gameIsCreative(bot)) return false;
    try {
        const Item = require('prismarine-item')(bot.registry);
        const id = writableBookId(bot);
        if (id == null) return false;
        const heldSlot = HOTBAR0 + (bot.quickBarSlot || 0);
        await bot.creative.setInventorySlot(heldSlot, new Item(id, 1));
        return true;
    } catch (e) {
        return false;
    }
}

/**
 * Erase the content (all pages) of every book and quill in the inventory.
 *
 * @returns {Promise<{ok:boolean,message:string}>}
 */
async function clearBooks(bot, logger) {
    const id = writableBookId(bot);
    if (id == null) return { ok: false, message: '无法识别「书与笔」物品。' };
    if (!bot.inventory) return { ok: false, message: '无法读取背包。' };

    const slots = [];
    for (let i = 9; i <= 44; i++) {
        const it = bot.inventory.slots[i];
        if (it && it.type === id) slots.push(i);
    }
    const off = bot.inventory.slots[45];
    if (off && off.type === id) slots.push(45);
    if (!slots.length) return { ok: false, message: '背包里没有书与笔。' };

    logger.log('info', `准备清空 ${slots.length} 本书与笔的内容。`);
    let cleared = 0;
    for (const slot of slots) {
        const it = bot.inventory.slots[slot];
        if (!it || it.type !== id) continue;
        try {
            await holdBookInMainHand(bot, slot);
            let applied = await clearHeldBookAndConfirm(bot);
            if (!applied) applied = await clearBookInCreative(bot);
            if (applied) cleared++;
            else logger.log('warn', '清空书与笔：未收到服务器回执，可能被服务器/反作弊拦截。');
        } catch (e) {
            logger.error('清空书与笔失败: ' + (e && e.message ? e.message : e));
        }
    }
    if (cleared === 0) {
        return { ok: false, message: '清空失败（服务器未接受，或机器人未持有书与笔）。' };
    }
    return { ok: true, message: `已清空 ${cleared} 本书与笔的内容。` };
}


function formatBookTitle(template, number) {
    return String(template == null ? '' : template).replace(/\{number\}/g, String(number));
}

/**
 * Write `opts.pages` into book(s) and run the configured start/end actions.
 *
 * @param {object} bot        mineflayer bot (must have spawned)
 * @param {object} opts       { pages, startPage, bookStart, pagesPerBook,
 *                              signBook, titleTemplate, startText, endText,
 *                              endDrop, autoGetBook, shouldStop, onProgress }
 * @param {object} logger     { log(level,msg), error(msg) }
 * @param {function} sendChat (text) => void
 * @returns {Promise<{ok:boolean,message:string,nextPage:number,stopped:boolean}>}
 */
async function writeBooks(bot, opts, logger, sendChat) {
    const pages = Array.isArray(opts.pages) ? opts.pages.map((p) => String(p)) : [];
    if (!pages.length) return { ok: false, message: '没有可写入的页面。', nextPage: 0, stopped: false };

    const startText = String(opts.startText || '').trim();
    const endText = String(opts.endText || '').trim();
    const endDrop = !!opts.endDrop;
    const autoGetBook = opts.autoGetBook !== false;
    const signBook = !!opts.signBook;
    const titleTemplate = String(opts.titleTemplate || '');
    const shouldStop = typeof opts.shouldStop === 'function' ? opts.shouldStop : null;
    const onProgress = typeof opts.onProgress === 'function' ? opts.onProgress : null;

    let perBook = parseInt(opts.pagesPerBook, 10);
    if (!perBook || perBook < 1) perBook = 100;
    if (perBook > 100) perBook = 100;

    let startPage = parseInt(opts.startPage, 10);
    if (!startPage || startPage < 0) startPage = 0;
    if (startPage > pages.length) startPage = pages.length;
    let bookStart = parseInt(opts.bookStart, 10);
    if (!bookStart || bookStart < 1) bookStart = 1;

    if (startPage >= pages.length) {
        return { ok: true, stopped: false, nextPage: pages.length, message: '内容已全部写完。' };
    }

    const remaining = pages.length - startPage;
    const totalBooks = Math.ceil(remaining / perBook);
    logger.log('info', `准备写入书与笔：从第 ${startPage + 1} 页开始，共 ${pages.length} 页，本次 ${totalBooks} 本。`);
    logger.log('info', `书与笔：版本 ${bot.version || '?'}，游戏模式 ${(bot.game && bot.game.gameMode) || '?'}，${signBook ? '签名为成书' : '保持书与笔'}。`);

    // Pre-flight stock check: how many blank books are there, and are some
    // books already written (those must be skipped, not overwritten).
    const stock = scanBooks(bot, null);
    const blanks = stock.blank.length;
    logger.log('info', `书与笔库存：空白 ${blanks} 本${stock.filled.length ? `，另有 ${stock.filled.length} 本已写过（本次会跳过，不再覆盖）` : ''}；本次需要 ${totalBooks} 本。`);
    if (blanks < totalBooks) {
        const canWrite = blanks * perBook;
        const stopPage = Math.min(pages.length, startPage + Math.max(0, canWrite));
        const shortfall = totalBooks - blanks;
        logger.log('warn', `空白书与笔不够：只有 ${blanks} 本（约 ${blanks * perBook} 页），`
            + `写到第 ${stopPage} 页就会停下，还差约 ${shortfall} 本，请先补给机器人再继续。`);
    }
    if (startText) { try { sendChat(startText); } catch (e) { /* ignore */ } }

    const used = new Set();
    let done = 0;
    let dropped = 0;
    let dropFailed = 0;
    let stopped = false;
    let nextPage = startPage;
    try {
        for (let b = 0; b < totalBooks; b++) {
            if (shouldStop && shouldStop()) { stopped = true; break; }
            const isLast = b === totalBooks - 1;
            const from = startPage + b * perBook;
            const to = Math.min(from + perBook, pages.length);
            const bookPages = pages.slice(from, to);
            const bookNumber = bookStart + b;

            let slot = findBookSlot(bot, used);
            if (slot < 0 && autoGetBook && gameIsCreative(bot)) {
                slot = await createBookInCreative(bot);
            }
            if (slot < 0) {
                const leftPages = pages.length - nextPage;
                const leftBooks = Math.ceil(leftPages / perBook);
                const stockLeft = scanBooks(bot, used);
                const none = '背包里没有空白书与笔了。请先给机器人书与笔，再点「从未写入的地方开始写入」继续。';
                if (done === 0) {
                    return { ok: false, stopped: true, nextPage, message: none };
                }
                if (endText) { try { sendChat(endText); } catch (e) { /* ignore */ } }
                return {
                    ok: true, stopped: true, nextPage,
                    message: `已写入 ${done} 本；空白书与笔用完，还剩 ${leftPages} 页（约 ${leftBooks} 本）没写`
                        + (stockLeft.filled.length ? `（另有 ${stockLeft.filled.length} 本已写过，已跳过）` : '')
                        + `。补给后点「从未写入的地方开始写入」继续（下次从第 ${nextPage + 1} 页继续）。`
                };
            }
            used.add(slot);
            await holdBookInMainHand(bot, slot);
            // The book is now in the main hand; remember that slot too so a
            // failed drop cannot make us rewrite the same book.
            const heldSlot = HOTBAR0 + (bot.quickBarSlot || 0);
            used.add(heldSlot);

            const title = signBook ? formatBookTitle(titleTemplate, bookNumber) : undefined;
            let applied = await writePagesAndConfirm(bot, bookPages, title);
            if (!applied) {
                // Vanilla flow fallback: right-click the book so the server opens
                // it, then send the packet again.
                try { bot.activateItem(); } catch (e) { /* ignore */ }
                await sleep(300);
                applied = await writePagesAndConfirm(bot, bookPages, title);
            }
            if (!applied) {
                applied = await setBookNbtInCreative(bot, bookPages, title);
            }
            await sleep(150);
            if (!applied || !bookMatches(bot, bot.heldItem, bookPages, title)) {
                // Preserve the last confirmed position and keep this book for inspection.
                const held = bot.heldItem;
                let detail = '';
                try {
                    const comps = (held && held.components) || [];
                    detail = `[诊断] 手持物品 type=${held && held.type}(${held && held.name || '?'})`
                        + ` 组件=${comps.map((c) => c.type).join(',') || '无'}`
                        + ` 页数=${(bookPages || []).length}`;
                    const comp = comps.find((c) => String(c.type).includes('book_content'));
                    if (comp && comp.data) {
                        detail += ` 服务端页数=${(comp.data.pages || []).length}`
                            + ` 标题=${JSON.stringify(comp.data.rawTitle)}`
                            + ` 作者=${JSON.stringify(comp.data.author)}`;
                    }
                } catch (e2) { /* ignore */ }
                logger.log('warn', detail);
                const message = `已確認完成 ${done} 本；第 ${bookNumber} 本寫入未獲確認，已停止並保留續寫進度：下次從第 ${nextPage + 1} 頁繼續。請核對遊戲內書籍後重試。`;
                logger.log('warn', message);
                return { ok: false, stopped: true, nextPage, message };
            }
            done++;
            nextPage = to;
            if (onProgress) {
                try {
                    onProgress({ nextPage, nextBook: bookNumber + 1, done, total: totalBooks, signed: signBook });
                } catch (e) { /* ignore */ }
            }
            if (endDrop || !isLast) {
                if (await dropBook(bot, heldSlot, logger, `第 ${bookNumber} 本`)) dropped++;
                else dropFailed++;
            }
        }
        if (endText) { try { sendChat(endText); } catch (e) { /* ignore */ } }
        const finished = nextPage >= pages.length;
        const dropNote = dropFailed ? `（有 ${dropFailed} 本没能丢出去，书还在背包里）` : '';
        let message;
        if (!finished) {
            message = `已写入 ${done} 本（暂停/停止，已记录进度：下次从第 ${nextPage + 1} 页继续）${dropNote}。`;
        } else {
            message = `已写入书与笔：${pages.length} 页，共 ${done} 本${signBook ? '（成书）' : ''}`
                + (dropped ? `，已丢出 ${dropped} 本` : '') + `${dropNote}。`;
        }
        return { ok: true, stopped, nextPage, message };
    } catch (e) {
        const msg = (e && e.message) ? e.message : String(e);
        logger.error('写入书与笔出错: ' + msg);
        return {
            ok: done > 0, stopped, nextPage,
            message: done > 0 ? `已写入 ${done} 本，随后出错：${msg}` : `写入失败：${msg}`
        };
    }
}

module.exports = { writeBooks, clearBooks, scanBooks, writableBookPages, HOTBAR0 };
