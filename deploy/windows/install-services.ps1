# Install the PMS and StaySuite Ledger as Windows services, and the nightly backup as a scheduled task.
# Run in PowerShell as Administrator from C:\StaySuite\smart-hotel after following docs/OPERATIONS.md steps 1-5.
# Uses NSSM (https://nssm.cc) to run Python web servers as services: put nssm.exe in C:\StaySuite\tools first.
# Not yet tried on the resort's server: check each service starts (Get-Service staysuite-*) before relying on it.
$ErrorActionPreference = "Stop"
$root = "C:\StaySuite\smart-hotel"
$py   = "$root\.venv\Scripts\python.exe"
$nssm = "C:\StaySuite\tools\nssm.exe"

function Add-StaySuiteService($name, $folder, $module, $port) {
    & $nssm install $name $py "-m uvicorn $module.main:create_app --factory --host 127.0.0.1 --port $port --proxy-headers --forwarded-allow-ips 127.0.0.1"
    & $nssm set $name AppDirectory "$root\$folder"
    & $nssm set $name AppStdout "C:\StaySuite\logs\$name.log"
    & $nssm set $name AppStderr "C:\StaySuite\logs\$name.log"
    & $nssm set $name AppRotateFiles 1
    & $nssm set $name AppRotateBytes 10485760
    & $nssm set $name Start SERVICE_AUTO_START
    & $nssm start $name
}

New-Item -ItemType Directory -Force C:\StaySuite\logs | Out-Null
Push-Location "$root\pms";    & $py -m app.migrate;         Pop-Location
Push-Location "$root\ledger"; & $py -m staysuite_ledger.migrate; Pop-Location
Add-StaySuiteService "staysuite-pms"    "pms"    "app"         8000
Add-StaySuiteService "staysuite-ledger" "ledger" "staysuite_ledger" 8100

# Nightly backup at 02:30, run from C:\StaySuite\backup where the backup .env lives
$action  = New-ScheduledTaskAction -Execute $py -Argument "$root\ops\backup.py" -WorkingDirectory "C:\StaySuite\backup"
$trigger = New-ScheduledTaskTrigger -Daily -At 2:30am
Register-ScheduledTask -TaskName "StaySuite nightly backup" -Action $action -Trigger $trigger -User "SYSTEM" -RunLevel Highest -Force
Write-Host "Done. Check: Get-Service staysuite-* ; then open http://127.0.0.1:8000/health and http://127.0.0.1:8100/health"
