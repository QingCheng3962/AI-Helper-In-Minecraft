package com.qingcheng.songmod;

import net.minecraft.network.chat.ClickEvent;
import net.minecraft.network.chat.Component;
import net.minecraft.network.chat.ComponentContents;
import net.minecraft.network.chat.MutableComponent;
import net.minecraft.network.chat.Style;
import net.minecraft.network.chat.contents.PlainTextContents;

import java.net.URI;
import java.util.List;

/**
 * 聊天里的「[链接]」还原（v0.4.5 意见 2）。
 *
 * <p>服务器会把公屏 http(s) 链接替换成 {@code [链接]} 文本，但原消息组件里的
 * {@code clickEvent(open_url)} 通常还在（参考 ChatTools 的点击事件预览）。
 * 这里只在样式带 open_url 点击事件时把对应的 {@code [链接]} 换回原 URL 文本，
 * 并保留原有样式/点击事件；和机器人自己的混淆链接编码无关。</p>
 */
public final class ChatLinkRestorer {
    private ChatLinkRestorer() {
    }

    public static Component restore(Component message) {
        if (message == null) {
            return null;
        }
        try {
            String full = message.getString();
            if (full == null || !full.contains("[链接]")) {
                return message;
            }
            Component rebuilt = rebuild(message, null);
            if (rebuilt != null) {
                return rebuilt;
            }
            // 非纯文本组件（少数翻译/记分板组件）回退为整行文本替换
            String url = clickUrl(message.getStyle());
            if (url == null || url.isEmpty()) {
                url = findFirstUrl(message);
            }
            MutableComponent fallback = Component.literal(replaceLinks(full, url));
            fallback.setStyle(message.getStyle());
            return fallback;
        } catch (Throwable ignored) {
            return message;
        }
    }

    private static Component rebuild(Component comp, String inheritedUrl) {
        if (comp == null) {
            return Component.empty();
        }
        Style style = comp.getStyle();
        String ownUrl = clickUrl(style);
        String url = (ownUrl != null && !ownUrl.isEmpty()) ? ownUrl : inheritedUrl;
        ComponentContents contents = comp.getContents();
        MutableComponent out;
        if (contents instanceof PlainTextContents) {
            String raw = ((PlainTextContents) contents).text();
            out = Component.literal(replaceLinks(raw, url));
            if (style != null) {
                out.setStyle(style);
            }
        } else {
            String own = contents == null ? "" : comp.getString();
            if (own == null || own.isEmpty()) {
                out = Component.empty();
                if (style != null) {
                    out.setStyle(style);
                }
            } else {
                return null;
            }
        }
        List<Component> siblings = comp.getSiblings();
        if (siblings != null) {
            for (Component sibling : siblings) {
                Component kid = rebuild(sibling, url);
                if (kid == null) {
                    return null;
                }
                out.append(kid);
            }
        }
        return out;
    }

    private static String replaceLinks(String text, String url) {
        if (text == null || !text.contains("[链接]") || url == null || url.isEmpty()) {
            return text == null ? "" : text;
        }
        return text.replace("[链接]", url);
    }

    private static String findFirstUrl(Component comp) {
        if (comp == null) {
            return "";
        }
        String own = clickUrl(comp.getStyle());
        if (own != null && !own.isEmpty()) {
            return own;
        }
        List<Component> siblings = comp.getSiblings();
        if (siblings != null) {
            for (Component child : siblings) {
                String u = findFirstUrl(child);
                if (u != null && !u.isEmpty()) {
                    return u;
                }
            }
        }
        return "";
    }

    /** 从 Style 的 ClickEvent 里取 open_url 链接（兼容 1.21.x 的 getValue 与 26.x 的 OpenUrl.uri()）。 */
    private static String clickUrl(Style style) {
        if (style == null) {
            return "";
        }
        try {
            ClickEvent ce = style.getClickEvent();
            if (ce == null) {
                return "";
            }
            String action = "";
            try {
                Object act = ce.getClass().getMethod("action").invoke(ce);
                action = String.valueOf(act);
            } catch (Throwable ignored) {
                try {
                    Object act = ce.getClass().getMethod("getAction").invoke(ce);
                    action = String.valueOf(act);
                } catch (Throwable ignored2) {
                    action = "";
                }
            }
            String al = action.toLowerCase();
            if (!al.contains("open_url")) {
                return "";
            }
            String value = "";
            try {
                Object v = ce.getClass().getMethod("getValue").invoke(ce);
                value = v == null ? "" : String.valueOf(v);
            } catch (Throwable ignored) {
                try {
                    Object v = ce.getClass().getMethod("value").invoke(ce);
                    value = v == null ? "" : String.valueOf(v);
                } catch (Throwable ignored2) {
                    try {
                        Object v = ce.getClass().getMethod("uri").invoke(ce);
                        value = v instanceof URI ? v.toString() : (v == null ? "" : String.valueOf(v));
                    } catch (Throwable ignored3) {
                        value = "";
                    }
                }
            }
            value = value.trim();
            String low = value.toLowerCase();
            return (low.startsWith("http://") || low.startsWith("https://")) ? value : "";
        } catch (Throwable ignored) {
            return "";
        }
    }
}
