<p align="right"><a href="README.md">简体中文</a> · <b>English</b></p>

# AI Helper In Minecraft

**Current version: v0.3.10-fixed** (SemVer; all historical version labels were rewritten — see the mapping table in the [changelog](#changelog))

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
- Auto re-login: when a LittleSkin session becomes invalid (e.g. "Invalid access token"), it launches the login flow automatically and reconnects.
- Auto reconnect & kick handling (**Reconnect·Kick** tab): when the connection ends by itself (drop / kick) the bot reconnects after a configurable delay, up to a configurable number of attempts (reset on a successful spawn). After being kicked and reconnecting it can send `/lobby` automatically. Clicking **Disconnect** manually never triggers a reconnect.
- Appearance (**Appearance** tab): pick a PNG / JPG as the window background image and dim it; the text theme can be **Auto (from background brightness)** / light background with black text / dark background with white text.

## Changelog

> Only v0.3.10 / v0.3.9 / v0.3.8 are kept here; older entries (v0.3.5 and earlier) live in [更新日志.md](更新日志.md).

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

## Project Layout

```
.
├─ main.py                # Entry point (GUI)
├─ aafm_py/               # Python side: GUI, config, controller, AI player
│  ├─ gui.py              #   Tabs: Settings / AI / Player / Roster / QQ / Reconnect·Kick / Appearance / Output
│  ├─ controller.py       #   Controller (event dispatch, runtime config, auto reconnect / kick handling)
│  ├─ ai_player.py        #   Trigger / context / filter logic of the AI player
│  ├─ config.py           #   Config models (config.json / mcai_chat.json)
│  ├─ llm.py              #   OpenAI-compatible / Anthropic client
│  └─ bot_engine.py       #   Manages the mineflayer subprocess
├─ bot_engine.js          # Node headless engine (3 login modes, chat parse, quiz/autoeat)
├─ 3rdparty_auth.js       # LittleSkin OAuth login / refresh / auto re-login
├─ msa_auth.js            # Microsoft account device-code login
├─ quiz.js / autoeat.js   # Quiz auto-answer / auto-eat (kept from the old project)
├─ app.js                 # Legacy pure-Node entry (not needed anymore, kept for compatibility)
├─ config.json            # Runtime config (gitignored, generated locally)
├─ mcai_chat.json         # AI player config (gitignored, generated locally)
├─ auth_profile.json      # LittleSkin session (gitignored)
└─ runtime_config.json    # Temp config written on connect (gitignored)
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

## License

This project is licensed under the **Apache License 2.0** — see [LICENSE](LICENSE).
You may use, modify, distribute and use it commercially (just keep the copyright/license notices);
it also includes an explicit **patent grant** and requires stating significant changes.
The song mod (`mc-song-mod/`) and the ZMusic plugin (`mc-music-bridge/`) are Apache-2.0 as well.

> Note: the mod bundles **JLayer** (MP3 decoder, `com.googlecode.soundlibs:jlayer`), which is a third-party
> **LGPL** component — independent from this project's Apache-2.0 license; comply with it when redistributing.

