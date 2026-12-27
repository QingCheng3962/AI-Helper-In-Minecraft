# Changelog (history)

> Versioning follows SemVer (`MAJOR.MINOR.PATCH`). **This file keeps every release from v0.4.4 down to v0.1.0**; v0.4.5-Fixed and v0.4.5 live in the [README](../README_EN.md#changelog). The Chinese version is [更新日志.md](更新日志.md).
>
> Historical display labels were rewritten: `v1.0 → v0.1.0`, `v2.0 → v0.2.1`, `v2.1 → v0.2.2`, `v3.0 → v0.3.0`, `v3.1 → v0.3.0.1`, `v3.2.0 → v0.3.0.2`. Of these, `0.3.0.1` / `0.3.0.2` are **display-only** labels (old tags `v3.1` / `v3.2.0`) and not valid SemVer; old tags and published releases stay untouched.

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

### v0.4.2

- **CustomTkinter settings parity**: the Settings / AI / Player / Document-to-book / Songs / QQ relay / Reconnect / Misc tabs now expose every field the legacy UI has, and saving no longer resets them to defaults. Also fixed the AI master switch getting out of sync with the top bar, the legacy UI launcher, and trigger-word parsing for the default regex.
- **Chat-log deduplication and pagination**: the dedupe key now includes source (player / server) and speaker, so identical lines from different players or announcements are kept; `/chat/data` returns the oldest unread batch and keeps advancing its cursor when a burst exceeds the limit, so messages are no longer skipped.
- **Unified artefact names**: the installer and local mod build only accept `AI-Helper-In-Minecraft-<version>-Client-<game version>.jar`; docs now state Minecraft 1.21.1 ~ 26.2 and the 26.x notes correctly mention the in-game song GUI.
- **Safer deployment script**: SSH now enforces `known_hosts` host-key verification, and scheduled tasks no longer pass the password through `/ru` / `/rp`.
- Tests: 242 Python tests pass (new regressions cover config round-tripping, chat pagination / dedupe, installer naming and SSH verification).

### v0.4.1

- **Server announcements are recognised by hit words**: the defaults are now `[权力宝石]` / `[教育部]` / `[Server]` / `[+]` / `[-]` / `joined` (editable in the chat-log tab). A hit classifies the line as `Server`; player messages are **always recorded** and no longer need a keyword.
- **Cross-midnight messages land on the right day**: when an uploaded log jumps from 23:59 to 00:0x, the messages go to the next day, so the single-day and archive pages each show their own slice.
- **Upload review + the `/chat/studio` admin page**: the GUI gains an "Enable upload review" switch. With it on, player uploads only enter a pending queue (`chat/pending/`); the admin opens `/chat/studio`, checks the count / dates / players / first lines, then **Approve (write to the log)** or **Reject**. With it off, uploads still go straight in.
- **Credentials live in `.env`**: `STUDIO_USER` / `STUDIO_PASSWORD` (optionally `STUDIO_SECRET` for the session signing key); edits apply on the next request, no restart. The session is an HttpOnly signed cookie, every form carries a server-issued CSRF token, and an IP with 5 failures in 10 minutes is locked out — **all checks run in the Python backend; the front-end JS does none**, so editing the page cannot bypass them.
- **Fabric client log parsing fixed**: only lines containing `[CHAT]` count as chat, so `Sodium:`, `Homepage: https://…` and `Created: …-atlas` are no longer misread as player messages.
- Tests: 233 Python tests pass (7 new ones cover server hit words, custom hit words, cross-day placement, approve/reject and CSRF / unauthorised access).

### v0.4.0

- **Switchable data storage**: a new "Data storage" block in the settings offers **local SQLite (default, unchanged behaviour)** or **network MySQL**. For MySQL, fill in host / port / user / password / database / charset, verify with "Test connection", then save and restart.
- **Database, tables and columns created automatically**: a missing MySQL database is created with `CREATE DATABASE`; the three datasets are created with the `data_` / `daily_` / `quiz_` prefixes (check-in, fortune, affinity, quiz, KV, prompt templates and QQ accounts all included), and missing columns are added with `ALTER TABLE ADD COLUMN`.
- **One-time import of local data**: when the remote tables are empty on first connect, the existing `data.db` / `daily.db` / `quiz.db` are copied over once (local files are kept, the result is recorded in `aafm_import_state`, and a failed run retries on the next start).
- **MySQL daily rotation**: instead of "back up the file and start a new database", the daily tables are cloned with `CREATE TABLE … LIKE …` into `daily_checkin_bak_<time>` etc., and `player_stats` (streaks) still carries over.
- **Failures never block startup**: if the MySQL probe fails, this run falls back to local SQLite and the reason is logged.
- **P0–P2 audit fixes**: the `chatlog` / `qa` config sections are read back after saving (they used to reset on restart); clearing the chat keywords no longer refills them with defaults; the port-scanner thread no longer raises `NameError`; multiple-choice answers stored as an array (e.g. `["B"]`) are scored correctly; the `date` parameter of `/chat`, `/chat/download` and `/chat/data` is validated; dead code and a duplicated Node-side `end` report were removed.
- Dependencies: optional `pymysql` (MySQL mode only, now in `requirements.txt` and the installer runtime); new `tests/test_dbbackend.py` (24 tests) plus storage config tests — 215 Python and 58 Node tests pass.

### v0.3.10-fixed

- Rewrote the `[Bot]Help` menu so it lists every command available today.
- The check-in fortune is shown only once, on the first check-in; use `[Bot]运势` afterwards.
- The chat-log page shows server messages and player messages together; each side can record everything or only keyword matches.
- Fixed lost chat colour codes: `toMotd()` keeps vanilla colours and the web page renders them the way the game does.
- The client installer now bundles SnowLuma.

### v0.3.10

- **Chat-log keywords + vanilla colors**: configurable `chatlog.keywords` / `keywordOnly`; optional keyword-only recording; preserve `&`/`§` color codes and render vanilla colors on the `/chat` page.
- **Bot movement**: chat commands `[Bot]forward/back/left/right/...` (optional seconds) or `[Bot]walk to x,z`; mineflayer executes direction control / simple straight-line walking; `[Bot]stop` supported.
- **Mass command**: the Misc tab now sends a command template to online players instead of private messages; `{player}` is replaced per player, otherwise the command runs once.
- **QQ relay toggle**: `qq.forwardRequireToolTrigger` requires `qq.toolTrigger` (default `[AI工具]`) before forwarding a group message to MC; when off, relay everything as before. Website API recording is unaffected.
- **Check-in fortune**: 11 fortune levels (大吉/中吉/.../平/中平/小平); configurable title, 宜/忌 prefixes and pools; attached after check-in and available via `[trigger]今日运势`.
- **Release naming / synchronized versioning**: client `AI-Helper-In-Minecraft-<Version>-Client-<GameVersion>`, server `...-Server-<GameVersion>`; Thinker (CustomThinker.exe) and the server plugin must ship together with the same version.

### v0.3.9

- **Mod version & naming**: Mod version 0.3.9; jars renamed to `AI-Helper-In-Minecraft_<version>_<game version>.jar`; new hand-drawn icon (PNG in jar, pure-CSS icon page `promo/icon.html`).
- **Speed buttons fixed**: order 2.0 → 1.5 → 1.0 → 0.75 → 0.5 with labels matching the actual speed.
- **Chat log website**: all player messages + server announcements saved per day under `chat/data/chat-YYYY-MM-DD.jsonl`; photo HTTP server now serves `/chat` (live polling `/chat/data`, no scroll-jump when reading history) and `/pic` gallery (images canonical at `/pic/<number>.<ext>`, legacy `/pic_http/` kept).
- **`<trigger>聊天记录`** sends the chat-log link in private chat (public base URL configurable); GUI 「杂项」 gets enable / base URL / open page / stats.
- **QQ online-player query fixed**: requests carry reqId and only the fresh response is used (first query no longer returns the previous list); explicit "bot offline" message; group tool trigger (default `[AI工具]`) configurable in the QQ tab.
- Version v0.3.9; 15 jars and installer rebuilt.

### v0.3.8

- **Single-page song GUI**: removed the "Mine" and "Listen together" pages; speed buttons realigned; progress bar now uses a version-safe slider (MC handles click/drag), 2.5s anti-snap-back and automatic restart-from-position fallback.
- **Quiz fixes**: correct `config.qa` read (answers were previously passed to the AI), raw A/B/C/D answers during an active question count as attempts, diagnostic logs, and a "wrong answer public once per question" toggle in both GUIs.

### v0.3.7

- **Chat quiz**: timed questions (360s default), answer timeout, players request questions via `<trigger>出题` (daily limit, public broadcast), `<trigger>答题记录` for private stats; rewards = custom commands (`/pay {player} 100`, `/give ...`), configurable wrong-answer message.
- **SQLite `quiz.db`** for questions (text / multi-blank / ABCD), records and daily ask counters; JSON import/export (`questions.example.json`).
- **UI**: dedicated CustomTkinter 「杂项」 tab (port scanner, misc features, quiz); same quiz config in the tkinter 杂项 tab.
- Version v0.3.7; 172 Python tests pass.

### v0.3.6

- **Chat-based song requests restored**: `[点歌]song`, `[点歌]一起听 player`, speed/stop/lyrics commands; the bot resolves the stream link and /msg's it to the requester (private per-player playback).
- **HTTP gateway API removed**: the mod no longer configures addresses/tokens and the bot no longer serves `/api/song/*` (no external gateway cost).
- **Mod GUI settings**: draggable progress bar, speed 0.5–2.0, pause/resume, stop, lyric mode (action bar/title/chat/off), volume, own NetEase cookie (local fallback), listener page.
- **Fixes**: seek crash (bad-frame resync), slider not draggable (no snap-back + restart-from-position fallback), listener spam, roomier song GUI, speed order 2.0→0.5.
- **Installer**: new UI + full packaging (15 mod jars, server plugin, sources, tests, docs; NapCat optional).
- Regression: 160 Python tests pass.

- New CustomTkinter GUI (Settings / Songs / Tools / Logs / About) as the default entry; `python main.py --legacy` keeps the original tkinter UI.
- Song Mod: brand-new in-game GUI (draggable progress, speed 0.5–2.0, listen-together, in-game lyrics) for both 1.21.x and 26.x.
- Port scanning with Minecraft Server List Ping; support-ticket / dev-blog links.

### v0.3.5

- **Session/concurrency safety**: the relay resyncs by upstream instance + true high-water mark (#39); Bot/QQ engine events carry a generation so late events from an old process cannot pollute a new session (#52); ZMusic requests/broadcasts use generations, so `stop` / quit / disable invalidates in-flight searches (#41); the OAuth callback now has `state`, timeout, single-shot handling and error cleanup (#48).
- **Song request safety**: the mod no longer plays a receipt just because the text contains your name; `botName` can restrict playback data to the trusted bot sender, otherwise it falls back to matching your latest request keyword (#53).
- **Data reliability**: book progress stores a document SHA-256 + pagination fingerprint and refuses to continue with stale page numbers (#40); affinity rolls back in-memory changes when saving fails (#45); bad config types are skipped safely and corrupt JSON is backed up before falling back to defaults (#43/#44).
- **Spreadsheet safety**: XLSX column insertion rewrites formula references (#42); player names/descriptions/aliases are prefixed with `'` to block formula injection (#54).
- **Process/credentials**: shutdown stops the receipt worker and drops queued tickets (#46); AutoEat uses generations so old timers cannot touch a new session (#47); browser launch uses `execFile` and only allows `http/https` (#55); the relay only sends its token to the upstream origin and strips it on cross-origin redirects (#56).
- Regression tests: Python 156, Node 58, and Java song-mod 15+15+8 scenarios pass; the ZMusic plugin builds successfully.

### v0.3.4

- **Configurable QQ group tool prefix**: default `[AI工具]`, editable in the GUI (`qq.toolTrigger`); supports `[AI工具]在线玩家`, `[AI工具]视频`, `[AI工具]音乐 <name>`, separate from the AI chat trigger. The old `[AI]在线玩家` is no longer a tool command.
- **MC → QQ `@QQ number`**: writing `@123456789` in a relayed in-game message now becomes a real OneBot `at` segment in the QQ group instead of plain text.
- **Minecraft chat receipt printer**: a new toggle in **Misc** prints **only player chat** to a Windows thermal receipt printer, effectively printing `chat.log` (ESC/POS + GBK). No server messages, bot lines, ActionBar, header, separator or cut; queued in the background, 58/80mm, per-minute cap, skip `/` commands, preview-only mode. Config keys: `misc.mcChatPrint*`.
- Regression tests added for tool commands, `@QQ number` at segments, and receipt layout/preview/queue; Python 126 tests and Node 8 tests pass.

### v0.3.3

- **QQ group online players**: `[AI]在线玩家` replied with the online list (from v0.3.4 the tool prefix is configurable `[AI工具]`).
- **Fixed emoticon codes being swallowed by media URLs**: a space is always inserted after `[图片]`/`[视频]` links, and the final MC text gets a URL-boundary pass so `...gif[哭]` cannot break the server's `URI.create()` / system-chat packet (thanks to [@FurryAoao](https://github.com/FurryAoao) for [#38](https://github.com/QingCheng3962/AI-Helper-In-Minecraft/issues/38)).
- **QQ text can no longer spoof colour codes or media placeholders**: `&c` / `§c` are neutralised; literal `[图片]`/`[视频]` in user text no longer consumes real media links (private-use markers in the engine).
- **Range support** for media: A/B/Web servers return `206` / `Content-Range` / `Accept-Ranges`, so `<video>` seeking works and iOS/Safari is happier.
- **Media size / disk protection**: per-file limit (default 100 MB) and low-disk pause threshold (default 200 MB), with skip + notice.
- **Automatic cleanup**: `pic_http/` is cleaned at most hourly by keep-days (default 7) and total-size cap (default 2 GB, 0 = unlimited), including stale `.part` files; the B relay also prunes old messages/media.
- **`.mp4` video support**: QQ videos (`.mp4` / `.m4v` / `.mov`) are downloaded like images, relayed as `[视频] link`, returned in the website API's `videos` field, and played with `<video>`; original video names are preserved when enabled.
- **Relay syncs videos**: `other_qq_pic_sent/relay.py` downloads/stores/serves videos, upgrades old SQLite databases with a `videos` column, and serves `/filename.mp4`; the web app CSP allows `media-src 'self'`.
- Regression tests added for link spacing, emoticon/URL separation, `.mp4` save/serve, Range, media limits/cleanup, video serialization, relay mp4 sync and the online-player command.

### v0.3.3-beta

- **Website integration (QQ → website)**: `qq.webApiEnabled` / `qq.webApiToken`; built-in endpoints `/api/qq/messages`, `/api/qq/images`, `/api/qq/stream` (SSE), `/health` with token auth and CORS.
- **Pure-image messages are no longer dropped**: `qq_engine.js` resolves images first and forwards them as `[图片]`.
- **Images saved once**: the website API and the MC chat link share `_prepare_qq_images()`; images are still saved when MC is offline.
- **GUI egress mode**: **This device** (A serves the website directly) or **another LAN device** (B runs the Python relay; selecting it switches the bind address to `0.0.0.0`).
- **Python relay** (`other_qq_pic_sent/relay.py`, stdlib only): polls A, downloads images, stores messages in SQLite with local increasing IDs, fingerprint dedup, handles A restarting and resetting IDs.
- **Python web app** (`other_qq_pic_sent/webapp.py`, stdlib only): public no-login gallery by default (optional `require_login` with PBKDF2/session/CSRF/rate limit), read-only API; image URLs are `https://domain/filename` (old `/pic_http/filename` also works).
- Deployment templates: `docs/deploy/nginx-pic.conf`, `docs/deploy/cloudflared-pic.yml`, `other_qq_pic_sent/qq-relay.service`.
- Docs: [`QQ图片网站接入.md`](QQ图片网站接入.md) and [QSP usage guide](<how to use QSP(QQ sent picture to minecraft).md>).

### v0.3.2

**Merged PRs #35–#37 (audit issues #5–#13)**

- **#5 Check-in transaction**: lookup, record and totals share one `BEGIN IMMEDIATE` transaction; storage failures roll back and grant nothing, and can be retried.
- **#6 Reward retries**: the first check-in freezes a reward snapshot and tracks pending / sending / submitted / unknown per item; later check-ins only retry items that were definitely not sent, without rerolling or double-counting.
- **#7 Book confirmation**: progress requires server-returned data matching pages, item type, title and author; unconfirmed writes keep the book and the continuation position.
- **#8 Command blocking**: unqualified dangerous commands also cover `minecraft:` and plugin namespaces, case-insensitively and by full command path.
- **#9 Reverse QQ auth**: malformed percent-encoding, empty values and duplicate `access_token` are rejected without crashing the QQ engine.
- **#10 Atomic settings**: app/AI settings, prompt templates, book progress and QQ account records use temp file + fsync + `os.replace`; failures keep the original and surface in the UI.
- **#11 AI worker**: chat, scheduled replies, identity answers, search, image generation and roster research run serially on a dedicated worker (1 active + 8 waiting), so MC/QQ events and daily rotation are no longer blocked.
- **#12 AI re-enable**: enabling again accepts new work, clearing stale schedules, cooldowns and deduplication; work from the disabled period is not revived.
- **#13 Cancel song requests**: stopping invalidates that player's unresolved lookups, local fallback and pending playback (both mod variants), so a stopped song cannot start later.

**Other audit fixes (#14–#33)**

- **Song playback**: #14 a stale playback thread no longer clears the new player; #15 `onlyMySong` now matches my name or the keywords of my latest request, consumed once; #19 `/msg` and public chat measure length in **UTF-16 units** so emoji cannot exceed the 256 limit.
- **Stability**: #16 `eng.running` is a property, not a method; #17 stale engine readers no longer overwrite a new process; #18 saving AI settings reloads providers immediately, closes the old ones and drops late replies; #20 a failed daily backup no longer advances the date; #21 changing the lucky-max no longer changes today's value; #24 expired dedup cleanup runs regardless of feature switches.
- **Data & features**: #22 CSV headers are written back after inserting columns; #23 video recommendations prefer fresh candidates and top up with old ones; #25 AutoEat registers its listener once; #26 Quiz delayed answers stay bound to their original question; #27 the local API uses exact routes plus type/size validation; #31 pagination splits by UTF-16.
- **Mod / plugin**: #28 ZMusicBridge requires a string `type`; #32 oversized packets fail explicitly and are reported by the plugin; #14/#15 are applied to both mod variants.
- **Build & docs**: #29 `build_all.ps1` derives paths, validates this run's artifacts and reads the mod version; #30 lock metadata aligned and Node **22+** documented; #33 pins `certifi>=2026.10.19`.
- Added `tests/test_fix_regressions.py` (8 tests). PR verification: Python 27 / 50 / 73, Node 40 / 47 / 47, Java cancellation 12 + 12 + 8 — all passing.

**Other**

- Version bumped to **v0.3.2**; `package.json` / `package-lock.json` updated.
- **Changelog split**: README keeps only the latest release; v0.3.1 and earlier moved to [更新日志.md](更新日志.md).
- Node requirement is now explicitly **`node >= 22`**.
- **Client mod built for all 15 versions** (1.21.1–1.21.11, 26.1–26.2) into `mc-song-mod/dist/Song_0.1.0_<gameVersion>.jar`; `build_all.ps1` also fixed for Windows PowerShell 5.1 (script encoding and Gradle output handling).

### v0.3.1

- **SemVer switch**: the project is now versioned **`v0.3.1`**, and the client mod **`0.1.0`** (jars are now named `Song_0.1.0_<gameVersion>.jar`); older entries use the mapping table above.

- **`[提示词]帮助` (help)**: send `[DiaoHelper]帮助` → the bot **whispers** you a usage guide (chat, song requests, stop, affinity, video recommendations, lucky value, other commands). The **提示词 is whatever is configured under 玩家配置 → 触发正则** (`[DiaoHelper]`, `@DiaoHelper`…), *not* the song trigger `[点歌]`. The help text deliberately avoids the half-width `[点歌]` (uses `【点歌】`) so modded clients don't mistake it for a song request.
- **Affinity (new)**: `[DiaoHelper]好感度` shows your score / level / points to the next level; `[DiaoHelper]好感度 <player>` shows someone else's. Defaults: +1 per AI reply (5 min cooldown), +2 per successful song request (1 min), +1 bonus on the first interaction of each day; levels 陌生人 → 脸熟 → 熟人 → 朋友 → 好朋友 → 挚友. Stored in `affinity.json`, configured under `affinity` in `config.json`.
- **New [`help-player.md`](help-player.md)**: the full player-facing guide (song requests, affinity, video recommendations, lucky value, FAQ, config map for server owners).
- **Video recommendations**: `[DiaoHelper]视频推荐` → **public chat** posts a batch of Bilibili videos (title + note + a **clickable** link — clicking opens the browser; some servers render it as a clickable `[链接]`). Sources are **pick-one**: **番剧追番榜 / anime-ranking (default)**, **B 站首页推荐 / homepage recommendations** (the feed you see on bilibili.com — the bot visits the homepage once to grab a `buvid3` cookie first, which avoids the `-412 request was banned` block), Bilibili homepage popular, the all-site ranking, or **我的收藏夹 / my own favourites** (paste a Bilibili cookie, pick a folder from the drop-down, and the bot draws items by **randomly paging** through it). Count and all texts are editable in the new **杂项 (Misc)** tab. The cooldown is **server-wide** (30 s by default) and asking again after it **swaps in a new batch** (picked from a pool of dozens, avoiding what was just shown).
- **Daily lucky value**: `[DiaoHelper]今日幸运值` → a value fixed for that day (max value and text are configurable in the Misc tab), refreshing the next day. It is rolled **once** on the day's first query and **stored in `daily.db`**, so asking again — or **restarting the bot** — returns the very same number.
- **Daily check-in**: `[DiaoHelper]签到` → once per day; posts the result and **grants rewards**: money (random within a configurable min~max, plus an optional per-streak-day bonus) and items (id + count). What actually gets granted is decided by **two command lines** (e.g. `eco give {player} {value}`, `give {player} {item} {count}` with the `{player} {value} {item} {count}` placeholders), and the success / already-signed / disabled texts are editable. Streak and total counts live in `daily.db` and survive restarts.
- **Daily data + cross-day backup**: new `daily.db` (SQLite) holds **today's lucky values** and **who checked in**; when the stored day is no longer today, the bot copies the old DB to `db_backup/db_backup_<time>.db`, then **deletes and rebuilds** it for the new day (cumulative streaks are carried over so 连签 never breaks).
- **New 杂项 (Misc) tab**: toggles + texts + cooldown for video recommendations, the lucky value and the daily check-in (including its reward scheme), plus **mass private message** — type a line, hit "发送给所有玩家", and the bot `/msg`s every online player one by one (with a configurable **gap between players** so it never gets kicked for spamming; the bot skips itself).
- Fix: `fabric.mod.json` now injects the `minecraft` dependency per version (fixes the **26.x "incompatible"** error — every jar used to hard-code `~1.21.11`).

### v0.3.0.2

**In-game song requests (new; two options — client mod + bot-side playback by default, zero server changes)**

- **Client mod** ([`mc-song-mod/`](../mc-song-mod/README.md)): one source tree building **15 versions** (Fabric **1.21.1 – 26.2**) via `build_all.ps1`; artifacts `dist/Song_<projectVersion>_<gameVersion>.jar`. 1.21.x uses **mojmap + remapping Loom** (`src/legacy`, includes the in-game screen); 26.x is unobfuscated with a rewritten render API → non-remapping Loom + Java 25 (`src/modern`, no screen).
  - Chat: `[点歌]song`, `[点歌]<netease link>`, `[点歌]<song id>`; press **K** (rebindable in Controls) or send `[点歌]台` to open the in-game **Song Screen**.
  - Fixed "the key does nothing in production": the keybind reflection hard-coded the dev-only class name `net.minecraft.client.KeyMapping$Category` (obfuscated in production) → now fully name-free reflection (match constructors by parameter types, take a static instance); works across 1.21.1–1.21.11.
  - Playback: prefers the bot's direct link; local fallback (own Netease cookie, VIP songs included) when the bot is offline; manual `302 https→http` redirect chasing, `SourceDataLine` created lazily after the first decoded frame.
- **Bot-side playback** (`aafm_py/netease.py`): the bot resolves with its **member account**, so **players never log in**. Song tab: **QR login** (drawn in the GUI), **Verify login** (shows nickname + `vipType` and tests a VIP song), playback toggle, play-text template, stop word, mod-download reply + cooldown.
  - Measured truth: the legacy endpoint `api/song/enhance/player/url` **does honor membership with a valid cookie** (320k, `trial=0`); only without a cookie you get a 30–45s trial. eapi (AES-128-ECB) is just a fallback.
- **"Whoever requests it, listens to it" (default, no broadcasting)**: the play data is sent back to the requester via **`/msg`** (`song.privatePlay`); the mod double-checks with `onlyMySong`. Turn both off for an old-style "whole server listens" broadcast.
- **Fast response**: `song.instantPlay` — a new request starts immediately instead of queueing behind the current song's duration; re-requesting the same song reuses the cached direct link (no new search).
- **`[点歌]help`**: the bot **whispers** the full usage list (song / stop / screen / help / login / link or id). The help deliberately shows the full-width `【点歌】` form (the bot accepts both, the mod only the half-width one, so help lines are never mistaken for song requests).
- **Per-player stop**: `[点歌]停止` clears only that player's queue; the mod only honors commands it sent itself.
- **Anti link-filter**: some servers replace `http(s)://…` with `[链接]` in chat. The bot now sends an **obfuscated direct link** (`¤`/`¥` for the scheme, `. / :` → `· ¦ ∶`, no `?vuutv=…`), so `http`/`://`/`.` never appear; the mod restores it, plus an `id:<songId>` fallback. `#` must not be used (servers treat it as a hex color code) and neither must `&` (MC color code).
- **Chat channel fix**: many servers re-broadcast player chat as **system messages** (`[title]name » text`), which only reach `ClientReceiveMessageEvents.GAME` — the mod now listens to **`CHAT` + `GAME`** and tells apart "messages I sent" from "server messages", so **another player's request no longer triggers my local fallback**.
- **`/msg` length guard**: MC's 256 limit applies to the **whole command** (`/msg ` + name + text); too long got the bot kicked (`DecoderException: serverbound/minecraft:chat_command`). The prefix length is now reserved and over-long lines are split/degraded automatically.
- **Optional server plugin** ([`mc-music-bridge/`](../mc-music-bridge/README.md)): for servers where you *can* install plugins — `ZMusicBridge` implements the **ZMusic v5 `zmusic:packet`** protocol itself (no official plugin / cloud API / device_token).

**Other additions**

- **Document → book** (`aafm_py/docbook.py` + `bookwriter.js`): upload `.docx` / `.doc` / `.txt`, auto-wrap by page width and auto-paginate, the bot writes it into a **book and quill** in-game; sign as a written book (title template `{number}`), **write progress / continue / start from volume X**, pause / stop / rewrite, one-click clear.
- **Log saving** (`aafm_py/log_saver.py`): every log line (chat / server notices / private messages / action bar / app logs) is buffered and flushed to `logs/yyyy_mm_dd_第N次.txt` on day rollover or app close.
- **Local API launcher** (`run_with_api.py`): hooks `BotEngine` and exposes a local HTTP endpoint so a website can send messages through the running bot (optional, does not modify other files).
- **QQ relay improvements**: switchable gateway frameworks (SnowLuma default / NapCat) with **independent** configs; SnowLuma auto-reads port + token from `config/onebot_*.json` and picks a working token by a real WS handshake; QQ↔MC direction toggles decoupled; friendly 5xx/timeout messages with exponential backoff; a hard **20s timeout** on all 3rd-party auth requests.
- **Apache License 2.0**: added [`LICENSE`](LICENSE) (with an explicit patent grant, friendlier for companies and redistribution).

### v0.3.0.1

- **Command block (bottom of the Player Config tab)**: a table of commands to block (without the slash; defaults include `pay kick ban op stop whitelist kill give tp gamemode`). Any bot-sent message (AI replies / random chat) starting with `/` whose command name is listed is dropped and logged, preventing prompt-injection from running dangerous commands. Rows with "＋ add row" and per-row "Delete".
- **Message after blocking**: when a command is blocked, an optional configurable line can be sent; placeholders `{player}` = who requested it, `{command}` = command name (`{cmd}` alias); empty = block silently.
- **Identity-learn fix**: "我是X / 俺是X / 本人就是X" no longer records "我" as a name; the statement is stored for the **speaker**, with X as an alias/description. Ignored when the speaker is unknown.
- **Active connect (bottom of the Reconnect tab)**: ① every s/min/hour **send `/lobby`** to enter the lobby; ② every s/min/hour **check online**, and while offline retry connecting every N seconds **until it is back**. Each has its own red/green toggle.
- **Enable/disable buttons**: command block and random chat each have a **red/green button** (green enabled / red disabled) that toggles and saves instantly.
- **Random chat moved into Player Config** (no longer its own tab): **each line has its own random interval** (per-row min~max seconds) and there is a **random count per fire (min~max)** that picks lines from the list; rows can be added/removed.

### v0.3.0

- **Reconnect improvements**
  - Reconnect interval uses a value + unit (sec/min/hour/day) picker (up to 30 days).
  - New "custom reconnect triggers" (one regex/substring per line): a matching server chat/announcement forces a reconnect (default includes `You were kicked from lobby`) — for being moved to a login/lobby server without dropping the connection.
  - New "proactive reconnect": while online, drop + reconnect every configured interval.
  - New "keep retrying until back": ignore maxAttempts while the server restarts (optional max minutes, 0 = unlimited).
- **Random chat (new tab)**: enable; interval and per-fire count are both randomized within a min~max range; message list with "＋ add row" and per-row "Delete".
- **Human-verification auto-pass**: reads the container after a delay (retries until items populate), clicks items by "target name" (`点击这里` / `点击这里步骤N` in step order); falls back to odd-slot detection.
- **Quiz fixes**: also accepts chat-bar `[教育部]` questions (strips `新题目:`; settlement/scoring lines ignored); supports `无人答对`; sends only the final answer (thinking discarded); reuses the global AI config and auto-appends `…/chat/completions`.
- **Server messages**: unparseable public chat (announcements, command output, joins/leaves) is shown in the log and can feed the AI context.
- **Identity Q&A via AI**: answers "xxx 是谁" from the roster (descriptions/aliases/AI notes) + recent chat, including aliases; "X是Y" reply is now "X是Y，我记住了".
- **Low-health alert**: say a configurable line when health ≤ threshold (with cooldown).
- **Quick login**: picker listing local accounts with nicknames (last one preselected), quick-login via `-q`.
- **Misc**: fixed `client.chat is not a function` (messages queued until ready).

### v0.2.2

- **QQ relay**: bundled NapCat with four buttons (Start / Connect / Reconnect / Disconnect); OneBot 11 forward/reverse, group filter, access token.
- **MC → QQ**: messages starting with a trigger (default `[sentQ]`, multiple allowed) are forwarded; group targeting, cooldown, color-code stripping, `?` for illegal chars, success/failure reply.
- **Image → local link**: images saved to `pic_http/` and served by the built-in Python HTTP server at `/pic_http/`.
- **Account safety**: online health check, warning + stop-auto-reconnect on risk, auto OneBot config for new scanned accounts.
- **Update notice**: checks latest NapCat / program version at startup.
- **Chat parsing fix**: works with or without a `[guild]`-style title prefix.
- **Misc**: log tab with `[HH:MM:SS]` timestamps; GUI tab cleanup; high-DPI.

### v0.2.1

- **Auto reconnect / kick handling**: reconnect after drops/kicks; auto `/lobby` after a successful kick-reconnect.
- **Appearance**: window background image + dimming and auto/light/dark text theme.

### v0.1.0

- Initial release: client-less AI player (mineflayer), offline / LittleSkin / Microsoft login, AI chat with triggers/context/filters, Quiz auto-answer, AutoEat; bilingual README and disclaimer.
