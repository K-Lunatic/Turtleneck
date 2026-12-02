# First-run helper for Windows PowerShell. No administrator rights or silent installs.
$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$BundleCandidates = @(
    (Join-Path $Root 'turtleneck\turtleneck.exe'),
    (Join-Path $Root 'turtleneck.exe'),
    (Join-Path $Root 'turtleneck\turtleneck')
)
$Bundle = $BundleCandidates | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
$Arguments = @('skills/university-agent/scripts/install_turtleneck.py') + $args

if ($Bundle) {
    & $Bundle @Arguments
    exit $LASTEXITCODE
}

$Python = Get-Command py -ErrorAction SilentlyContinue
if (-not $Python) { $Python = Get-Command python -ErrorAction SilentlyContinue }
if ($Python) {
    & $Python.Source (Join-Path $Root 'skills\university-agent\scripts\install_turtleneck.py') @args
    exit $LASTEXITCODE
}

Write-Error @'
터틀넥 설치기를 실행하려면 Python이 필요합니다.
Python을 따로 설치하지 않으려면 GitHub Release에서 Windows 무설치 번들을 받아
압축을 푼 뒤 그 폴더의 설치기를 다시 실행하세요.
Codex CLI 또는 Claude Code CLI도 대화형 사용 전에 별도로 설치·로그인해야 합니다.
'@
exit 2
