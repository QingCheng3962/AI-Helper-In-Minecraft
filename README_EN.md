<p align="right"><a href="README.md">简体中文</a> · <b>English</b></p>

# AI Helper In Minecraft

**Current version: v0.4.0** (SemVer; all historical version labels were rewritten — see the mapping table in the [changelog](#changelog))

A "client-less" Minecraft AI player: it never opens the game itself. A GUI drives a mineflayer engine to join a server, and a large language model powers the in-game chat behaviour.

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

## Changelog

> Versioning follows SemVer (`MAJOR.MINOR.PATCH`). **This file keeps the complete history from v0.4.0 down to v0.1.0** — nothing is split into another file; `更新日志.md` keeps a copy of the same history.
>
> Historical display labels were rewritten: `v1.0 → v0.1.0`, `v2.0 → v0.2.1`, `v2.1 → v0.2.2`, `v3.0 → v0.3.0`, `v3.1 → v0.3.0.1`, `v3.2.0 → v0.3.0.2`. Of these, `0.3.0.1` / `0.3.0.2` are **display-only** labels (old tags `v3.1` / `v3.2.0`) and not valid SemVer; old tags and published releases stay untouched.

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
- Docs: [`docs/QQ图片网站接入.md`](docs/QQ图片网站接入.md) and [QSP usage guide](<how to use QSP(QQ sent picture to minecraft).md>).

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
- **New [`HELP.md`](HELP.md)**: the full player-facing guide (song requests, affinity, video recommendations, lucky value, FAQ, config map for server owners).
- **Video recommendations**: `[DiaoHelper]视频推荐` → **public chat** posts a batch of Bilibili videos (title + note + a **clickable** link — clicking opens the browser; some servers render it as a clickable `[链接]`). Sources are **pick-one**: **番剧追番榜 / anime-ranking (default)**, **B 站首页推荐 / homepage recommendations** (the feed you see on bilibili.com — the bot visits the homepage once to grab a `buvid3` cookie first, which avoids the `-412 request was banned` block), Bilibili homepage popular, the all-site ranking, or **我的收藏夹 / my own favourites** (paste a Bilibili cookie, pick a folder from the drop-down, and the bot draws items by **randomly paging** through it). Count and all texts are editable in the new **杂项 (Misc)** tab. The cooldown is **server-wide** (30 s by default) and asking again after it **swaps in a new batch** (picked from a pool of dozens, avoiding what was just shown).
- **Daily lucky value**: `[DiaoHelper]今日幸运值` → a value fixed for that day (max value and text are configurable in the Misc tab), refreshing the next day. It is rolled **once** on the day's first query and **stored in `daily.db`**, so asking again — or **restarting the bot** — returns the very same number.
- **Daily check-in**: `[DiaoHelper]签到` → once per day; posts the result and **grants rewards**: money (random within a configurable min~max, plus an optional per-streak-day bonus) and items (id + count). What actually gets granted is decided by **two command lines** (e.g. `eco give {player} {value}`, `give {player} {item} {count}` with the `{player} {value} {item} {count}` placeholders), and the success / already-signed / disabled texts are editable. Streak and total counts live in `daily.db` and survive restarts.
- **Daily data + cross-day backup**: new `daily.db` (SQLite) holds **today's lucky values** and **who checked in**; when the stored day is no longer today, the bot copies the old DB to `db_backup/db_backup_<time>.db`, then **deletes and rebuilds** it for the new day (cumulative streaks are carried over so 连签 never breaks).
- **New 杂项 (Misc) tab**: toggles + texts + cooldown for video recommendations, the lucky value and the daily check-in (including its reward scheme), plus **mass private message** — type a line, hit "发送给所有玩家", and the bot `/msg`s every online player one by one (with a configurable **gap between players** so it never gets kicked for spamming; the bot skips itself).
- Fix: `fabric.mod.json` now injects the `minecraft` dependency per version (fixes the **26.x "incompatible"** error — every jar used to hard-code `~1.21.11`).

### v0.3.0.2

**In-game song requests (new; two options — client mod + bot-side playback by default, zero server changes)**

- **Client mod** ([`mc-song-mod/`](mc-song-mod/README.md)): one source tree building **15 versions** (Fabric **1.21.1 – 26.2**) via `build_all.ps1`; artifacts `dist/Song_<projectVersion>_<gameVersion>.jar`. 1.21.x uses **mojmap + remapping Loom** (`src/legacy`, includes the in-game screen); 26.x is unobfuscated with a rewritten render API → non-remapping Loom + Java 25 (`src/modern`, no screen).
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
- **Optional server plugin** ([`mc-music-bridge/`](mc-music-bridge/README.md)): for servers where you *can* install plugins — `ZMusicBridge` implements the **ZMusic v5 `zmusic:packet`** protocol itself (no official plugin / cloud API / device_token).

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
│  ├─ storage.py          #   data.db: KV / affinity / prompt templates / QQ accounts
│  ├─ dbbackend.py        #   Storage layer: local SQLite or MySQL, dialect translation, auto schema, local→MySQL import
│  ├─ dailydb.py          #   daily.db: fortune / check-in / streaks / daily rotation
│  ├─ quiz.py             #   Quiz questions and records (quiz.db)
│  ├─ chatlog.py          #   Chat log (daily jsonl + /chat page)
│  ├─ receipt_printer.py  #   ESC/POS chat receipt printer
│  ├─ roster.py           #   Player roster
│  ├─ updater.py          #   Update check for NapCat and the app
│  ├─ photo_server.py     #   Local media HTTP server (/pic_http/, /pic, /chat)
│  ├─ affinity.py         #   Affinity data
│  ├─ bilibili.py         #   Video picks: anime / home / hot / rank / favourites
│  ├─ bot_engine.py       #   Manages the mineflayer subprocess
│  └─ qq_engine.py        #   Manages the OneBot 11 relay subprocess
├─ bot_engine.js          # Node headless engine (3 logins + chat parsing + quiz/autoeat + book writing)
├─ bookwriter.js          # Document → book and quill / written book (edit_book, signing, progress, stop)
├─ mc-song-mod/           # Client song mod (Fabric 1.21.1–26.2, one source tree, many versions)
│  ├─ src/main/java/...   #   Shared: config / NetEase search / player (JLayer) / volume
│  ├─ src/legacy/java/... #   1.21.x (mojmap + remapped Loom, in-game song GUI)
│  ├─ src/modern/java/... #   26.x (unobfuscated + Java 25, no GUI)
│  ├─ build_all.ps1       #   Build every 1.21.1–26.2 jar in one go
│  └─ dist/               #   Song_<project version>_<game version>.jar
├─ mc-music-bridge/       # Optional server plugin for servers you control: ZMusicBridge
│  ├─ src/main/java/...   #   zmusic:packet encoding + NetEase search + request logic
│  └─ dist/               #   Built ZMusicBridge-1.0.0.jar
├─ docs/                  # Integration docs (QQ images/messages to a website, ...)
├─ other_qq_pic_sent/     # Plan B relay: relay.py + stdlib web app + deployment templates
├─ promo/                 # Promo page (single 1920×1080 HTML, screen-record ready)
├─ run_with_api.py        # Launcher with a local HTTP API (optional)
├─ 更新日志.md            # Backup of the historical changelog (merged into this README)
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

