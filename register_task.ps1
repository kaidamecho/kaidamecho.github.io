# Windowsタスクスケジューラに「毎朝6:30に run_daily.ps1 を実行」を登録する（自分で1回だけ実行）
$script = Join-Path $PSScriptRoot "run_daily.ps1"
$action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$script`""
$trigger = New-ScheduledTaskTrigger -Daily -At 6:30am
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable
Register-ScheduledTask -TaskName "RakutenAffiDaily" -Action $action -Trigger $trigger -Settings $settings -Force
Write-Host "登録しました。解除するには: Unregister-ScheduledTask -TaskName RakutenAffiDaily"
