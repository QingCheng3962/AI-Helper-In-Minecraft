param(
    [string]$Target = ''
)

$ErrorActionPreference = 'Stop'

# 需要替换/新增的文件（相对 AIHelper 根目录）
$files = @(
    'aafm_py\photo_server.py',
    'aafm_py\chatlog.py',
    'aafm_py\controller.py',
    'aafm_py\chat_template.html'
)

if (-not $Target) {
    $Target = Read-Host '请输入 AIHelper 目录（里面有 main.py），可直接把文件夹拖进来'
}
$Target = $Target.Trim().Trim('"').Trim("'")

if (-not $Target) {
    Write-Host ''
    Write-Host '没有输入目录，已退出。' -ForegroundColor Red
    Read-Host '按回车退出'
    exit 1
}

if (-not (Test-Path -LiteralPath $Target)) {
    Write-Host ''
    Write-Host ('目录不存在：' + $Target) -ForegroundColor Red
    Read-Host '按回车退出'
    exit 1
}
$targetMain = Join-Path $Target 'main.py'
if (-not (Test-Path -LiteralPath $targetMain)) {
    Write-Host ''
    Write-Host '这个目录里没有 main.py，请确认是 AIHelper 安装目录或源码目录。' -ForegroundColor Red
    Read-Host '按回车退出'
    exit 1
}

$src = $PSScriptRoot
$stamp = Get-Date -Format 'yyyyMMdd_HHmmss'
$backup = Join-Path $Target ('_backup_' + $stamp)
$ok = 0
$skip = 0

Write-Host ''
Write-Host ('目标目录：' + $Target)
Write-Host ('备份目录：' + $backup)
Write-Host '----------------------------------------'

foreach ($rel in $files) {
    $s = Join-Path $src $rel
    $d = Join-Path $Target $rel
    if (-not (Test-Path -LiteralPath $s)) {
        Write-Host ('[跳过] 脚本旁边缺少文件：' + $rel) -ForegroundColor Yellow
        $skip++
        continue
    }
    if (Test-Path -LiteralPath $d) {
        $bd = Join-Path $backup $rel
        New-Item -ItemType Directory -Force -Path (Split-Path $bd -Parent) | Out-Null
        Copy-Item -LiteralPath $d -Destination $bd -Force
    }
    New-Item -ItemType Directory -Force -Path (Split-Path $d -Parent) | Out-Null
    Copy-Item -LiteralPath $s -Destination $d -Force
    Write-Host ('[OK] ' + $rel) -ForegroundColor Green
    $ok++
}

Write-Host '----------------------------------------'
Write-Host ('完成：替换 ' + $ok + ' 个，跳过 ' + $skip + ' 个。')
if ($ok -gt 0) {
    Write-Host '请重启 AIHelper（以及它启动的机器人 Node 进程）后生效。' -ForegroundColor Cyan
    Write-Host ('如需还原：把 ' + $backup + ' 里的文件按原路径复制回去。')
}
Write-Host ''
Read-Host '按回车退出'
