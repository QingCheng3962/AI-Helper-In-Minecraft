'use strict';

// 聊天行解析：公屏 / 私聊（/msg、/tell、/w）/ 公会格式。
// 返回 { player, content, isPrivate, guild } 或 null。

function isSelfTarget(target, selfName) {
    const t = String(target || '').trim().toLowerCase();
    if (t === 'me' || t === 'you' || t === '我') return true;
    const self = String(selfName || '').trim().toLowerCase();
    return !!(self && t === self);
}

function parseChat(message, selfName) {
    if (typeof message !== 'string' || !message) return null;

    // 私聊：原版 1.19+ 显示为 "[发送者 -> me] 内容"；
    // 有的服务端把接收者写成真实玩家名（"[发送者 -> 机器人名] 内容"）。
    let match = message.match(/^\[([^\[\]]{1,32}?)\s*->\s*([^\[\]]{1,32}?)\]\s*(.*)$/);
    if (match && isSelfTarget(match[2], selfName)) {
        return { player: match[1].trim(), content: match[3].trim(), isPrivate: true, guild: null };
    }

    // 私聊："Name whispers to you: 内容" / "Name 悄悄地对你说：内容"
    match = message.match(/^([A-Za-z0-9_]{1,16})\s+whispers to you:?\s*(.*)$/i);
    if (match) {
        return { player: match[1].trim(), content: match[2].trim(), isPrivate: true, guild: null };
    }
    match = message.match(/^\[?([A-Za-z0-9_]{1,16})\]?\s*悄悄(?:地)?对你说[:：]?\s*(.*)$/);
    if (match) {
        return { player: match[1].trim(), content: match[2].trim(), isPrivate: true, guild: null };
    }

    // Guild / public with » / > / : separator.
    // Allows an optional leading '|' and zero or more [title] prefixes,
    // e.g. "|[工会]Name » hi", "|Name » hi", "[工会]Name » hi", "Name » hi".
    match = message.match(/^\|?\s*((?:\[[^\]]*\]\s*)*)([A-Za-z0-9_]{1,16})\s*[»>:]\s*(.+)$/);
    if (match) {
        const prefix = match[1] || '';
        const gm = prefix.match(/\[([^\]]*)\]/);
        return {
            player: match[2].trim(),
            content: match[3].trim(),
            isPrivate: false,
            guild: gm ? gm[1].trim() : null
        };
    }

    // Standard vanilla: <player> content
    match = message.match(/^<([^>]{1,32})>\s*(.+)$/);
    if (match) {
        return { player: match[1].trim(), content: match[2].trim(), isPrivate: false, guild: null };
    }

    // [player] content  (player-like name to avoid matching system tags)
    match = message.match(/^\[([A-Za-z0-9_]{1,16})\]\s*(.+)$/);
    if (match) {
        return { player: match[1].trim(), content: match[2].trim(), isPrivate: false, guild: null };
    }

    return null;
}

module.exports = { parseChat, isSelfTarget };
