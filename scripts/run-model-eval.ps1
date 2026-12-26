# run-model-eval.ps1 —— 一键跑 Qwen 3.8 Max / Flash 的模型层实验（python -m lab.models）
#
# 默认仅在本地检查或预览。显式传 -Live 才会请求模型，可能计费。
# 用法（在仓库根目录，或任意目录直接调用）：
#   .\scripts\run-model-eval.ps1 -Live                      # 免费自检 + 预览 + 五个实验实时跑
#   .\scripts\run-model-eval.ps1 -FreeOnly            # 只跑不花钱的部分（自检 + 预览）
#   .\scripts\run-model-eval.ps1 -Live -Only compare,thinking
#   .\scripts\run-model-eval.ps1 -Live -Tag 20261213-1      # 复用同一 Tag 会对已存在的目录加 --resume
#   .\scripts\run-model-eval.ps1 -Live -BaseUrl https://maas.qianwenaiapi.com/compatible-mode/v1
#
# 关键点：
# - 默认端点是千问 MaaS；换端点用 -BaseUrl。
# - Key 只从环境变量读 DASHSCOPE_API_KEY；没有时提示输入（不回显）。
# - 默认档位 medium、输出上限 32768。2026-12-14 实测 qwen3.8-flash 单题思考量：
#   none 不思考 / low 51 / medium 68 / high 58 / xhigh 269 / max 739 reasoning tokens，
#   墙钟 0.81s / 1.07s / 1.25s / 0.99s / 3.44s / 8.14s。批跑默认用 medium 控时间；
#   只在少量必须的高难题上加 -Effort xhigh（max 档单题思考可达 740+，不建议批跑）。
#   实测 low 档思考预算封顶 4096，xhigh 单次输出可到 8800+，用 8192 会被截断（finish=length 判失败）。
#   thinking 实验自带四档，不接受 --effort，脚本会自动跳过。
# - 每次运行用带时间戳的新目录，避免 --out 撞名（目录已存在时必须 --resume）。
# - 续跑前不要改代码或换端点，否则 lab.models 会拒绝续跑（manifest 校验）。
# - cache 实验固定串行，忽略 -Workers。

[CmdletBinding()]
param(
    [string]$BaseUrl        = 'https://maas.qianwenaiapi.com/compatible-mode/v1',
    [string]$Config         = 'config.example.toml',
    [string]$Flash          = 'flash38',
    [string]$Max            = 'max38',
    [string]$Effort         = 'medium',
    [int]$Minutes           = 30,
    [int]$Workers           = 1,
    [int]$MaxTokens         = 32768,
    [string]$Tag            = (Get-Date -Format 'yyyyMMdd-HHmmss'),
    [string[]]$Only         = @(),
    [switch]$Live,
    [switch]$FreeOnly
)

if ($Live -and $FreeOnly) { throw '-Live 与 -FreeOnly 不能混用' }
if (-not $Live) { $FreeOnly = $true }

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

# 跑完后扫一遍结果：输出被截断（finish=length）和思考预算封顶（reasoning 恰好 4096）。
function Get-ModelIssues {
    param([string]$Dir)
    $trialCount = 0; $errors = 0; $length = 0; $cap = 0
    foreach ($reportFile in Get-ChildItem -Path (Join-Path $Dir 'results') -Filter '*.json' -ErrorAction SilentlyContinue) {
        try { $report = Get-Content $reportFile.FullName -Raw -Encoding UTF8 | ConvertFrom-Json } catch { continue }
        $trialCount++
        if ($report.error) { $errors++ }
        foreach ($call in $report.calls) {
            if ($call.finish -eq 'length') { $length++ }
            if ($call.tokens -and $call.tokens.reasoning -eq 4096) { $cap++ }
        }
    }
    return [pscustomobject]@{ Total = $trialCount; Errors = $errors; Length = $length; Cap = $cap }
}

# 每个实验一组固定参数，与 docs/models.md 的示例一致。
$Studies = [ordered]@{
    compare  = @('--seeds', '2')
    thinking = @('--group', 'portfolio', '--seeds', '1')
    team     = @('--group', 'calendar', '--seeds', '2')
    agent    = @('--group', 'calendar', '--only', 'flash', 'max', 'max-compress', '--seeds', '1')
    cache    = @('--group', 'clearing', '--seeds', '8')
}

$names = if ($Only.Count) { $Only } else { @($Studies.Keys) }
foreach ($studyName in $names) {
    if (-not $Studies.Contains($studyName)) {
        Write-Host "未知实验 $studyName，可选：$($Studies.Keys -join ', ')" -ForegroundColor Red
        exit 1
    }
}
if (@('off', 'low', 'medium', 'xhigh') -notcontains $Effort) {
    Write-Host "未知档位 $Effort，可选：off, low, medium, xhigh" -ForegroundColor Red
    exit 1
}

# 0. 环境

$env:DASHSCOPE_BASE_URL = $BaseUrl
Write-Host "base_url=$BaseUrl  config=$Config  flash=$Flash  max=$Max  tag=$Tag" -ForegroundColor Green
Write-Host "实验：$($names -join ', ')  effort=$Effort（thinking 自带四档）  max_tokens=$MaxTokens" -ForegroundColor Green

if (-not $FreeOnly) {
    if (-not $env:DASHSCOPE_API_KEY) {
        Write-Host '未检测到 DASHSCOPE_API_KEY，请输入（输入时不回显）' -ForegroundColor Yellow
        $env:DASHSCOPE_API_KEY = [System.Net.NetworkCredential]::new(
            '', (Read-Host 'API Key' -AsSecureString)).Password
    }
}

# 1. 免费自检与预览

Invoke-Py @('-m', 'lab.meta', '--suite', 'hard') '判分器元评测（不花钱）'
foreach ($studyName in $names) {
    $preview = @('-m', 'lab.models', '--study', $studyName) + $Studies[$studyName] + @('--max-tokens', "$MaxTokens")
    if ($studyName -ne 'thinking') { $preview += @('--effort', $Effort) }
    Invoke-Py $preview "预览 $studyName（不花钱，不发请求）"
}

if ($FreeOnly) {
    Write-Host "`n-FreeOnly：已跳过所有调用模型的实验。" -ForegroundColor Green
    exit 0
}

# 2. 实时实验

$dirs = @()
foreach ($studyName in $names) {
    $out = "eval-runs/model-live-$studyName-$Tag"
    $runArgs = @('-m', 'lab.models', '--study', $studyName) + $Studies[$studyName] +
               @('--live', '--out', $out, '--config', $Config, '--flash', $Flash, '--max', $Max,
                 '--minutes', "$Minutes", '--max-tokens', "$MaxTokens")
    if ($studyName -ne 'thinking') { $runArgs += @('--effort', $Effort) }
    if ($studyName -eq 'cache') {
        $runArgs += @('--workers', '1')
    } else {
        $runArgs += @('--workers', "$Workers")
    }
    if (Test-Path $out) { $runArgs += '--resume' }
    Invoke-Py $runArgs "实时 $studyName -> $out"
    $dirs += $out
}

# 3. 补价（可选）

if (Test-Path 'prices.json') {
    foreach ($resultDir in $dirs) {
        if (Test-Path $resultDir) {
            Invoke-Py @('-m', 'lab.model_review', $resultDir, '--prices', 'prices.json') "按 prices.json 补价 $resultDir"
        }
    }
} else {
    Write-Host "`n没有 prices.json，跳过费用估算。事后可运行：python -m lab.model_review <目录> --prices prices.json" -ForegroundColor DarkGray
}

# 4. 总结

Write-Host "`n================ 完成情况 ================" -ForegroundColor Green
foreach ($resultDir in $dirs) {
    if (Test-Path (Join-Path $resultDir 'summary.json')) {
        Write-Host "  $resultDir  已出报告（summary.json / decisions.csv）" -ForegroundColor Green
    } elseif (Test-Path $resultDir) {
        Write-Host "  $resultDir  未完成：排查后用同一命令加 -Tag $Tag 续跑" -ForegroundColor Yellow
    }
    if (Test-Path (Join-Path $resultDir 'results')) {
        $issues = Get-ModelIssues $resultDir
        Write-Host "    尝试 $($issues.Total)  请求错误 $($issues.Errors)  输出截断 $($issues.Length)  思考封顶4096 $($issues.Cap)" -ForegroundColor DarkGray
        if ($issues.Length -gt 0) {
            Write-Host "    有输出被截断（finish=length，会判失败）：提高 -MaxTokens 后重跑" -ForegroundColor Yellow
        }
        if ($issues.Cap -gt 0) {
            Write-Host "    有思考预算封顶在 4096：low 档的固有上限，提高 -MaxTokens 无效，需换档位（-Effort xhigh）" -ForegroundColor Yellow
        }
    }
}
Write-Host "结果在 eval-runs/model-live-*-$Tag 。归档前请移除凭据、原始请求和本机路径。" -ForegroundColor DarkGray
