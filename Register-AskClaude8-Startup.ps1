# Optional explicit owner action, after verifying V8. Does not modify V7 or tunnel tasks.
$ErrorActionPreference = "Stop"
$name = "AskClaude8Local"
if (Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue) {
    throw "Task already exists. Inspect it manually; nothing was changed."
}
$script = Join-Path $PSScriptRoot "Start-V8-Local.ps1"
if (!(Test-Path -LiteralPath $script)) { throw "Run this from the verified installed V8 directory." }
$user = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$exe = Join-Path $PSHOME "powershell.exe"
$action = New-ScheduledTaskAction -Execute $exe -Argument ('-NoProfile -File "' + $script + '" -Supervise')
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $user
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Days 0)
Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger -Principal $principal -Settings $settings
Write-Host "Registered user logon startup (V8 only); no other service changed."
