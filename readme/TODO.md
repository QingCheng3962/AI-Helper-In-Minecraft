# TODO

书与笔（document → book and quill）功能待办。opencode/编辑器可直接识别本文件的 `- [ ]` 复选框。

## 进行中

- [x] 审计修复 P0–P2：`AppConfig.load` 补回漏载的 `chatlog`/`qa` 段（此前保存后重启全部回默认）、`ChatLogConfig` 空关键词不再被旧 `keywords` 回填（旧配置在 load 时一次性迁移，空数组视为用户主动清空）、tkinter 端口扫描异常改用局部变量避免 `except as e` 的 `NameError`、`/chat` 的 `date` 只接受 `YYYY-MM-DD`（页面/下载/接口，防响应头注入与路径穿越）、选择题 `a` 写成数组时归一化判分、补 `pathlib.Path` 导入并清理死代码、`ensureEnd` 与 `end` 不再重复上报；同步 3 条过时断言并补 5 条回归测试（187 passed）。

- [x] 审计修复 #39–#56（15 项）：中继实例/高水位游标与分页、写书来源指纹、ZMusic 请求代次、引擎代次隔离、点歌回执来源校验、XLSX 插列公式平移与公式注入、配置类型容错/损坏备份、好感度落盘回滚、小票线程关闭、AutoEat 代次、OAuth 回调超时/state/单次处理、浏览器启动与跨域 Token 隔离。

- [x] #13：Python 點歌以全域／玩家代次同步停止、解析結果及播放發布；兩套 Mod 同步取消延遲、搜尋、取鏈與播放器連線，拒絕過期提示，保留新請求。Java 隔離回歸含排程／網路替身及實際播放器；聊天協定無請求識別碼的限制另列 README。

- [x] #12：AI 啟停同步設定與執行狀態；重新啟用只接受新代次，清除舊排程／冷卻；涵蓋反覆啟停、等待中啟停、離線重連、停用重載及重複啟用。

- [x] #11：以單一有界 AI 工作者承接訊息、定時、搜尋、圖像與研究；停用／斷線／重載取消舊代次，重連沿用工作者；阻塞 Provider、佇列上限、回覆順序、玩家歸屬、MC／QQ 與週期工作回歸通過。

- [x] #10：JSON 設定及相同直接覆寫路徑改為獨立暫存檔＋同步／關閉後原子替換；回傳儲存結果，介面失敗保留編輯、不顯示成功、不重載舊值；保留停止操作並在關閉時確認是否放棄編輯。
- [x] #9：反向 OneBot 嚴格解析 Token 查詢參數，安全拒絕畸形編碼、空值與重複值；入口替身及本機真實 WebSocket 驗證拒絕後仍能合法連線。
- [x] #8：危險命令攔截正規化根命令的命名空間、大小寫及空白，保留多詞路徑和明確命名空間規則；以假引擎驗證被攔截原命令不下傳。
- [x] #5：簽到交易失敗不發獎；唯讀、查詢／寫入／提交失敗與雙連線並發測試覆蓋。
- [x] #7：以伺服器封包及 NBT／Components 內容核對寫書；無關／本機更新不推進，簽名驗證作者與書名，創造兜底亦須內容回執。
- [x] #6：新增持久化獎勵狀態與固定快照，安全補送未送出項目；管道不明結果不重送，跨日先建立完整新庫再備份替換，避免遺失欠發紀錄。

- [x] 修复“设置行数却写超”：`docbook.paginate` 改为严格单遍排版，`wrap_line` 字宽保守估计（英文 ≤6、`@~`=7、空格 4、窄字符 3、中文/全角 9），保证每行 ≤114px、每页 ≤ 行数/字数上限
- [x] `bookwriter.js`：支持“编辑为成书（署名）”，标题模板 `{number}` 按第几本替换（只含数字）
- [x] `bookwriter.js`：写入进度记录（从 `startPage` 开始、`bookStart` 起始编号），每写完一本回调进度
- [x] `bookwriter.js`：支持停止/暂停（`shouldStop`），书用完时保留进度
- [x] `bot_engine.js`：`writeBook` 透传 `startPage/bookStart/signBook/titleTemplate`；新增 `bookControl`（stop/pause）+ `bookProgress` 事件
- [x] Python：`BotEngine` / `Controller` 桥接 `start_page/book_start/sign_book/title_template`、`bookControl`
- [x] Python：`book_progress.json` 进度读写；`continue_book()` / `rewrite_book()` / `pause_book()`
- [x] GUI：「编辑为成书（署名）」勾选 + 书名模板输入；按钮 停止/暂停/重新写入/从未写入处继续；进度显示
- [x] README：成书署名、编号、进度与停止/暂停/继续说明
- [x] 字数与行数冲突：分页只按「每页最大行数」，字数仅保留 1024 硬上限（移除 GUI「每页最大字数」输入框，进度/继续统一按行数排版）
- [x] 绝对不超 14 行：保守字宽（非 ASCII=10px、ASCII 取上界）+ 2px 安全边距（114→112）+ `pageLines` 硬锁 1..14（配置/GUI/`paginate` 三重），保证每页渲染 ≤14 行、成书不被截断；预览显示每页最宽像素
- [x] 「从第 X 册开始写入」按钮：起始页 =(X−1)×每本页数、`bookStart=X`（署名 `{number}` 从 X 起），越界提示
- [x] QQ 网关框架可切换（默认 SnowLuma）：`QqConfig.framework` + `launcherPath`；Controller 按框架启动（SnowLuma 自动找 launcher.bat/exe，NapCat 用内置）；自动写配置仅 NapCat；GUI 顶部「启动框架」下拉 + 「启动路径」；默认正向地址 ws://127.0.0.1:3001
- [x] SnowLuma 鉴权自动读取：从 `<launcherPath>/config/onebot_*.json` 的 `wsServers[0]` 自动取 host/port/accessToken（解决 WS 401），GUI 加载时自动回填、连接时兜底；手填优先
- [x] QQ 配置按框架拆分：`qq.snowluma` / `qq.napcat` 各自独立（launcherPath/mode/url/accessToken/listenHost/listenPort/autoConfigNewAccounts），旧扁平键自动迁移；`QqConfig.active()`
- [x] NapCat 也支持选文件夹加载（`_napcat_base_dir/_inner_dir/_config_dir/_cache_dir`，留空用项目自带 NapCat/）
- [x] QQ 转述页分模块重排：网关设置 / 双向转发 / 账号安全 / 图片转链接；切换框架自动切换该框架的路径·地址·Token
- [x] SnowLuma token 用真实 WS 握手逐个探测选用（解决 SnowLuma 重启后文件 token 失效导致的 401）；多账号候选排序（上次登录→最近修改）
- [x] 方向开关与网关解耦：新增 `qq.qqToMcEnabled`（QQ→MC 转发开关，关闭只停止发游戏、不断开 QQ、不影响 MC→QQ）；移除会误杀网关的顶部「启用 QQ 转述」勾选，网关由 连接/断开 控制；修 `QqConfig.validate` 重复段；启动探测公网 IP 改后台线程避免卡界面
- [x] 游戏内点歌（新目录 `mc-music-bridge/`，Paper/Spigot 插件 ZMusicBridge，Java/Gradle）：玩家 `[点歌]歌名`（触发词可配）或 `/zmplay 歌名`；插件按 ZMusic v5 `zmusic:packet` 协议自己当服务端，收到 `client.hello` 回 `server.hello`、点歌发 `server.play`（`ZMPK`+v1+JSON envelope，校验 UUID/`mode:replace`/`audio.type:url`/请求头黑名单）；歌曲搜索自写（网易云公开搜索 + `music.163.com/song/media/outer/url` 直链）；`broadcast`/冷却/自定义 Referer；**无需** ZMusic 官方插件/云 API/device_token；已用腾讯镜像的 Gradle Wrapper 构建通过（`dist/ZMusicBridge-1.0.0.jar`），协议编解码做过程序自测
- [x] 主 GUI「点歌」标签页（改为客户端 Mod 方案）：触发词 + 「让机器人点歌」（机器人发 `触发词+歌名` → 所有装了 Mod 的人一起听）；「机器人回复 Mod 下载链接」开关 + 链接 + 文案(`{url}`) + 冷却；说明服务端零改动；`config.json` 的 `song` 段（trigger/replyEnabled/modUrl/replyText/replyCooldownSeconds）
- [x] 控制器：`_maybe_song_reply` —— 看到聊天里的 `[点歌]` 就在公屏回一条 Mod 下载链接（按玩家冷却、跳过机器人自己、没填链接则日志告警），并吞掉这条消息不让 AI 再插嘴
- [x] 新目录 `mc-song-mod/`：**客户端点歌 Mod**（Fabric 1.21.11 / Java 21，Loom 1.19 + JDK25 构建）：监听聊天里的 `[点歌]歌名`（自己发的 + 服务器广播来的），本地用网易云公开接口搜歌 + 内嵌 JLayer 经 `javax.sound` 播放（系统音频，可配音量）；纯客户端触发 → 等于全服点歌且**服务端零改动**；无需 ZMusic 服务端插件/云 API
- [x] 外置登录/网络服务异常友好化：`bot_engine.js` 归类 5xx/非 JSON/超时（`serviceError` 事件）；控制器按「首次 + 每 60 秒一条」提示「外置登录/会话服务暂时不可用（对方问题）」，并进入**指数退避**重连（5s→10s→…→最高 900s），连上后（spawn）自动清除；顺带修 `spawn` 分支里未判空的 `ai_player.set_online(True)`
- [x] 外置登录请求统一 **20s 硬超时**：`3rdparty_auth.js` 的 OAuth/角色/MC token 请求改用 `AbortSignal.timeout(20000)`（原 `fetchRoles` 写的 `timeout:5000` node-fetch 不认=没超时）；`bot_engine.js` 在加载 mineflayer 前替换 `node-fetch` 出口，给 yggdrasil 的 `session/join` 也加 20s 超时（原来完全没超时、会无限挂起）；可用 `AAF_AUTH_TIMEOUT_MS` 覆盖；已用「不可达 IP」实测到点 abort
- [x] 超时后的 `AbortError`（`The user aborted a request.`）归类为 `timeout` → 同样走友好提示 + 退避，不再当普通红字报错
- [x] 点歌 Mod 实测修复两处：①网易云直链是 `302 → http://`，JDK `HttpURLConnection` 不跟随 https→http（实测拿到空 302）→ `SongPlayer` 改为手动逐跳解析 `Location`（http 失败回退 https）；②`openImpl()` 在解码首帧前被调用，`Decoder` 频率/声道为 0 → `0.0Hz/0channels` 打不开音频线路 → 改为像 JLayer 自带设备那样**首帧后再懒建 `SourceDataLine`**；用真实歌曲在本机跑通（`played=true` 7.7s、无报错）。另：Mod 里所有提示切回客户端主线程 + 后台任务 `catch(Throwable)`，不再静默失败
- [x] 点歌停止：Mod 配置 `stopWord`（默认 `停止`），发 `[点歌]停止` 即 `SongPlayer.stop()` 并提示「已停止播放」；机器人侧 `SongConfig.stopWord` 同步跳过（`[点歌]停止` 不再回下载链接）；GUI「点歌」页新增「停止词」输入框
- [x] P0 修复「只有起风了能放，别的歌不行」：根因是 `outer/url` 对 `fee=1` 的会员歌会跳 `music.163.com/404`；改用 `api/song/enhance/player/url`（**320k 直链**），并把默认 Cookie `os=pc; appver=2.9.7` 带上；搜索取**前 5 条候选**、优先挑**完整版**（识别 `freeTrialInfo` 试听片段）；拿不到时给出明确原因（需会员 / 暂不可用）
- [x] 网易云会员：Mod 新增 **扫码登录**（`[点歌]登录`，用免加密的 `login/qrcode/unikey` + `qrcode/client/login` 轮询，803 后从 `Set-Cookie` 取 `MUSIC_U` 自动写入 `neteaseCookie`）；`[点歌]登出` 清除；未登录时 VIP 歌提示「45s 试听」
- [x] 链接点歌：`[点歌]<网易云链接>` / `[点歌]<歌曲id>` 直接播放（`extractId` 支持 `id=`、纯数字、短链跟跳转；`api/song/detail` 取标题歌手，兼容 `ar/al` 字段）
- [x] Mod 播放成功后追加一行**链接提示**（`modUrl` + `hintText`，`{url}` 占位），样式同机器人那条
- [x] 机器人日志页新增**歌曲日志**（新 tag `song`，青色）：每次点歌/停止/登录都记一条，如 `[点歌] Steve 点了歌：起风了（已回复 Mod 下载链接）`
- [x] 多版本编译：源码改用 **Mojang 官方映射（mojmap）**（26.x 无 yarn，一份源码跨 1.21.1~26.2）；`build.gradle` 用 `-Pmcver=` 参数化并自动解析 loader / Fabric API；产物命名 `Song_<项目版本>_<游戏版本>.jar`；`build_all.ps1` 一键编 15 个版本到 `dist/`
- [x] **架构改为「机器人代播」**：方案从「每个玩家各自登录」改成「机器人在控制页登录会员 → 替全服放 VIP 歌」。新增 `aafm_py/netease.py`（搜索/取 320k 直链/识别试听/链接与 id 解析/扫码 unikey+轮询）；控制器 `_resolve_and_post` 用机器人 Cookie 解析后把「`[点歌]歌名 - 歌手 | 直链`」发到公屏；Mod 改为**优先播放机器人直链**，等不到（3.5s）再**本地兜底**；`song` 段新增 `postPlayLink` / `neteaseCookie`
- [x] 机器人 GUI「点歌」页新增**网易云扫码登录**（线程里走 unikey + 轮询，成功自动写入 `neteaseCookie` 并保存）+「机器人代播」开关 + Cookie 输入框 + 状态
- [x] 修复多版本构建：`build.gradle` 改为**内置 Fabric API 版本表**（15 个版本）+ 联网兜底重试，解决「找不到与 MC 1.21.1 匹配的 Fabric API 版本」
- [x] **修复「机器人自己发的播放消息被再次当成点歌」导致的无限循环**（服务器会把 URL 变成 `[链接]`，所以原来的 `| http` 判断失效）：①宽松自身名判断 `_is_self_name`（去掉 `[称号]`/括号再比）；②含 ` | ` 视作机器人自己的格式直接跳过；③刚发过的歌 30s 内去重（`_song_posted_at`）
- [x] 点歌改为**以机器人为准**：Mod 新增 `localFallback`（默认 **false**）；等不到机器人直链时不再自己搜歌（提示「机器人没有响应」），避免各端版本不一致 / VIP 只听 45s；需要本地兜底时在 `config/songmod.json` 打开
- [x] 修复 GUI「扫码登录」成功但不自动填充：`netease.QrLogin` 改用**持久 httpx.Client**，从 Cookie jar 取 `MUSIC_U`（比只解析响应头可靠）；成功后写入输入框 + 立即保存 `config.json`
- [x] 机器人播放文案做成好看的模板：`song.playText`（默认 **`{player} 点了一首 {music}`**，另支持 `{title}`/`{artist}`），发出时自动追加 ` | 直链`；GUI「点歌」页可改。例：`[点歌]Steve 点了一首 夏天的风 - 火羊瞌睡了 | http://…mp3`
- [x] Mod 精简为**只播机器人的直链**：删掉本地搜索/本地登录（`MusicSearch`/`NeteaseLogin`）与 `localFallback`；等不到机器人就提示「**机器人不在线（或没登录网易云），点歌失败**」，绝不做本地兜底
- [x] **机器人真播放队列** + 新 GUI 页「**点歌台**」：`netease` 补上歌曲时长；控制器按队列逐首发（当前放完再发下一条，时长取自接口，未知兜底 3 分钟）；页面可**点歌**（触发词可改）、看**正在播放**与**队列**、**只看自己的**（默认开，可切全部）、**清空队列并停止**；队列里**别人的歌**后面有「**我也要听**」按钮，点了把它再排进队列
- [x] 「点歌台」**改为做进 Mod（游戏内 GUI）**，py 里那个页面已删除：Mod 内按 **K**（可在「按键设置」改）打开「点歌台」——点歌 / 正在播放 / 我点过的 / 填自己的 Cookie / 停止；`KeyMapping` 用反射构造以兼容不同版本的构造签名
- [x] Mod **保底加回来**：`localFallback`（默认 true，有机器人在线**优先用机器人**，3.5s 等不到就本地搜歌）+ 恢复 `MusicSearch`；玩家的 Cookie 由自己抓（Mod 界面里填，不搞 Mod 内扫码）
- [x] 登录体验：GUI 直接把**二维码画出来**（`qrcode`+PIL，已加入 requirements），另有「在浏览器打开 / 复制链接」按钮；`QrLogin` 用持久 `httpx.Client` 从 Cookie jar 取 `MUSIC_U`
- [x] 多版本：**26.x 单独走了另一套**（Minecraft 26.x 未混淆 + 渲染 API 大改）——非重映射 Loom 插件、无 mappings、Java 25、`src/modern`（无界面）；1.21.x 用 mojmap + 重映射 Loom、`src/legacy`（含界面）；26.1.2 已编译通过
- [x] **VIP 歌真正的修复：改用 eapi 接口**。根因：旧接口 `api/song/enhance/player/url` **不认会员权限**（`fee=1` 的会员歌只给 null；游客才给 45s 试听）。改用 **eapi**（`interface3.music.163.com` + AES-128-ECB(`e82ckenh8dichen8`) + md5 摘要 `nobody{path}use{data}md5forencrypt` 的 payload）后，**实测孤勇者拿到 320k 完整直链**（`payed:1`, `fee:1`, 无试听）。机器人（Python，`cryptography`）与 Mod（Java 原生 AES）都已实现，有 Cookie 时优先走 eapi，失败再退回旧接口
- [x] 兜底等待 3.5s → **30s**（避免机器人还在启动/登录时被本地兜底抢先；期间收到机器人直链即以机器人为主）；`SongScreen` 重写（自算宽度居中避开 `drawCenteredString` 签名差异、整体 try/catch 防崩）；按键反射改用 `getDeclaredConstructors`；新增**聊天入口 `[点歌]台`**（按键打不开时的备用）+ `SongConfig.guiWord`
- [x] **K 键没反应的真正原因**：反射里写死了开发期类名 `Class.forName("net.minecraft.client.KeyMapping$Category")`——正式环境 MC 类名是**混淆后**的（`net.minecraft.class_304$…`），开发名不存在 → ClassNotFoundException → **按键根本没注册上**（开发环境能跑，正式环境不生效）。已改为**不看类名/字段名**的写法：遍历构造器只按「参数类型/个数」匹配（`String, InputConstants.Type, int, X`），第 4 参是 String 就用分类名，否则取该类型的一个**静态实例**（`Category` 的 MOVEMENT/MISC…）→ 全程 name-free，1.21.1~1.21.11 通用。注册后 `[点歌]台`/K 都能开界面，且可在「按键设置」里改键。
- [x] 客户端事件回调全部加 try/catch（`onChat` 外层包一层；`SongPlayer` 线程 catch `Throwable`）——任何异常都不再可能把客户端连接搞崩
- [x] **VIP 播放的真实结论**（用实测推翻之前的猜测）：**旧接口 `api/song/enhance/player/url` 带有效 Cookie 时本来就认会员** —— 实测「孤勇者/爱如火」都返回 320k 完整直链（`trial=0`）；不带 Cookie 才只有 30~45s 试听。之前那些「会员歌拿不到」的结论，是当时用的 Cookie 无效/过期（网上粘贴的串）造成的。所以机器人（httpx）**走旧接口**即可，eapi 仅作兜底（Python 侧 eapi 会被服务端判「参数错误」，Java 侧正常）
- [x] 机器人**防自触发/防刷屏**加固：带音频直链的消息一律不当作新点歌；payload 含播放模板固定文字（默认「点了一首」）的跳过；去重 key 归一化（去括号备注/`by …`）60s 内不重复；20 秒内超过 12 次点歌直接忽略。实测把机器人自己发的消息喂回去（且用不认识的名字绕过 `_is_self_name`）→ 正确忽略，队列不增长
- [x] 机器人 GUI「点歌」页新增 **「验证登录」按钮**：`netease.check_login(cookie)` 显示账号昵称 + `vipType`，并实测一首会员歌能不能拿到完整直链；通过就顺手存进 `config.json`
- [x] **公屏把直链替换成「[链接]」导致 Mod 收不到 URL（机器人有输出却唤起不了 Mod、30s 后走本地兜底）**：服务器聊天插件会把 `http(s)://…` 整条替换成 `[链接]`，Mod 自然解析不到直链。改为机器人发**混淆直链**：`[点歌]文案 | ¤m801·music·126·net¦…·mp3`（`¤`=http、`¥`=https，去掉协议头 + 去掉 `?vuutv=…`（实测去掉照样播）+ 把 `. / :` 换成 `· ¦ ∶`）→ 消息里**完全不出现** `http`/`://`/`.`，混淆过滤认不出来；Mod 侧 `extractObfuscatedUrl` 还原成完整直链再播。实测：223 字符（<256 上限）、还原后 HTTP 200 `audio/mpeg`、会员歌无「试听」标记；把机器人这条消息喂回机器人 → 仍被正确忽略（防循环）
- [x] 直链混淆的边界：文案+直链超过 250 字符时**自动拆两条** —— 先发一条**不带触发词**的纯文案（Mod 忽略、玩家看得见谁点了什么），再发 `[点歌]歌名 | ¤混淆直链`；实测两条都 ≤256 字符且直链完整可播
- [x] **快速响应、不排队等**：新增 `song.instantPlay`（默认开，GUI「点歌」页可关）—— 新点歌**立刻插播**，不再按歌长等上一首放完（以前等 3 分钟，客户端 Mod 会误以为机器人没响应、30s 后自己本地搜一遍 = 双重播放）。实测：当前歌还剩 202s 时，B 一点，1 秒内就切到 B 的歌
- [x] **同一首歌再点 = 直接重播，不重新搜索**：`_song_recent` 缓存（`歌名`/`歌名 - 歌手`/渲染文案/玩家当初的关键词 多种别名，8 分钟内有效）→ 换成新的点歌人重发原直链，搜索次数 **0**（实测）。防回声：同一首歌 20 秒内被"再点"超过 4 次直接忽略（万一是自己消息的回声，防死循环）
- [x] **`[点歌]help` → 机器人 `/msg` 私聊该玩家全部用法**（6 条）：歌名 / 停止 / 台 / help / 登录·登出 / 网易云链接或 id / 没装 Mod 怎么办。帮助里教的是**全角 `【点歌】`**写法（机器人两种写法都认：`【点歌】`/`〔点歌〕`/`［点歌］`），这样**客户端 Mod 不会把帮助消息当成一次点歌**（Mod 只认半角 `[点歌]`，否则每个看帮助的人都会 30s 后报「没找到」）。另：`[点歌]台` 机器人不再当成歌曲名去搜（那是 Mod 界面）。
- [x] **改成「谁点谁听」（不广播）**：机器人侧新增 `song.privatePlay`（默认开）—— 播放数据用 **`/msg` 私聊**发给点歌的人，公屏不再出现点歌消息（GUI「点歌」页可关）；名字不合法或私聊失败时退回公屏。Mod 侧新增 `onlyMySong`（默认 true，`config/songmod.json` 可改）—— `isForMe()`：**要么我 5 分钟内点过歌、要么文案里出现我的游戏名**才播，所以即使机器人是公屏发的（或服务器把私聊广播了），也只有点歌的人会真的响。实测：私聊模式下点歌的人收到两条 `/msg`（文案提示 + `[点歌]… | ¤直链 id:…`），公屏 `[点歌]` 消息 **0 条**；关掉开关 → 正好回到公屏模式。
- [x] **别人的消息不再触发我的本地兜底**（谁点谁听的关键）：Mod 现在区分「我自己发的」（`ClientSendMessageEvents.CHAT` → `mine=true`）和「服务器发来的」（`CHAT`/`GAME` → `mine=false`）。收到别人的 `[点歌]歌名`（公屏）时**直接忽略**，不再等 30 秒、不再本地搜歌把别人的歌放出来；`[点歌]停止` / `[点歌]台` 这类指令也**只认自己发的**。机器人侧 `clear_song_queue(who)` **只清该玩家自己的队列**（A 发停止不会关掉 B 已经在听的歌）。
- [x] **`/msg` 超长会被服务器踢（`DecoderException: serverbound/minecraft:chat_command`）—— 已修**：MC 的 256 上限算的是**整条命令**（`/msg ` + 玩家名 + 内容）。之前没算命令前缀，文案长一点（用户模板 `&a{player} &f点了一首 &b{music} &7&o| 验证地址`）就直接超限被踢。现在预留了 `/msg <名字> ` 的长度，超了就**拆成两条**（纯文案一条 + `[点歌]歌名 | ¤直链 id:…` 一条），还超就依次丢 `id:` 标记 / 缩歌名 / 退化成「只发 id（Mod 自己取链）」。实测（用户同款模板 + 长歌名）：最长 **218 字符**、超限 **0 条**。
- [x] **「机器人有输出、Mod 却还是没反应」的第二个（更根本的）原因：事件通道**。很多服务器的聊天插件会把玩家消息**改格式后当「系统消息」重播**（形如 `[称号]名字 » 消息`），这种**不走 `ClientReceiveMessageEvents.CHAT`、只走 `GAME`**；Mod 原来只监听 CHAT，于是机器人那条消息**根本没进来**（表现为干等 30 秒走本地兜底）。已改为**同时监听 `CHAT` + `GAME`**（Fabric 的 GAME 事件签名为 `(Message, boolean overlay)`，两个通道都收；自己给自己发的提示不会走这两个事件，不会自触发）。26.x 版同步修改
- [x] 再加一道**保险**：机器人直链后面附 `id:<歌曲id>`（如 `id:1330348068`），万一服务器把混淆直链也弄坏，Mod 用 `MusicSearch.byId` 自己取链（Mod 里填了 Cookie 就是完整版，没填就是试听）。实测消息 224 字符、仍然没有任何 `http`/`.`/`://`
- [x] **`#`/`&` 都不能用**：实测服务器把 `#3399839173` 当**十六进制颜色码**吃掉（`#339983` 变颜色、只剩 `9173`），`&` 是 MC 颜色符同理 —— 所以 id 标记改成 **`id:3399839173`**（Mod 同时兼容老写法 `#123…`，但机器人只发 `id:`）。当前公屏消息实测：**不含** `#`、`&`、`http`，224 字符
- [x] Mod 加**诊断日志**（排查「机器人发了、Mod 没动静」用）：带触发词的消息一律打 `[songmod] 收到点歌消息: …`，命中直链时打 `[songmod] 用机器人直链播放: …`；启动时打版本标记 `[songmod] 版本 v1.0.0+obflink2-20261017`


- [x] **修复「机器人回复自己说的话」死循环（实测被服务器以 Kicked for spamming 踢出）**：根因是「日志转发」功能把带触发词的日志 [点歌] 没找到「X」 发进了游戏公屏，服务器广播回来又被 _maybe_song_reply 当成新点歌 → 越滚越长（没找到「没找到「…」」）。三层防线：① **日志转发永不发送含触发词的行**（根治）；② _remember_sent/_is_own_echo——机器人发出的一切（send_chat、/msg、chatSent 事件、以及自己写的含触发词日志）都记 15 分钟，收到同样内容直接忽略；③ **熔断**——同一句话 8 秒内被点 ≥3 次即暂停点歌 60 秒并告警。实测：把机器人自己的消息（3 种前缀 × 3 个发送者）喂回去 → **0 次新搜索**；连点 5 次 → 熔断生效；带触发词的日志不再转到游戏 ✅

- [x] **「没找到」的真凶：搜索接口带会员 Cookie 时被网易云返回空结果**。实测同一个搜索：带 MUSIC_U →
esult.songs 为空（显示「没找到」）；**完全不带 Cookie → 正常返回**（起风了/孤勇者/甲乙丙丁 全部 OK，试听标记 trial=0）。根因应该是短时间内搜索请求过多，带会话的请求被风控喂空。修复：① search() **匿名优先**（第 3 次重试才带 Cookie 兜底）；② 每次搜索间隔 ≥0.8 秒 + **5 分钟结果缓存**（同一首歌反复点不再打接口）；③ _get_json 记录 LAST_ERROR（HTTP 状态/异常），
esolve() 在**请求失败**时抛 SearchUnavailable → GUI 显示「解析「X」失败：HTTP 403」而不是误报「没找到「X」」；④ 取播放地址失败时提示「可能被限流，稍等一下再试」。

- [x] 机器人新增聊天命令（都认「提示词」而不是 `[点歌]`）：`[提示词]帮助`（私聊 8 行用法，文案里故意只用全角 `【点歌】`）、`[提示词]好感度 [玩家]`（分数/等级/下一档；数据 `affinity.json`）、`[提示词]今日幸运值`、`[提示词]视频推荐`、`[提示词]签到`。触发判断复用 `ai_player._compile_trigger` + `_split_top_level_commas`，读 `ai_config.triggerRegex`（`ai_player` 关着也能用），没有提示词才退回点歌触发词
- [x] 视频推荐走 `bilibili.recommend()`：大池子（30 条）里挑，**先避开刚推过的 id** → 每次冷却过后再点就是**换一批**；来源可选 番剧追番榜（默认，`season_type=1&day=3`）/ 首页热门 / 全站排行；**发公屏**、**全服共用**冷却（默认 30s，谁点都算）
- [x] GUI 新增「杂项」页：视频推荐（开关/来源/条数/冷却/抬头·每条·冷却中·失败文案）、今日幸运值（开关/上限/文案）、每日签到（开关/金币范围/连签加成/物品·数量/发钱命令/发物命令/成功·已签·未开文案）、**群发私聊**（一句话逐个 `/msg` 所有在线玩家，**玩家之间的间隔秒数**可调，跳过机器人自己，`_remember_sent` 防自触发）。`listPlayers` 由 `bot_engine.js` 提供（等 ≤1.2s 的 `players` 事件）
- [x] **每日数据落 SQLite（修「重启后今天的幸运值被重写」）**：新增 `aafm_py/dailydb.py`（`daily.db`）存**当天幸运值**（第一次查询随机定下来落库，重启/改上限都不再变）+ **当天签到**（`checkin` 表）+ 跨天累计 `player_stats`（连签天数/总次数）+ `meta.current_day`；跨天由 `ensure_day()` 做「备份 → 删除 → 重建」，旧库复制到 `db_backup/db_backup_<时间>.db`，`player_stats` 带到新库所以**连签不断**；`tick` 里每秒 `_maybe_daily_rotate()` 兜跨天
- [x] 每日签到：`[提示词]签到`（也认 打卡/checkin/每日签到）每天一次，金币在 `[最少, 最多]` 随机 + 连签加成，物品可选；奖励由**两行命令**发放（`{player} {value} {item} {count}`，不写 `/` 自动补，整条 ≤250 字符，发前 `_remember_sent`）；帮助里加了签到行。实测：首次 → `/eco give …` + `/give …` + 成功文案；同天再签 → 只回「今天已经签过啦」；重启进程后幸运值与签到状态都还在

- [x] 视频推荐新增两个来源（**五选一**，GUI 下拉框）：`home` = **B 站首页推荐**（`x/web-interface/index/top/rcmd`，先访问一次 bilibili.com 拿 `buvid3` 再调才不会被 `-412 request was banned`；`ps` 只能 12，一次 30 条，实测连推 3 批 0 重合）；`fav` = **我的收藏夹**（`x/v3/fav/resource/list?order=mtime`，**随机翻页 2 页**凑池子，跳过失效条目）。实测：home 3/3 成功、fav 抽到 5 条可用视频；其余来源 1 个没坏
- [x] 收藏夹要登录：`misc.biliCookie`（整条 Cookie 或只填 SESSDATA 值，`cookie_header` 归一化）+ `misc.biliFavMediaId` + `biliFavName`（只用于显示，文案里 `{source}` 会显示成「收藏夹「名字」」）；GUI「杂项 → B 站账号」有 SESSDATA 输入（密码框）+ **「读取收藏夹」按钮**（后台线程调 `login_info`/`fav_folders`，把自建+收藏的夹子填进**可选下拉框**，也能直接填收藏夹 id）+ 状态提示；选 fav 但没配 Cookie 时**在冷却之前**就公屏提示，不白扣冷却。换夹子时「推过」记录按 `fav:<media_id>` 分开记

## 2026-10-25 审计 Issues 修复（#14–#33）

- [x] #14 `SongPlayer`：旧播放线程 finally 只在 `player == mine` 时清引用，不再把新歌的播放器清掉（否则新歌停不了）
- [x] #15 `onlyMySong`：记录自己最近一次点歌的**关键词**；只有「文案含我名字」或「关键词匹配」才播，并在收到后清掉，5 分钟内不再接受别人的歌
- [x] #16 群发私聊 `refresh_player_list`：`eng.running` 是属性，原来写成 `eng.running()` 会抛异常 → 改用属性
- [x] #17 `BotEngine`：读取线程固定自己对应的进程，旧线程结束时不再覆盖新进程的 `_running`
- [x] #18 AI 配置保存后立即 `reload_ai_player()`；`AiPlayer.reload()` 增加配置代次、关闭旧 Provider，迟到的旧回复直接丢弃
- [x] #19 `/msg` 与公屏发送按 **UTF-16 码元** 计长度（`_mc_len` / `_mc_clip`），含 emoji 也不会超 256 被踢
- [x] #20 `daily.db` 跨天：备份失败（或任何异常）不推进日期、不删旧库
- [x] #21 幸运值：已落库的值直接返回，不再被当前上限二次裁剪
- [x] #22 CSV 写入：插列后把表头写回 `grid[0]`，权威描述列 / 别名列不再变成无表头空列
- [x] #23 视频推荐换批：新候选优先，数量不够时用旧候选补，不再整批退回旧池子
- [x] #24 `AiPlayer.tick()`：过期去重清理移到功能开关判断之前，AI/定时回复关闭时也不会无限增长
- [x] #25 `AutoEat`：health 监听器只在构造时注册一次，`toggle()` / `setAutoeat` 不再重复注册
- [x] #26 `quiz.js`：延迟发送回调捕获当时的 session，旧题的答案不会发到新题
- [x] #27 `run_with_api.py`：路由精确匹配、请求体必须是 JSON 对象（≤64KB）、玩家名/金额严格校验
- [x] #28 `ZMusicBridge`：`type` 必须是字符串，`null`/对象/数组安全忽略
- [x] #29 `build_all.ps1`：路径从脚本位置推导、JDK 缺失时明确报错、版本从 `gradle.properties` 读取、按退出码 + 本次产物判定
- [x] #30 `package-lock.json` 根版本/授权与 `package.json` 对齐；README 改为 Node 22+；说明历史 `0.3.0.x` 只是展示编号、非 SemVer
- [x] #31 `docbook.paginate`：硬切分改用 UTF-16 感知的 `_wrap_line`，小预算下 emoji 不超页
- [x] #32 `PacketCodec.encode`：最终帧超过 32760 字节抛 `IllegalArgumentException`，插件侧捕获并提示，不再静默产出超限包
- [x] 回归测试：`tests/test_fix_regressions.py`（8 项）；PR #35/#36/#37 已在独立 worktree 验证：Python 27/50/73 项、Node 40/47/47 项、Java 取消测试 12+12+8 项全部通过

## 2026-10-25 v0.3.2 发布

- [x] 合并 PR #35 / #36 / #37（顺序合并；冲突处理：`dailydb._rotate` 采用「staging 新库 + 备份失败抛错保留旧库」、`config.py`/`gui.py` 采用 PR #36 的原子保存、`ai_player` 采用 PR #37 工作线程并补 `_close_providers`、两套 Mod 保留 PR #37 取消逻辑并补 #15 关键词匹配）
- [x] 合并后完整测试：Python 81 项、Node 47 项、Java 取消 12+12+8 项全部通过
- [x] 版本号升至 **v0.3.2**（`README*.md` / `package.json` / `package-lock.json` / `AGENTS.md`）
- [x] 更新日志拆分：README 只保留最新版 v0.3.2；v0.3.1 及更早（中英）移入 `更新日志.md`
- [x] `package.json` 增加 `engines.node >= 22`；README 环境要求同步（#30）
- [x] `build_all.ps1` 修复 Windows PowerShell 5.1 下的两个问题：①脚本需带 UTF-8 BOM，否则中文注释被按 ANSI 解析、`$g` 变空；②用 `cmd.exe /c` 调用 Gradle，避免 stderr 警告被 `$ErrorActionPreference=Stop` 当成致命错误
- [x] **Mod 全量构建通过（15/15）**：1.21.1 ~ 1.21.11、26.1 ~ 26.2，产物 `mc-song-mod/dist/Song_0.1.0_<游戏版本>.jar`；已逐个校验 `fabric.mod.json` 的 `version=0.1.0` 与按版本注入的 `minecraft` / `java` 依赖
- [x] 构建期网络问题处理：Mojang `client.jar` / `server.jar` 从 BMCLAPI 镜像补齐到 Loom 缓存；1.21.10 mappings 临时下载失败后重试成功

## 2026-10-25 网站接入（QQ → 网站）

- [x] `photo_server.py`：新增 QQ 消息/图片内存环形缓冲（最近 500 条/500 张）与 `/api/qq/messages`、`/api/qq/images`、`/api/qq/stream`（SSE）、`/health`；支持 Token（`X-Token` / `Authorization: Bearer` / `?token=`）与 CORS
- [x] `photo_server.py`：图片响应改为按块读取；HEAD 不再发送 body；API 增加 `since` / `limit` 参数与 `abs_url`（由 `imagePublicBase` 生成）
- [x] `qq_engine.js`：先解析图片再判断文本，纯图片消息以 `[图片]` 进入事件（此前被直接跳过）
- [x] `controller.py`：新增 `_prepare_qq_images()`；网站 API 与 MC 转发共用同一次图片落盘；MC 离线时也保存图片并记录网站消息
- [x] `config.py` / `gui.py`：新增 `qq.webApiEnabled`、`qq.webApiToken` 及 GUI 开关/Token 输入框
- [x] `_build_qq_runtime_config()`：开启网站 API 时向 qq_engine 传 `collectImages: true`
- [x] 回归测试：`tests/test_photo_api.py`（鉴权、消息/图片列表、CORS、图片文件、Controller 落盘与公屏链接），全套 86 项通过
- [x] 文档：新增 `docs/QQ图片网站接入.md`（数据流、配置、Nginx/Caddy、API、Python Web 后台、自己的网站用 Flask/FastAPI 接入、前端轮询/SSE、安全与清理）
- [x] GUI：新增「监听地址」下拉（127.0.0.1 / 0.0.0.0，可手填）与「保留 QQ 图片原始文件名」开关
- [x] 图片命名：`save_image_bytes(..., preserve_name=True)` 保留 QQ 原名（安全字符过滤、扩展名按真实格式修正、重名自动 `_2/_3`、防路径穿越）
- [x] 部署模板：`docs/deploy/nginx-pic.conf`（B 机器反代中继）、`docs/deploy/cloudflared-pic.yml`（CF 隧道指向 B 中继）、`other_qq_pic_sent/qq-relay.service`（systemd）
- [x] **方案二：B 端 Python 中继** `other_qq_pic_sent/relay.py`（标准库）：轮询 A 的 `/api/qq/messages`、下载图片到 `relay_data/pic_http/`、消息落 SQLite、本地自增 id、指纹去重、A 重启 id 归零自动重拉；对外提供 `/api/qq/*`、`/pic_http/*`、`/health` 与 SSE
- [x] **GUI 出站方式**：`qq.webMode`（`local` 此设备出站 / `relay` 内网其他设备出站），选 relay 时自动把监听地址从 127.0.0.1 调到 0.0.0.0
- [x] **Python Web 后台**：`other_qq_pic_sent/webapp.py`（标准库；默认 `require_login=false` 免登录，公开图片墙；可选登录：PBKDF2、会话 Cookie、CSRF、登录限速；CSP、textContent 防 XSS、图片同源白名单、Token 服务端保存）
- [x] B 端图片地址改为 `https://域名/文件名`（不带 `/pic_http/`），同时保留 `/pic_http/` 兼容 A 发到 MC 的旧链接
- [x] 文档重写为两个方案：`docs/QQ图片网站接入.md`（本地直接用 / A+B 中继 + Cloudflare + Python Web 后台）
- [x] 回归测试：`tests/test_qq_relay.py`（同步、图片下载、鉴权、去重、上游 id 回绕）
- [x] 文档：新增 `how to use QSP(QQ sent picture to minecraft).md`（QSP 到 MC/网站的两个方案、GUI 配置、B 部署、Cloudflare、API、安全、排错、命令速查）

## 2026-10-25 v0.3.3-beta 发布

- [x] 版本号升至 **v0.3.3-beta**（README / README_EN / package.json / package-lock / AGENTS）
- [x] 更新日志：README 只留 v0.3.3-beta；v0.3.2（中英）移入 \更新日志.md- [x] B 端默认免登录、图片地址 \/文件名\、Python relay + webapp
- [x] 全量测试 100 项通过

## 2026-11-06 v0.3.3

- [x] 修复图片链接后跟 `[哭]` 等表情代码被并进 URL：链接后强制空格 + 最终 MC 文本 URL 边界处理，避免服务端 `URI.create()` 失败导致整条 system_chat 丢包
- [x] QQ 文本颜色码/占位符防注入：`&`/`§` 中和；引擎用私有区标记真图片/真视频，群友字面量 `[图片]`/`[视频]` 不再抢链接
- [x] 视频 Range：`photo_server.py` / `relay.py` / `webapp.py` 支持 206、`Content-Range`、`Accept-Ranges`
- [x] 媒体大小与磁盘保护：默认单文件 100 MB、磁盘剩余低于 200 MB 暂停保存；超限/空间不足跳过并提示
- [x] 媒体自动清理：A 端每小时最多一次，按保留天数（7 天）/ 总大小（2 GB）清理 `pic_http/` 与过期 `.part`；B 端中继同步清理旧消息与媒体
- [x] 新增 `.mp4` 视频支持：`qq_engine.js` 收集 `video` 段（`videos` 字段）；`controller.py` 新增 `_prepare_qq_videos()`，与图片共用落盘/链接逻辑
- [x] `photo_server.py`：识别 ISO-BMFF `ftyp` 头（`.mp4`/`.m4v`/`.mov`），保留原始文件名；消息序列化增加 `videos`
- [x] `other_qq_pic_sent/relay.py`：同步/下载/入库视频，旧 SQLite 自动补 `videos` 列；根路径 `/文件名.mp4` 可直接访问
- [x] Web 后台：CSP 增加 `media-src 'self'`，图片墙用 `<video controls>` 播放视频
- [x] GUI / 配置说明同步改为「图片/视频转链接」，新增媒体上限/清理配置项
- [x] 回归测试：链接空格、表情代码 URL 分离、`.mp4` 落盘与访问、Range、媒体上限/清理、视频字段序列化、B 端 mp4 同步、QQ 在线玩家命令
- [x] 版本号设为 **v0.3.3**（README / README_EN / package.json / package-lock / AGENTS）

## 2026-11-07 v0.3.4

- [x] QQ 群内工具命令：`[AI工具]在线玩家` / `[AI工具]视频` / `[AI工具]音乐 歌名`；`qq.toolTrigger` 可自定义，与 AI 对话提示词分开，旧 `[AI]在线玩家` 不再当工具命令；OneBot 自消息过滤，避免机器人自己的回复被再次转述
- [x] MC → QQ 支持 `@QQ号`：转述内容里的 `@123456789` 会变成 OneBot `at` 段，真正艾特群友（`qq_engine.js` 的 `sendGroup` 支持 `segments`）
- [x] **Minecraft 聊天小票机**：新增 `aafm_py/receipt_printer.py`（ESC/POS + GBK + Windows winspool RAW，纯标准库），**杂项** 页可开关/选打印机/纸宽/每分钟上限/预览；只打印玩家聊天，效果相当于 `chat.log`（`[时:分:秒] <玩家> 内容`），不打印服务器消息/机器人/ActionBar，也没有标题/分隔线/切纸
- [x] 版本号设为 **v0.3.4**（README / README_EN / package.json / package-lock / AGENTS）

## 2026-11-14 v0.3.6

- [x] 主界面迁移到 CustomTkinter（`aafm_py/gui_ctk.py`：设置/点歌/工具/日志/关于；`main.py` 默认新界面，`--legacy` 回旧界面）
- [x] 点歌 Mod 播放引擎重写：整首下载 + MP3 帧索引（拖动进度 / 倍速重采样 / 暂停 / 精确进度；非 MP3 回流式）
- [x] 点歌 Mod 新界面：点歌 / 一起听 / 我的 三页（进度条、倍速档位、播放控制、歌词模式、音量、Cookie）
- [x] 26.x 版同款界面（`GuiGraphicsExtractor` 提取式渲染 + `setScreenAndShow` + `Hud` 聊天/动作条/标题）
- [x] 一起听：机器人 `_song_listeners` 记账「谁在听什么/已播秒数」，`[点歌]一起听` 名单、`[点歌]一起听 玩家` 按估算进度跟播（`at:` 标记）
- [x] 歌词：按歌曲 id 抓网易云 LRC（`SongLyrics`），动作条/标题/聊天三种显示 + `[点歌]歌词` 切换
- [x] 倍速语法：`[点歌]歌名 1.5`（机器人搜索前剥离）、`[点歌]倍速 1.5`
- [x] 端口扫描：`aafm_py/portscan.py`（常见端口/自定义范围/全端口 + Minecraft status 识别版本/MOTD/人数），新界面「工具」页一键填端口
- [x] 支持与工单 / 开发者博客链接：`aafm_py/links.py` + 新界面「关于」页 + README
- [x] 回归：`tests/run_song_core_java.py`（51 项断言）；两代 Mod 源码 javac 类型检查通过
- [x] GitHub Issues：#39–#56 在 v0.3.5 已修复但未关闭，已逐条留言（修复位置 + 回归测试）并关闭；#58（询问为何不修 issue）已回复并关闭；当前 open issues = 0
- [x] 点歌 Mod jar 构建：1.21.1~1.21.11（11 个）由 Gradle/Loom 构建；26.1/26.1.1/26.1.2/26.2（4 个）用 `mc-song-mod/build_modern_local.py`（javac + zipfile，绕过沙箱 zipfs 只读问题）构建；15 个产物全部校验通过（fabric.mod.json 版本/依赖/java、入口类、GUI 类、内嵌 JLayer、lang）
  - 注意：26.1.1 / 26.2 的 Fabric API 聚合 jar 本机没缓存且下载超时，编译时借用了 26.1.2 的模块 jar；事件接口在 26.x 之间稳定，若实机出现事件不触发，用有网环境跑一次 Gradle 构建即可
- [ ]（非必要）游戏画面渲染 / 群组服菜单选择 / 容器物品左右键交互
## 2026-11-14 v0.3.6-26.11.14（数据层 + 安装包）

- [x] 运行数据统一进 SQLite（`aafm_py/storage.py` → `data.db`）：好感度（原 affinity.json）、写书进度（book_progress.json）、提示词模板（mcai_prompt_templates.json）、QQ 账号记录（qq_accounts.json）
  - 老 JSON 第一次访问自动导入，成功后改名 `<名字>.json.bak`（不删）
  - 表：affinity / kv / prompt_templates / qq_accounts / meta；WAL + 单库一把锁；连接弱引用缓存（没人用自动关，Windows 下临时目录才能删干净）
  - 迁移失败可重试（不会把 `_migrated` 提前置真导致丢数据）
  - 设置文件（config.json / mcai_chat.json）仍保持 JSON：要人手改、带 API Key，放 DB 反而不好维护
- [x] 一键安装包：`installer/`（C# 安装向导 + 启动器 + Python 构建脚本）
  - 自带 Python 3.9 运行时 + requirements 全部依赖 + node.exe + 生产 node_modules；目标机无需另装环境
  - 选安装目录 / 可选 NapCat / 建桌面与开始菜单快捷方式 / 静默安装 `/S /D=\path /NAPCAT=1`
  - 内置 15 个点歌 Mod jar（Mod/）与服务端插件，安装不覆盖 data.db / config.json 等用户数据
  - 自检：静默安装 + 内置 Python 导入全部 aafm_py 模块与第三方依赖通过
- [x] 测试：156 项全部通过（test_affinity_save / test_config_persistence 改成 SQLite 契约）

### v0.3.6-26.11.14 补充（点歌 Mod 修复）

- [x] 点歌台界面重新排版：面板加大（400×300）、区块独占一行，文字不再互相压
- [x] 倍速按钮顺序改为 2.0 / 1.5 / 1.0 / 0.75 / 0.5（左→右）
- [x] 一起听刷屏修复：
  - 机器人收到任何含「一起听名单」的消息（自己的回声/系统重播）直接忽略
  - 一起听名单/加入冷却：列表 10s、加入 5s（机器人侧）+ 客户端 5s 静默冷却
  - **只列正在播的玩家**（按歌曲时长判断活跃；没时长按 5 分钟封顶）
  - 名单/加入不再往聊天刷「正在获取…」，状态只显示在界面
- [x] 拖动进度条 Index out of bounds：解码坏帧自动跳帧重同步（最多 5 次），重采样加越界保护
- [x] 测试：新增 tests/test_song_listen.py（活跃度判断 4 项），Python 160 项通过
- [x] 点歌 HTTP API（不用聊天）：`/api/song/request|state|listeners`，复用图片服务端口+Token；
  配置 `song.apiEnabled`；测试 tests/test_song_api.py（5 项）；文档 docs/点歌API.md（含命令/Mod 直连方案对比）
- [ ] Mod 侧直连 API（`SongApiClient`：点歌/一起听名单走 HTTP，失败回退聊天）——服务端已就绪，待实现并重打 jar
- [x] Mod 直连 API（SongApiClient，纯 Java 标准库，http/https + Token）：
  点歌/一起听名单/加入优先走 HTTPS，失败自动回退聊天；机器人端新增 POST /api/song/join
- [x] Mod「我的」页可配：模式（服务器 / 自用：完全不连服务器）、API 开关、API 地址(https)、Token、机器人超时(5-180s)
- [x] 客户端命令 /songmod join <玩家>（Fabric 客户端命令 API；26.x 用 ClientCommands，1.21.x 用 ClientCommandManager）
- [x] 谁点歌了：机器人播出时公屏播报，可点击按钮（/tellraw + clickEvent → 客户端命令 → HTTPS API join）；
  配置 song.announceRequest / announceStyle(click|plain) / announceText；无 OP 自动回退纯文本
- [x] 一起听「只能点玩家后面的按钮」：名单每行右侧独立按钮，行本身不响应点击；自用模式隐藏/提示
- [x] 测试：tests/test_song_announce.py（4 项）、tests/test_song_api.py 扩展 join；Python 全量 173 项通过
- [x] 两代源码 Gradle 编译通过（1.21.11 / 26.2），全量 15 版本重打 jar
### v0.3.6-26.11.15-Fxied 补充（点歌架构改为服务端解析 + 进度条）

- [x] 点歌改为 `mod → 机器人 HTTP API → 网易云 → API 返回播放数据 → Mod`：
  - 服务端 `POST /api/song/request` 用**机器人自己的 Cookie** 搜索、取会员直链、取歌词（`netease.lyric`），
    返回 `data{title,artist,label,url,id,duration,trial,at,lyrics}`；客户端不再搜歌/取链/查歌词
  - Mod 点歌直接 POST API → 收到播放数据立刻播；不再发聊天、不再回退聊天；「停止」只停本地
  - 一起听：页签切换不再自动请求，只有「刷新名单」发请求；加入仍走 `/api/song/join`（服务端返回进度+歌词）
  - 客户端只配 API 地址/Token/超时/模式；Cookie、端口、触发词等都在机器人侧配置
- [x] 进度条修复：拖动先记时间再判断（不再被 tick 拉回）、`duration>0` 即可拖、拖动后 1.2s 内不覆盖；
  原位 seek 1.5s 未生效时自动按目标进度用直链重新起播（兼容解码器跳不过去的情况）
- [x] 测试：tests/test_song_api.py 改为验证服务端解析返回播放数据/歌词（mock netease），全量 Python 169 项通过
- [x] 全量 15 版本 jar 重打 + 安装包重打
### v0.3.6-26.11.15-Fxied 补充（示例地址写死 + GUI 配置 + 端口 8767）

- [x] Mod 点歌服务地址**写死**为示例站点 `https://cubexmusic.qingchengsep.top`（`SongApiClient.DEFAULT_BASE`）；
  客户端不再显示/允许编辑 API 地址，只填 Token；改地址需改源码重新编译；也可把自己的机器人接入该站点
- [x] 默认端口 8765 → **8767**（config `qq.imageHttpPort`），GUI 可改（CTk 与 tkinter「点歌」页都加「点歌服务（HTTP API）」配置区：
  启用开关 / 端口 / Token / 播报谁点歌 / 播报方式 / 文案 / 网易云 Cookie，保存即生效）
- [x] `Controller.start_song_api()`：保存配置立即启动/停止 HTTP 服务；连接服务器时也会按配置自动启动
- [x] 文档：点歌API.md / README / README_EN 说明「地址写死为示例站点、改需重编译、端口 8767」
- [x] 测试：Python 169 项通过；CTk 配置往返 smoke 通过；两代 Mod 编译通过；15 版本 jar 重打
- [x] 玩家零配置：点歌地址 + **32 位内置握手 Token**（``SongApiClient.DEFAULT_TOKEN` = 服务端 `song.apiToken` 默认值`）；
  客户端每次请求带 X-Token，服务端校验 401；新增 `GET /api/song/ping` 握手自检；
  Mod「我的」页不再显示 Token/地址输入（只保留模式/超时/API 开关）
- [x] AGENTS.md 开发守则：用户要求 push 时**直接用其本机 GitHub 账户**（凭据管理器），不询问/索要/打印 Token

### v0.3.6-26.11.15（聊天点歌 + GUI 设置版）

- [x] 回退到 v0.3.5 后重建：从备份恢复播放引擎/界面/歌词/一起听，点歌改回聊天（`[点歌]歌名`、`[点歌]一起听 玩家`）
- [x] 全部删除 HTTP 网关 API（Mod 端地址/Token/请求逻辑、机器人 /api/song/* 与 GUI 点歌服务配置）
- [x] Mod GUI 只做播放设置：进度条/倍速/暂停/停止/歌词方式/音量/Cookie；一起听页保留
- [x] 保留 v0.3.6 修复：进度条拖动、坏帧重同步、一起听防刷屏、界面不拥挤、倍速顺序
- [x] 版本号 v0.3.6-26.11.15；安装包重做（UI + 全量打包）；160 项 Python 测试通过
