package com.qingcheng.songmod;

import net.minecraft.client.gui.GuiGraphicsExtractor;
import net.minecraft.client.gui.components.Button;
import net.minecraft.client.gui.components.EditBox;
import net.minecraft.client.gui.screens.Screen;
import net.minecraft.network.chat.Component;

import java.util.List;

/**
 * 快捷按钮页（Minecraft 26.x）：读取 config/songmod.json 的 quickButtons，
 * 点按钮自动发送 /msg、/tell（带机器人名）或直接命令 / 聊天。
 * 顶部输入框可改触发头（如 [Bot]）：非 / 开头的命令会自动拼上这个头，关闭界面时保存。
 */
public class QuickButtonsScreen extends Screen {

    private static final int PANEL_TOP = 0xF21B2130;
    private static final int PANEL_BOTTOM = 0xF20D1017;
    private static final int HEADER_TOP = 0xFF24313F;
    private static final int HEADER_BOTTOM = 0xFF141A24;
    private static final int ACCENT = 0xFF58A6FF;
    private static final int TEXT = 0xFFE6EDF3;
    private static final int DIM = 0xFF8B949E;

    private List<SongConfig.QuickButton> buttons;
    private EditBox prefixBox;

    public QuickButtonsScreen() {
        super(Component.literal("快捷按钮"));
    }

    private int panelW() {
        return Math.min(440, Math.max(340, this.width - 24));
    }

    private int panelH() {
        return Math.min(340, Math.max(250, this.height - 24));
    }

    private int panelX() {
        return (this.width - panelW()) / 2;
    }

    private int panelY() {
        return (this.height - panelH()) / 2;
    }

    @Override
    protected void init() {
        super.init();
        SongConfig cfg = SongModClient.settings();
        buttons = cfg == null || cfg.quickButtons == null ? List.of() : cfg.quickButtons;
        int px = panelX();
        int py = panelY();
        int pw = panelW();

        prefixBox = new EditBox(this.font, px + 64, py + 40, 130, 18, Component.literal("[Bot]"));
        prefixBox.setMaxLength(24);
        prefixBox.setValue(cfg == null || cfg.triggerPrefix == null ? "" : cfg.triggerPrefix);
        prefixBox.setResponder(text -> {
            SongConfig c = SongModClient.settings();
            if (c != null) {
                c.triggerPrefix = text == null ? "" : text;
            }
        });
        addRenderableWidget(prefixBox);

        int cw = pw - 32;
        int cols = cw >= 330 ? 3 : 2;
        int gap = 6;
        int bw = (cw - (cols - 1) * gap) / cols;
        int bh = 20;
        int top = py + 68;
        int maxRows = Math.max(1, (panelH() - 68 - 58) / (bh + gap));
        int limit = Math.min(buttons.size(), cols * maxRows);
        for (int i = 0; i < limit; i++) {
            final SongConfig.QuickButton btn = buttons.get(i);
            int col = i % cols;
            int row = i / cols;
            addRenderableWidget(Button.builder(Component.literal(btn.name),
                            b -> SongModClient.sendQuickAction(btn))
                    .bounds(px + 16 + col * (bw + gap), top + row * (bh + gap), bw, bh).build());
        }
        addRenderableWidget(Button.builder(Component.literal("返回点歌台"),
                        b -> SongModClient.openScreen())
                .bounds(px + 16, py + panelH() - 30, 96, 18).build());
        addRenderableWidget(Button.builder(Component.literal("关闭"), b -> this.onClose())
                .bounds(px + pw - 16 - 56, py + panelH() - 30, 56, 18).build());
    }

    @Override
    public void onClose() {
        SongConfig c = SongModClient.settings();
        if (c != null) {
            if (prefixBox != null) {
                c.triggerPrefix = prefixBox.getValue();
            }
            c.validate();
            c.save();
        }
        super.onClose();
    }

    @Override
    public void extractBackground(GuiGraphicsExtractor gui, int mouseX, int mouseY, float delta) {
        super.extractBackground(gui, mouseX, mouseY, delta);
        try {
            drawPanel(gui);
        } catch (Throwable ignored) {
            // ignore
        }
    }

    @Override
    public void extractRenderState(GuiGraphicsExtractor gui, int mouseX, int mouseY, float delta) {
        super.extractRenderState(gui, mouseX, mouseY, delta);
        try {
            drawTexts(gui);
        } catch (Throwable ignored) {
            // ignore
        }
    }

    private void drawPanel(GuiGraphicsExtractor gui) {
        int px = panelX();
        int py = panelY();
        int pw = panelW();
        int ph = panelH();
        gui.fill(px - 4, py - 4, px + pw + 4, py + ph + 4, 0x2248B4FF);
        gui.fill(px - 2, py - 2, px + pw + 2, py + ph + 2, 0x88000000);
        gui.fillGradient(px, py, px + pw, py + ph, PANEL_TOP, PANEL_BOTTOM);
        gui.fillGradient(px, py, px + pw, py + 34, HEADER_TOP, HEADER_BOTTOM);
        gui.fill(px, py + 34, px + pw, py + 35, ACCENT);
        gui.fill(px, py, px + 3, py + ph, ACCENT);
    }

    private void drawTexts(GuiGraphicsExtractor gui) {
        int px = panelX();
        int py = panelY();
        int pw = panelW();
        gui.text(this.font, "§b⚡ §f快捷按钮", px + 14, py + 10, TEXT);
        gui.text(this.font, "§7触发头：", px + 16, py + 45, DIM);
        gui.text(this.font, "§8如 [Bot]，可留空", px + 200, py + 45, DIM);
        if (buttons == null || buttons.isEmpty()) {
            gui.centeredText(this.font, "§e还没有配置快捷按钮（config/songmod.json → quickButtons）",
                    px + pw / 2, py + panelH() / 2, TEXT);
        }
        gui.text(this.font, "§8触发头会拼在非 / 开头的命令前（如 签到 → [Bot]签到），关闭界面自动保存",
                px + 16, py + panelH() - 46, DIM);
        gui.text(this.font, "§8按钮在 config/songmod.json → quickButtons（name / command / mode: msg|tell / botName）",
                px + 16, py + panelH() - 36, DIM);
    }

    @Override
    public boolean isPauseScreen() {
        return false;
    }
}
