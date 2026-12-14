# Registers (or updates) the "WaterH bottle reader" scheduled task: reader.py every 15 minutes
# while you are logged in, hidden (pythonw). Remove it with:  .\install-task.ps1 -Remove
param([switch]$Remove)

$name = 'WaterH bottle reader'
if ($Remove) {
    Unregister-ScheduledTask -TaskName $name -Confirm:$false
    "Removed '$name'."
    return
}

$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$pyw = Join-Path $here '.venv\Scripts\pythonw.exe'
if (-not (Test-Path $pyw)) { throw "No venv at $here\.venv - see README 'PC fallback reader'." }

$action = New-ScheduledTaskAction -Execute $pyw -Argument "`"$here\reader.py`"" -WorkingDirectory $here
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 15)
$settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Minutes 5) `
    -MultipleInstances IgnoreNew -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
$principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited

Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger -Settings $settings `
    -Principal $principal -Description 'Reads the WaterH bottle over Bluetooth and uploads sips to waterh_to_garmin (fallback for the phone).' `
    -Force | Out-Null
"Registered '$name': every 15 min. Log: $here\data\reader.log"
