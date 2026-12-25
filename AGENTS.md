# AGENTS.md — 给自动化助手 / 协作者的规则
## 〇、客户端 / 服务端同步更新（硬性）

- **客户端（Thinker / CustomThinker.exe）和服务端插件必须共同更新、共同发版。**
  - 客户端可执行文件：`Thinker`（即 `CustomThinker.exe`）
  - 服务端：Paper 插件 `AIHelperPaper`
  - 发版时两端使用同一个 `<Version>`：客户端 Mod / 服务端插件当前统一为 `v0.4.5`（自 2026-12-19 重写 AIHelperPaper 与客户端 Mod 起，项目 / 客户端 / 服务端同一版本）
  - 不允许只改一端就发版；变更说明要同时写客户端与服务端影响
- 产物命名：
  - 客户端 / Mod：`AI-Helper-In-Minecraft-<Version>-Client-<GameVersion>`
  - 服务端：`AI-Helper-In-Minecraft-<Version>-Server-<GameVersion>`
- 版本号、README、更新日志、安装器、服务端 `pom.xml` / `plugin.yml` 必须同步。
- 服务端插件源码在 `E:\something\项目\个人博客\pl`（Maven，gson shade；产物 `target/AI-Helper-In-Minecraft-<Version>-Server-1.20-1.26.3.jar`），构建产物不进 Git，发布走 Release。



> 这个文件是**硬性约束**，做任何改动前先读一遍。人类贡献者也可以参考。

## 〇、不懂就问，不自己乱改乱猜（硬性，最高优先级）

- **不懂的地方必须问用户**：需求、规则、数值、交互、文案、入口位置、数据归属、涉及哪个工程 / jar / 路径看不懂，或存在多种合理做法时，**先停下来问用户**（给出选项 + 取舍 + 推荐），禁止按自己的猜测直接改。
- **禁止擅自扩大改动范围**，禁止「先做了再说」；没弄懂的需求宁可先问、先不做。
- **版本号只有用户明确要求时才改**（README / installer / package.json / package-lock / pom.xml / plugin.yml / 测试文件名等全部位置同步改）；用户没提版本号就保持当前版本，**不要自己顺手升级版本**（当前项目版本 `v0.4.4`）。
- 不确定实现方案时，说明 2~3 个方案的取舍，让用户确认后再动手。

## 多端同步（硬性）

- Thinker、CustomThinker.exe、jar 三端功能同步：
  - Thinker 有的，CustomThinker.exe 必须有；
  - jar 有的，GUI 必须有；
  - 仅 jar 物理无法实现的功能除外。
- 禁止单端偷偷上线功能；做不到同步就先别做。

## 不确定就问

见上文「〇、不懂就问，不自己乱改乱猜（硬性，最高优先级）」。

## 客户端打包 / 内置 SnowLuma（用户要求，自 2026-12-19 起）

- **直接打包成双击就能运行的 exe，不再走安装向导**（不要「选择安装目录 → 释放文件 → 建快捷方式」那套安装流程）。
- 打包时把 SnowLuma 内置进去；SnowLuma 源目录在 `D:\SnowLuma-v1.14.22-win-x64`，放 `SnowLuma/`。
- 不打包 SnowLuma 的 config / logs / data / cache，避免携带账号和用户数据。

## 一、Git 工作流（最重要）

1. **默认只在本地 `git commit`，不要 `git push`。**（用户明确要求推送时：**直接用用户本机 GitHub 账户**——
   凭据在 Windows 凭据管理器里的 `git credential`，用 `GIT_TERMINAL_PROMPT=0` 非交互推送；
   **不要**询问/索要/打印 Token，也不要换成别的账号或新建仓库。）
   - 只有用户**明确要求**（"推送" / "push" / "推到 GitHub"）时才执行 `git push`。
   - 用户没提推送 → 改完、提交完就停下，在回复里说明「已本地提交 `<hash>`，等你要求再推」。
2. **不要删除 / 重建已被 Release 使用的 tag。**
   - 需要让 tag 指向新提交时用：`git tag -f <tag>` + `git push -f origin <tag>`（强制更新，不会动 Release）。
   - 历史事故：`git tag -d` + 重新创建导致 GitHub 上已有的 v3.2.0 Release 消失/变草稿。
3. **构建产物（jar）不进仓库**：`mc-song-mod/dist/`、`mc-music-bridge/dist/` 已在 `.gitignore`，发布走 GitHub Releases。
4. 提交前扫一眼 `git status`：不要提交 `config.json`（含 API Key / Cookie）、`affinity.json`、`daily.db`、`db_backup/`、`logs/`、`*.rar`、`node_modules/`、`NapCat/`、`.gradle/`、`build/`。
5. 提交信息用中文、一句主题 + 可选要点，风格参考 `git log`。

## 二、项目结构（速查）

| 路径 | 内容 |
| --- | --- |
| `aafm_py/` | Python 端：`gui.py`（tkinter 多标签页）、`controller.py`（事件分发 / 点歌 / 好感度 / 命令 / 群发 / QQ 群绑定·签到·积分·兑换 / 游戏内 Help 链接）、`ai_player.py`（LLM 对话）、`netease.py`（网易云）、`bilibili.py`（视频推荐抓取）、`affinity.py`（好感度存取）、`dailydb.py`（每日数据 SQLite：当天幸运值 / 签到 + 跨天备份重建）、`docbook.py` + `log_saver.py`；v0.4.3 扩展功能：`features.py`（功能注册表与配置）、`litematic.py`（.litematic 解析/旋转）、`hud.py`（坐标/时间/史莱姆区块）、`chat_heads.py`（聊天头像：按 Chat Heads 方式从皮肤站裁 8×8 脸 + 叠帽层，纯标准库 PNG 编解码）；网站页面 `home.html`（首页 `/`）、`wiki.html`（`/wiki`）、`chat_template.html`（`/chat`）——页面模板/生成代码入 Git，聊天记录、图片、配置等运行数据不入库 |
| `bot_engine.js` / `qq_engine.js` / `features.js` / `printer.js` | Node 端：mineflayer 无头引擎 / OneBot 11 QQ 转述 / 扩展功能（自动钓鱼、Tweakeroo·TweakerMore 行为、容器区域）/ 投影打印四模式（pathfinder 寻路、容器取料、精确放置与状态校验、脚下自动补充） |
| `mc-song-mod/` | 客户端点歌 Mod（Fabric **1.21.1 ~ 26.2**）：`src/main`（共用）+ `src/legacy`（1.21.x，mojmap + 重映射 Loom，含界面）+ `src/modern`（26.x，Java 25，v0.3.6 起同样有新界面） |
| `mc-music-bridge/` | 服务端插件（可选，ZMusic v5 协议） |
| `docs/` | 除 README / AGENTS 外的全部文档：`更新日志.md` / `更新日志_EN.md`（v0.4.2 及更早的历史更新）、`help-player.md`（玩家说明书，游戏内 Help 默认链接指向它）、`TODO.md`（逐条改动记录）、QSP 接入说明 |
| `README.md` / `README_EN.md` | 总说明 + **最近两次更新**（中英各一份，留在仓库根目录；新增功能记得补 vX.Y.Z 条目，并把更早的条目移进 `docs/更新日志*.md`） |

## 三、构建 / 测试

```powershell
# 单版本构建（增量 ~10-20 秒）
$env:JAVA_HOME = "C:\Program Files\Java\latest\jdk-25"
$env:GRADLE_USER_HOME = "C:\Users\HI\AppData\Local\Temp\opencode\gradle-home"
cd mc-song-mod
gradle.bat build "-Pmcver=1.21.11"      # 26.x 用 -Pmcver=26.2

# 全量 15 个版本 → dist/
powershell -ExecutionPolicy Bypass -File build_all.ps1
```

- Python 改动至少过一遍 `python -m py_compile aafm_py/*.py`。
- **只改 `aafm_py/` 的 bug 修复不需要重打 jar**；改了 `mc-song-mod/src/**` 或 `fabric.mod.json` 才需要。
- jar 名格式：`AI-Helper-In-Minecraft-<Version>-Client-<GameVersion>.jar`；`fabric.mod.json` 的 `minecraft` 依赖必须是 `~${minecraft_version}`（按版本注入，别写死）。
- **版本号用语义化（SemVer）**：项目当前 `v0.4.5`；Mod / 服务端插件当前 `0.4.5`（v0.4.4 重写了 AIHelperPaper 与客户端 Mod 并重打全部 jar，后续版本同步改 `mc-song-mod/gradle.properties` 与插件 `pom.xml` / `plugin.yml`）；项目版本在 `README*.md` / `installer/build_installer.py` / `installer/Setup.cs` / `package.json` 里改。**README 中英各一份留在根目录，更新日志只保留最近两次更新；更早的条目移进 `docs/更新日志.md`（中文）与 `docs/更新日志_EN.md`（英文），两边同步增删**。旧 tag（`v1.0`/`v2.0`/`v3.0`/`v3.1`/`v3.2.0`）和已发的 Release **保留不动**，别再按旧编号发版。
- **文档位置**：除 `README.md` / `README_EN.md` 外的 `.md` 一律放 `docs/`；`AGENTS.md` 例外，必须留在根目录（Claude Code / Codex 只从根目录自动加载）。`docs/` 里的文档引用项目其它目录时用 `../` 前缀。

## 四、几个人肉踩过的坑（别重犯）

1. **服务器会改聊天**：公屏把 `http(s)://…` 换成 `[链接]`、把 `#xxxxxx` 当十六进制颜色码吃掉、`&` 是颜色符 → 直链要混淆（`¤`/`¥` + `· ¦ ∶`），id 标记用 `id:`，别用 `#`/`&`。
2. **服务器会把玩家聊天当系统消息重播** → Mod 必须同时监听 `ClientReceiveMessageEvents.CHAT` + `.GAME`。
3. **`/msg` 命令也算长度**：MC 单包 256 上限是整条命令（`/msg <名字> ` + 内容），文案长了会把机器人踢下线。
4. **网易云搜索不要带会员 Cookie**：带 `MUSIC_U` 会被返回空结果（误报「没找到」），搜索匿名、取直链才带 Cookie。
5. **机器人会被自己的话触发**：带触发词的日志不要转发到游戏；发出过的内容要记账（回声忽略）；同一句连点要熔断。
6. **26.2 聊天栏入口**从 `mc.gui.getChat()` 挪到了 `mc.gui.hud.getChat()` → 用反射两条路都试。
7. 玩家消息 / 指令只认**玩家自己发的**（Mod 里的 `mine` 标记），别人的点歌不能触发我的本地兜底，`[点歌]停止` 只停自己。
8. **提示词 ≠ 点歌触发词**：`帮助 / 好感度 / 视频推荐 / 今日幸运值` 认的是**「玩家配置 → 触发正则」里配的提示词**（`[DiaoHelper]`、`@DiaoHelper`…，正则，可能用逗号分隔多条），**不是** `[点歌]`。判断要复用 `ai_player._compile_trigger` / `_split_top_level_commas`（`[xxx]` 当字面量、其余当正则），别自己按逗号切。
9. **QQ 群内工具**（v0.4.4）：`[QQ触发词]绑定游戏账号 <ID>` / `解绑游戏账号` / `换绑游戏账号 <ID>` / `签到` / `积分` / `兑换 <积分>` / `帮助菜单`，触发词是 `qq.toolTrigger`（默认 `[AI工具]`，用户可设成 `[Bot]`）；绑定记录存独立的 `qq_bindings.db`（表 `qq_bindings` 明文列 `qq/game_id/bound_at/unbound_at/nick`，首次自动从老 `data.db` 迁移一次、老表保留；MySQL 模式不变，仍走 `data_qq_bindings`），活跃积分存 `data.db` 的 `qq_points`（key 是游戏账号小写名）；群签到成功 / 积分兑换成功后会在游戏公屏再喊一遍（文案 `misc.qqCheckinBroadcastText` / `misc.qqExchangeBroadcastText`，模板空或机器人离线则跳过）；唯一绑定、解绑冷却 10 分、绑定满 120 分才可换绑、签到积分 10~20、1 积分 = 1 币、发币命令 `pay {player} {value}` 与全部文案都在 `misc.qq*` 可配（总开关 `qqBindEnabled`）；帮助菜单里的 `[QQ触发词]` 必须替换成配置的触发词。
10. 游戏内 `[Bot]Help` / `[提示词]帮助` **只私聊一条链接**（`misc.helpLink` + `misc.helpLinkText`，`{link}` / `{player}`，默认指向 `docs/help-player.md`），别再改回刷一整页菜单。

## 五、默认行为约定

- 点歌默认**谁点谁听**（机器人 `/msg` 私聊 + Mod `onlyMySong`）。
- 帮助 / 好感度私聊或公屏回复都**不能包含半角 `[点歌]`**（会把 Mod 骗去点歌），统一用 `【点歌】`。
- 好感度默认（v0.4.4）：聊天随机 +1~3 / 5 分钟、点歌 +2 / 1 分钟、视频推荐 +2 / 1 分钟（仅游戏内请求，QQ 侧不算）、每日首次额外 +1；上限 `affinity.maxScore` 默认 1000（0 = 不限，到顶不再涨）；等级名仍是固定阈值 `affinity.LEVELS`。签到按性格档位：档数 = `affinity.tierCount`（0 = 自动：上限 ≤100 → 5 档、≤1000 → 10 档、更大每 10 分一档如 10000 → 1000 档），最低档 0%、最高档 = `misc.checkinAffinityBoostPercent`（默认 100 = 金币与物品翻倍），中间线性递增；数据在 `data.db` 的 affinity 表（含 `lastVideoAt`/`videos`）。
- 视频推荐默认**发公屏**、来源**番剧追番榜**、**全服共用** 30 秒冷却；冷却过后再点要**换一批新的**（先避开刚推过的 id）。文案都在「杂项」页。
- 视频来源**五选一**（`config.misc.videoSource`：`anime` / `home` / `hot` / `rank` / `fav`），GUI 的 `_VIDEO_SOURCE_KEYS/_LABELS` 顺序必须和 `config.VIDEO_SOURCES` 一致。选 `fav` 时靠 `misc.biliCookie`（整条 Cookie 或只填 `SESSDATA` 值都行，`bilibili.cookie_header` 会归一化）+ `misc.biliFavMediaId`，`tick`/推荐线程里**不要**偷偷换成别的来源（用户要求只能二选一）。
- `bilibili.py` 用一个**共享 httpx.Client**（保留 cookie）：首页推荐必须先 `_warm()` 访问一次 `https://www.bilibili.com/` 拿 `buvid3`，否则直接干调会 `-412 request was banned`；该接口 `ps` 只能 12（`ps=30` 会 `-400 请求错误`），一次返回 30 条。收藏夹用 `x/v3/fav/resource/list`（`order=mtime`）**随机翻页** 2 页凑池子，失效条目（`attr` 位 / 标题含「已失效」）要跳过。
- 群发命令（GUI「杂项」页）：输入命令模板，对在线玩家执行；含 `{player}` 时逐个替换，不含时只执行一次；每个玩家之间有间隔（默认 0.5 秒）；自触发防线照旧要记 `_remember_sent`。
- 「每日数据」一律走 `aafm_py/dailydb.py`（SQLite `daily.db`）：当天幸运值**第一次查询时随机定下来就落库**（别再用「日期+名字」现算，重启会变），签到记录也在这里。跨天由 `ensure_day()` 做「备份 → 删除 → 重建」，旧库进 `db_backup/db_backup_<时间>.db`，`player_stats`（连签/累计）要带到新库，不然连签会断。`tick` 里每秒调一次 `_maybe_daily_rotate()`。
- 每日签到（`[提示词]签到`）默认：金币在 `[最少, 最多]` 随机 + 连签加成，物品默认不给；再按好感度档位放大金币与物品（数量 `round(base * (100 + pct) / 100)`，`pct` 由 `affinity.tier_boost_percent` 算）；发奖励靠配置里那**两行命令**（`{player} {value} {item} {count}`），命令不写 `/` 会自动补，长度按整条命令算（≤250）；文案新增 `{tier}` / `{tiers}` / `{affinity}` / `{affinity_boost}` 占位符。
- 「今日幸运值 / 视频推荐 / 签到 / 帮助 / 好感度」都认**提示词**（`ai_config.triggerRegex`），不是 `[点歌]`。

## 六、界面与工具（v0.3.6 起）

- **tkinter 是最主要的界面，必须先把 tkinter 做完、验证能用，再去做 CustomTkinter**（用户明确要求；
  实现顺序固定：tkinter 先行，CTk 后跟；两套功能保持一致）。
- **两套界面功能保持一致**：新功能要么两套都加，要么在 CTk 里做并在 tkinter 里留入口；别让 exe 装完还要 --legacy 才有功能。
- 主界面默认入口是 **CustomTkinter**（`aafm_py/gui_ctk.py`，`python main.py`，需要 `pip install customtkinter`）；**功能最全、最主要维护的是原 tkinter 界面**（`python main.py --legacy`，内置 Python 运行时自带依赖）。
  改界面时**两个入口都要能跑**：新界面缺的功能可以在旧界面里找，但不要删掉旧界面。
- 端口扫描在 `aafm_py/portscan.py`（纯标准库）；改扫描逻辑后至少手动跑一次 `python -m aafm_py.portscan <host>`。
- 对外链接统一走 `aafm_py/links.py`（支持与工单 support.qingchengsep.top / 开发者博客 qingchengsep.top），别把 URL 散落在界面代码里。
- 点歌 Mod 的聊天协议（倍速 / 一起听 / 歌词）在 `SongProtocol` + `SongSpeed`（纯 Java，无 MC 依赖），改协议要同步 1.21.x 与 26.x 两套客户端 + 机器人 `controller.py`。

## 七、数据存储与安装包（v0.3.6-26.11.14 起，安装包全量打包自 v0.3.9）

- **运行数据统一在 SQLite `data.db`**（`aafm_py/storage.py`）：好感度 / 写书进度 / 提示词模板 / QQ 账号。
  新加持久化数据时**加表**而不是新建 JSON；老 JSON 迁移必须「先导入、再备份成 .json.bak」，不许直接删用户数据。
- 设置/凭据（`config.json` / `mcai_chat.json` / `auth_profile.json`）保持 JSON：要人手改、好备份，**不要**塞进数据库。
- **可切网络 MySQL（v0.3.11 起）**：连接层统一在 `aafm_py/dbbackend.py`，`storage.py` / `dailydb.py` / `quiz.py` 都只写 SQLite 方言 SQL，由它翻译成 MySQL 并加表前缀（`data_` / `daily_` / `quiz_`）；默认 `storage.mode=local`，行为与旧版完全一致。
  新增表/列时**改各模块的 DDL 常量**即可（连上会自动建表、`ALTER TABLE ADD COLUMN` 补列），别在业务代码里写 `IF NOT EXISTS` 之外的分支；MySQL 下 `TEXT` 不能做复合主键，用 `VARCHAR(n)`。
  远端空库会在首次连接时整表导入一次本地 `.db`（标记在 `aafm_import_state`），本地文件不删；连不上时本次回退本地并在日志记 `storage_error`。
- 客户端打包：`python installer/build_installer.py [--no-napcat] [--verify]`；**产物改为双击即运行的便携 exe（不需要安装向导），并内置 `D:\SnowLuma-v1.14.22-win-x64` 的 SnowLuma（不带 config / logs / data / cache）**；改了打包逻辑后至少跑一次 `--verify` 自检。
  产物在 `dist/installer/`，**不进仓库**，发布走 Release。


## 八、v0.3.10 功能契约（本次新增）

- **聊天记录**
  - `chatlog.keywords`：记录关键词；`chatlog.keywordOnly` 开=只记录含关键词的聊天
  - 颜色代码统一按原版逻辑保存为 `&0~&f` / `&l` / `&o` / `&n` / `&m` / `&r`
  - 网页 `/chat` 必须把 `&`/`§` 颜色还原成游戏内颜色；服务端消息也走同一规则
- **Bot 移动**
  - 聊天发 `[Bot]向前/向后/向左/向右/左后/右后/左前/右前`（可带 `2秒`）
  - 或 `[Bot]走到 x,z`，由 mineflayer 执行方向控制 / 简单直线步行
  - 移动状态要有超时和停止命令，不能无限走
- **QQ 转发**
  - `qq.forwardRequireToolTrigger` 开关：
    - 开：群消息必须包含 `qq.toolTrigger`（默认 `[AI工具]`）才转发到 MC
    - 关：所有群消息直接转发
  - 网站 API 记录不受这个开关影响
- **签到运势**
  - 12 档：吉（大吉/中吉/小吉/小小吉）、凶（大凶/中凶/小凶/小小凶/凶）、平（平/中平/小平）
  - `misc.fortuneTitle` / `fortuneYiPrefix` / `fortuneJiPrefix` 三个开头语可配置
  - `fortuneLevelTexts`、`fortuneLevelWeights`、`fortuneYiPool`、`fortuneJiPool` 可配置
  - 运势按日期+玩家固定；签到成功后附带一条运势；`[提示词]今日运势` 可单独查
