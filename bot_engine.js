'use strict';

// Headless mineflayer bot engine controlled by the Python app over stdio.
// Usage: node bot_engine.js <runtime-config.json>
// runtime config auth.type: "offline" | "littleskin" | "microsoft"
// Events (stdout, one JSON per line):
//   {"event":"log","level":..., "message":...}
//   {"event":"spawn","username":..., "players":[...]}
//   {"event":"chat","player":..., "content":..., "isPrivate":bool, "guild":...}
//   {"event":"actionBar","text":...}
//   {"event":"health","health":..., "food":...}
//   {"event":"kicked","reason":..., "loggedIn":bool}
//   {"event":"error","message":...}
//   {"event":"end","reason":...}
//   {"event":"chatSent","text":...}
//   {"event":"bookResult","ok":bool,"message":...}
//   {"event":"bookProgress","nextPage":int,"nextBook":int,"done":int,"total":int}
//   {"event":"msaCode","user_code":..., "verification_uri":...}
// Commands (stdin, one JSON per line):
//   {"type":"chat","text":...}
//   {"type":"setAutoeat","enabled":bool}
//   {"type":"setQuiz","enabled":bool}
//   {"type":"writeBook","pages":[...],"startPage":int,"bookStart":int,"signBook":bool,"titleTemplate":str,"startText":...,"endText":...,"endDrop":bool,"autoGetBook":bool,"pagesPerBook":int}
//   {"type":"clearBook"}
//   {"type":"bookControl","action":"stop"|"pause"}
//   {"type":"listPlayers"}   -> {"event":"players","players":[...]}   (在线玩家名单，群发私信用)
//   {"type":"ping"}
//   {"type":"quit"}

const fs = require('fs');
const readline = require('readline');

// --- 给外置登录(yggdrasil)的 HTTP 请求加 20s 硬超时 ---
// yggdrasil 用的是 node-fetch 且没设超时，皮肤站(sessionserver/join)挂掉时会一直挂住。
// 在加载 mineflayer（会间接加载 yggdrasil）之前，把 node-fetch 换成带 AbortSignal.timeout 的版本。
const AUTH_TIMEOUT_MS = parseInt(process.env.AAFM_AUTH_TIMEOUT_MS || '20000', 10) || 20000;
try {
    const nodeFetch = require('node-fetch');
    if (nodeFetch && !nodeFetch.__aafmTimeout && typeof AbortSignal !== 'undefined'
        && typeof AbortSignal.timeout === 'function') {
        const wrapped = function (url, options) {
            const opts = Object.assign({}, options || {});
            if (!opts.signal) {
                try { opts.signal = AbortSignal.timeout(AUTH_TIMEOUT_MS); } catch (e) { /* ignore */ }
            }
            return nodeFetch(url, opts);
        };
        Object.assign(wrapped, nodeFetch);
        wrapped.__aafmTimeout = true;
        wrapped.default = wrapped;
        require.cache[require.resolve('node-fetch')].exports = wrapped;
    }
} catch (e) { /* 没有 node-fetch 就跳过 */ }

const mineflayer = require('mineflayer');
const Vec3 = require('vec3');
const chatI18n = require('./chat_i18n.js');
let pathfinderPlugin = null, PathfinderGoals = null, PathfinderMovements = null;
try {
    const pf = require('mineflayer-pathfinder');
    pathfinderPlugin = pf.pathfinder;
    PathfinderGoals = pf.goals;
    PathfinderMovements = pf.Movements;
} catch (e) {
    log('warn', 'mineflayer-pathfinder 不可用，将退回 controlState 移动');
}

function emitEvent(obj) {
    process.stdout.write(JSON.stringify(obj) + '\n');
}

function log(level, message) {
    emitEvent({ event: 'log', level, message: String(message) });
}

function logError(message) {
    emitEvent({ event: 'log', level: 'error', message: String(message) });
}

function makeLogger() {
    return {
        info: (m) => log('info', m),
        warn: (m) => log('warn', m),
        error: (m) => log('error', m)
    };
}

// --- Chat parsing (server-specific formats + standard vanilla; see chat_parse.js) ---
const { parseChat } = require('./chat_parse');

// --- Config ---
const configPath = process.argv[2];
if (!configPath) {
    console.error('usage: node bot_engine.js <runtime-config.json>');
    process.exit(1);
}

let config;
try {
    config = JSON.parse(fs.readFileSync(configPath, 'utf8'));
} catch (e) {
    console.error('Failed to read runtime config: ' + e.message);
    process.exit(1);
}

const server = config.server || {};
const auth = config.auth || { type: 'offline' };
const quizCfg = config.quiz || {};
const autoEatCfg = config.autoeat || {};

// Mutable runtime toggles shared with quiz / autoeat
const runtime = {
    autoeat: { enabled: !!autoEatCfg.enabled },
    quiz: { enabled: !!quizCfg.enabled }
};

// --- Auth: offline / littleskin / microsoft ---
// Third-party yggdrasil (LittleSkin): reuse a stored yggdrasil session and point
// the join-validation (sessionserver) at the configured skin site.
function makeLittleSkinAuth(site) {
    const sessionServer = site + '/api/yggdrasil/sessionserver';
    return function littleskinAuth(client, options) {
        client.username = options.username;
        client.uuid = options.uuid;
        options.sessionServer = sessionServer;
        options.auth = 'mojang';
        client.session = options.loginSession;
        options.haveCredentials = true;
        options.connect(client);
    };
}

function stripTrailing(s) {
    return String(s == null ? '' : s).trim().replace(/\/+$/, '');
}

const botOptions = {
    host: server.host,
    port: server.port || 25565,
    username: auth.username || 'AI_Bot',
    version: server.version || undefined,
    viewDistance: server.viewDistance || 'tiny',
    brand: server.brand || 'aafm-python',
    hideErrors: true,
    logErrors: false,
    auth: 'offline'
};

if (auth.type === 'littleskin') {
    const site = stripTrailing(auth.site) || 'https://littleskin.cn';
    if (auth.session && auth.uuid) {
        botOptions.username = auth.username;
        botOptions.uuid = auth.uuid;
        botOptions.auth = makeLittleSkinAuth(site);
        botOptions.loginSession = auth.session;
        botOptions.accessToken = auth.session.accessToken;
        botOptions.clientToken = auth.session.clientToken;
        log('info', 'LittleSkin: ' + site + '  (user ' + auth.username + ')');
    } else {
        log('warn', 'LittleSkin 登录信息缺失，将以离线身份尝试进入。请先在 GUI 设置页完成 LittleSkin 登录。');
    }
} else if (auth.type === 'microsoft') {
    botOptions.auth = 'microsoft';
    botOptions.username = auth.username || 'MSA_Account';
    if (auth.profilesFolder) botOptions.profilesFolder = auth.profilesFolder;
    botOptions.onMsaCode = (data) => {
        const obj = Object.assign({ event: 'msaCode' }, data || {});
        emitEvent(obj);
        // Keep a plain-text copy in the log stream for console users too.
        log('info', '[正版登录] 请在浏览器打开 ' + (data && data.verification_uri || 'https://www.microsoft.com/link') +
            ' 并输入代码 ' + (data && data.user_code || '') + ' 完成微软账户授权。');
    };
    log('info', '正版登录(微软): 使用账户标识 ' + botOptions.username);
}

let bot;
try {
    bot = mineflayer.createBot(botOptions);
} catch (e) {
    logError('createBot failed: ' + (e && e.message));
    process.exit(1);
}

if (pathfinderPlugin) {
    try {
        bot.loadPlugin(pathfinderPlugin);
        bot.on('goal_reached', () => {
            stopMovement(true);
            emitEvent({ event: 'moveDone', reason: 'arrived' });
        });
        bot.on('path_update', (r) => {
            if (r && r.status === 'noPath') {
                stopMovement(true);
                emitEvent({ event: 'moveError', reason: 'no_path' });
            }
        });
    } catch (e) {
        log('warn', '加载 mineflayer-pathfinder 失败: ' + e.message);
        pathfinderPlugin = null;
    }
}

// --- Optional handlers (quiz / autoeat from the original small project) ---
let QuizHandler = null;
let AutoEat = null;
let VerifyHandler = null;
let quiz = null;
let autoEat = null;
let verify = null;

try {
    QuizHandler = require('./quiz').QuizHandler;
} catch (e) {
    logError('quiz module not available: ' + e.message);
}
try {
    AutoEat = require('./autoeat').AutoEat;
} catch (e) {
    logError('autoeat module not available: ' + e.message);
}
try {
    VerifyHandler = require('./verify').VerifyHandler;
} catch (e) {
    logError('verify module not available: ' + e.message);
}

const engineLogger = makeLogger();

// --- 扩展功能（v0.4.3）：Tweakeroo / TweakerMore / 自动钓鱼 / 容器区域 / 投影打印 ---
let FeatureManager = null;
let Printer = null;
try {
    FeatureManager = require('./features').FeatureManager;
} catch (e) {
    logError('features module not available: ' + e.message);
}
try {
    Printer = require('./printer').Printer;
} catch (e) {
    logError('printer module not available: ' + e.message);
}
let featureManager = null;
let printer = null;
if (FeatureManager) {
    try {
        featureManager = new FeatureManager(bot, {
            log: (level, message) => log(level, message),
            emit: (obj) => emitEvent(obj)
        });
        featureManager.applyConfig(config.features || {});
    } catch (e) {
        logError('features init: ' + e.message);
    }
}
if (Printer) {
    try {
        printer = new Printer(bot, {
            log: (level, message) => log(level, message),
            emit: (obj) => {
                // 打印开始/结束时同步 FeatureManager 的“打印中”标记，避免容器区域抢操作
                if (featureManager) {
                    if (obj && obj.event === 'printerResult') featureManager.setPrinterActive(false);
                }
                emitEvent(obj);
            },
            pathfinder: pathfinderPlugin
                ? { pathfinder: pathfinderPlugin, goals: PathfinderGoals, Movements: PathfinderMovements }
                : null
        });
    } catch (e) {
        logError('printer init: ' + e.message);
    }
}

if (QuizHandler) {
    const quizConfig = {
        quiz: {
            enabled: runtime.quiz.enabled,
            minDelay: quizCfg.minDelay,
            questionBank: quizCfg.questionBank
        },
        llm: config.llm || {}
    };
    const chatLog = { info: (m) => emitEvent({ event: 'quizLog', message: String(m) }) };
    try {
        quiz = new QuizHandler(bot, chatLog, engineLogger, quizConfig);
    } catch (e) {
        logError('quiz init: ' + e.message);
    }
}

if (AutoEat) {
    try {
        // Construct with enabled=false so the engine drives the health check itself.
        autoEat = new AutoEat(bot, engineLogger, { autoeat: { enabled: false } });
        autoEat.enabled = runtime.autoeat.enabled;
    } catch (e) {
        logError('autoeat init: ' + e.message);
    }
}

if (VerifyHandler) {
    try {
        verify = new VerifyHandler(bot, engineLogger, config);
        if (verify && verify.enabled) {
            log('info', '人机验证自动通过已启用。');
        }
    } catch (e) {
        logError('verify init: ' + e.message);
    }
}

// --- Bot events ---
let spawnDone = false;
let endEmitted = false;
let unlockTimer = null;
const chatQueue = [];
// 玩家加入/离开记录（聊天记录页用）：spawn 初始同步的玩家列表忽略，之后的变化才记
let playerPresenceKnown = new Set();
let presenceReadyAt = 0;

// Some mineflayer / minecraft-protocol combinations don't set `client.chat`
// when the server's configuration handshake is unusual (proxies, reconnects).
// Patch a working implementation so sending never throws.
function ensureClientChat() {
    try {
        if (!bot || !bot._client || typeof bot._client.chat === 'function') return;
        if (typeof bot._client._signedChat === 'function') {
            bot._client.chat = bot._client._signedChat;
        } else {
            bot._client.chat = (message) => {
                try {
                    bot._client.write('chat_message', {
                        message,
                        timestamp: BigInt(Date.now()),
                        salt: 0n,
                        signature: undefined,
                        offset: 0
                    });
                } catch (e) {
                    bot._client.write('chat', { message });
                }
            };
        }
        log('warn', '已为客户端补上 chat 发送接口。');
    } catch (e) { /* ignore */ }
}

function sendChat(text) {
    if (!text) return false;
    ensureClientChat();
    if (bot && typeof bot.chat === 'function'
        && bot._client && typeof bot._client.chat === 'function') {
        bot.chat(text);
        return true;
    }
    return false;
}

function ensureEnd(reason) {
    if (spawnDone || endEmitted) return;
    if (unlockTimer) { clearTimeout(unlockTimer); unlockTimer = null; }
    // 先记标记再发：之后 mineflayer 自己的 'end' 只做清理，不再重复上报。
    endEmitted = true;
    emitEvent({ event: 'end', reason: String(reason == null ? '' : reason) });
}

// --- Document -> book and quill (书与笔) ----------------------------------
const bookwriter = require('./bookwriter');

// Set when the GUI asks to pause/stop the current write; the writer checks it
// between books.
let bookStop = false;

async function handleWriteBook(cmd) {
    if (!spawnDone) {
        emitEvent({ event: 'bookResult', ok: false, message: '尚未进入服务器，无法写入书与笔。' });
        return;
    }
    bookStop = false;
    try {
        const result = await bookwriter.writeBooks(
            bot,
            {
                pages: cmd.pages,
                startPage: cmd.startPage,
                bookStart: cmd.bookStart,
                signBook: !!(cmd.signBook),
                titleTemplate: cmd.titleTemplate,
                startText: cmd.startText,
                endText: cmd.endText,
                endDrop: cmd.endDrop,
                autoGetBook: cmd.autoGetBook !== false,
                pagesPerBook: cmd.pagesPerBook,
                shouldStop: () => bookStop,
                onProgress: (progress) => emitEvent({
                    event: 'bookProgress',
                    nextPage: progress.nextPage,
                    nextBook: progress.nextBook,
                    done: progress.done,
                    total: progress.total,
                    signed: progress.signed
                })
            },
            {
                log: (level, message) => log(level, message),
                error: (message) => logError(message)
            },
            (text) => { try { sendChat(text); } catch (e) { /* ignore */ } }
        );
        emitEvent({
            event: 'bookResult',
            ok: !!(result && result.ok),
            stopped: !!(result && result.stopped),
            nextPage: (result && result.nextPage) || 0,
            message: (result && result.message) || ''
        });
    } catch (e) {
        const msg = (e && e.message) ? e.message : String(e);
        logError('写入书与笔出错: ' + msg);
        emitEvent({ event: 'bookResult', ok: false, message: '写入失败：' + msg });
    }
}

function handleBookControl(cmd) {
    const action = String((cmd && cmd.action) || 'stop');
    bookStop = true;
    log('info', '书与笔写入：收到' + (action === 'pause' ? '暂停' : '停止') + '请求，将在当前这本写完后停下。');
}


async function handleBookStock(cmd) {
    if (!spawnDone) {
        emitEvent({ event: 'bookStock', ok: false, message: '尚未进入服务器，读不到背包。', reqId: cmd.reqId || 0 });
        return;
    }
    try {
        const scan = bookwriter.scanBooks(bot, null);
        const pagesPerBook = parseInt(cmd.pagesPerBook, 10) > 0 ? parseInt(cmd.pagesPerBook, 10) : 100;
        emitEvent({
            event: 'bookStock',
            ok: true,
            blank: scan.blank.length,
            filled: scan.filled.length,
            pagesPerBook,
            reqId: cmd.reqId || 0,
            message: `背包里空白书与笔 ${scan.blank.length} 本`
                + (scan.filled.length ? `，已写过 ${scan.filled.length} 本（会跳过）` : '')
                + `；每本 ${pagesPerBook} 页，足够写 ${scan.blank.length * pagesPerBook} 页。`
        });
    } catch (e) {
        const msg = (e && e.message) ? e.message : String(e);
        emitEvent({ event: 'bookStock', ok: false, message: '读取背包失败：' + msg, reqId: cmd.reqId || 0 });
    }
}

async function handleClearBook() {
    if (!spawnDone) {
        emitEvent({ event: 'bookResult', ok: false, message: '尚未进入服务器，无法清空书与笔。' });
        return;
    }
    try {
        const result = await bookwriter.clearBooks(bot, {
            log: (level, message) => log(level, message),
            error: (message) => logError(message)
        });
        emitEvent({
            event: 'bookResult',
            ok: !!(result && result.ok),
            message: (result && result.message) || ''
        });
    } catch (e) {
        const msg = (e && e.message) ? e.message : String(e);
        logError('清空书与笔出错: ' + msg);
        emitEvent({ event: 'bookResult', ok: false, message: '清空失败：' + msg });
    }
}



// --- 服务器 [链接] 还原 & 成就广播校验（v0.4.5 意见 1/2） -----------------
// 服务器会把公屏的 http(s) 链接替换成「[链接]」文本，但原消息组件里通常保留了
// clickEvent(open_url)（参考 ChatTools 的点击事件预览）。只在系统/聊天组件 JSON
// 里提取 open_url，把对应 [链接] 还原成原链接文本；与机器人自己的混淆链接无关。
function _chatPlainText(node) {
    if (node == null) return '';
    if (typeof node === 'string' || typeof node === 'number') return String(node);
    if (Array.isArray(node)) return node.map(_chatPlainText).join('');
    if (typeof node !== 'object') return '';
    let out = '';
    if (typeof node.text === 'string' || typeof node.text === 'number') out += String(node.text);
    if (typeof node[''] === 'string' || typeof node[''] === 'number') out += String(node['']);
    if (typeof node.translate === 'string') {
        const args = Array.isArray(node.with) ? node.with
            : (Array.isArray(node.arguments) ? node.arguments : []);
        if (args.length) out += args.map(_chatPlainText).join(' ');
        else out += String(node.fallback || node.translate);
    }
    if (Array.isArray(node.extra)) out += node.extra.map(_chatPlainText).join('');
    return out;
}

function _clickOpenUrl(node) {
    if (!node || typeof node !== 'object') return '';
    const ce = node.clickEvent || node.click_event;
    if (!ce || typeof ce !== 'object') return '';
    const action = String(ce.action || '').toLowerCase();
    if (action !== 'open_url') return '';
    let val = ce.value != null ? ce.value : (ce.url != null ? ce.url : ce.uri);
    if (val && typeof val === 'object') {
        val = val.url != null ? val.url : (val.value != null ? val.value : val.uri);
    }
    const url = String(val || '').trim();
    return /^https?:\/\//i.test(url) ? url : '';
}

function _collectLinkUrls(node, inheritedUrl, out) {
    if (!node || out.length >= 40) return;
    if (Array.isArray(node)) {
        for (const item of node) _collectLinkUrls(item, inheritedUrl, out);
        return;
    }
    if (typeof node !== 'object') return;
    const own = _clickOpenUrl(node);
    const url = own || inheritedUrl;
    if (url) {
        for (const field of ['text', '']) {
            const val = node[field];
            if (typeof val === 'string' && val.includes('[链接]')) {
                const n = val.split('[链接]').length - 1;
                for (let i = 0; i < n && out.length < 40; i++) out.push(url);
            }
        }
    }
    for (const key of ['with', 'arguments', 'extra']) {
        if (Array.isArray(node[key])) _collectLinkUrls(node[key], url, out);
    }
}

function _restoreLinkPlaceholders(text, urls) {
    if (!urls || !urls.length) return text;
    let i = 0;
    return String(text).replace(/\[链接\]/g, () => urls[i++] || '[链接]');
}

function extractAdvancement(json) {
    let found = null;
    const walk = (node, depth) => {
        if (found || !node || depth > 24) return;
        if (Array.isArray(node)) {
            for (const item of node) walk(item, depth + 1);
            return;
        }
        if (typeof node !== 'object') return;
        const tr = typeof node.translate === 'string' ? node.translate : '';
        const m = /^chat\.type\.advancement\.(task|goal|challenge)$/.exec(tr);
        if (m) {
            const args = Array.isArray(node.with) ? node.with
                : (Array.isArray(node.arguments) ? node.arguments : []);
            const player = _chatPlainText(args[0]).trim();
            let title = '';
            try { title = chatI18n.translateAdvancementTitle(args[1]); } catch (e) { title = ''; }
            if (!title) title = _chatPlainText(args[1]).trim();
            if (/^[A-Za-z0-9_]{1,16}$/.test(player) && title) {
                found = { player, title, kind: m[1] };
                return;
            }
        }
        for (const key of ['with', 'arguments', 'extra']) {
            if (Array.isArray(node[key])) walk(node[key], depth + 1);
        }
    };
    walk(json, 0);
    return found;
}

bot.on('message', (jsonMsg, position) => {
    if (position === 'game_info') return;
    const jsonObj = jsonMsg && jsonMsg.json ? jsonMsg.json : null;
    let raw = jsonMsg.toString();
    // toString() 会剥掉 § 颜色代码；toMotd() 保留原版颜色。
    let formatted = raw;
    try {
        if (jsonMsg && typeof jsonMsg.toMotd === 'function') formatted = jsonMsg.toMotd();
    } catch (e) { formatted = raw; }
    // 把服务器过滤后的 [链接] 按组件 clickEvent(open_url) 还原成原链接（仅用于展示/聊天记录）
    try {
        const urls = [];
        _collectLinkUrls(jsonObj, '', urls);
        if (urls.length) {
            raw = _restoreLinkPlaceholders(raw, urls);
            formatted = _restoreLinkPlaceholders(formatted, urls);
        }
    } catch (e) { /* ignore */ }
    emitEvent({ event: 'message', raw, formatted });

    if (quiz) quiz.onChat(raw);

    const chat = parseChat(raw, (bot && bot.username) || '');
    if (chat) {
        if (chat.player && bot.username && chat.player.toLowerCase() === bot.username.toLowerCase()) return;
        // 服务端实测时，聊天内容直接由 Node 解析一次，避免 Python -> stdin 链路丢命令。
        if (handleLocalBotCommand(chat.content) || handleLocalBotCommand(raw)) {
            log('info', '本地移动指令：' + chat.content);
        }
        emitEvent({
            event: 'chat',
            player: chat.player,
            content: chat.content,
            isPrivate: !!chat.isPrivate,
            guild: chat.guild,
            raw: raw,
            formatted: formatted
        });
        return;
    }
    // Anything that is not a player chat (server announcements, command
    // output, join/leave/death messages, plugin text...) is surfaced so the
    // user can see it in the log instead of being silently dropped.
    let sysZh = '';
    try { sysZh = chatI18n.translateSpecialMessage(jsonObj); } catch (e) { sysZh = ''; }
    if (sysZh) {
        // 加入/离开/死亡/成就广播等系统消息：翻成中文并让聊天记录页强制收录
        emitEvent({ event: 'serverMessage', raw: sysZh, formatted: sysZh, forceChatLog: true });
    } else if (raw && raw.trim()) {
        emitEvent({ event: 'serverMessage', raw: raw, formatted: formatted });
    }
    // 只认真正带 chat.type.advancement.* translate 的系统广播，玩家手打文本不会命中
    try {
        const adv = extractAdvancement(jsonObj);
        if (adv) emitEvent({ event: 'advancement', player: adv.player, title: adv.title, kind: adv.kind });
    } catch (e) { /* ignore */ }
});

bot.on('actionBar', (jsonMsg) => {
    const text = jsonMsg.toString();
    if (!text || text === ' ') return;
    emitEvent({ event: 'actionBar', text });
    if (quiz) quiz.onActionBar(text);
});

bot.once('spawn', () => {
    spawnDone = true;
    ensureClientChat();
    if (unlockTimer) { clearTimeout(unlockTimer); unlockTimer = null; }
    try {
        playerPresenceKnown = new Set(Object.keys(bot.players || {}));
        presenceReadyAt = Date.now() + 3000;
    } catch (e) { /* ignore */ }
    emitEvent({ event: 'spawn', username: bot.username, players: Object.keys(bot.players) });
    while (chatQueue.length) {
        const queued = chatQueue.shift();
        if (sendChat(queued)) emitEvent({ event: 'chatSent', text: queued });
    }
});

// 玩家加入/离开：服务器的系统广播一般也会被 message 翻译后记录，这里对没有广播
// 加入/离开消息的服务器兜底；同文本 3 秒内由 Python 聊天记录去重。
bot.on('playerJoined', (player) => {
    try {
        const name = player && player.username ? String(player.username) : '';
        if (!name || !spawnDone || name === ((bot && bot.username) || '')) return;
        if (Date.now() < presenceReadyAt) { playerPresenceKnown.add(name); return; }
        if (playerPresenceKnown.has(name)) return;
        playerPresenceKnown.add(name);
        const text = name + '加入了游戏';
        emitEvent({ event: 'serverMessage', raw: text, formatted: text, forceChatLog: true });
    } catch (e) { /* ignore */ }
});

bot.on('playerLeft', (player) => {
    try {
        const name = player && player.username ? String(player.username) : '';
        if (!name || !spawnDone || name === ((bot && bot.username) || '')) return;
        const known = playerPresenceKnown.has(name);
        playerPresenceKnown.delete(name);
        if (!known || Date.now() < presenceReadyAt) return;
        const text = name + '退出了游戏';
        emitEvent({ event: 'serverMessage', raw: text, formatted: text, forceChatLog: true });
    } catch (e) { /* ignore */ }
});

bot.on('kicked', (reason, loggedIn) => {
    const msg = typeof reason === 'string' ? reason : JSON.stringify(reason);
    emitEvent({ event: 'kicked', reason: msg, loggedIn: !!loggedIn });
    ensureEnd('kicked');
});

// 把「外置登录 / 网络服务」类错误归类成友好提示，避免一屏看不懂的原始报错。
// 典型来源：yggdrasil 包在 LittleSkin sessionserver 返回 5xx(HTML) 时抛出的
// "Response is not JSON. Status code: 504"。
function friendlyError(raw, name) {
    const m = String(raw || '');
    const n = String(name || '');
    if (/AbortError/i.test(n) || /aborted|timed?\s?out|timeout/i.test(m)) {
        return {
            kind: 'timeout',
            message: '外置登录 / 网络请求超时（对方服务太慢或不可达），不是你的问题',
        };
    }
    if (/Response is not JSON/i.test(m)
        || /Status code:\s*5\d\d/i.test(m)
        || /HTTP\s*5\d\d/i.test(m)
        || /\b50[0-9]\b/.test(m)) {
        return {
            kind: 'http5xx',
            message: '外置登录 / 会话服务返回 5xx（对方服务暂时不可用，不是你的问题）',
        };
    }
    if (/(ECONNREFUSED|ETIMEDOUT|EAI_AGAIN|ENOTFOUND|socket hang up|fetch failed|network error|getaddrinfo)/i.test(m)) {
        return {
            kind: 'network',
            message: '连接服务失败（网络超时 / 对方不可达）',
        };
    }
    return null;
}

bot.on('error', (e) => {
    const raw = e && e.message ? e.message : String(e);
    const friendly = friendlyError(raw, e && e.name);
    if (friendly) {
        // 交给 Python 去做退避重试 + 明确提示
        emitEvent({ event: 'serviceError', kind: friendly.kind,
                    message: friendly.message, detail: raw });
    } else {
        emitEvent({ event: 'error', message: raw });
    }
    // Unlock the UI if we fail before ever reaching spawn (auth / connect errors).
    if (!spawnDone && unlockTimer == null) {
        unlockTimer = setTimeout(() => ensureEnd('error'), 1500);
    }
});

bot.on('end', (reason) => {
    const firstEnd = !endEmitted;
    endEmitted = true;
    stopMovement();
    if (autoEat) autoEat.stop();
    if (featureManager) { try { featureManager.stop(); } catch (e) { /* ignore */ } }
    if (printer) { try { printer.stop(); } catch (e) { /* ignore */ } }
    if (unlockTimer) { clearTimeout(unlockTimer); unlockTimer = null; }
    // ensureEnd() 已经上报过（连接/认证阶段失败）时只做清理，避免 Python 收到两次 end。
    if (firstEnd) emitEvent({ event: 'end', reason: reason == null ? '' : String(reason) });
});

bot.on('health', () => {
    emitEvent({ event: 'health', health: bot.health, food: bot.food });
    if (autoEat) autoEat._check();
});

// --- Movement (mineflayer control states) ---
let moveTimer = null;
let moveInterval = null;
let moveStartedAt = 0;

function stopMovement(quiet) {
    if (moveTimer) { clearTimeout(moveTimer); moveTimer = null; }
    if (moveInterval) { clearInterval(moveInterval); moveInterval = null; }
    try {
        if (bot && bot.pathfinder && typeof bot.pathfinder.stop === 'function') {
            bot.pathfinder.stop();
        }
    } catch (e) { /* ignore */ }
    try {
        if (bot) {
            ['forward', 'back', 'left', 'right', 'jump', 'sprint'].forEach((k) => {
                bot.setControlState(k, false);
            });
        }
    } catch (e) { /* ignore */ }
    if (!quiet) emitEvent({ event: 'moveDone', reason: 'stopped' });
}

function moveDirection(direction, durationMs) {
    if (!bot || !bot.entity) {
        emitEvent({ event: 'moveError', reason: 'not_spawned' });
        return;
    }
    stopMovement(true);
    try {
        if (!bot.physicsEnabled) {
            bot.physicsEnabled = true;
            log('warn', 'Bot 物理已自动开启，否则不会移动。');
        }
    } catch (e) { /* ignore */ }

    const ms = Math.max(200, Math.min(10000, Number(durationMs) || 1200));
    const states = {
        forward: ['forward'], back: ['back'], left: ['left'], right: ['right'],
        left_forward: ['left', 'forward'], right_forward: ['right', 'forward'],
        left_back: ['left', 'back'], right_back: ['right', 'back']
    };
    const keys = states[direction] || states.forward;

    // 优先 pathfinder：真实寻路比单纯 controlState 稳，能绕开障碍。
    if (pathfinderPlugin && PathfinderGoals && PathfinderMovements && bot.pathfinder) {
        try {
            const yaw = Number(bot.entity.yaw) || 0;
            const dirVec = (() => {
                switch (direction) {
                    case 'back': return { x: Math.sin(yaw), z: -Math.cos(yaw) };
                    case 'left': return { x: Math.cos(yaw), z: Math.sin(yaw) };
                    case 'right': return { x: -Math.cos(yaw), z: -Math.sin(yaw) };
                    case 'left_forward': return { x: -Math.sin(yaw) + Math.cos(yaw), z: Math.cos(yaw) + Math.sin(yaw) };
                    case 'right_forward': return { x: -Math.sin(yaw) - Math.cos(yaw), z: Math.cos(yaw) - Math.sin(yaw) };
                    case 'left_back': return { x: Math.sin(yaw) + Math.cos(yaw), z: -Math.cos(yaw) + Math.sin(yaw) };
                    case 'right_back': return { x: Math.sin(yaw) - Math.cos(yaw), z: -Math.cos(yaw) - Math.sin(yaw) };
                    default: return { x: -Math.sin(yaw), z: Math.cos(yaw) };
                }
            })();
            const dist = Math.max(2.5, Math.min(18, ms / 1000 * 3.0));
            const pos = bot.entity.position;
            const target = { x: pos.x + dirVec.x * dist, y: Math.floor(pos.y), z: pos.z + dirVec.z * dist };
            bot.pathfinder.setMovements(new PathfinderMovements(bot));
            bot.pathfinder.setGoal(new PathfinderGoals.GoalNear(target.x, target.y, target.z, 1));
            moveStartedAt = Date.now();
            emitEvent({ event: 'moveStarted', direction: direction, durationMs: ms,
                        physics: !!bot.physicsEnabled, pos: bot.entity.position, mode: 'pathfinder' });
            moveTimer = setTimeout(() => {
                stopMovement(true);
                emitEvent({ event: 'moveDone', reason: 'duration', direction: direction });
            }, ms + 800);
            return;
        } catch (e) {
            log('warn', 'pathfinder 移动失败，退回 controlState: ' + e.message);
            stopMovement(true);
        }
    }

    keys.forEach((key) => bot.setControlState(key, true));
    moveStartedAt = Date.now();
    emitEvent({ event: 'moveStarted', direction: direction, durationMs: ms,
                physics: !!bot.physicsEnabled, pos: bot.entity.position, mode: 'control' });
    moveTimer = setTimeout(() => {
        stopMovement(true);
        emitEvent({ event: 'moveDone', reason: 'duration', direction: direction });
    }, ms);
}

function walkTo(x, z) {
    if (!bot || !bot.entity) {
        emitEvent({ event: 'moveError', reason: 'not_spawned' });
        return;
    }
    stopMovement(true);
    const targetX = Number(x);
    const targetZ = Number(z);
    if (!Number.isFinite(targetX) || !Number.isFinite(targetZ)) {
        emitEvent({ event: 'moveError', reason: 'bad_coords' });
        return;
    }
    moveStartedAt = Date.now();

    if (pathfinderPlugin && PathfinderGoals && PathfinderMovements && bot.pathfinder) {
        try {
            const pos = bot.entity.position;
            bot.pathfinder.setMovements(new PathfinderMovements(bot));
            bot.pathfinder.setGoal(new PathfinderGoals.GoalNear(targetX, Math.floor(pos.y), targetZ, 1));
            emitEvent({ event: 'moveStarted', direction: 'walkTo', x: targetX, z: targetZ, mode: 'pathfinder' });
            moveTimer = setTimeout(() => {
                stopMovement(true);
                emitEvent({ event: 'moveDone', reason: 'timeout', x: targetX, z: targetZ });
            }, 30000);
            return;
        } catch (e) {
            log('warn', 'pathfinder 坐标移动失败，退回 controlState: ' + e.message);
            stopMovement(true);
        }
    }

    emitEvent({ event: 'moveStarted', direction: 'walkTo', x: targetX, z: targetZ, mode: 'control' });
    moveInterval = setInterval(() => {
        try {
            if (!bot || !bot.entity) { stopMovement(true); return; }
            const pos = bot.entity.position;
            const dist = Math.hypot(targetX - pos.x, targetZ - pos.z);
            if (dist <= 1.2) {
                stopMovement(true);
                emitEvent({ event: 'moveDone', reason: 'arrived', x: targetX, z: targetZ });
                return;
            }
            if (Date.now() - moveStartedAt > 30000) {
                stopMovement(true);
                emitEvent({ event: 'moveDone', reason: 'timeout', x: targetX, z: targetZ });
                return;
            }
            bot.lookAt(new Vec3(targetX, pos.y, targetZ), true);
            bot.setControlState('forward', true);
        } catch (e) {
            stopMovement(true);
            emitEvent({ event: 'moveError', reason: String((e && e.message) || e) });
        }
    }, 250);
}

function handleLocalBotCommand(content) {
    const text = String(content || '').replace(/[&§][0-9a-fk-or]/gi, '').trim();
    const m = text.match(/(?:^|[\s>»:：])\[Bot\]\s*(.+)$/i);
    if (!m) return false;
    const body = m[1].trim();
    if (!body) return false;
    if (body === '停止' || body === '停下' || body === '停' || body.toLowerCase() === 'stop') {
        stopMovement();
        emitEvent({ event: 'moveDone', reason: 'stopped' });
        return true;
    }
    const dirs = {
        '向前': 'forward', '前进': 'forward', '前': 'forward',
        '向后': 'back', '后退': 'back', '后': 'back',
        '向左': 'left', '左': 'left', '向右': 'right', '右': 'right',
        '左后': 'left_back', '左前': 'left_forward',
        '右后': 'right_back', '右前': 'right_forward'
    };
    const dm = body.match(/^(向前|前进|向后|后退|向左|向右|左后|右后|左前|右前|前|后|左|右)(?:\s*(\d+(?:\.\d+)?)\s*秒)?$/);
    if (dm) {
        moveDirection(dirs[dm[1]] || 'forward', dm[2] ? Number(dm[2]) * 1000 : 1200);
        return true;
    }
    const cm = body.match(/(?:走到|前往|移动到|移动至|去)\s*x?\s*[=:：]?\s*(-?\d+(?:\.\d+)?)\s*[,，\s]+z?\s*[=:：]?\s*(-?\d+(?:\.\d+)?)/i);
    if (cm) {
        walkTo(Number(cm[1]), Number(cm[2]));
        return true;
    }
    return false;
}

function collectBotState() {
    if (!bot || !bot.entity || !bot.entity.position) return null;
    const p = bot.entity.position;
    const yaw = Number(bot.entity.yaw) || 0;
    const pitch = Number(bot.entity.pitch) || 0;
    const dx = -Math.sin(yaw);
    const dz = Math.cos(yaw);
    let facing = 'south';
    if (Math.abs(dx) > Math.abs(dz)) facing = dx > 0 ? 'east' : 'west';
    else facing = dz > 0 ? 'south' : 'north';
    const facingZh = { north: '北', south: '南', east: '东', west: '西' }[facing];
    let time = bot.time || {};
    let timeOfDay = Number(time.timeOfDay);
    if (!Number.isFinite(timeOfDay)) timeOfDay = 0;
    let isDay = time.isDay;
    if (isDay === undefined) isDay = (timeOfDay % 24000) < 13000;
    const dim = String((bot.game && bot.game.dimension) || 'minecraft:overworld');
    return {
        x: Number(p.x), y: Number(p.y), z: Number(p.z),
        block: { x: Math.floor(p.x), y: Math.floor(p.y), z: Math.floor(p.z) },
        yaw, pitch, facing, facingZh,
        dimension: dim,
        gameMode: String((bot.game && bot.game.gameMode) || ''),
        timeOfDay, day: Number(time.day) || 0, isDay: !!isDay,
        username: bot.username || '',
        health: Number(bot.health) || 0,
        food: Number(bot.food) || 0
    };
}

// --- Stdin commands ---
const rl = readline.createInterface({ input: process.stdin, terminal: false });

function handleCommand(cmd) {
    switch (cmd.type) {
        case 'chat': {
            const text = String(cmd.text || '');
            if (!text) return;
            if (!spawnDone) {
                // Not in play state yet: queue and send right after spawn.
                chatQueue.push(text);
                if (chatQueue.length > 50) chatQueue.shift();
                log('info', '消息已排队（等待进入服务器后发送）。');
                return;
            }
            if (sendChat(text)) {
                emitEvent({ event: 'chatSent', text });
            } else {
                logError('发送失败：客户端聊天接口未就绪。');
            }
            break;
        }
        case 'setAutoeat':
            runtime.autoeat.enabled = !!cmd.enabled;
            if (autoEat) autoEat.setEnabled(runtime.autoeat.enabled);
            log('info', 'AutoEat ' + (runtime.autoeat.enabled ? 'enabled' : 'disabled'));
            break;
        case 'setQuiz':
            runtime.quiz.enabled = !!cmd.enabled;
            if (quiz) quiz.setEnabled(runtime.quiz.enabled);
            log('info', 'Quiz ' + (runtime.quiz.enabled ? 'enabled' : 'disabled'));
            break;
        case 'writeBook':
            handleWriteBook(cmd).catch((e) => logError(
                'writeBook: ' + (e && e.message ? e.message : e)));
            break;
        case 'bookControl':
            handleBookControl(cmd);
            break;
        case 'bookStock':
            handleBookStock(cmd).catch((e) => logError(
                'bookStock: ' + (e && e.message ? e.message : e)));
            break;
        case 'clearBook':
            handleClearBook().catch((e) => logError(
                'clearBook: ' + (e && e.message ? e.message : e)));
            break;
        case 'listPlayers':
            try {
                const names = Object.keys((bot && bot.players) || {})
                    .filter((n) => n && n !== (bot && bot.username));
                emitEvent({ event: 'players', players: names, reqId: cmd.reqId || 0 });
            } catch (e) {
                emitEvent({ event: 'players', players: [], reqId: cmd.reqId || 0 });
            }
            break;
        case 'move':
            moveDirection(String(cmd.direction || 'forward'), cmd.durationMs);
            break;
        case 'walkTo':
            walkTo(cmd.x, cmd.z);
            break;
        case 'stopMove':
            stopMovement();
            break;
        case 'setFeatures':
            try {
                if (featureManager) featureManager.applyConfig(cmd.features || {});
            } catch (e) {
                logError('setFeatures: ' + ((e && e.message) || e));
            }
            break;
        case 'printerStart':
            if (!printer) {
                emitEvent({ event: 'printerResult', ok: false, stopped: false, message: '投影打印模块不可用。' });
                break;
            }
            try {
                const r = printer.start(cmd.job || {});
                if (r && r.ok) {
                    if (featureManager) featureManager.setPrinterActive(true);
                    emitEvent({ event: 'printerProgress', mode: (cmd.job && cmd.job.mode) || 'print',
                                done: 0, total: 0, placed: 0, skipped: 0, missing: 0, failed: 0 });
                } else {
                    emitEvent({ event: 'printerResult', ok: false, stopped: false,
                                message: (r && r.message) || '无法开始打印。' });
                }
            } catch (e) {
                emitEvent({ event: 'printerResult', ok: false, stopped: false,
                            message: '启动打印失败：' + ((e && e.message) || e) });
            }
            break;
        case 'printerControl':
            try {
                if (printer) {
                    const action = String(cmd.action || 'stop');
                    if (action === 'pause') printer.pause();
                    else if (action === 'resume') printer.resume();
                    else printer.stop();
                }
            } catch (e) {
                logError('printerControl: ' + ((e && e.message) || e));
            }
            break;
        case 'printerAnswer':
            try {
                if (printer) printer.answer(!!cmd.skip);
            } catch (e) { /* ignore */ }
            break;
        case 'reportState':
            try {
                emitEvent({ event: 'botState', state: collectBotState(), reqId: cmd.reqId || 0 });
            } catch (e) {
                emitEvent({ event: 'botState', state: null, reqId: cmd.reqId || 0,
                            message: String((e && e.message) || e) });
            }
            break;
        case 'ping':
            emitEvent({ event: 'pong' });
            break;
        case 'quit':
            try { if (bot) bot.end('quit'); } catch (e) { /* ignore */ }
            process.exit(0);
            break;
        default:
            log('warn', 'Unknown command: ' + cmd.type);
    }
}

rl.on('line', (line) => {
    line = line.trim();
    if (!line) return;
    let cmd;
    try {
        cmd = JSON.parse(line);
    } catch (e) {
        logError('Bad command: ' + line);
        return;
    }
    try {
        handleCommand(cmd);
    } catch (e) {
        logError('Command error: ' + e.message);
    }
});

log('info', 'Bot engine started. Waiting for spawn...');
