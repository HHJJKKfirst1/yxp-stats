# Register silent twice-daily Windows Scheduled Task for autonomous S10 data & empty-slot sync
$ErrorActionPreference = "Stop"
$TaskName = "YxpStatsAutoSync"
$Pyw = (Get-Command pythonw -ErrorAction SilentlyContinue).Source
if (-not $Pyw) { $Pyw = (Get-Command python).Source }
$Script = "e:\弈仙牌助手\yxp-stats\pipeline\sync_all.py"
$LogFile = "e:\弈仙牌助手\yxp-stats\pipeline\auto_sync.log"
$Runner = "e:\弈仙牌助手\yxp-stats\pipeline\run_sync_silent.py"

$Action = New-ScheduledTaskAction -Execute $Pyw -Argument "`"$Runner`"" -WorkingDirectory "e:\弈仙牌助手\yxp-stats"
$Trigger1 = New-ScheduledTaskTrigger -Daily -At "07:05"
$Trigger2 = New-ScheduledTaskTrigger -Daily -At "17:05"
$Settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Minutes 30)

Register-ScheduledTask -TaskName $TaskName -Action $Action -Trigger @($Trigger1, $Trigger2) -Settings $Settings -Description "Autonomous S10 stats & HuggingFace empty-slot replay sync for HHJJKKfirst1/yxp-stats" -Force | Out-Null
Write-Output "Registered scheduled task: $TaskName (07:05 & 17:05 daily)"
