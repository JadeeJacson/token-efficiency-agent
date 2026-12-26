# run-paired-eval.ps1 —— 一键跑 lab.run 的新套件：配对四组对照（paired）与难题（hard）
#
# 与 run-model-eval.ps1 分工：
#   run-model-eval.ps1  跑模型层（lab.models：compare/thinking/team/agent/cache）
#   run-paired-eval.ps1 跑工具矩阵层（lab.run：paired 七个主题 + hard 难题）
# 两个脚本输出目录前缀不同（model-* / paired-* / hard-*），可以开两个终端并行。
#
# 默认仅在本地检查或预览。显式传 -Live 才会请求模型，可能计费。
# 用法：
#   .\scripts\run-paired-eval.ps1 -Live                      # 预览 + 七个 paired 主题实时跑
#   .\scripts\run-paired-eval.ps1 -FreeOnly            # 只预览题量和调用上限（无请求、不写盘）
#   .\scripts\run-paired-eval.ps1 -OfflineOnly         # 跑离线配对探针（固定脚本，不花钱、写盘）
#   .\scripts\run-paired-eval.ps1 -Live -Studies context,memory -Seeds 2
#   .\scripts\run-paired-eval.ps1 -Live -Hard -SkipPaired   # 只跑 hard 难题套件
#   .\scripts\run-paired-eval.ps1 -Live -Arms control,a -Studies pipeline   # 先预跑部分配置
#   .\scripts\run-paired-eval.ps1 -Live -Tag 20261213-1      # 复用同一 Tag 会对已存在目录加 --resume
#
# 关键点：
# - 默认 profile 是 config.toml 里的 qwen（千问 MaaS 端点）。
#   换 profile 时记得同时改 -KeyEnv，例如 flash38 用 DASHSCOPE_API_KEY。
# - paired 的 --limit 必须为偶数；四组（control/a/b/ab）齐全才会生成效果表。
# - 续跑前不要改代码或配置，否则 lab.run 会拒绝续跑。
# - 输出上限默认 32768。hard/paired 是长题，实测 low 档单次输出就有 4000+，
#   沿用 lab.run 默认的 2048 会被截断（stop=length 判失败）。
# - 思考档位由 profile 决定（config.toml 的 reasoning_effort），lab.run 没有 --effort；
#   -Thinking 会显式传 --thinking 打开思考。

[CmdletBinding()]
param(
    [string]$Profile   = 'qwen',
    [string]$Config    = 'config.toml',
    [string]$KeyEnv    = 'QWEN_API_KEY',
    [int]$Seeds        = 8,
    [int]$Workers      = 1,
    [double]$Minutes   = 30,
    [int]$MaxTokens    = 32768,
    [switch]$Thinking,
    [int]$Limit        = 0,
    [string[]]$Arms    = @(),
    [string[]]$Studies = @(),
    [switch]$Hard,
    [switch]$SkipPaired,
    [switch]$Live,
    [switch]$FreeOnly,
    [switch]$OfflineOnly,
    [string]$Tag       = (Get-Date -Format 'yyyyMMdd-HHmmss')
)

if ($Live -and ($FreeOnly -or $OfflineOnly)) { throw '-Live 与离线参数不能混用' }
if (-not $Live -and -not $OfflineOnly) { $FreeOnly = $true }

$ErrorActionPreference = 'Continue'
$ProjectRoot = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $ProjectRoot
$py = Join-Path $ProjectRoot '.venv\Scripts\python.exe'
if (-not (Test-Path $py)) {
    Write-Host "找不到虚拟环境 $py" -ForegroundColor Red
    exit 1
}

function Invoke-Py {
    param([string[]]$Arguments, [string]$Title)
    Write-Host "`n=== $Title ===" -ForegroundColor Cyan
    Write-Host ("  python " + ($Arguments -join ' ')) -ForegroundColor DarkGray
    & $py @Arguments | Out-Host
    $script:LastCode = $LASTEXITCODE
    Write-Host "  退出码 $script:LastCode" -ForegroundColor DarkGray
}

# 跑完后扫一遍各配置的 report.json：输出被截断（stop=length）和请求错误。
function Get-PairedIssues {
    param([string]$Dir)
    $trialCount = 0; $length = 0; $errors = 0
    foreach ($reportFile in Get-ChildItem -Path $Dir -Filter 'report.json' -Recurse -ErrorAction SilentlyContinue) {
        try { $report = Get-Content $reportFile.FullName -Raw -Encoding UTF8 | ConvertFrom-Json } catch { continue }
        foreach ($trial in $report.trials) {
            $trialCount++
            if ($trial.stop -eq 'length') { $length++ }
            if ($trial.error) { $errors++ }
        }
    }
    return [pscustomobject]@{ Total = $trialCount; Length = $length; Errors = $errors }
}

$All = @('context', 'editing', 'memory', 'search', 'recovery', 'pipeline', 'workflow')
$names = if ($SkipPaired) { @() } elseif ($Studies.Count) { $Studies } else { $All }
foreach ($studyName in $names) {
    if ($All -notcontains $studyName) {
        Write-Host "未知主题 $studyName，可选：$($All -join ', ')" -ForegroundColor Red
        exit 1
    }
}
if (-not $names.Count -and -not $Hard) {
    Write-Host '没有可跑的任务：指定 -Studies，或用 -Hard 跑难题套件。' -ForegroundColor Red
    exit 1
}
if ($Limit -gt 0 -and $Limit % 2 -ne 0) {
    Write-Host "paired 的 -Limit 必须为偶数（每对题有 clean/stress 两侧）" -ForegroundColor Red
    exit 1
}

Write-Host "profile=$Profile  config=$Config  seeds=$Seeds  workers=$Workers  minutes=$Minutes  tag=$Tag" -ForegroundColor Green
Write-Host "主题：$($names -join ', ')$(if ($Hard) { '  + hard' })" -ForegroundColor Green

# 1. 免费：判分器元评测 + 预览

Invoke-Py @('-m', 'lab.meta', '--suite', 'paired') '配对题判分器元评测（不花钱）'

foreach ($studyName in $names) {
    $preview = @('-m', 'evals.run', 'matrix', '--study', $studyName, '--seeds', "$Seeds", '--config', $Config)
    if ($Limit -gt 0) { $preview += @('--limit', "$Limit") }
    Invoke-Py $preview "预览 $studyName（不花钱，不发请求，不写盘）"
}
if ($Hard) {
    $preview = @('-m', 'evals.run', 'matrix', '--suite', 'hard', '--seeds', "$Seeds", '--config', $Config)
    Invoke-Py $preview '预览 hard（不花钱，不发请求，不写盘）'
}

if ($FreeOnly) {
    Write-Host "`n-FreeOnly：只做了元评测和预览。" -ForegroundColor Green
    exit 0
}

# 2. 离线配对探针（可选）

if ($OfflineOnly) {
    $dirs = @()
    foreach ($studyName in $names) {
        $out = "eval-runs/local/paired-offline-$studyName-$Tag"
        $runArgs = @('-m', 'evals.run', 'matrix', '--study', $studyName, '--seeds', "$Seeds", '--offline',
                     '--workers', "$Workers", '--config', $Config, '--out', $out)
        if ($Limit -gt 0) { $runArgs += @('--limit', "$Limit") }
        if (Test-Path $out) { $runArgs += '--resume' }
        Invoke-Py $runArgs "离线探针 $studyName -> $out"
        $dirs += $out
    }
    foreach ($resultDir in $dirs) {
        if (Test-Path $resultDir) { Invoke-Py @('-m', 'lab.results', $resultDir) "导出 trials.csv 与效果表 $resultDir" }
    }
    Write-Host "`n-OfflineOnly：离线固定策略只测机制，不能当作模型成绩。" -ForegroundColor Green
    exit 0
}

# 3. 实时

if (-not (Get-Item "env:$KeyEnv" -ErrorAction SilentlyContinue)) {
    Write-Host "未检测到 $KeyEnv，请输入（输入时不回显）" -ForegroundColor Yellow
    Set-Item "env:$KeyEnv" ([System.Net.NetworkCredential]::new(
        '', (Read-Host "$KeyEnv" -AsSecureString)).Password)
}

$dirs = @()
foreach ($studyName in $names) {
    $out = "eval-runs/paired-live-$studyName-$Tag"
    $runArgs = @('-m', 'evals.run', 'matrix', '--study', $studyName, '--seeds', "$Seeds",
                 '--profile', $Profile, '--config', $Config,
                 '--workers', "$Workers", '--minutes', "$Minutes", '--max-tokens', "$MaxTokens",
                 '--out', $out)
    if ($Arms.Count) { $runArgs += (@('--only') + $Arms) }
    if ($Limit -gt 0) { $runArgs += @('--limit', "$Limit") }
    if ($Thinking) { $runArgs += '--thinking' }
    if (Test-Path $out) { $runArgs += '--resume' }
    Invoke-Py $runArgs "实时 paired $studyName -> $out"
    $dirs += $out
}
if ($Hard) {
    $out = "eval-runs/hard-live-$Tag"
    $runArgs = @('-m', 'evals.run', 'matrix', '--suite', 'hard', '--seeds', "$Seeds",
                 '--profile', $Profile, '--config', $Config,
                 '--workers', "$Workers", '--minutes', "$Minutes", '--max-tokens', "$MaxTokens",
                 '--out', $out)
    if (Test-Path $out) { $runArgs += '--resume' }
    if ($Thinking) { $runArgs += '--thinking' }
    Invoke-Py $runArgs "实时 hard -> $out"
    $dirs += $out
}

# 4. 导出（免费）

foreach ($resultDir in $dirs) {
    if (Test-Path $resultDir) { Invoke-Py @('-m', 'lab.results', $resultDir) "导出 trials.csv 与效果表 $resultDir" }
}

# 5. 总结

Write-Host "`n================ 完成情况 ================" -ForegroundColor Green
foreach ($resultDir in $dirs) {
    if (Test-Path (Join-Path $resultDir 'trials.csv')) {
        Write-Host "  $resultDir  已导出 trials.csv" -ForegroundColor Green
    } elseif (Test-Path $resultDir) {
        Write-Host "  $resultDir  未完成：排查后用同一命令加 -Tag $Tag 续跑" -ForegroundColor Yellow
    }
    if (Test-Path $resultDir) {
        $issues = Get-PairedIssues $resultDir
        if ($issues.Total -gt 0) {
            Write-Host "    尝试 $($issues.Total)  请求错误 $($issues.Errors)  输出截断 $($issues.Length)" -ForegroundColor DarkGray
        }
        if ($issues.Length -gt 0) {
            Write-Host "    有输出被截断（stop=length，会判失败）：提高 -MaxTokens 后重跑" -ForegroundColor Yellow
        }
    }
}
Write-Host "四组（control/a/b/ab）齐全时 lab.results 才会生成效果表。" -ForegroundColor DarkGray
Write-Host "结果在 eval-runs/paired-* 与 eval-runs/hard-* （Tag $Tag）。归档前请移除凭据、原始请求和本机路径。" -ForegroundColor DarkGray
