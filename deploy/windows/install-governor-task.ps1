# Register the LCA Core Governor scheduled task for the current Windows user.
#
#   powershell -NoProfile -ExecutionPolicy Bypass -File deploy\windows\install-governor-task.ps1
#   powershell -NoProfile -ExecutionPolicy Bypass -File deploy\windows\install-governor-task.ps1 -Distro Ubuntu-22.04
#
# Runs as you, only while you are logged on, with your normal rights (no admin, no stored
# password). At each log on (after 1 minute) it starts, inside WSL:
#   cd ~/9nammon-git && python3 scripts/core_governor.py watch --log ~/lca-governor.log
# The governor's lock makes a second copy (cron @reboot, or one started by hand) exit at once.
# List your distros with: wsl.exe -l -v
param(
    [string]$Distro = "Ubuntu",
    [string]$TaskName = "LCA Core Governor"
)
$ErrorActionPreference = "Stop"

if ($Distro -notmatch '^[A-Za-z0-9._-]+$') {
    throw "Distro name '$Distro' may contain only letters, digits, '.', '_' and '-' (see: wsl.exe -l -v)"
}

$xmlPath = Join-Path $PSScriptRoot "lca-governor-task.xml"
$text = Get-Content -Path $xmlPath -Raw -Encoding UTF8
if (-not $text.Contains("-d Ubuntu --")) { throw "unexpected template: '-d Ubuntu --' not found in $xmlPath" }
$text = $text.Replace("-d Ubuntu --", "-d $Distro --")

[xml]$doc = $text
$ns = "http://schemas.microsoft.com/windows/2004/02/mit/task"
$user = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name

# Trigger only on YOUR log on (UserId goes between Enabled and Delay, as the schema orders it).
$trigger = $doc.Task.Triggers.LogonTrigger
$tUser = $doc.CreateElement("UserId", $ns)
$tUser.InnerText = $user
[void]$trigger.InsertBefore($tUser, $trigger.Item("Delay", $ns))

# Run as you (interactive token, least privilege: already in the template).
$principal = $doc.Task.Principals.Principal
$pUser = $doc.CreateElement("UserId", $ns)
$pUser.InnerText = $user
[void]$principal.PrependChild($pUser)

# The XML is handed over as a string: drop the declaration so its encoding cannot disagree.
if ($doc.FirstChild -is [System.Xml.XmlDeclaration]) { [void]$doc.RemoveChild($doc.FirstChild) }

Register-ScheduledTask -Xml $doc.OuterXml -TaskName $TaskName -Force | Out-Null

Write-Host "Registered '$TaskName' for $user (WSL distro: $Distro)."
Write-Host "It starts at your next log on. Start it now:  Start-ScheduledTask -TaskName '$TaskName'"
Write-Host "Check it:   Get-ScheduledTask -TaskName '$TaskName' | Get-ScheduledTaskInfo"
Write-Host "Log (WSL):  wsl.exe -d $Distro -- tail -n 20 ~/lca-governor.log"
Write-Host "Remove it:  Unregister-ScheduledTask -TaskName '$TaskName' -Confirm:`$false"
