<p align="right"><b>简体中文</b> · <a href="README_EN.md">English</a></p>

# AI Helper In Minecraft

**当前版本：v0.4.3**（语义化版本；历史版本编号已统一改写，对照表见[更新日志](#更新日志)）

一个"无客户端"的 Minecraft AI 玩家：不需要打开游戏本体，用 GUI 控制 mineflayer 引擎进入服务器，由大模型驱动它在游戏内与人聊天互动。

- **一键安装包**：下载 `AI-Helper-In-Minecraft-*-Client-*.exe`，选目录安装即可（内置 Python / Node 运行时与全部依赖，无需另装环境）；详见 [[installer/README.md](installer/README.md)]。
- 入口为 Python GUI：**新版 CustomTkinter 界面**（设置 / 点歌 / 工具 / 日志 / 关于，`python main.py`）+ 原 tkinter 全功能界面（`python main.py --legacy`，多标签页：设置 / AI 配置 / 玩家配置 / 文档转书 / 点歌 / 杂项 / 玩家资料库 / QQ 转述 / 重连·踢出 / 界面美化 / 日志），后台由 Node.js（mineflayer）负责连接与协议。
- 支持 **离线 / LittleSkin / 正版(微软账号)** 三种登录方式。
- 登录失效时自动重新登录（LittleSkin 自动打开浏览器 OAuth，完成后自动重连）。
- 附带可选辅助功能：Quiz 自动答题、AutoEat 自动进食（自旧 Cubex 机器人项目保留）。

> 本项目仅供学习与个人使用。使用前请阅读文末[免责声明](#免责声明)。

## 功能特性

- 三种登录方式
  - 离线模式：仅填玩家名即可进入离线服务器。
  - LittleSkin：支持自定义皮肤站站点地址 / OAuth Client ID / Secret / 回调端口（默认 littleskin.cn），`3rdparty_auth.js` 完成 OAuth 登录并把 yggdrasil 会话写入 `auth_profile.json`。
  - 正版（微软账户）：`msa_auth.js` 使用设备码流程登录，凭据缓存在本机，之后自动静默登录。
- AI 玩家对话（OpenAI 兼容端点，支持 Anthropic）
  - 系统提示词 + 模板管理、上下文窗口、回复条数/字数限制。
  - 触发回复：多个触发词用英文逗号分隔；形如 `[名字]` 的单独触发词按**字面量**匹配（自动转义、忽略大小写），其它写法按完整正则匹配。检测对象为聊天框里的**完整原文**（含频道 / 称号 / 前缀），命中任一即回复。
  - 自动回复、定时回复、冷却时间。
  - 消息过滤正则、玩家黑名单。
  - 可选文生图（把图片 URL 发到聊天）。
- 自动重登：LittleSkin 会话失效（如 "Invalid access token"）时自动拉起登录流程并重新连接。
- QQ 群聊转述（OneBot 11）：配合 NapCat / Lagrange / go-cqhttp 等网关，在「QQ 转述」页填好网关地址/Token 与群号后，即可把群消息按 `&7&o[群名][昵称]：内容` 的灰色斜体格式发到服务器公共聊天；支持正向连接与反向监听两种模式，图片/表情等非文本以 `[图片]`/`[表情]` 占位；可选把图片和 `.mp4` 视频保存到本地并由内置 Python HTTP 服务以链接形式发出（带单文件上限、磁盘保护和自动清理）。群内发送 `[AI工具]在线玩家` / `[AI工具]视频` / `[AI工具]音乐 歌名` 可使用工具命令（提示词可自定义，与 AI 对话分开）。
- MC → QQ 反向转述：公屏消息以触发词（默认 `[sentQ]`，可逗号分隔多个）开头即发送到 QQ 群，支持 `[sentQ:群号] 内容` 临时指定群、`@QQ号` 真正艾特群友、冷却时间、自动去除 MC 颜色码，非法字符以 `?` 代替；并在公屏回执「转述成功/失败」（话术可配置，支持 `{player}`）。
- **网站接入（QQ → 网站）**：QQ 转述页勾选「启用网站 API」后，内置 HTTP 服务提供 `GET /api/qq/messages`、`GET /api/qq/images`、`GET /api/qq/stream`（SSE）和 `GET /health`，可选 Token 鉴权；纯图片消息也会以 `[图片]` 记录，视频以 `videos` 字段返回。配合 Nginx/Caddy 反代或直接用内置 Python 页面即可展示群消息、图片与视频，详见 [`docs/QQ图片网站接入.md`](docs/QQ图片网站接入.md)。
- 自动重连与踢出处理（**重连/踢出** 页）：连接意外结束（掉线 / 被踢）时按设定延迟自动重连，可设最大次数（重连成功后重置）；被踢出并重连成功后可自动发送 `/lobby`。手动点「断开」不会触发重连。
- 外置登录/网络服务异常友好化：当 LittleSkin 的外置登录接口返回 **5xx**（如 `Response is not JSON. Status code: 504`）、网络超时/不可达时，不再刷一屏原始报错，而是提示「外置登录/会话服务暂时不可用（对方问题）」并按**指数退避**重试（5s→10s→20s… 最高 15 分钟），且同类提示**最多每 60 秒一条**；连上后自动恢复正常。
- 外置登录请求统一 **20 秒硬超时**：OAuth 换 token、角色列表、MC token、以及登录时的 `session/join`（yggdrasil 包，原本用 node-fetch **没有超时**，皮肤站卡住会无限挂起）都改用 `AbortSignal.timeout(20000)`；可用环境变量 `AAF_AUTH_TIMEOUT_MS` 覆盖。
- 界面美化（**界面美化** 页）：可选择一张 PNG / JPG 作为窗口背景图片并调节暗度；字体主题支持「自动（按背景亮度）」/ 浅色背景黑字 / 深色背景白字。
- QQ 网关框架可切换、配置各自独立（**QQ 转述** 页顶部「网关设置」）：默认 **SnowLuma**，可切到 **NapCat**。两者的**启动路径 / 正向地址 / Access Token / 连接模式 / 反向监听**分别保存（`config.json` 里 `qq.snowluma` 与 `qq.napcat` 两个块），互不影响。SnowLuma 会自动从 `<启动路径>/config/onebot_*.json` 读取端口和 token（解决 401）；NapCat 留空路径即用项目自带 `NapCat/`，也支持填自己的 NapCat 目录。
- 账号安全（**QQ 转述 → 账号安全**）：可选自动重连、在线检测间隔；连接因疑似风控被关闭或在线检测连续失败时，明确告警并停止自动重连，避免反复登录加重风控。
- 联网更新提示：启动时后台检查 NapCat 与本程序的最新版本，结果写入**日志**页（NapCat 有新版本、本程序有新提交都会提示）。
- 日志页：原「游戏输出」标签改名为「日志」，每行带 `[时:分:秒]` 时间戳；服务器公告、指令输出等非玩家聊天也会显示（浅蓝 `server` 标签）。
- 低血量报警（**玩家配置** 页）：血量 ≤ 预设值时自动在公屏发言，话术可配（支持 `&` 颜色码）并带冷却。
- 文档转书（**文档转书** 页）：上传 `.docx` / `.doc` / `.txt`，**按书页宽度自动换行、按行数自动翻页**（Java 版每页约 14 行、每本 ≤ 100 页、每页 1024 字为硬上限），由机器人在游戏内把内容写入**书与笔**；可选择**编辑为成书（署名）**，书名模板支持 `{number}`（替换为第几本，只含数字，如 `资本论 P{number}`）；**记录写入进度**（写到第几页/第几本），可**从未写入的地方继续**或**从第 X 册开始**；支持**暂停 / 停止 / 重新写入**；也可**一键清空**书与笔的全部内容。
- 日志保存（底层自动）：日志页里的所有内容——包括服务器聊天、公告/指令输出、私聊、ActionBar 以及程序自身日志——都会在内存中缓存，**每跨过一天或关闭程序时**写入 `logs/yyyy_mm_dd_第N次.txt`（同一天多次保存依次为 第1次、第2次…）。
- 游戏内点歌（**mc-song-mod** 客户端 Mod）：玩家在聊天里发 `[点歌]歌名`（触发词可改）→ **机器人**用会员账号解析出可播放直链、**私聊发回给点歌的人** → 该玩家的客户端 Mod 播放，**谁点谁听**（不打扰别人），而**服务端不需要装任何插件**。机器人不在线时客户端可本地兜底（自己搜网易云）。玩家发 `[点歌]help` 机器人会私聊他全部用法。详见 [`mc-song-mod/README.md`](mc-song-mod/README.md)。（另有 `mc-music-bridge/`：给**自己能装插件**的服务端用的 ZMusic 服务端插件，可选。）
- **Minecraft 聊天小票机**（**杂项** 页）：只把玩家聊天打印到 Windows 热敏小票机，效果相当于把 `chat.log` 打到纸上；不打印服务器消息、机器人发言、ActionBar，也没有标题/分隔线/切纸。ESC/POS + GBK，后台队列打印，不阻塞 MC；支持 58/80mm、每分钟上限、`/命令` 跳过和仅生成预览。
- **扩展功能（v0.4.3，GUI「扩展功能」页）**：把参考客户端 Mod（Tweakeroo / TweakerMore / XPlus-AutoFish / MiniHUD / Litematica Printer / Chat Heads）里适合无头机器人的**行为类**功能移植到机器人：自动钓鱼（`[Bot]开始自动钓鱼` / `[Bot]关闭自动钓鱼`）、**投影打印**（选 `.litematic`、填加载 x/y/z 与旋转，支持打印 / 挖掘 / 填充 / 排流体四种模式、7 种迭代顺序、创造自动飞行 / 生存搭方块并拆脚手架、遇到错误方块在 GUI 弹窗询问是否跳过）、**容器区域**（起止坐标 + 容器类型如箱子/木桶/潜影盒，循环拿取 / 补充物品）、**MiniHUD 汇报**（`[Bot]坐标` / `[Bot]史莱姆区块` / `[Bot]时间`，史莱姆区块按原版 Java Random 算法）、聊天记录网页**玩家头像**、以及 Tweakeroo/TweakerMore 的快速攻击/使用、自动切换工具武器、鞘翅烟花、永久潜行疾跑、自动重生、安全挂机、自动清空/填充容器等；每个功能都有总开关与独立「配置」弹窗。
- **玩家说明书**：玩家在游戏里发 `[提示词]帮助`（触发词可改），机器人会**私聊**他全部指令；完整版（点歌、好感度、视频推荐、幸运值、常见问题、给服主的配置表）在 GitHub 网页就能看：**[help-player.md](https://github.com/QingCheng3962/AI-Helper-In-Minecraft/blob/main/docs/help-player.md)**，仓库里也有一份 [`docs/help-player.md`](docs/help-player.md)。

## 更新日志

> 版本号统一为语义化写法（`MAJOR.MINOR.PATCH`）。**这里只保留最近两次更新**（v0.4.3、v0.4.2）；更早的 v0.4.1 ~ v0.1.0 见 [docs/更新日志.md](docs/更新日志.md)（英文版 [docs/更新日志_EN.md](docs/更新日志_EN.md)）。历史展示编号 `v1.0 → v0.1.0`、`v2.0 → v0.2.1`、`v2.1 → v0.2.2`、`v3.0 → v0.3.0`、`v3.1 → v0.3.0.1`、`v3.2.0 → v0.3.0.2`（后两个只是展示编号，不是合法 SemVer；旧 tag 与已发 Release 不动）。

### v0.4.3

- **新增「扩展功能」页（两套 GUI 同步：CustomTkinter + 旧 tkinter）**：把参考客户端 Mod（Tweakeroo / TweakerMore / XPlus-AutoFish / MiniHUD / Litematica Printer / Chat Heads）里适合无头 mineflayer 机器人的**行为类**功能移植到机器人；每个功能有总开关，点「配置」弹出独立设置窗口（`config.json` 新增 `features` 段）。
- **自动钓鱼**：`[Bot]开始自动钓鱼` / `[Bot]关闭自动钓鱼`；监听浮标附近气泡粒子判上钩，自动收杆重抛、超时重抛、自动手持钓鱼竿。
- **投影打印（Litematica Printer 移植）**：GUI 里选 `.litematic` 投影、填加载 x/y/z 与旋转（0/90/180/270，含朝向旋转），Python 解析投影换算绝对坐标；支持**打印 / 挖掘 / 填充 / 排流体**四种模式、7 种迭代顺序（从下到上/从上到下/从左到右/从右到左/从前到后/从后到前/最近优先）；创造模式自动飞行直接调出方块；生存模式用 mineflayer-pathfinder 真正寻路走到目标方块旁（`goto`），**背包缺材料时会自己去「容器区域」配置的容器（箱子/木桶/潜影盒等）打开取出所需方块、再走回来继续建造**，够不到时搭方块并在结束后拆除；遇到错误方块或容器里也没有材料时通过 `printerAsk` 在 GUI 弹窗询问是否跳过（也可停止）；支持暂停/继续/停止与进度显示。
- **容器区域**：输入起止坐标（两个角）与容器类型（箱子/木桶/潜影盒/末影箱/漏斗/全部），常驻循环按间隔扫描区域内容器，按「拿取物品 / 补充物品」列表自动拿走或放入，可选处理完关界面。
- **MiniHUD 汇报**：`[Bot]坐标`（维度 + 坐标 + 朝向）、`[Bot]时间`（游戏内时间/第几天/时段 + 现实系统时间）、`[Bot]史莱姆区块`（私聊汇报以当前区块为圆心、半径 10 区块内的史莱姆区块，算法与原版 Java `Random` 逐区块一致；世界种子在配置里填）；三项文案模板均可在配置里改。
- **聊天记录头像（Chat Heads 方式）**：`/chat` 每条玩家消息前显示玩家的头——和 Chat Heads mod 一样拿玩家皮肤裁 **8×8 的脸并叠加帽子/外层**。机器人按玩家名去皮肤站查皮肤（默认 LittleSkin 的 Yggdrasil API，可在配置里改），下载 64×64 皮肤后在 **本机**裁头放大成 32×32 的 PNG，走 `/chat/avatar/<玩家名>.png` 提供（不依赖外部头像站，也不怕被墙）；查不到的玩家显示内置默认头像。**默认开启**，可在「扩展功能 → 聊天记录玩家头像」关闭或改填外部 URL 模板（`{player}` / `{size}`）。
- **Tweakeroo / TweakerMore 行为移植**：快速攻击 / 持续攻击 / 周期攻击、快速使用 / 持续使用 / 周期使用、自动切换最佳工具、自动切换武器、快坏工具替换、主手补货、鞘翅自动替换、空中自动放烟花、放置前选方块、瞄准锁定、永久潜行/疾跑、自动重生、安全挂机、自动清空容器、自动填充容器、自动放回同类物品等（纯渲染/鼠标键盘类如灵魂出窍、伽马覆写不移植）。
- **网页站点：首页 + 统一素雅风格**：新增站点首页 `/`（入口卡片：使用百科 `/wiki`、服务器聊天记录 `/chat`、QQ 群图片 `/pic`），`/pic` 与首页统一成浅色素雅 Wiki 风格（白底黑字、蓝色链接、灰色边框，去掉深色渐变与动画）；**聊天记录页 `/chat`、`/chat/<日期>` 改用灰褐色纸面底色**（列表卡片 `#f1ece2`、正文黑褐字），并把 Minecraft 颜色码里过亮的白/黄/亮绿等自动压暗（静态渲染与实时追加两处都做），公告文字不再"看不见"；各页顶栏互通导航；页面模板 `aafm_py/home.html`、`wiki.html`、`chat_template.html` 与生成代码随仓库提交，聊天记录 / 图片 / 配置等运行数据不入库。
- **私聊（/msg、/tell）触发 [Bot] 功能**：玩家用 `/msg 机器人 [Bot]坐标`、`/tell 机器人 [Bot]开始自动钓鱼` 等私聊也能触发全部 `[Bot]` 功能（移动 / 钓鱼 / 坐标 / 时间 / 史莱姆区块 / 帮助 / 运势 / 签到 及提示词命令），并按触发渠道用 `/msg` 私聊回复；私聊里的 `[Bot]xxx` **不会**进入 AI 对话，公屏行为不变。Node 端聊天解析拆到 `chat_parse.js`，兼容 `[玩家 -> me]`、`[玩家 -> 机器人名]`、`X whispers to you:`、`X 悄悄地对你说：` 等私聊格式。
- 测试：Python 288 项通过（新增 v0.4.3 测试 46 项：功能注册表与配置往返、.litematic 解析/跨界位打包/旋转、史莱姆区块与 Java 结果对齐、聊天头像裁皮/叠外层/默认头像/路由、`[Bot]` 命令、打印任务构造、首页与网页风格、MC 颜色码压暗、私聊触发）；另有 Node 测试：`tests/chat_parse.test.js` 3 项私聊解析、`tests/printer.test.js` 7 项投影寻路与容器取料。

### v0.4.2

- **CustomTkinter 界面配置补齐**：设置 / AI / 玩家 / 文档转书 / 点歌 / QQ 转述 / 重连 / 杂项各页补齐旧界面已有字段，保存后不再被默认值覆盖；修复 AI 总开关与顶部工具栏不同步、旧界面入口无法直接打开、按钮触发词在默认正则下解析失效。
- **聊天记录去重与分页修复**：去重键加入来源（玩家 / 服务器）与发言者，不同玩家或公告同文不再被误丢；`/chat/data` 从最旧未读开始分页，突发消息超过单批上限时继续拉取，不再跳消息。
- **产物命名统一**：安装器与本地 Mod 构建只认 `AI-Helper-In-Minecraft-<版本>-Client-<游戏版本>.jar`，文档同步 Minecraft 1.21.1 ~ 26.2；26.x 说明修正为含游戏内点歌台界面。
- **部署脚本安全**：SSH 强制校验 `known_hosts` 主机指纹，计划任务不再通过 `/ru` / `/rp` 传递密码。
- 测试：Python 242 项通过（新增配置回读、聊天分页 / 去重、安装器命名与 SSH 校验回归）。

## 目录结构

```
.
├─ main.py                # 启动入口（GUI）
├─ aafm_py/               # Python 端：GUI、配置、控制器、AI 玩家
│  ├─ gui_ctk.py          #   新版 CustomTkinter 主界面（默认入口）
│  ├─ gui.py              #   原 tkinter 全功能界面（python main.py --legacy）
│  ├─ portscan.py         #   端口扫描 + Minecraft status 识别（版本/MOTD/人数）
│  ├─ links.py            #   支持与工单 / 开发者博客 / 仓库链接
│  ├─ controller.py       #   控制器（事件分发、运行时配置、自动重连 / 踢出处理 / NapCat 启动）
│  ├─ ai_player.py        #   AI 玩家触发/上下文/过滤逻辑
│  ├─ docbook.py          #   文档(.docx/.doc/.txt)解析与书页分页
│  ├─ log_saver.py        #   日志持久化（每天/关闭时保存为 yyyy_mm_dd_第N次.txt）
│  ├─ netease.py          #   网易云：搜索 / 取 320k 直链 / 扫码登录 / 会员验证 / 链接与 id 解析
│  ├─ config.py           #   配置模型（config.json / mcai_chat.json，含 storage 段）
│  ├─ llm.py              #   OpenAI 兼容 / Anthropic 客户端
│  ├─ storage.py          #   数据持久化（data.db：KV / 好感度 / 提示词模板 / QQ 账号）
│  ├─ dbbackend.py        #   存储连接层：本地 SQLite / 网络 MySQL 切换、方言翻译、自动建表补列、本地→MySQL 导入
│  ├─ dailydb.py          #   每日数据（daily.db：幸运值 / 签到 / 连签统计 / 跨天轮转）
│  ├─ quiz.py             #   问答题库与答题记录（quiz.db）
│  ├─ chatlog.py          #   聊天记录（按天 jsonl + /chat 网页）
│  ├─ receipt_printer.py  #   ESC/POS 聊天小票机
│  ├─ roster.py           #   玩家资料库
│  ├─ updater.py          #   启动时联网检查 NapCat / 本程序更新
│  ├─ photo_server.py     #   内置 HTTP 服务：首页 /、/wiki、/chat、/pic、/pic_http/ 与 QQ 图片 API
│  ├─ home.html           #   站点首页（卡片入口：使用百科 / 服务器聊天记录 / QQ 群图片，素雅 Wiki 风格）
│  ├─ wiki.html           #   使用百科单页（/wiki）
│  ├─ chat_template.html  #   聊天记录页模板（/chat 与 /chat/<日期>）
│  ├─ affinity.py         #   好感度数据（affinity.json）
│  ├─ bilibili.py         #   视频推荐：番剧榜 / 首页推荐 / 热门 / 排行 / 收藏夹
│  ├─ features.py         #   扩展功能注册表与配置（v0.4.3：自动钓鱼 / 投影打印 / 容器区域 / MiniHUD / Tweakeroo·TweakerMore 移植）
│  ├─ litematic.py        #   .litematic 投影解析（NBT + BitArray 位打包）与旋转 / 绝对坐标换算
│  ├─ hud.py              #   MiniHUD 汇报：坐标 / 时间 / 史莱姆区块（Java Random 算法）
│  ├─ bot_engine.py       #   管理 mineflayer 子进程
│  └─ qq_engine.py        #   管理 OneBot 11 QQ 转述子进程
├─ bot_engine.js          # Node 端无头引擎（三种登录 + 聊天解析 + quiz/autoeat + 写书 + 扩展功能命令）
├─ features.js            # 扩展功能 Node 侧：自动钓鱼 / Tweakeroo·TweakerMore 行为 / 容器区域常驻循环
├─ printer.js             # 投影打印 Node 侧：print/mine/fill/fluid、pathfinder 寻路行走、容器取料、创造飞行、生存脚手架、错误方块询问
├─ bookwriter.js          # 文档写入书与笔/成书（自动翻页排版结果 → edit_book，含署名/进度/停止）
├─ mc-song-mod/           # 客户端点歌 Mod（Fabric 1.21.1~26.2，一份源码多版本）
│  ├─ src/main/java/...   #   共用：配置/网易云搜索/播放器（JLayer）/音量
│  ├─ src/legacy/java/... #   1.21.x（mojmap + 重映射 Loom，含游戏内「点歌台」界面）
│  ├─ src/modern/java/... #   26.x（未混淆 + Java 25，含游戏内「点歌台」界面）
│  ├─ build_all.ps1       #   一键构建 1.21.1~26.2 全部版本
│  └─ dist/               #   AI-Helper-In-Minecraft-<Mod版本>-Client-<游戏版本>.jar（如 AI-Helper-In-Minecraft-0.3.10-fixed-Client-1.21.11.jar）
├─ mc-music-bridge/       # 服务端点歌插件（可选，给能装插件的服务器）：ZMusicBridge
│  ├─ src/main/java/...   #   zmusic:packet 协议编码 + 网易云搜索 + 点歌逻辑
│  └─ dist/               #   已构建好的 ZMusicBridge-1.0.0.jar
├─ other_qq_pic_sent/     # 方案二 B 端：relay.py + Python 网页（默认免登录）+ 部署模板
├─ promo/                 # 宣传片：单文件网页（1920×1080，全屏录屏即出片）
├─ run_with_api.py        # 带本地 HTTP 接口的启动器（供网站借用机器人发消息，可选）
├─ docs/                  # 文档目录（除 README / AGENTS 外的 .md 都在这里）
│  ├─ 更新日志.md         #   历史更新记录（v0.3.10 及更早）
│  ├─ 更新日志_EN.md      #   同一份历史的英文版
│  ├─ help-player.md      #   玩家说明书（[提示词]帮助 的完整版）
│  ├─ TODO.md             #   逐条改动记录 / 踩坑
│  └─ how to use QSP(...).md   # QQ 图片发到 MC / 网站 的完整说明
├─ LICENSE                # Apache-2.0
├─ qq_engine.js           # Node 端 OneBot 11 群聊转述引擎（正向/反向 WebSocket）
├─ 3rdparty_auth.js       # LittleSkin OAuth 登录/刷新/自动重登
├─ msa_auth.js            # 微软账号设备码登录
├─ quiz.js / autoeat.js   # 旧项目保留的答题 / 自动进食
├─ app.js                 # 旧版纯 Node 入口（不再需要，保留兼容）
├─ NapCat/                # 随项目携带的 NapCat（含 launcher-win10.bat，gitignore）
├─ config.json            # 运行时配置（gitignore，本地生成）
├─ mcai_chat.json         # AI 玩家配置（gitignore，本地生成）
├─ auth_profile.json      # LittleSkin 会话（gitignore）
├─ runtime_config.json    # 连接时生成的临时配置（gitignore）
├─ book_progress.json     # 书与笔写入进度（gitignore，本地生成）
├─ qq_runtime_config.json # QQ 转述临时配置（gitignore）
└─ pic_http/              # QQ 图片本地发布目录（gitignore，本地生成）
```

## 环境要求

- 从源码跑：Python 3.9+（需 tkinter，Windows 官方 Python 自带；新界面还需 `customtkinter`）、Node.js 22+；用安装包则自带这些
- Node.js **22+**（`mineflayer` / `minecraft-protocol` 要求 `node >= 22`，推荐 22 LTS 或更新）
- 可联网（访问 LLM API、皮肤站 / 微软账号服务、目标服务器）

## 安装

```bash
pip install -r requirements.txt
npm install
```

## 运行

```bash
python main.py
```

在 **设置页** 填好服务器地址、选择登录方式并登录（离线可直接填名字），再到 **玩家配置页** 写好 AI 设置，点顶部「连接」。

> 新版 CustomTkinter 界面：`python main.py`（设置页有「旧界面（全部功能）」按钮）；需要文档转书 / 玩家资料库 / QQ 转述 / 界面美化 / 重连踢出等页面时用 `python main.py --legacy`。

其它入口（可选）：

```bash
npm run login:littleskin   # 仅执行 LittleSkin 登录
npm run login:msa          # 仅执行微软账号登录
```

## 登录方式说明

1. 离线模式：任意名字，服务器需开启离线（非正版验证）。
2. LittleSkin：
   - 在设置页填写站点地址（如 `https://littleskin.cn`）与 OAuth 应用信息（Client ID / Secret / 回调端口，默认使用 LittleSkin 公开示例应用）。
   - 点「LittleSkin 登录」会弹出控制台并自动打开浏览器授权页；登录后无需重启，直接点「连接」。
   - 会话失效时会自动重登并重连。
3. 正版（微软）：
   - 点「正版登录（微软）」在弹出控制台按提示完成设备码授权；账号需已购买 Minecraft。
   - 凭据缓存在本机（默认 `~/.minecraft/nmp-cache`，可在设置页指定缓存目录），之后自动静默登录。

## AI 配置

- 在 **设置页 → AI API** 填写提供方 / API 地址 / 密钥 / 模型。兼容 OpenAI 格式，如 DeepSeek、Moonshot、Ollama 等；Anthropic 也支持。
- 在 **玩家配置页**：
  - 系统提示词决定 AI 的说话风格与行为（模板可保存复用）。
  - 触发回复示例：填 `[DiaoHelper],@Helper,!ai` 时，聊天完整原文命中任意一个即回复。单独 `[名字]` 自动按字面量匹配；其余按正则。留空则仅在启用"自动回复/定时回复"时说话。

## QQ 群聊转述

通过 OneBot 11 网关（[SnowLuma](https://github.com/SnowLuma/SnowLuma) 或 [NapCat](https://github.com/NapNeko/NapCatQQ)）把 QQ 群消息转发到 MC 服务器公共聊天。**QQ 转述** 页现在按模块分区：

- **网关设置**：选「启动框架」SnowLuma / NapCat；填「启动路径」；连接模式 / 正向地址 / Access Token / 反向监听；下面一排按钮 **启动 / 快速登录 / 连接 / 重连 / 断开** 与状态。**「连接 / 断开」只控制这个 OneBot 网关本身**。
- **双向转发**（两个方向各自独立开关）：
  - 上半「**QQ → MC**」：**启用 QQ → MC**（群号、转述格式）。**关闭只停止把群消息发进游戏，不会断开 QQ、也不影响 MC → QQ**。
  - 下半「**MC → QQ**」：**启用 MC → QQ**（触发词、目标群、消息模板、冷却、成功/失败提示）。
- **账号安全**：自动重连、在线检测、自动为新扫码账号写配置（仅 NapCat）。
- **图片/视频转本地链接**：图片与 `.mp4` 视频存 `pic_http/` 并发本地 HTTP 链接。

> **两个框架的配置各自独立保存**（`config.json` 里的 `qq.snowluma` 和 `qq.napcat` 两个块）：路径 / 地址 / Token / 模式 / 监听端口互不影响，切换「启动框架」即切换，可分别修改。

**启动 / 连接**
- 「**启动路径**」：SnowLuma 填它解压后的目录（含 `launcher.bat`/`index.mjs`）；NapCat 填含 `launcher-win10.bat` 的目录。**留空**：SnowLuma 找项目下 `SnowLuma/`，NapCat 用项目自带的 `NapCat/`。程序会自动在该目录找可执行启动文件并拉起。
- **SnowLuma**：在其 WebUI 里登录 QQ 并开「正向 WebSocket（服务端）」，端口默认 **3001**。程序**无需你填对路径**：它会**自动发现正在运行的 SnowLuma 目录**（按运行的 `node.exe`/`index.mjs`），读取 `config/onebot_*.json` 的候选端口/token，并**用真实 WebSocket 握手逐个验证，选用真正能连上的那个**（SnowLuma 重启后文件里的 token 可能失效，会 401，所以不能只读文件）。这样换设备只要 SnowLuma 在跑就能自动连上。日志会打印选中的账号：`[QQ] SnowLuma 账号 UIN=…`。
- **NapCat**：点「启动」调用 `NapCat/napcat/launcher-win10.bat`（弹窗/UAC），并自动打开 `cache` 目录扫码；支持「快速登录」用 `-q <QQ>` 复用会话。程序会**自动为新扫码账号写 OneBot 配置**（`napcat_<QQ>.json` / `napcat_protocol_<QQ>.json` / `onebot11_<QQ>.json`）。
- 「**快速登录**」仅 NapCat 可用（SnowLuma 请在它的 WebUI 里登录）。

**连接后**
1. 点 **连接**：连上后状态显示「QQ 已连接」。**重连** 断开再连；**断开** 停止。
2. QQ → MC：把「群号」填成要转的群（多个逗号分隔，留空=全部群）；群消息按「转述格式」发到公屏。
3. MC → QQ：勾选启用，公屏消息以「触发词」开头即发到「目标群」。触发词可多个（逗号分隔，如 `[sentQ],[-]`），也支持 `[sentQ:群号] 内容` 临时指定群；消息里写 `@QQ号`（如 `@123456789`）会变成真正的 QQ 艾特；发送前自动去掉 MC 颜色码、回执「成功/失败提示」（支持 `{player}`）。
4. 反向模式：选 `reverse`，填「反向监听」地址与端口（网关侧配反向 WS 连到本程序，如 `ws://127.0.0.1:3002/onebot/v11/ws`）。正向模式更省事，建议用正向。
5. 可用 `netstat -ano | findstr :3001` 确认端口处于 `LISTENING`。

> QQ → MC 的图片、表情、语音、视频等非文本消息会分别以 `[图片]`、`[表情]`、`[语音]`、`[视频]` 等占位符转述。勾选「图片/视频转链接」后，图片和 `.mp4` 视频会存到 `pic_http/` 并通过本机 Python HTTP 服务发布（只暴露 `/pic_http/` 路径，不会暴露项目根目录），转述文本为 `[图片] http://公网地址:端口/pic_http/文件名`（视频为 `[视频] .../文件名.mp4`）。链接后面会自动补空格，避免后续文字被并入 URL；链接由你自己提供，稳定不过期（除非删文件）。

**账号风控 / 掉线处理**

- 程序会定期（默认每 30 秒，可关）调用 `get_login_info` 检测 QQ 是否在线。
- 若连接因疑似风控/受限被关闭，或在线检测连续 3 次失败，会**明确告警并停止自动重连**，状态显示「QQ 受限/离线」，避免反复登录加重风控；处理完账号后点「启动/重连 QQ」即可恢复。
- 「自动重连」可关闭：关闭后断开不再自动重连。
- NapCat 核心配置（`napcat_<QQ>.json`）没有直接的风控开关；稳妥做法：保持 `autoTimeSync: true`、不要频繁重登、不要刷屏、使用官方 QQ + 较新 NapCat，被要求验证时按手机 QQ 提示完成。

## Minecraft 聊天小票机

在 **杂项** 页开启后，**只打印玩家聊天**，效果相当于把 `chat.log` 直接打到热敏纸上（ESC/POS + GBK，纯标准库，不依赖 pywin32/PowerShell）。

1. 安装小票机驱动（本机参考型号为 `XP-58`），在「杂项」页点 **刷新** 选打印机；留空会自动优先找在线的 `XP-58`，避免打到 A4 打印机。
2. 勾选 **只打印玩家聊天（相当于 chat.log）**，设置纸宽（58/80mm）、每分钟上限。
3. 点 **测试打印** 打一行示例；勾选 **只看预览（不真打印）** 时会生成 `preview/mcchat-preview.bin`。
4. 默认跳过 `/` 命令；服务器消息、机器人发言、ActionBar 都不打印。

打印出来就是一行行聊天日志，没有标题、分隔线和切纸：

```
[21:20:00] <Steve> 今天挖到钻石啦！
[21:20:07] <Alex> 来主城看烟花
[21:20:15] <Steve> [私聊] 马上到
```

配置项：`misc.mcChatPrintEnabled`、`misc.mcChatPrinterName`、`misc.mcChatPaperWidth`、`misc.mcChatPrintIgnoreCommands`、`misc.mcChatPrintMaxPerMinute`、`misc.mcChatPrintMinInterval`、`misc.mcChatPrintDryRun`。

## 文档转书（上传文档 → 游戏内书与笔）

在 **文档转书** 页：

1. 点「选择文件…」选择 `.docx` / `.doc` / `.txt` 文档（`.docx`/`.txt` 无额外依赖；`.doc` 为尽力而为的文本提取，可能有少量乱码）。
2. 设置「每页最大行数」（**上限 14**，Java 版一屏只能放 14 行，会自动锁死）与「每本书最大页数」（默认 100）。**分页只按行数**；程序用保守字体宽度换行并留安全边距，**保证每页不超过 14 行**（签成成书也不会被截断）。超出每本页数会自动拆成多本。
3. 可选填写「开始提示」「结束提示」（会在游戏公屏各说一句），勾选「写完后把书丢出」。
4. 勾选「**编辑为成书（署名）**」后，机器人会把每本**签名成成书**（作者为机器人名），并在「**书名模板**」里用 `{number}` 表示“第几本”（只含数字）。例：模板 `资本论 P{number}` → 第 1 本署名 `资本论 P1`、第 2 本 `资本论 P2`…；不勾选则保持未署名的**书与笔**。
5. 点「预览分页」查看分页结果，点「**写入书与笔**」开始写入（从头开始）。
6. 写入过程中/书与笔用完时：点「**暂停**」「**停止**」会在当前这本写完后停下，并**记录进度**（写到第几页、下一本编号）；点「**从未写入的地方开始写入**」可接着写；点「**重新写入**」从第一页重来。进度保存在项目 `book_progress.json`。
7. 想从**某一册**开始：在控制行「从第 [ ] 册开始」里填册号，点「**从该册开始写入**」——程序从该册对应的页开始，且署名模板 `{number}` 也从该册号开始（例：填 5 → 从第 5 册写，书名 `…P5`、`P6`…）。
8. 点「清空书与笔内容」可删除机器人背包里**所有书与笔的全部页**（只清空内容，不删除书与笔本身）。

原理：机器人调用 mineflayer，找到背包里的**书与笔**并握在主手，然后发送 `edit_book` 协议包把页面写入（不署名时省略 title → 保持「书与笔」；署名时带上 title → 变成成书）。因此：

- 机器人身上需要有书与笔；若在**创造模式**且勾选了「创造模式下缺少书与笔时自动获取」，会自动补一本。
- 生存模式下没有书与笔时会提示失败；多本内容需要对应数量的书与笔（用完后进度会保留，补齐书后点「从未写入的地方开始写入」继续）。
- 需要机器人有权限写入（服务端一般默认允许），部分插件服/反作弊可能拦截。
- 「清空书与笔内容」通过发送空页 `edit_book`（`pages:[]`）清空；创造模式下若服务器未接受，会直接把该书替换为一本全新的书与笔（同样保持未署名）。

> 关于自动翻页（Java 版）：每页最多 **1024** 个字符、每本最多 **100** 页；游戏一屏固定只能放 **14 行**，一行超过约 **114 像素**会自动换行。程序**以「每页最大行数」为准**分页（上限硬性锁死 **14 行**），并按**保守的字体宽度**换行（中文/全角按 10px、英文取上界、并留 2px 安全边距）——宁可每行少放几个字，也**保证每页渲染出来不超过 14 行**，这样签成成书也不会被截断。

## 游戏内点歌

玩法：玩家在聊天里发 **`[点歌]歌名`** → 机器人（会员账号）解析出可播放直链 → **私聊发回给点歌的人** → 他装了「点歌 Mod」的客户端播放。
**谁点谁听**：不广播、不打扰别人；**服务端不需要装任何插件**。机器人不在线时客户端可本地兜底自己搜歌。

| 谁 | 做什么 |
| --- | --- |
| 玩家 | 装 `点歌 Mod`（[`mc-song-mod/`](mc-song-mod/README.md)，Fabric 1.21.1~26.2），聊天里发 `[点歌]告白气球`（也支持 `[点歌]网易云链接` / `[点歌]歌曲id`）；`[点歌]help` 看用法；`[点歌]停止` 停**自己**的。 |
| 机器人 | 在「点歌」页**扫码登录网易云会员**后，看到 `[点歌]` 就用会员账号解析出**可播放直链**，再 **`/msg` 私聊发回给点歌的人**（谁点谁听，默认文案 **`{player} 点了一首 {music}`** + ` \| 混淆直链`，可在「点歌」页改）；该玩家的客户端 Mod 直接播放（**玩家无需各自登录**）；同时记一条**歌曲日志**。 |
| 服务端 | **什么都不用做**（这是纯客户端 + 机器人方案的关键）。 |

- 「点歌」标签页：设**触发词**、**停止词**（默认 `停止`）、**Mod 下载链接**、**回复文案/冷却**；**扫码登录网易云会员**；也可点「点歌」让机器人在聊天里发 `触发词+歌名`。日志页会显示**歌曲日志**（谁点了什么歌）。
- **代播（一次登录，全服共享）**：机器人在「点歌」页扫码登录网易云会员 → 解析出**可播放直链**发回给点歌的人 → 客户端 Mod 直接播放（VIP 歌也能放完整版，**玩家不用各自登录**）。机器人没开/没登录时，客户端可本地兜底（Mod 配置 `localFallback`）。
- **「点歌台」在 Mod 里（游戏内界面）**：装 Mod 后按 **K** 打开，可**点歌**、看**正在播放**与**我点过的歌**、填**自己的网易云 Cookie**（机器人不在线时本地兜底）、一键停止。
- **谁点谁听（不广播）**：机器人侧 `song.privatePlay`（默认开）把播放数据用 `/msg` **私聊**发给点歌的人，公屏不出现点歌消息；Mod 侧 `onlyMySong`（默认 true）只播「文案里带我的名字」或「我最近点过」的歌 —— 所以**即使机器人是公屏发的，也只有点歌的人会响**。想让全服一起听：把两边开关都关掉（机器人 GUI「只放给点歌的人」取消勾选 + `config/songmod.json` 里 `"onlyMySong": false`）。
- 机器人侧负责「**解析 + 发直链 + 排队**」：默认**新点歌立刻插播**（`song.instantPlay`，不等当前这首放完，响应最快）；同一首歌再点会**直接复用刚才的直链重播**（不再搜索）。玩家发 `[点歌]help` 机器人会**私聊**他全部用法（歌名/停止/台/help/登录登出/链接或 id）——帮助里教的是全角 `【点歌】` 写法（机器人两种都认，而 Mod 只认半角，所以帮助消息不会被 Mod 误当成点歌）。
- **为什么公屏上的直链是「乱码」**：不少服务器的聊天插件会把 `http(s)://…` 整条替换成 `[链接]`，Mod 就收不到直链了（表现：机器人有输出，Mod 却要等 30s 走本地兜底）。所以机器人发的是**混淆直链** `¤m801·music·126·net¦…·mp3`（`¤`=http、`¥`=https；去掉协议头、去掉 `?vuutv=…`、把 `. / :` 换成 `· ¦ ∶`），消息里**不出现** `http`/`://`/`.`，绕过链接过滤；Mod 收到后还原成完整直链再播。文案+直链超过 250 字符时会自动拆两条（文案一条、`[点歌]歌名 | ¤直链` 一条）。消息末尾还会附 `id:<歌曲id>`（**不能用 `#`/`&`，会被服务器当颜色码吃掉**），万一直链被改坏，Mod 就用 id 自己取链。
- **Mod 为什么同时监听 `CHAT` 和 `GAME`**：很多服务器的聊天插件会把玩家消息**改格式后当「系统消息」重播**（形如 `[称号]名字 » 消息`），这种只走 `ClientReceiveMessageEvents.GAME`、不走 `CHAT`；只监听 CHAT 的 Mod 会**完全收不到**机器人那条消息。
- Mod 的触发词/音量在客户端 `config/songmod.json` 里改。
- 限制：只有**装了 Mod** 的玩家能听到；音源目前只有网易云（VIP 歌可能拿不到直链）。

> 另有一套**服务端插件** [`mc-music-bridge/`](mc-music-bridge/README.md)（`ZMusicBridge`）：给**自己能装插件**的服务端用，
> 按 ZMusic v5 的 `zmusic:packet` 协议直接向客户端 ZMusic Mod 下发播放。你这种「服务端动不了」的情况用**上面的客户端 Mod**方案。

## 日志保存

日志保存在**底层**自动完成（`aafm_py/log_saver.py` + 控制器），无需手动操作：

- 日志页显示的每一行（服务器聊天、公告与指令输出、私聊、ActionBar，以及程序自身日志）都会带时间戳缓存。
- **每跨过一天**（程序运行中日期变化）以及**关闭程序时**，各保存一次到项目 `logs/` 目录下。
- 文件名形如 `yyyy_mm_dd_第N次.txt`，例如 `2026_10_12_第1次.txt`；同一天再次保存会递增为 `第2次`、`第3次`…（不会覆盖旧文件）。
- 保存成功后会在日志页提示「日志已保存：<文件名>」。

## 本地文件与安全

- `config.json` / `mcai_chat.json` / `auth_profile.json` / `runtime_config.json` / `qq_runtime_config.json` 属于本地运行时文件，已加入 `.gitignore`，**请勿提交到公开仓库**，它们包含你的 API Key、皮肤站刷新令牌等敏感信息。
- 如需发布到远程仓库，请先确认没有把上述文件以及任何密钥提交进去。

## 免责声明

1. 本项目仅用于学习、研究与个人娱乐，作者不对任何使用后果负责。
2. 使用本项目登录第三方服务器、皮肤站或微软账户属于个人行为；请遵守相关服务器规则、皮肤站服务条款与微软/游戏的服务条款。请勿用于任何违反规则或法律法规的用途。
3. 本项目会自动保存登录凭据与 API 密钥到本地文件（见上文"本地文件与安全"），请妥善保管你的设备与文件；因泄露、误用凭据导致的损失由使用者自行承担。
4. 调用大模型 API 会产生费用，费用由使用者的 API 账户承担，与作者无关。
5. 本项目可能被服务器以任何方式检测或禁止，作者不对账号被封禁、被踢出、数据丢失等任何直接或间接损失负责。
6. 本项目按"现状"提供，不提供任何明示或暗示的担保（包括但不限于适销性、特定用途适用性、不侵权）。

## License

本项目采用 **Apache License 2.0** —— 见 [LICENSE](LICENSE)。你可以自由使用、修改、分发、商用（保留版权声明与许可声明即可）；
该协议还包含**明确的专利授权**，并对贡献者署名/变更说明有要求。
点歌 Mod（`mc-song-mod/`）与 ZMusic 服务端插件（`mc-music-bridge/`）同样以 Apache-2.0 授权。

> 说明：Mod 里内嵌的 MP3 解码库 **JLayer** 是 LGPL 授权的第三方组件（`com.googlecode.soundlibs:jlayer`），
> 与本项目自身的 Apache-2.0 授权相互独立；二次分发时请一并遵守其许可。

## 致谢 / Acknowledgements

感谢以下朋友提交 Issue / PR，帮助项目发现并修复了大量问题：

- [@HU-TAO-520](https://github.com/HU-TAO-520)
  - 提交 Issue **#1、#2、#5–#34**：签到/写书一致性、命令拦截、QQ 反向验证、配置保存、AI 工作队列、点歌取消、每日数据、CSV/分页、构建脚本、依赖安全等 P1–P3 问题；其中 #1 是对项目的支持与鼓励。
  - 提交 PR **#3、#35–#37**：实际修复写书确认、签到发奖、命令拦截、QQ 反向验证、配置原子保存、AI 调度、点歌取消等问题。
- [@FurryAoao](https://github.com/FurryAoao)
  - 提交 Issue **#38**：图片后紧跟 `[哭]` 等表情代码时，`open_url` 正则误匹配导致 `URI.create()` 失败、整条转发消息丢失；该问题已在 **v0.3.3** 修复。

也感谢所有提交反馈、帮忙测试和提出建议的玩家与开发者。

## 贡献者 / Contributors

感谢所有为本项目做出贡献的人：
Thanks to everyone who has contributed to this project:

<a href="https://github.com/QingCheng3962/AI-Helper-In-Minecraft/graphs/contributors">
  <img src="https://contrib.rocks/image?repo=QingCheng3962/AI-Helper-In-Minecraft" />
</a>

> 想参与？欢迎提 Issue / PR（Bug 反馈、功能建议、文档修正、多版本兼容测试都算）。
> Want to help? Issues and PRs are welcome — bug reports, feature ideas, doc fixes and multi-version test results all count.
