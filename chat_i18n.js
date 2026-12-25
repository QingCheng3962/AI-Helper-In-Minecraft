'use strict';

// 常用系统消息中文翻译（加入/离开/死亡/成就广播）+ 成就标题中文名。
// 数据表 chat_lang_zh.js 由 Minecraft zh_cn 语言文件生成。
const LANG = require('./chat_lang_zh.js');

const SPECIAL_RE = /^(multiplayer\.player\.(joined|left)|death\..+|chat\.type\.advancement\.(task|goal|challenge))$/;

function stripColor(text) {
    return String(text == null ? '' : text).replace(/\u00a7./g, '');
}

function formatTemplate(tpl, args) {
    let out = stripColor(tpl);
    const list = Array.isArray(args) ? args : [];
    if (!list.length) return out;
    const hasPositional = /%\d+\$s/.test(out);
    if (hasPositional) {
        out = out.replace(/%(\d+)\$s/g, (m, n) => {
            const idx = Number(n) - 1;
            return idx >= 0 && idx < list.length ? String(list[idx]) : '';
        });
    }
    let seq = 0;
    out = out.replace(/%s/g, () => (seq < list.length ? String(list[seq++]) : ''));
    out = out.replace(/%%/g, '%');
    return out;
}

function translateNode(node, depth) {
    if (depth == null) depth = 0;
    if (depth > 16 || node == null) return '';
    if (typeof node === 'string' || typeof node === 'number') return String(node);
    if (Array.isArray(node)) return node.map((x) => translateNode(x, depth + 1)).join('');
    if (typeof node !== 'object') return '';
    let out = '';
    if (typeof node.translate === 'string') {
        const args = Array.isArray(node.with) ? node.with
            : (Array.isArray(node.arguments) ? node.arguments : []);
        const rendered = args.map((x) => translateNode(x, depth + 1));
        const tpl = Object.prototype.hasOwnProperty.call(LANG, node.translate) ? LANG[node.translate] : null;
        if (tpl != null) {
            out += formatTemplate(tpl, rendered);
        } else if (node.fallback != null) {
            out += translateNode(node.fallback, depth + 1);
        } else if (rendered.length) {
            out += rendered.join(' ');
        } else {
            out += stripColor(node.translate);
        }
    } else {
        if (typeof node.text === 'string' || typeof node.text === 'number') out += String(node.text);
        if (typeof node[''] === 'string' || typeof node[''] === 'number') out += String(node['']);
    }
    if (Array.isArray(node.extra)) out += node.extra.map((x) => translateNode(x, depth + 1)).join('');
    return out;
}

function containsSpecial(node, depth) {
    if (depth == null) depth = 0;
    if (depth > 16 || node == null) return false;
    if (Array.isArray(node)) return node.some((x) => containsSpecial(x, depth + 1));
    if (typeof node !== 'object') return false;
    if (typeof node.translate === 'string' && SPECIAL_RE.test(node.translate)) return true;
    for (const key of ['with', 'arguments', 'extra']) {
        if (Array.isArray(node[key]) && node[key].some((x) => containsSpecial(x, depth + 1))) return true;
    }
    return false;
}

/** 若消息是加入/离开/死亡/成就广播等系统消息，返回翻译后的中文文本；否则返回 ''。 */
function translateSpecialMessage(json) {
    if (!json || !containsSpecial(json, 0)) return '';
    return translateNode(json).trim();
}

/** 把成就标题组件翻成中文（未知 key 会退回 fallback 文本）。 */
function translateAdvancementTitle(node) {
    return translateNode(node).trim();
}

module.exports = {
    LANG,
    stripColor,
    formatTemplate,
    translateNode,
    translateSpecialMessage,
    translateAdvancementTitle,
};
