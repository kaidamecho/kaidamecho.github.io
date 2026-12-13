# 毎日1回実行：楽天APIから取得 → docs/ にサイト生成 → (gitリポジトリなら) push して公開
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$log = Join-Path $PSScriptRoot "data\run.log"
New-Item -ItemType Directory -Force (Split-Path $log) | Out-Null

"=== $(Get-Date -Format 'yyyy-MM-dd HH:mm') ===" | Out-File $log -Append -Encoding utf8
python main.py 2>&1 | Out-File $log -Append -Encoding utf8

if (Test-Path ".git") {
    git add docs data/prices.sqlite
    git commit -m "daily update $(Get-Date -Format 'yyyy-MM-dd')" | Out-File $log -Append -Encoding utf8
    git push | Out-File $log -Append -Encoding utf8
}
