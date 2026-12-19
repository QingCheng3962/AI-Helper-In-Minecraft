<p align="right"><a href="README.md">简体中文</a> · <b>English</b></p>

# AI Helper In Minecraft

**Current version: v0.4.4** (SemVer; all historical version labels were rewritten — see the mapping table in the [changelog](#changelog))

A "client-less" Minecraft AI player: it never opens the game itself. A GUI drives a mineflayer engine to join a server, and a large language model powers the in-game chat behaviour.

- **Portable single-file exe (since v0.4.4, no installer needed)**: download `AI-Helper-In-Minecraft-*-Client-*.exe` and **double-click to run** — on first launch it extracts to `%LOCALAPPDATA%\AI-Helper-In-Minecraft` and starts automatically (bundles Python / Node runtimes, all dependencies, song-Mod / server-plugin jars, and **SnowLuma**); no setup wizard, no extra installation; see [installer/README.md](installer/README.md).
- The front end is a Python tkinter GUI with multiple tabs: **Settings / AI Config / Player Config / Roster / QQ Relay / Reconnect·Kick / Appearance / Log**. The Node.js (mineflayer) engine handles the connection and protocol in the background.
- Supports **Offline / LittleSkin / Premium (Microsoft account)** login.
- Automatic re-login when a session expires (LittleSkin auto-opens the browser OAuth flow and reconnects when done).
- Optional extras kept from the old Cubex bot: Quiz auto-answer, AutoEat.

> For learning and personal use only. Please read the [Disclaimer](#disclaimer) before using it.

## Features

- Three login modes
  - **Offline**: enter any name to join an offline-mode server.
  - **LittleSkin**: skin site URL / OAuth Client ID / Secret / callback port are configurable (defaults to littleskin.cn). `3rdparty_auth.js` performs the OAuth login and stores the yggdrasil session in `auth_profile.json`.
  - **Premium (Microsoft)**: `msa_auth.js` uses the device-code flow; credentials are cached locally for silent sign-in afterwards.
- AI player chat (OpenAI-compatible endpoints; Anthropic also supported)
  - System prompt + reusable templates, context window, max reply messages / max chars per message.
  - Trigger replies: multiple triggers separated by commas. A lone `[Name]` trigger is matched as a **literal** (auto-escaped, case-insensitive); anything else is treated as a full regex. Matching runs against the **full raw chat line** (channel / prefix / title included); any hit triggers a reply.
  - Auto reply, scheduled reply and cooldown settings.
  - Message filter regex and player blacklist.
  - Optional image generation (posts the image URL into chat).
- QQ group relay (OneBot 11): with SnowLuma / NapCat / Lagrange / go-cqhttp as the gateway, group messages are relayed into server chat as `&7&o[group][nick]: text`; supports forward and reverse WebSocket, image / video links served by the built-in HTTP server, and an optional website API (`/api/qq/messages`, `/api/qq/images`, `/api/qq/stream`, `/health`).
- MC → QQ relay: a public chat line starting with a trigger (default `[sentQ]`) is sent to the group, with `[sentQ:group] text`, real `@QQ number` mentions, cooldown, colour-code stripping and success/failure receipts.
- Document to book: upload `.docx` / `.doc` / `.txt`, auto-wrap and paginate, and let the bot write it into **book and quill** (optionally signed), with progress tracking, resume and pause / stop.
- In-game song requests: the **mc-song-mod** client mod plays the song that the bot resolved and private-messaged back — only the requester hears it, and the server needs no plugin (an optional ZMusic server plugin is included for servers you control).
- Minecraft chat receipt printer: print only player chat to a Windows thermal printer (ESC/POS + GBK, 58/80 mm, per-minute cap, preview mode).
- Extras: port scanner with Minecraft Server List Ping, daily check-in with fortune levels, chat quiz with rewards, affinity system, chat-log website with vanilla colours, and the switchable SQLite / MySQL storage.
- Auto re-login: when a LittleSkin session becomes invalid (e.g. "Invalid access token"), it launches the login flow automatically and reconnects.
- Auto reconnect & kick handling (**Reconnect·Kick** tab): when the connection ends by itself (drop / kick) the bot reconnects after a configurable delay, up to a configurable number of attempts (reset on a successful spawn). After being kicked and reconnecting it can send `/lobby` automatically. Clicking **Disconnect** manually never triggers a reconnect.
- Appearance (**Appearance** tab): pick a PNG / JPG as the window background image and dim it; the text theme can be **Auto (from background brightness)** / light background with black text / dark background with white text.
- **Extended features (v0.4.3, "扩展功能" tab)**: behaviour-style features from the reference client mods (Tweakeroo / TweakerMore / XPlus-AutoFish / MiniHUD / Litematica Printer / Chat Heads) ported to the headless bot: auto-fishing (`[Bot]开始自动钓鱼` / `[Bot]关闭自动钓鱼`), **schematic printer** (pick a `.litematic`, set load x/y/z and rotation; print / mine / fill / drain-fluid modes, 7 iteration orders, creative auto-fly or survival scaffolding with cleanup, GUI dialog asking whether to skip an erroneous block), **container area** (two corners + container type such as chest/barrel/shulker box, loops to take/restock items), **MiniHUD reports** (`[Bot]坐标` / `[Bot]史莱姆区块` / `[Bot]时间`; slime chunks match vanilla Java `Random`), **player avatars** on the chat-log site, plus Tweakeroo/TweakerMore behaviours (fast attack/use, auto tool/weapon switch, elytra fireworks, permanent sneak/sprint, auto respawn, safe AFK, auto clean/fill container, etc.). Every feature has a master switch and a "配置" settings dialog.
- **QQ group account binding / group check-in / activity points (v0.4.4)**: in the QQ group, send `绑定游戏账号 <game ID>`, `解绑游戏账号`, `换绑游戏账号 <new game ID>` with the "QQ trigger" (`toolTrigger` on the QQ Relay tab, e.g. `[Bot]`); one game account can be bound to one QQ only, unbinding has a 10-minute cooldown before the next binding and changing the bound account requires 2 hours since the last binding (all configurable). `签到` checks in for the bound game account (reward delivered in game, reusing the in-game check-in settings) and grants activity points; `积分` shows the balance and `兑换 <amount>` converts points into in-game coins (default 1 point = 1 coin, payout command defaults to `/pay`, configurable); `帮助菜单` lists every available command and expands `[QQ触发词]` to the configured trigger. Bindings, points and every message / cooldown / switch live in the new section under "杂项 → 每日签到". In-game `[Bot]Help` / `[提示词]帮助` now DMs a single configurable link (defaults to the player guide; edit it in the "游戏内 Help" section below).
- **Affinity upgrades (v0.4.4)**: `[trigger]好感度` now also shows the **check-in tier**; chat adds a random **+1–3** per reply, song requests add **+2**, video recommendations add **+2** (gains and cooldowns configurable); affinity has a **configurable cap** (default 1000, 0 = unlimited) that defines **check-in tiers** (cap 100 → 5 tiers, 1000 → 10 tiers, 10000 → 1000 tiers), and daily check-in **coins and item counts** scale linearly with the tier (lowest tier 0%, top tier defaults to **+100% = double**, configurable) — the higher your affinity, the bigger the check-in reward. Everything lives in the "杂项 → 好感度" block.
- **Player guide**: players send `[trigger]help` in game (trigger configurable) or `[Bot]Help` and the bot DMs a single configurable link (no more long menu wall; set link and text under "杂项 → 游戏内 Help", defaulting to the GitHub page below); the complete guide (song requests, affinity, video picks, lucky value, FAQ, server-owner config map) is readable on GitHub at **[help-player.md](https://github.com/QingCheng3962/AI-Helper-In-Minecraft/blob/main/docs/help-player.md)**, with a copy at [`docs/help-player.md`](docs/help-player.md).

## Changelog

> Versioning follows SemVer (`MAJOR.MINOR.PATCH`). **Only the two latest releases are kept here** (v0.4.4 and v0.4.3); everything from v0.4.2 back to v0.1.0 lives in [docs/更新日志_EN.md](docs/更新日志_EN.md) (Chinese: [docs/更新日志.md](docs/更新日志.md)). Historical labels were rewritten as `v1.0 → v0.1.0`, `v2.0 → v0.2.1`, `v2.1 → v0.2.2`, `v3.0 → v0.3.0`, `v3.1 → v0.3.0.1`, `v3.2.0 → v0.3.0.2` (the last two are display-only, not valid SemVer; old tags and published releases stay untouched).

### v0.4.4

- **Bind a game account in the QQ group**: send `绑定游戏账号 <game ID>` / `解绑游戏账号` / `换绑游戏账号 <new game ID>` with the "QQ trigger" (`toolTrigger` on the QQ Relay tab, e.g. `[Bot]`). Defaults (all editable in the GUI under "杂项 → QQ 群绑定"): one game account can be bound to one QQ only; after unbinding, the QQ cannot bind another account for 10 minutes; changing the bound account requires 2 hours (120 minutes) since the last binding, and the timer restarts after a change. Bindings live in a standalone **`qq_bindings.db`** (table `qq_bindings` with plain columns `qq / game_id / bound_at / unbound_at / nick`, easy to inspect or edit with any SQLite tool; existing rows in the old `data.db` `qq_bindings` table are migrated once and the old table is kept; MySQL mode is unchanged and still writes `data_qq_bindings`).
- **QQ group check-in + activity points**: `[trigger]签到` in the group checks in with the bound game account, **reusing the in-game daily check-in reward** (coins / items / texts) and granting extra activity points (10–20 random by default, configurable); `[trigger]积分` shows the balance and its coin value; `[trigger]兑换 <amount>` (or `全部` for everything) converts points into in-game coins at the configured rate (default 1 point = 1 coin), with a configurable payout command (default `pay {player} {value}`, e.g. `eco give ...`). Points are stored per game account (lower-cased) in `qq_points`; if the payout is not delivered the points are refunded, and if the outcome is unknown the deduction stands and is logged. Each game account counts once per day (shared `daily.db` with the in-game check-in). Successful QQ group check-ins and point exchanges are also **announced in the in-game public chat** (configurable via "签到公屏喊话 / 兑换公屏喊话" under "杂项 → QQ 群绑定"; placeholders `{sender}` `{qq}` `{player}` `{points}` `{value}` `{balance}` `{streak}` `{total}`).
- **QQ help menu**: `[trigger]帮助菜单` (also `帮助` / `菜单` / `help` etc.) lists the available commands; every `[QQ触发词]` in the menu is **expanded to the configured trigger** (e.g. `[Bot]在线玩家`, `[Bot]签到`).
- **New QQ binding / check-in / points config block (both GUIs)**: under "杂项 → 每日签到" there is a new "QQ 群绑定游戏账号 / 群签到 / 活跃积分" block: master switch, unbind cooldown (minutes), change-bind cooldown (minutes), check-in points min / max, exchange rate, payout command, and texts for bind / unbind / change / not-bound / check-in points / points query / exchange success / feature off / in-game check-in announcement / in-game exchange announcement — all configurable; the whole block can be switched off (commands reply with the off text).
- **In-game Help now sends a configurable link**: `[Bot]Help` / `[提示词]帮助` no longer floods a long menu; it DMs one "text + link" message. Link and text are configured in the "游戏内 Help" block right below "QQ 群绑定" on the Misc tab (defaults to the GitHub page of `docs/help-player.md`, can be any doc / web page).
- **`senderId` added to the QQ engine event**: the `qqMessage` event from `qq_engine.js` now carries the sender's QQ number, so binding / check-in / points are keyed by the real QQ number instead of a renameable group nickname; the QQ Relay tab now labels it "QQ 触发词" with command examples.
- **Affinity matters more (daily check-in scales with affinity tiers)**: a configurable **affinity cap** (`affinity.maxScore`, default 1000, 0 = unlimited) stops scores from growing past the cap; check-in tiers derive from the cap (≤100 → 5 tiers; ≤1000 → 10 tiers; larger → one tier per 10 points, e.g. 10000 → 1000 tiers), or set manually with `affinity.tierCount` (default 0 = auto). Check-in **coins and item counts** scale linearly with the tier: lowest tier 0%, top tier = `misc.checkinAffinityBoostPercent` (default 100 = double, set 0 to disable), middle tiers in between; the check-in text gains `{tier}` / `{tiers}` / `{affinity}` / `{affinity_boost}` placeholders.
- **Chat affinity is now a random +1–3**: each AI reply adds a random amount between `affinity.chatGainMin` and `chatGainMax` (default 1–3; 5-minute chat cooldown, daily-first bonus still applies) instead of a fixed +1.
- **Video recommendations also grant affinity**: after an in-game `[trigger]视频推荐` successfully delivers a batch, the requester gains `affinity.videoGain` (default 2, `videoCooldownSeconds` default 60 s); QQ-side requests do not count; song requests stay at +2.
- **Both GUIs gain an "好感度" block on the Misc tab** (below Lucky Value, above Daily Check-in): enable switch, cap, chat gain min/max, chat cooldown, song gain, video gain and cooldown, daily bonus, check-in tier count and top-tier bonus (%) — all editable; the `[trigger]好感度` reply now also shows the current check-in tier and coin/item bonus.
- **AIHelperPaper server plugin rewrite (v0.4.4, `E://something//项目//个人博客//pl`)**: the Paper plugin now fully takes over the old headless bot's in-game and QQ-group features without requiring a mineflayer bot: in-game features become **slash commands** (`/菜单`, `/绑定QQ <QQ>`, `/解绑QQ`, `/换绑QQ <QQ>`, `/签到`, `/积分`, `/兑换 <amount>`, `/点歌 <song>`, `/切歌`, `/停止点歌`, `/幸运值`, `/运势`, `/好感度 [player]`, `/视频推荐`, `/帮助`) while legacy `[Bot]xxx` chat text still works (consumed, not broadcast); `/菜单` opens a **Chest GUI** menu (check-in / song / next / stop / video / fortune / lucky / affinity / bind / unbind / change QQ / points / exchange / help / close); affinity, daily check-in (tier boost), fortune, lucky value, Bilibili video recommendations (five sources, shared cooldown rotations), points and exchange are all implemented in the plugin with `config.yml` switches/texts; AI chat replies now also grant affinity (in-game and QQ groups, random 1–3 with configurable cooldown).
- **ZMusic protocol for server-side song requests**: `/点歌` (or chat `[点歌]song`) searches NetEase (optional cookie for 320k) and pushes playback directly to online players running the **ZMusic client Mod** using the **ZMusic v5 protocol** (`zmusic:packet` channel: `client.hello`/`server.hello`, `server.play`/`server.stop`); configurable broadcast / requester-only, `/切歌` plays the next search result, `/停止点歌` stops; successful requests grant +2 affinity.
- **In-game QQ binding (v0.4.4)**: `/绑定QQ <QQ>`, `/解绑QQ`, `/换绑QQ <new QQ>` follow the same rules as the QQ group (one game account per QQ; 10-minute unbind cooldown; re-bind allowed only after 120 minutes, all configurable); data lives in the plugin data folder: QQ bindings use a standalone SQLite database **`bindings.db`** (table `bindings` with plain columns `qq / game / bound_at / unbound_at / nick`, plus `game_cooldowns`; an existing `bindings.yml` is imported on first start and backed up as `bindings.yml.bak`), while the rest stay in `points.yml` / `daily.yml` / `affinity.yml`.
- **QQ group check-in / point exchange announced in game**: after a successful group check-in or point exchange the plugin also broadcasts a line to the in-game public chat (`qq.checkin-broadcast-text` / `qq.exchange-broadcast-text` in the plugin `config.yml`; placeholders `{sender}` `{qq}` `{player}` `{points}` `{value}` `{balance}` `{streak}` `{total}`).
- **Direct OneBot 11 forward-WebSocket connection to NapCat / SnowLuma**: with `qq.enabled` + `qq.ws-url` + `qq.token`, group commands (`绑定游戏账号 / 解绑游戏账号 / 换绑游戏账号 / 签到 / 积分 / 兑换 / 帮助菜单 / 在线玩家 / 视频 / 音乐`) and QQ-side AI chat (counted toward the bound account's affinity) are handled by the plugin itself; trigger word, allowed groups, cooldowns, points range, exchange rate and all texts live in the plugin `config.yml` (`qq` / `game` sections).
- **Client Mod quick-buttons page (v0.4.4, both 1.21.1–1.21.11 and 26.x)**: a "快捷按钮" button on the song screen opens the quick-buttons page; entries come from `quickButtons` in `config/songmod.json` (`name`, `command`, `mode`: `msg` or `tell`, `botName`); clicking sends `/msg <botName> <command>` or `/tell <botName> <command>`; with an empty bot name it runs `/` commands or sends the text as chat; defaults: 签到 / 运势 / 幸运值 / 积分 / 菜单; all 15 version jars were rebuilt as 0.4.4.
- **Portable exe build (v0.4.4)**: `installer/build_installer.py` now produces a self-extracting portable exe (`Portable.cs`): double-click extracts once to `%LOCALAPPDATA%\AI-Helper-In-Minecraft` and launches `AIHelper.exe` (supports `/D=dir`, `/FORCE`, `/SELFTEST`), bundling **SnowLuma** (source `D://SnowLuma-v1.14.22-win-x64`, excluding `config/logs/data/cache`), 15 song Mod jars and the `AIHelperPaper` server jar.
- **Standalone QQ binding `.db` + in-game announcement for group check-in / exchange (v0.4.4)**: on the Python side QQ bindings moved from `data.db` to a standalone `qq_bindings.db` (plain columns, migrated once, old table kept, MySQL mode unchanged); the plugin replaced `bindings.yml` with a SQLite `bindings.db` (sqlite-jdbc shaded; legacy `bindings.yml` imported and backed up as `bindings.yml.bak`); successful QQ group check-ins and point exchanges are now announced in the in-game public chat (two new GUI fields "签到公屏喊话 / 兑换公屏喊话", plugin keys `qq.checkin-broadcast-text` / `qq.exchange-broadcast-text`).
- Tests: 336 Python tests pass (47 new in v0.4.4: 23 QQ-binding tests — bind / uniqueness / 10-minute unbind cooldown / 120-minute change cooldown / change edge cases / feature switch / group check-in reward and points / points query / exchange rate and multiple validation / refund when not sent / unknown outcome / help-menu trigger expansion / in-game Help link / config clamping and round-trip — plus 5 for the standalone `qq_bindings.db`, one-time legacy migration and in-game broadcast of check-in / exchange; plus 19 in `tests/test_affinity_v044.py` — tier rules and boundaries, linear boost, cap clamping, video cooldown and counter, random chat range and cooldown, video grant and disabling, check-in coin/item scaling by tier, text placeholders, affinity query tier display, config validation and round-trip); Node: 8 `qq_engine.test.js` (with `senderId` assertion), 20 `printer.test.js`, 3 `chat_parse.test.js`.

### v0.4.3

- **New "扩展功能" (Extended Features) tab in both GUIs (CustomTkinter + legacy tkinter)**: behaviour-style features from the reference Fabric mods (Tweakeroo / TweakerMore / XPlus-AutoFish / MiniHUD / Litematica Printer / Chat Heads) are ported to the headless mineflayer bot. Each feature has a master switch and a "配置" dialog; `config.json` gains a `features` section.
- **Auto-fishing**: `[Bot]开始自动钓鱼` / `[Bot]关闭自动钓鱼`; watches bubble particles near the bobber to detect a bite, then reels in, recasts, handles timeouts and equips a fishing rod automatically.
- **Schematic printer (Litematica Printer port)**: pick a `.litematic` in the GUI and enter load x/y/z plus rotation (0/90/180/270, rotating block facing too); Python parses the schematic into absolute coordinates and forwards block states (facing / half / axis) to Node. Supports **print / mine / fill / drain-fluid** modes, 7 iteration orders (bottom-up, top-down, left-right, right-left, front-back, back-front, nearest). **Placement accuracy**: `bot._genericPlace` with an exact click point (`delta`) and `forceLook:'ignore'`, the bot settles first (clears control states, waits for ground contact and near-zero velocity), picks the reference face from the block state (top slabs only click a bottom face or the upper half of a side face, stairs choose stance/half by schematic facing, logs pick faces by axis), **skips references whose line of sight is blocked by other blocks**, sneaks while clicking next to interactive blocks like chests, waits for server confirmation and verifies the result (digs and re-places when facing/half/axis is wrong), moves away or digs when the target cell is occupied or inside the bot's body, repositions or defers to the next pass when no reference is usable (up to 5 passes, no holes). **Automatic foot support**: in survival it places a block under the bot whenever it is unsupported (optionally a chosen block name, or a "foot support coordinate x,y,z" to walk to first), and only removes scaffolding outside the schematic area afterwards; missing blocks are fetched from containers in the "容器区域" area, opening them and walking back. Creative auto-flies and conjures blocks, survival walks via `mineflayer-pathfinder` (`goto`) and scaffolds when out of reach. A GUI dialog (via `printerAsk`) asks whether to skip a block on error or when neither inventory nor containers have the material. **`/lobby` and proactive reconnect are suspended while printing** so the bot is not teleported away mid-print; duplicate starts are rejected and every failure is logged; pause/resume/stop and progress display included.
- **Container area**: enter two corner coordinates and a container type (chest / barrel / shulker box / ender chest / hopper / all); a resident loop scans the area at a configurable interval, takes matching items into the bot's inventory and puts matching items back, optionally closing the window afterwards.
- **MiniHUD reports**: `[Bot]坐标` (dimension + coordinates + facing), `[Bot]时间` (in-game time / day / phase + real system time), `[Bot]史莱姆区块` (DMs all slime chunks within a 10-chunk radius of the current chunk, matching vanilla Java `Random` chunk-for-chunk; world seed is set in the config). Templates for all three are editable.
- **Chat-log avatars (Chat Heads style)**: every player message on `/chat` gets the player's head - like the Chat Heads mod, the **8x8 face is cut from the player's skin and the hat overlay is composited on top**. The bot looks up the skin by username on a skin site (LittleSkin Yggdrasil API by default, configurable), downloads the 64x64 skin and renders a 32x32 PNG **locally**, served at `/chat/avatar/<player>.png` (no external avatar host, no blocking issues); players without a skin get a built-in default head. **Enabled by default**; turn it off or set an external URL template (`{player}` / `{size}`) under "扩展功能 -> 聊天记录玩家头像".
- **Tweakeroo / TweakerMore behaviour ports**: fast / hold / periodic attack, fast / hold / periodic use, auto best-tool switch, auto weapon switch, broken-tool swap, hand restock, elytra swap, mid-air firework boost, pick-before-place, aim lock, permanent sneak/sprint, auto respawn, safe AFK, auto clean container, auto fill container, auto put-back items, etc. (render-only or input-only tweaks such as freecam and gamma override are not ported).
- **Web site: home page + unified plain style**: new landing page at `/` (cards for the wiki `/wiki`, server chat archive `/chat`, and QQ group images `/pic`); `/pic` and the home page share the plain light Minecraft-Wiki style (white background, dark text, blue links, grey borders, no dark gradients or animations); **the chat pages (`/chat`, `/chat/<date>`) use a grey-brown paper background** (list card `#f1ece2`, dark brown text) and automatically darken over-bright Minecraft colour codes (white / yellow / bright green) both when rendering and when live-appending, so announcements are never invisible; all pages share cross-page navigation in the top bar. Page templates `aafm_py/home.html`, `wiki.html`, `chat_template.html` and their generators are committed to the repo; runtime data (chat logs, images, configs) is never committed.
- **Private messages (/msg, /tell) trigger `[Bot]` features**: players can DM the bot with `/msg <bot> [Bot]坐标`, `/tell <bot> [Bot]开始自动钓鱼`, etc. to run every `[Bot]` function (movement / fishing / coords / time / slime chunks / help / fortune / check-in and prompt commands); replies go back privately via `/msg` according to the channel used, and `[Bot]xxx` sent privately never enters AI chat. Public chat behaviour is unchanged. Node chat parsing now lives in `chat_parse.js` and recognises `[player -> me]`, `[player -> BotName]`, `X whispers to you:` and `X 悄悄地对你说：` formats.
- Tests: 289 Python tests pass (46 new v0.4.3 tests: feature registry and config round-trip, `.litematic` parsing / cross-boundary bit packing / rotation, slime chunks checked against Java output, chat-head skin cropping / hat overlay / default head / route, `[Bot]` commands, printer job construction and state forwarding, foot-support options, no `/lobby` while printing, home page and site style, Minecraft colour dimming, private-message triggers); plus Node tests: 3 private-message parsing tests in `tests/chat_parse.test.js` and 20 printer tests in `tests/printer.test.js` covering walking / container pickup / placement accuracy (line-of-sight blocking, slab halves, stair facing, log axis, sneaking next to interactive blocks, retry after server rejection, dig-and-replace on wrong block, body occupancy, multi-pass deferral, foot support coordinate / chosen block).


## Project Layout

```
.
├─ main.py                # Entry point (GUI)
├─ aafm_py/               # Python side: GUI, config, controller, AI player
│  ├─ gui_ctk.py          #   New CustomTkinter UI (default entry)
│  ├─ gui.py              #   Original full tkinter UI (python main.py --legacy)
│  ├─ portscan.py         #   Port scan + Minecraft status (version / MOTD / players)
│  ├─ links.py            #   Support ticket / dev blog / repo links
│  ├─ controller.py       #   Controller (events, runtime config, auto reconnect, kick handling, NapCat)
│  ├─ ai_player.py        #   Trigger / context / filter logic of the AI player
│  ├─ docbook.py          #   .docx/.doc/.txt parsing and page pagination
│  ├─ log_saver.py        #   Log persistence (logs/yyyy_mm_dd_第N次.txt)
│  ├─ netease.py          #   NetEase: search / 320k link / QR login / VIP check / link & id parsing
│  ├─ config.py           #   Config models (config.json / mcai_chat.json, incl. storage)
│  ├─ llm.py              #   OpenAI-compatible / Anthropic client
│  ├─ storage.py          #   data.db: KV / affinity / prompt templates / QQ accounts / activity points (qq_points); QQ bindings in standalone qq_bindings.db
│  ├─ dbbackend.py        #   Storage layer: local SQLite or MySQL, dialect translation, auto schema, local→MySQL import
│  ├─ dailydb.py          #   daily.db: fortune / check-in / streaks / daily rotation
│  ├─ quiz.py             #   Quiz questions and records (quiz.db)
│  ├─ chatlog.py          #   Chat log (daily jsonl + /chat page)
│  ├─ receipt_printer.py  #   ESC/POS chat receipt printer
│  ├─ roster.py           #   Player roster
│  ├─ updater.py          #   Update check for NapCat and the app
│  ├─ photo_server.py     #   Built-in HTTP server: home `/`, /wiki, /chat, /pic, /pic_http/ and QQ image APIs
│  ├─ home.html           #   Site home page (cards: wiki / server chat / QQ group images, plain Wiki style)
│  ├─ wiki.html           #   Player & owner wiki single page (/wiki)
│  ├─ chat_template.html  #   Chat-log page template (/chat and /chat/<date>)
│  ├─ affinity.py         #   Affinity data (data.db affinity table: score / chat·song·video counters / cap / tier & check-in boost)
│  ├─ bilibili.py         #   Video picks: anime / home / hot / rank / favourites
│  ├─ features.py         #   Extended-feature registry & config (v0.4.3: auto-fish / printer / container area / MiniHUD / Tweakeroo·TweakerMore ports)
│  ├─ litematic.py        #   .litematic parsing (NBT + BitArray packing), rotation and absolute coordinates
│  ├─ hud.py              #   MiniHUD reports: coords / time / slime chunks (Java Random algorithm)
│  ├─ bot_engine.py       #   Manages the mineflayer subprocess
│  └─ qq_engine.py        #   Manages the OneBot 11 relay subprocess
├─ bot_engine.js          # Node headless engine (3 logins + chat parsing + quiz/autoeat + book writing + extended-feature commands)
├─ features.js            # Extended features (Node): auto-fishing / Tweakeroo·TweakerMore behaviours / container-area loop
├─ printer.js             # Schematic printer (Node): print/mine/fill/fluid, pathfinder walking, container pickup, creative fly, survival scaffolding, placement accuracy (line of sight / states / confirmation / retry / multi-pass), auto foot support, error prompt
├─ bookwriter.js          # Document → book and quill / written book (edit_book, signing, progress, stop)
├─ mc-song-mod/           # Client song mod (Fabric 1.21.1–26.2, one source tree, many versions)
│  ├─ src/main/java/...   #   Shared: config / NetEase search / player (JLayer) / volume
│  ├─ src/legacy/java/... #   1.21.x (mojmap + remapped Loom, in-game song GUI)
│  ├─ src/modern/java/... #   26.x (unobfuscated + Java 25, in-game song GUI)
│  ├─ build_all.ps1       #   Build every 1.21.1–26.2 jar in one go
│  └─ dist/               #   AI-Helper-In-Minecraft-<Mod version>-Client-<game version>.jar
├─ mc-music-bridge/       # Optional server plugin for servers you control: ZMusicBridge
│  ├─ src/main/java/...   #   zmusic:packet encoding + NetEase search + request logic
│  └─ dist/               #   Built ZMusicBridge-1.0.0.jar
├─ other_qq_pic_sent/     # Plan B relay: relay.py + stdlib web app + deployment templates
├─ promo/                 # Promo page (single 1920×1080 HTML, screen-record ready)
├─ run_with_api.py        # Launcher with a local HTTP API (optional)
├─ docs/                  # Docs: every .md except the READMEs / AGENTS.md
│  ├─ 更新日志.md          #   Changelog, v0.3.10 and earlier (Chinese)
│  ├─ 更新日志_EN.md       #   Same history in English
│  ├─ help-player.md      #   Player guide (full text of the `[trigger]help` link)
│  ├─ TODO.md             #   Change log / lessons learned
│  └─ how to use QSP(...).md  # QQ images to MC / website guide
├─ LICENSE                # Apache-2.0
├─ qq_engine.js           # Node OneBot 11 relay engine (forward / reverse WebSocket)
├─ 3rdparty_auth.js       # LittleSkin OAuth login / refresh / auto re-login
├─ msa_auth.js            # Microsoft account device-code login
├─ quiz.js / autoeat.js   # Quiz auto-answer / auto-eat (kept from the old project)
├─ app.js                 # Legacy pure-Node entry (kept for compatibility)
├─ NapCat/                # Bundled NapCat (gitignored)
├─ config.json            # Runtime config (gitignored, generated locally)
├─ mcai_chat.json         # AI player config (gitignored, generated locally)
├─ auth_profile.json      # LittleSkin session (gitignored)
├─ runtime_config.json    # Temp config written on connect (gitignored)
├─ book_progress.json     # Book writing progress (gitignored)
├─ qq_runtime_config.json # Temp relay config (gitignored)
└─ pic_http/              # Local QQ media publishing folder (gitignored)
```

## Requirements

- Python 3.9+ with tkinter (bundled with the official Windows Python)
- Node.js **22+** (`mineflayer` / `minecraft-protocol` require `node >= 22`; 22 LTS or newer recommended)
- Internet access (LLM API, skin site / Microsoft account services, and the target server)

## Install

```bash
pip install -r requirements.txt
npm install
```

## Run

```bash
python main.py
```

Fill in the server address on the **Settings** page, choose and complete a login method (offline mode only needs a name), configure the AI on the **Player Config** page, then click **Connect** in the toolbar.

Optional standalone commands:

```bash
npm run login:littleskin   # LittleSkin login only
npm run login:msa          # Microsoft account login only
```

## Login Modes

1. **Offline** – any name; the server must run in offline (cracked / non-premium) mode.
2. **LittleSkin**
   - On the Settings page, fill in the site URL (e.g. `https://littleskin.cn`) and the OAuth app info (Client ID / Secret / callback port; the public LittleSkin demo app is used by default).
   - Click **LittleSkin 登录**; a console opens and the browser authorization page opens automatically. No restart needed – just click **Connect** afterwards.
   - When the session expires, the app re-logins and reconnects automatically.
3. **Premium (Microsoft)**
   - Click **正版登录（微软）** and complete the device-code authorization in the console that pops up. The account must own Minecraft.
   - Credentials are cached locally (default `~/.minecraft/nmp-cache`; a custom cache folder can be set on the Settings page) for silent sign-in afterwards.

## AI Configuration

- On the **Settings → AI API** section fill in provider / API URL / key / model. OpenAI-compatible formats work (DeepSeek, Moonshot, Ollama, ...); Anthropic is supported too.
- On the **Player Config** page:
  - The system prompt defines the AI's style and behaviour (templates can be saved and reused).
  - Trigger example: `[DiaoHelper],@Helper,!ai` replies when the full raw chat line matches any of them. A lone `[Name]` is auto-treated as a literal; other tokens are regexes. Leave blank to stay silent unless **Auto reply / Scheduled reply** is on.

## QQ Group Relay

Relay QQ group messages into the server's public chat through an OneBot 11 gateway ([SnowLuma](https://github.com/SnowLuma/SnowLuma) or [NapCat](https://github.com/NapNeko/NapCatQQ)). The **QQ Relay** tab is split into blocks:

- **Gateway**: choose the framework (SnowLuma / NapCat), the start path, connect mode / forward address / access token / reverse listen address, plus **Start / Quick login / Connect / Reconnect / Disconnect** and the current status. Only these buttons control the gateway itself.
- **Two independent directions**: **QQ → MC** (group IDs and relay format) and **MC → QQ** (trigger, target group, template, cooldown, success/failure text). Turning one off never disconnects the other.
- **Account safety**: automatic reconnect, online check interval, and automatic OneBot config for newly scanned accounts (NapCat only).
- **Images / videos as local links**: images and `.mp4` videos are stored in `pic_http/` and published by the built-in HTTP server (only `/pic_http/` is exposed, never the project root).

> Each framework keeps its own settings (`qq.snowluma` and `qq.napcat` in `config.json`): path / address / token / mode / listen port never overwrite each other.

**Starting and connecting**

1. **Start path**: point at the SnowLuma folder (contains `launcher.bat` / `index.mjs`) or the NapCat folder (contains `launcher-win10.bat`). Leave it blank to use the bundled `SnowLuma/` or `NapCat/`.
2. **SnowLuma**: log in through its WebUI and enable the forward WebSocket server (default port **3001**). The app discovers the running SnowLuma instance by itself, reads the candidate ports/tokens from `config/onebot_*.json`, and verifies each one with a real WebSocket handshake (a stale token gives 401, so reading files alone is not enough).
3. **NapCat**: **Start** launches `NapCat/napcat/launcher-win10.bat` and opens the `cache` folder for scanning; **Quick login** reuses a session with `-q <QQ>`. OneBot configs (`napcat_<QQ>.json`, `onebot11_<QQ>.json`, ...) are written automatically.
4. Click **Connect**; the status shows "QQ 已连接" once the handshake succeeds. Use `netstat -ano | findstr :3001` to confirm the port is `LISTENING`.
5. Reverse mode: set the mode to `reverse` and fill in the listen address (the gateway connects to you, e.g. `ws://127.0.0.1:3002/onebot/v11/ws`). Forward mode is simpler and recommended.

Non-text messages become placeholders: `[图片]`, `[表情]`, `[语音]`, `[视频]`. With media links enabled the relayed text is `[图片] http://host:port/pic_http/file` (videos: `[视频] .../file.mp4`); a space is always appended so the URL cannot swallow following text.

**Risk control / disconnects**

- The bot calls `get_login_info` every 30 seconds (configurable, can be disabled).
- If the connection is closed for suspected risk control, or three online checks fail in a row, it warns clearly and stops auto-reconnect (status "QQ 受限/离线") to avoid making things worse; log in again and press **Reconnect**.
- Tuning advice: keep `autoTimeSync: true`, avoid frequent re-logins or spamming, use official QQ + a recent NapCat, and complete any verification prompt in the mobile app.

**Website API (QQ → website)**

Enable "Website API" in the QQ Relay tab to expose `GET /api/qq/messages`, `GET /api/qq/images`, `GET /api/qq/stream` (SSE) and `GET /health`, optionally protected by a token (`X-Token`, `Authorization: Bearer` or `?token=`); CORS is configurable. Pure-image messages are recorded as `[图片]`, videos come back in the `videos` field. See [`docs/QQ图片网站接入.md`](docs/QQ图片网站接入.md) for both deployment modes (this device egress, or a relay on another LAN device with `other_qq_pic_sent/relay.py`).

## Minecraft Chat Receipt Printer

Enabled in the **Misc** tab, it prints **only player chat** to a Windows thermal printer — effectively `chat.log` on paper (ESC/POS + GBK, standard library only).

1. Install the printer driver (the reference model here is `XP-58`), press **Refresh** and pick it; leaving it blank prefers an online `XP-58` so an A4 printer is not used by accident.
2. Tick **only player chat**, set the paper width (58/80 mm) and the per-minute cap.
3. **Test print** prints one sample line; **preview only** writes `preview/mcchat-preview.bin` instead.
4. `/` commands are skipped by default; server messages, bot lines and ActionBar are never printed.

Config keys: `misc.mcChatPrintEnabled`, `misc.mcChatPrinterName`, `misc.mcChatPaperWidth`, `misc.mcChatPrintIgnoreCommands`, `misc.mcChatPrintMaxPerMinute`, `misc.mcChatPrintMinInterval`, `misc.mcChatPrintDryRun`.

## Document to Book

On the **Document → Book** tab:

1. Pick a `.docx` / `.doc` / `.txt` file (`.docx` / `.txt` need no extra dependency; `.doc` is best-effort and may show a few garbled characters).
2. Set the maximum lines per page (**hard cap 14** — a Java book page holds 14 lines) and pages per book (default 100). Pagination is line-based; conservative font metrics plus a safety margin guarantee that no page exceeds 14 rendered lines, so a signed book is never truncated.
3. Optionally set a start / end message (said once in public chat) and tick "drop the book when done".
4. Tick **sign as written book** to have each book signed by the bot, and use `{number}` in the title template for the book index (e.g. `Das Kapital P{number}`).
5. **Preview pagination** shows the result; **Write into book and quill** starts from the beginning.
6. **Pause** / **Stop** stop after the current book is finished and record progress in `book_progress.json`; **Continue from where it stopped** and **Rewrite from the start** are both available.
7. To start from a specific volume, fill the volume number and press **Start from this volume** — both pages and the `{number}` title continue from there.
8. **Clear book pages** empties every page of all books and quills in the bot's inventory (the items themselves stay).

The bot holds a book and quill in its main hand and sends `edit_book` packets (omitting the title keeps it a book and quill; sending one turns it into a written book). In creative mode a missing book can be obtained automatically; in survival you need enough books, and progress is kept until you provide more.

## In-game Song Requests

A player sends **`[点歌]song`** in chat → the bot (with a NetEase VIP account) resolves a playable direct link → **private message back to the requester** → their client mod plays it. **Only the requester hears it**, nothing is broadcast, and **the server needs no plugin**. When the bot is offline the client can fall back to a local search.

| Who | What they do |
| --- | --- |
| Player | Install the song mod ([`mc-song-mod/`](mc-song-mod/README.md), Fabric 1.21.1–26.2) and send `[点歌]告白气球` (also links or song IDs); `[点歌]help` for usage, `[点歌]停止` stops their own playback. |
| Bot | After scanning the NetEase QR code in the **Songs** tab, resolve the direct link and `/msg` it back (template `{player} 点了一首 {music}`, editable), plus a song log entry. |
| Server | Nothing at all. |

- The **Songs** tab configures the trigger, stop word, mod download link, reply text / cooldown and the NetEase login.
- **One login, whole server**: VIP tracks play in full without each player logging in; `song.privatePlay` (default on) keeps playback data private.
- **Why the link looks obfuscated**: many servers rewrite `http(s)://...` into `[链接]`, so the bot sends `¤m801·music·126·net¦…·mp3` (`¤`=http, `¥`=https, `. / :` replaced) and appends `id:<song id>` as a fallback.
- The mod listens to both `CHAT` and `GAME` because many servers re-broadcast player messages as system messages.
- Limits: only players with the mod can hear it; the only source is NetEase Cloud Music.

> For servers you control, [`mc-music-bridge/`](mc-music-bridge/README.md) (`ZMusicBridge`) pushes playback through the ZMusic v5 `zmusic:packet` protocol instead.

## Log Saving

Saving happens automatically (`aafm_py/log_saver.py` + the controller):

- Every line shown in the log tab (server chat, announcements and command output, private messages, ActionBar, the app's own logs) is buffered with a timestamp.
- When the date changes while running, and when the app closes, the buffer is written to `logs/`.
- File names look like `yyyy_mm_dd_第N次.txt` (e.g. `2026_10_12_第1次.txt`); later saves the same day become `第2次`, `第3次`, ... and never overwrite.
- A "log saved" notice appears in the log tab after each save.

## Local Files & Security

- `config.json`, `mcai_chat.json`, `auth_profile.json` and `runtime_config.json` are local runtime files and are already listed in `.gitignore`. **Do not commit them to a public repository** – they contain your API keys, skin-site refresh tokens, etc.
- Before publishing to a remote repository, double-check that none of those files or any secret has been committed.

## Disclaimer

1. This project is for learning, research and personal entertainment only. The author is not responsible for any consequences of its use.
2. Logging into third-party servers, skin sites or Microsoft accounts through this project is your own act. Please comply with the relevant server rules and the terms of service of the skin site and Microsoft/game services. Do not use it for anything that violates rules or laws.
3. This project stores login credentials and API keys in local files (see "Local Files & Security" above). Please protect your device and files; any loss caused by leaked or misused credentials is your own responsibility.
4. Calling LLM APIs may incur costs, which are billed to your own API account and are unrelated to the author.
5. This project may be detected or banned by servers in any way. The author is not liable for any direct or indirect loss, including but not limited to account bans, kicks and data loss.
6. This project is provided "as is" without any express or implied warranty (including but not limited to merchantability, fitness for a particular purpose, and non-infringement).

## Acknowledgements

Thanks to the following people for filing issues and pull requests that helped find and fix many problems:

- [@HU-TAO-520](https://github.com/HU-TAO-520)
  - Issues **#1, #2, #5–#34**: check-in / book-writing consistency, command blocking, QQ reverse auth, config saving, AI work queue, song cancellation, daily data, CSV/pagination, build scripts and dependency security (P1–P3); #1 was encouragement for the project.
  - PRs **#3, #35–#37**: fixes for write confirmation, check-in rewards, command blocking, QQ reverse auth, atomic config saving, AI scheduling and song cancellation.
- [@FurryAoao](https://github.com/FurryAoao)
  - Issue **#38**: when an image was followed by an emoticon code such as `[哭]`, the `open_url` regex swallowed it and `URI.create()` failed, dropping the whole relayed message; fixed in **v0.3.3**.

Thanks also to every player and developer who reported feedback, helped test or suggested improvements.

## Contributors

Thanks to everyone who has contributed to this project:
感谢所有为本项目做出贡献的人：

<a href="https://github.com/QingCheng3962/AI-Helper-In-Minecraft/graphs/contributors">
  <img src="https://contrib.rocks/image?repo=QingCheng3962/AI-Helper-In-Minecraft" />
</a>

> Want to help? Issues and PRs are welcome — bug reports, feature ideas, doc fixes and multi-version test results all count.
> 想参与？欢迎提 Issue / PR（Bug 反馈、功能建议、文档修正、多版本兼容测试都算）。

## License

This project is licensed under the **Apache License 2.0** — see [LICENSE](LICENSE).
You may use, modify, distribute and use it commercially (just keep the copyright/license notices);
it also includes an explicit **patent grant** and requires stating significant changes.
The song mod (`mc-song-mod/`) and the ZMusic plugin (`mc-music-bridge/`) are Apache-2.0 as well.

> Note: the mod bundles **JLayer** (MP3 decoder, `com.googlecode.soundlibs:jlayer`), which is a third-party
> **LGPL** component — independent from this project's Apache-2.0 license; comply with it when redistributing.

