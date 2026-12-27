# -*- coding: utf-8 -*-
"""跨会话单实例保护。

同一台机器若重复启动 AI Helper，会各自拉起 bot_engine.js / qq_engine.js，
同一个 Minecraft 账号在服务器上被判定为「重复会话」而一直卡在大厅进不去，
界面始终停在「正在连接...」；QQ 侧还会出现同一条消息回复两遍。

Windows 下用 Global 命名互斥体实现，计划任务（SYSTEM / Session 0）与桌面手动
启动的进程之间也能互相拦截；非 Windows 平台直接放行。
"""

import os

MUTEX_NAME = r"Global\AIHelperMinecraftPayBridge"

_handle = None


def acquire() -> bool:
    """尝试获取单实例锁。返回 False 表示已有实例在运行。

    成功后句柄保存在模块全局变量里，进程退出时由系统自动释放。
    """
    global _handle
    if os.name != "nt":
        return True
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.restype = wintypes.HANDLE
        kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
        handle = kernel32.CreateMutexW(None, False, MUTEX_NAME)
        if not handle:
            err = ctypes.get_last_error()
            # 5 = ERROR_ACCESS_DENIED：锁已存在，但由其它会话（如 SYSTEM）创建、
            # 默认 DACL 不允许当前用户打开；同样视为已有实例在运行。
            return err not in (5, 183)
        if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
            kernel32.CloseHandle(handle)
            return False
        _handle = handle
        return True
    except Exception:  # noqa: BLE001
        return True


def notify_duplicate(message: str, title: str = "AI Helper") -> None:
    """提示用户已有实例在运行；无桌面会话（Session 0）时只打印日志，不弹窗。"""
    try:
        print(message, flush=True)
    except Exception:  # noqa: BLE001
        pass
    if os.name != "nt":
        return
    try:
        import ctypes
        from ctypes import wintypes

        sid = wintypes.DWORD(0)
        ctypes.windll.kernel32.ProcessIdToSessionId(
            ctypes.windll.kernel32.GetCurrentProcessId(), ctypes.byref(sid))
        if sid.value == 0:
            return
        ctypes.windll.user32.MessageBoxW(None, message, title, 0x40)
    except Exception:  # noqa: BLE001
        pass
