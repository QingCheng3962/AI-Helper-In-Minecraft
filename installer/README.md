# 便携 exe 构建（v0.4.4 起，免安装）

把整个项目打成一个 **双击即运行的便携 Windows exe**：**不需要安装向导**，双击后首次自动解压到
`%LOCALAPPDATA%\AI-Helper-In-Minecraft`（可用 `/D=目录` 指定）并直接启动 `AIHelper.exe`。
exe **自带全部运行环境**（Python 3.9 + Node + node_modules + SnowLuma + Mod / 服务端插件 jar），目标机不需要另装 Python / Node。

## 构建

环境要求（只在**打包机**上需要）：Windows + Python 3.9（装好 `requirements.txt` 里的依赖）+ Node.js 22+（项目 `node_modules` 已 `npm install`）+ .NET Framework 4 的 `csc.exe`（Windows 自带）。

```powershell
# 1) 先构建点歌 Mod jar（可选，但安装包会把 dist/ 里的 jar 一起带上）
cd mc-song-mod
powershell -ExecutionPolicy Bypass -File build_all.ps1

# 2) 打安装包
cd ..
python installer/build_installer.py                # 带 NapCat（体积大）
python installer/build_installer.py --no-napcat    # 不带 NapCat
python installer/build_installer.py --no-napcat --verify   # 构建 + 静默安装自检
```

产物：`dist/installer/AI-Helper-In-Minecraft-0.4.5-Client-1.21.1-26.2.exe`（支持 Minecraft 1.21.1 ~ 26.2，体积大，已在 `.gitignore`，发布走 GitHub Releases）。

## 便携 exe 做了什么

1. 组装 `payload/`：程序文件 + `runtime/python`（Python 3.9 + 依赖）+ `runtime/node/node.exe` + `node_modules`（仅生产依赖）+ `SnowLuma/`（内置 SnowLuma，不带 config/logs/data/cache）+ `NapCat/`（可选）+ `Mod/`（15 个点歌 Mod jar）+ `服务端插件/`（AIHelperPaper 服务端插件 jar 与配置模板）；
2. 编译 `Portable.cs` 成便携启动 stub；同时编译 `Launcher.cs` → `payload/AIHelper.exe`（用内置 Python 启动 `main.py`）；
3. payload 打成 zip，**追加**到 stub 末尾并写 footer（magic + 偏移 + 长度）；
4. 双击 exe：首次解压到 `%LOCALAPPDATA%\AI-Helper-In-Minecraft`（显示解压进度窗）→ 写 `portable.marker` → 启动 `AIHelper.exe`；之后每次双击秒开（不重复解压，除非 exe 被更新或加 `/FORCE`）。同时支持 `/D=目录` 指定解压位置、`/SELFTEST` 静默解压自检。

```text
AI-Helper-In-Minecraft-0.4.5-Client-1.21.1-26.2.exe /SELFTEST /D=D:\Temp\AIHelper
```

上面的命令只静默解压到指定目录（不启动 GUI），用于自检。

## 说明

- payload 里不带用户数据（`data.db` / `daily.db` / `config.json` 等）；解压目录里已有这些文件时不会被覆盖；
- NapCat 默认打进 `NapCat/`，可用 `--no-napcat` 跳过；
- `Setup.cs` 是旧安装向导源码，已不再作为默认产物（保留备查）；
- 内置 Python 的精简方式：复制标准库（跳过 test/idlelib 等）+ 只带 `requirements.txt` 用到的 site-packages。


## SnowLuma

打包时会从 `D:\SnowLuma-v1.14.22-win-x64` 复制 SnowLuma 到 `SnowLuma/` 并打进 exe。
用户配置、日志、缓存和数据目录不打包，首次运行自行生成。
