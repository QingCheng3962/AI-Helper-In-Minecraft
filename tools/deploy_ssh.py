#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把本仓库的代码发布到远端 Windows 上的 AIHelper 安装目录（走 SSH/SFTP）。

设计原则（避免再次出现"发布一次功能全丢"）：

* 只发代码，**绝不覆盖**远端的数据与密钥：``config.json``、``.env``、
  ``*.db`` / ``*.db-wal`` / ``*.db-shm``、``runtime_config.json``、
  ``qq_runtime_config.json``、``mcai_*.json``、``auth_profile.json``、
  ``pic_http/``、``chat/``、``node_modules/`` 都不会被上传。
* 上传前先把远端同名目录备份到 ``_backup_<时间戳>/``，出问题可以直接还原。
* 远端有而仓库没有的代码文件不动；内容一致（大小 + mtime）的文件直接跳过。
* ``--restart`` 时用计划任务在**已登录的用户会话**里重启，保证 GUI 仍然可见。

用法::

    set AHIM_SSH_PASS=xxxx                      # 远端 Administrator 的密码
    python tools/deploy_ssh.py --host 192.168.1.100 --target "C:\\Users\\Administrator\\Desktop\\AI Helper In Minecraft v0.4.2" --restart

    # 如远端主机公钥不在默认 known_hosts 里，先 ssh-keyscan 或显式指定：
    set AHIM_SSH_KNOWN_HOSTS=C:\\Users\\HI\\.ssh\\known_hosts
    python tools/deploy_ssh.py --host ... --known-hosts ... --target ... --dry-run

    # 只看会传哪些文件，不真的上传
    python tools/deploy_ssh.py --host ... --target ... --dry-run
"""
import argparse
import datetime as dt
import getpass
import os
import posixpath
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# 仓库根目录下要发布的单个文件
ROOT_FILES = [
    'main.py', 'package.json', 'package-lock.json', 'requirements.txt',
    'README.md', 'README_EN.md', 'AGENTS.md',
    'app.js', 'bot_engine.js', 'qq_engine.js', 'autoeat.js', 'bookwriter.js',
    'quiz.js', 'verify.js', '3rdparty_auth.js', 'msa_auth.js', 'logger.js',
    'utils.js', 'features.js', 'printer.js', 'chat_parse.js',
]
# 要发布的子目录（只发 .py / .html / .md）
SUBDIRS = [('aafm_py', ('.py', '.html')), ('docs', ('.md',))]

BLOCK_SUFFIX = ('.db', '.db-wal', '.db-shm', '.bak', '.corrupt')
BLOCK_NAMES = {'config.json', '.env', 'auth_profile.json', 'runtime_config.json',
               'qq_runtime_config.json', 'mcai_chat.json',
               'mcai_prompt_templates.json', 'affinity.json'}


def collect_files():
    """返回 [(本地绝对路径, 远端相对路径)]。"""
    out = []
    for name in ROOT_FILES:
        p = os.path.join(ROOT, name)
        if os.path.isfile(p):
            out.append((p, name))
    for sub, exts in SUBDIRS:
        d = os.path.join(ROOT, sub)
        if not os.path.isdir(d):
            continue
        for name in sorted(os.listdir(d)):
            if not name.lower().endswith(exts):
                continue
            p = os.path.join(d, name)
            if os.path.isfile(p):
                out.append((p, sub + '/' + name))
    return [(a, b.replace('/', '\\')) for a, b in out
            if os.path.basename(b) not in BLOCK_NAMES
            and not b.lower().endswith(BLOCK_SUFFIX)]


def connect(host, user, password, port=22, known_hosts=None):
    import paramiko
    cli = paramiko.SSHClient()
    # 必须校验远端主机指纹，禁止自动信任未知主机（防中间人）。
    hosts_file = known_hosts or os.environ.get('AHIM_SSH_KNOWN_HOSTS', '')
    try:
        if hosts_file:
            cli.load_host_keys(os.path.expanduser(hosts_file))
        else:
            cli.load_system_host_keys()
        cli.set_missing_host_key_policy(paramiko.RejectPolicy())
        cli.connect(host, port=port, username=user, password=password,
                    timeout=20, banner_timeout=30, auth_timeout=30)
    except Exception as exc:  # noqa: BLE001
        cli.close()
        hint = ('请先把远端主机公钥加入 known_hosts（ssh-keyscan -p %d %s >> ~/.ssh/known_hosts），'
                '或用 --known-hosts / AHIM_SSH_KNOWN_HOSTS 指定文件。' % (port, host))
        raise SystemExit('SSH 连接或主机指纹校验失败：%s\n%s' % (exc, hint)) from exc
    return cli


def run(cli, cmd, timeout=120):
    stdin, stdout, stderr = cli.exec_command(cmd, timeout=timeout)
    out = stdout.read().decode('utf-8', 'replace')
    err = stderr.read().decode('utf-8', 'replace')
    return out, err


KILL_PS1 = '''$ErrorActionPreference = 'SilentlyContinue'
$found = Get-CimInstance Win32_Process | Where-Object {
    ($_.Name -eq 'python.exe' -and $_.CommandLine -like '*main.py*') -or
    ($_.Name -eq 'node.exe' -and ($_.CommandLine -like '*bot_engine.js*' -or $_.CommandLine -like '*qq_engine.js*'))
}
$out = @()
foreach ($p in $found) {
    $out += "kill $($p.ProcessId) $($p.Name)"
    Stop-Process -Id $p.ProcessId -Force
}
Start-Sleep -Seconds 2
# 还没退干净的直接按 PID 树杀
foreach ($p in (Get-CimInstance Win32_Process | Where-Object { $_.Name -eq 'python.exe' -and $_.CommandLine -like '*main.py*' })) {
    & taskkill /PID $p.ProcessId /T /F | Out-Null
    $out += "taskkill $($p.ProcessId)"
}
if (-not $out) { $out = @('no running ahim') }
$out | Out-File -Encoding utf8 'C:\\Users\\Administrator\\_kill_ahim.txt'
Write-Output 'kill done'
'''


CLICK_PS1 = r'''
$ErrorActionPreference = 'SilentlyContinue'
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
Add-Type @"
using System;
using System.Runtime.InteropServices;
public class W {
  [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
  [DllImport("user32.dll")] public static extern void mouse_event(uint f, uint dx, uint dy, uint d, UIntPtr e);
  public struct RECT { public int Left, Top, Right, Bottom; }
}
"@
$p = Get-Process python | Where-Object { $_.MainWindowTitle -like 'Aafm*' } | Select-Object -First 1
if (-not $p) { 'no ahim window'; exit 1 }
$h = $p.MainWindowHandle
[void][W]::SetForegroundWindow($h)
Start-Sleep -Milliseconds 800
$r = New-Object W+RECT
[void][W]::GetWindowRect($h, [ref]$r)
$x = $r.Left + 100; $y = $r.Top + 61
[System.Windows.Forms.Cursor]::Position = New-Object System.Drawing.Point($x, $y)
Start-Sleep -Milliseconds 300
[W]::mouse_event(0x0002, 0, 0, 0, [UIntPtr]::Zero)
Start-Sleep -Milliseconds 120
[W]::mouse_event(0x0004, 0, 0, 0, [UIntPtr]::Zero)
"clicked $x,$y pid=$($p.Id)"
'''


def ps_connect(cli):
    """点一下 GUI 的「连接」按钮：网页图片服务只有在连接后才启动。"""
    ps1 = 'C:\\Users\\Administrator\\_click_connect.ps1'
    sftp = cli.open_sftp()
    with sftp.file(ps1, 'w') as f:
        f.write(CLICK_PS1)
    sftp.close()
    stamp = 'AHIM_DEPLOY_CONNECT'
    run(cli, 'schtasks /delete /tn "%s" /f' % stamp)
    # 用 SSH 当前登录用户创建交互式计划任务，不传 /ru /rp（密码不进命令行/进程列表）。
    run(cli, 'schtasks /create /tn "%s" /tr "powershell -NoProfile -ExecutionPolicy Bypass -File %s" '
        '/sc once /st 23:58 /it /f' % (stamp, ps1))
    run(cli, 'schtasks /run /tn "%s"' % stamp)
    time.sleep(6)
    print('  · 已触发「连接」按钮')


def ps_restart(cli, target, py_exe):
    """杀掉正在跑的 AHIM，再用计划任务在登录会话里重新拉起。"""
    stamp = 'AHIM_DEPLOY_RESTART'
    bat = posixpath.join(target, '_restart_ahim.bat').replace('/', '\\')
    py_exe = py_exe or 'python'
    bat_body = (
        '@echo off\r\n'
        'cd /d "{target}"\r\n'
        'start "" "{py}" main.py\r\n'
    ).format(target=target, py=py_exe)

    sftp = cli.open_sftp()
    with sftp.file(bat, 'w') as f:
        f.write(bat_body)
    kill_ps1 = 'C:\\Users\\Administrator\\_kill_ahim.ps1'
    with sftp.file(kill_ps1, 'w') as f:
        f.write(KILL_PS1)
    sftp.close()

    run(cli, 'powershell -NoProfile -ExecutionPolicy Bypass -File %s' % kill_ps1)
    time.sleep(4)
    out, _ = run(cli, 'type C:\\Users\\Administrator\\_kill_ahim.txt')
    for line in out.splitlines():
        if line.strip():
            print('  ·', line.strip())

    run(cli, 'schtasks /delete /tn "%s" /f' % stamp)
    # /tr 里的路径本身带空格，必须再套一层引号，否则计划任务会报 0x80070002
    # 用当前 SSH 用户建交互式任务，不把密码放进 /rp 或命令行。
    run(cli, 'schtasks /create /tn "%s" /tr "\\"%s\\"" /sc once /st 23:58 /it /f'
        % (stamp, bat))
    run(cli, 'schtasks /run /tn "%s"' % stamp)
    out, _ = run(cli, 'schtasks /query /tn "%s" /v /fo list' % stamp)
    for line in out.splitlines():
        if 'Result' in line or 'Status' in line:
            print('  · 任务:', line.strip())
    print('  · 已通过计划任务重新启动 AHIM')


def verify(cli, port, mc_host=''):
    """检查图片/聊天网页端口和到游戏服的连接是否回来。"""
    ok_port = ok_mc = False
    for _ in range(10):
        time.sleep(4)
        out, _ = run(cli, 'netstat -ano | findstr :%s' % port)
        ok_port = 'LISTENING' in out
        if mc_host:
            out2, _ = run(cli, 'netstat -ano | findstr "%s"' % mc_host)
            ok_mc = 'ESTABLISHED' in out2
        if ok_port and (ok_mc or not mc_host):
            break
    return ok_port, ok_mc


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--host', default=os.environ.get('AHIM_SSH_HOST', ''))
    ap.add_argument('--user', default=os.environ.get('AHIM_SSH_USER', 'Administrator'))
    ap.add_argument('--password', default=os.environ.get('AHIM_SSH_PASS', ''))
    ap.add_argument('--port', type=int, default=22)
    ap.add_argument('--known-hosts', default=os.environ.get('AHIM_SSH_KNOWN_HOSTS', ''),
                    help='known_hosts 文件（默认系统 ~/.ssh/known_hosts，需先信任远端主机指纹）')
    ap.add_argument('--target', default=os.environ.get('AHIM_SSH_TARGET', ''))
    ap.add_argument('--py-exe', default=os.environ.get('AHIM_PY_EXE', 'python'))
    ap.add_argument('--restart', action='store_true', help='发布完重启远端 AHIM')
    ap.add_argument('--dry-run', action='store_true', help='只列出要传的文件')
    ap.add_argument('--check-port', type=int, default=8765, help='重启后校验的网页端口')
    ap.add_argument('--mc-host', default='', help='重启后校验到游戏服的连接，如 120.220.44.62')
    args = ap.parse_args()

    if not args.host or not args.target:
        ap.error('必须提供 --host 与 --target')

    files = collect_files()
    print('仓库:', ROOT)
    print('远端:', args.target)
    print('待发布文件 %d 个' % len(files))
    if args.dry_run:
        for _, rel in files:
            print('   ', rel)
        return 0

    pwd = args.password or getpass.getpass('远端 %s 的密码: ' % args.user)
    cli = connect(args.host, args.user, pwd, args.port, known_hosts=args.known_hosts)
    sftp = cli.open_sftp()

    stamp = dt.datetime.now().strftime('%Y%m%d_%H%M%S')
    backup = posixpath.join(args.target.replace('\\', '/'), '_backup_' + stamp)
    run(cli, 'if not exist "%s" mkdir "%s"' % (backup.replace('/', '\\'), backup.replace('/', '\\')))

    uploaded = skipped = 0
    for local, rel in files:
        remote = posixpath.join(args.target.replace('\\', '/'), rel.replace('\\', '/'))
        try:
            st = sftp.stat(remote)
            same = (int(st.st_size) == os.path.getsize(local)
                    and abs(int(st.st_mtime) - int(os.path.getmtime(local))) < 2)
        except IOError:
            st, same = None, False
        if same:
            skipped += 1
            continue
        if st is not None:  # 先备份旧文件
            bpath = posixpath.join(backup, rel.replace('\\', '/'))
            run(cli, 'if not exist "%s" mkdir "%s"'
                % (posixpath.dirname(bpath).replace('/', '\\'),
                   posixpath.dirname(bpath).replace('/', '\\')))
            run(cli, 'copy /Y "%s" "%s" >nul' % (remote.replace('/', '\\'), bpath.replace('/', '\\')))
        sftp.put(local, remote)
        uploaded += 1
        print('   ↑', rel)

    sftp.close()
    print('发布完成：上传 %d 个，跳过 %d 个；旧文件备份在 %s' % (uploaded, skipped, backup))

    if args.restart:
        print('重启远端 AHIM …')
        ps_restart(cli, args.target, args.py_exe)
        time.sleep(8)
        ps_connect(cli)          # 网页服务只在「连接」后启动，必须补点一下
        ok_port, ok_mc = verify(cli, args.check_port, args.mc_host)
        print('   · 网页端口 %s: %s' % (args.check_port, 'OK' if ok_port else '未监听'))
        if args.mc_host:
            print('   · 游戏服 %s: %s' % (args.mc_host, '已连接' if ok_mc else '未连接'))
        if not ok_port:
            cli.close()
            return 1
    cli.close()
    return 0


if __name__ == '__main__':
    sys.exit(main())
