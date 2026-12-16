# run-all-evals.ps1 —— 在已设好 QWEN_API_KEY 的终端里一次跑完全部评测
#
# 默认仅在本地检查或预览。显式传 -Live 才会请求模型，可能计费。
# 用法（在仓库根目录，或任意目录直接调用）：
#   .\run-all-evals.ps1 -Live                    # 全量：免费自检 + 真实模型
#   .\run-all-evals.ps1 -FreeOnly          # 只跑不花钱的部分
#   .\run-all-evals.ps1 -Live -Minutes 120 -Workers 4
#   .\run-all-evals.ps1 -Live -OnlyEval          # 只跑 evals.run 的 40 题
#
# 关键点：
# - 不会清除你已设置的环境变量；若未设置才会提示输入。
# - 每次运行使用带时间戳的新目录，避免 --out 撞名。
# - lab.run 未跑完时自动加 --resume 续跑，最多 $ResumeTries 次。
# - --minutes 是软截止：到点停止派发新尝试，已在跑的会跑完。

[CmdletBinding()]
param(
    [string]$Profile    = 'qwen',
    [int]$Minutes       = 120,
    [int]$Workers       = 4,
    [int]$MaxTokens     = 2048,
    [int]$MaxTurns      = 8,
    [int]$ResumeTries   = 3,
    [string]$Tag        = (Get-Date -Format 'yyyyMMdd-HHmmss'),
    [switch]$Live,
    [switch]$FreeOnly,
    [switch]$OnlyEval,
    [switch]$SkipPublic
)

if ($Live -and $FreeOnly) { throw '-Live 与 -FreeOnly 不能混用' }
if (-not $Live) { $FreeOnly = $true }

$ErrorActionPreference = 'Continue'
Set-Location $PSScriptRoot
$py = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
$start = Get-Date

if (-not (Test-Path $py)) {
    Write-Host "找不到虚拟环境 $py" -ForegroundColor Red
    exit 1
}

# ---- 工具函数 -------------------------------------------------------------

function Invoke-Py {
    param([string[]]$Arguments, [string]$Title)
    Write-Host "`n=== $Title ===" -ForegroundColor Cyan
    Write-Host ("  python " + ($Arguments -join ' ')) -ForegroundColor DarkGray
    & $py @Arguments | Out-Host
    $script:LastCode = $LASTEXITCODE
    Write-Host "  退出码 $script:LastCode" -ForegroundColor DarkGray
}

function Get-Incomplete {
    param([string]$Dir)
    $bad = @()
    if (-not (Test-Path $Dir)) { return $bad }
    foreach ($f in Get-ChildItem -Path $Dir -Filter 'report.json' -Recurse -ErrorAction SilentlyContinue) {
        try {
            $r = Get-Content $f.FullName -Raw -Encoding UTF8 | ConvertFrom-Json
            if (-not $r.complete) { $bad += $f.Directory.Name }
        } catch {
            $bad += "$($f.Directory.Name)(读取失败)"
        }
    }
    return $bad
}

function Invoke-LabRun {
    param([string[]]$Arguments, [string]$Title, [string]$OutDir)
    Invoke-Py $Arguments $Title
    for ($try = 2; $try -le $ResumeTries; $try++) {
        $bad = Get-Incomplete $OutDir
        if (-not $bad) { break }
        Write-Host "  未完成：$($bad -join ', ') —— 第 $try 次续跑" -ForegroundColor Yellow
        Invoke-Py ($Arguments + '--resume') "$Title（续跑 $try）"
    }
    $bad = Get-Incomplete $OutDir
    if ($bad) {
        Write-Host "  仍未完成：$($bad -join ', ')。可稍后手动加 --resume 续跑" -ForegroundColor Yellow
    }
}

# ---- 0. 环境检查 ----------------------------------------------------------

if (-not $FreeOnly) {
    if (-not $env:QWEN_API_KEY) {
        Write-Host '未检测到 QWEN_API_KEY，请输入（输入时不回显）' -ForegroundColor Yellow
        $env:QWEN_API_KEY = [System.Net.NetworkCredential]::new(
            '', (Read-Host '千问 API Key' -AsSecureString)).Password
    }
    Write-Host "profile=$Profile  minutes=$Minutes  workers=$Workers  max_tokens=$MaxTokens  tag=$Tag" -ForegroundColor Green
}

# ---- 1. 免费自检 ----------------------------------------------------------

Invoke-Py @('-m', 'pytest', '-q', '--basetemp=.pytest-tmp') '开发测试（不花钱）'
if ($script:LastCode -ne 0) { exit $script:LastCode }
if ($FreeOnly) {
    Write-Host '离线回归完成。需要单独冒烟时运行 python -m evals.run --offline。'
    exit 0
}
Invoke-Py @('-m', 'evals.run', '--offline') '固定脚本冒烟自检（不花钱）'
Invoke-Py @('-m', 'lab.meta') '判分器元评测（不花钱）'

if (-not $SkipPublic) {
    Invoke-Py @('-m', 'lab.public', '--size', '64') '导入公开数据 BFCL + GSM8K（不花钱，需联网）'
    if (Test-Path 'eval-runs/public/bfcl.jsonl') {
        Invoke-Py @('-m', 'lab.meta', '--suite', 'core', 'probes',
                    'eval-runs/public/bfcl.jsonl', 'eval-runs/public/gsm.jsonl') '含公开数据的元评测（不花钱）'
    }
}

# ---- 2. evals.run 40 题 ---------------------------------------------------

$allDir = "eval-runs/v1-live-all-$Tag"
Invoke-Py @('-m', 'evals.run', '--profile', $Profile, '--suite', 'all',
            '--max-turns', "$MaxTurns", '--max-tokens', "$MaxTokens", '--out', $allDir) `
          "evals.run 全 40 题 -> $allDir"
Invoke-Py @('-m', 'evals.review', $allDir, '--regrade') "按当前判分器复核 $allDir"

if ($OnlyEval) {
    Write-Host "`n-OnlyEval：已跳过 lab 实验。" -ForegroundColor Green
    exit 0
}

# ---- 3. lab 六阶段预设 ----------------------------------------------------

$stagesDir = "eval-runs/probes-live-stages-$Tag"
Invoke-LabRun @('-m', 'evals.run', 'matrix', '--profile', $Profile,
                '--preset', 'base', 'tools', 'context', 'guarded', 'research', 'team',
                '--workers', "$Workers", '--minutes', "$Minutes", '--max-tokens', "$MaxTokens",
                '--out', $stagesDir) `
              "lab 六阶段预设（104 题 x 6 配置）-> $stagesDir" $stagesDir

# ---- 4. lab 第一组消融 ----------------------------------------------------

$firstDir = "eval-runs/probes-live-first-$Tag"
Invoke-LabRun @('-m', 'evals.run', 'matrix', '--profile', $Profile, '--matrix', 'lab/first.toml',
                '--workers', "$Workers", '--minutes', "$Minutes", '--max-tokens', "$MaxTokens",
                '--out', $firstDir) `
              "lab 第一组消融（104 题 x 14 配置）-> $firstDir" $firstDir

# ---- 5. lab 第二组消融 ----------------------------------------------------

$secondDir = "eval-runs/probes-live-second-$Tag"
Invoke-LabRun @('-m', 'evals.run', 'matrix', '--profile', $Profile, '--matrix', 'lab/second.toml',
                '--workers', "$Workers", '--minutes', "$Minutes", '--max-tokens', "$MaxTokens",
                '--out', $secondDir) `
              "lab 第二组消融（104 题 x 18 配置）-> $secondDir" $secondDir

# ---- 6. 汇总导出 CSV ------------------------------------------------------

foreach ($dir in @($stagesDir, $firstDir, $secondDir)) {
    if (Test-Path $dir) {
        Invoke-Py @('-m', 'lab.results', $dir) "汇总导出 trials.csv -> $dir"
    }
}

# ---- 7. 总结 --------------------------------------------------------------

Write-Host "`n================ 完成情况 ================" -ForegroundColor Green
foreach ($dir in @($allDir, $stagesDir, $firstDir, $secondDir)) {
    if (-not (Test-Path $dir)) { continue }
    $bad = Get-Incomplete $dir
    if ($bad) {
        Write-Host "  $dir  未完成：$($bad -join ', ')" -ForegroundColor Yellow
    } else {
        Write-Host "  $dir  完整" -ForegroundColor Green
    }
}
$spent = (Get-Date) - $start
Write-Host ("总耗时 {0:hh\:mm\:ss}" -f $spent) -ForegroundColor Green
Write-Host "续跑未完成的目录：把原命令末尾加上 --resume" -ForegroundColor DarkGray
