#Requires -RunAsAdministrator
# Run the LCA core natively on Windows (no WSL, no Docker): gateway + Ollama + cloudflared.
#
# Run from an elevated Windows PowerShell console (not ISE) in the repo root, e.g. E:\9nammon-git:
#   powershell -NoProfile -ExecutionPolicy Bypass -File deploy\windows\setup-native.ps1 -MigrateFromWsl
#
# Safe to run again: every step checks what is already there, and the gateway is restarted on
# the freshly pulled code each run.
# The gateway binds 127.0.0.1:8421 only (app_server refuses anything else); the public way in
# is the Cloudflare tunnel to core.lcacode.com. No firewall port is opened.
# Secrets are never printed: .env values are shown as lengths only, TUNNEL_TOKEN goes straight
# to `cloudflared service install` (newer cloudflared keeps it in a token file, older ones in the
# service command line), the backup passphrase is kept DPAPI-encrypted.
# -MigrateFromWsl copies data\ only when deploy\core\data\data\lca.db does not exist yet: run it
# on the first setup, before the gateway has created an empty store.
# Exit codes: 0 ok, 3 a required secret is missing in deploy\core\.env, 2 WSL does not start
# (-MigrateFromWsl), 1 a step failed.

[CmdletBinding()]
param(
    [switch]$MigrateFromWsl,                 # one time: stop the WSL pod, copy data\ and .env from it
    [string]$WslDistro = "Ubuntu",
    [string]$WslRepo = "/home/hello/9nammon-git",
    [string]$Gguf = "D:\ai_core\models\lca-coder-1.5b-q4_k_m.gguf",
    [switch]$SkipModelRelease,
    [switch]$SkipTunnel,
    [switch]$ReinstallTunnel,                # re-register cloudflared, e.g. after rotating TUNNEL_TOKEN
    [switch]$RunTests,                       # full unittest run (about 5 minutes on an i3)
    [switch]$SkipBackup,
    [switch]$SkipBundle
)

$ErrorActionPreference = "Stop"
if ($Host.Name -ne "ConsoleHost") { throw "run this in a PowerShell console, not $($Host.Name) (ISE turns native stderr into errors)" }
$Repo = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$Core = Join-Path $Repo "deploy\core"
$EnvFile = Join-Path $Core ".env"
$DataDir = Join-Path $Core "data"
$LcaHome = Join-Path $env:USERPROFILE "lca"
$Metrics = "127.0.0.1:20241"
$Results = [ordered]@{}

function Step($name) { Write-Host ""; Write-Host "== $name ==" -ForegroundColor Cyan }
function Mark($name, $status) { $Results[$name] = $status; Write-Host "   -> $status" }
function Refresh-Path {
    $env:Path = [Environment]::GetEnvironmentVariable("Path", "Machine") + ";" +
                [Environment]::GetEnvironmentVariable("Path", "User")
}
function Need($cmd, $hint) {
    if (-not (Get-Command $cmd -ErrorAction SilentlyContinue)) { throw "$cmd not found: $hint" }
}
function Sq($s) { $s -replace "'", "''" }    # for a value placed inside '...' in generated code
function Get-HealthCode($url, $timeout = 15) {
    # Windows PowerShell 5.1 throws on 4xx/5xx; return the status code either way (0 = no answer).
    try { return [int](Invoke-WebRequest $url -UseBasicParsing -TimeoutSec $timeout).StatusCode }
    catch { if ($_.Exception.Response) { return [int]$_.Exception.Response.StatusCode } else { return 0 } }
}
function Wsl-Run($cmd) {
    wsl.exe -d $WslDistro -- bash -lc $cmd
    if ($LASTEXITCODE) { throw "WSL step failed ($LASTEXITCODE): $cmd" }
}

if ((Test-Path $LcaHome) -and -not (Test-Path $LcaHome -PathType Container)) {
    # Seen on the HP: %USERPROFILE%\lca was a plain file, so every copy into it failed.
    # Keep that file (renamed), never delete it.
    $aside = $LcaHome + ".file-" + (Get-Date -Format "yyyyMMdd-HHmmss")
    Move-Item $LcaHome $aside
    Write-Host "   $LcaHome was a file, not a folder; kept it as $aside" -ForegroundColor Yellow
}
New-Item -ItemType Directory -Force $LcaHome | Out-Null
Set-Location $Repo
Need git "install Git for Windows"
Need python "install Python 3.12 and tick 'Add to PATH'"
python -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)"
if ($LASTEXITCODE) { throw "python on PATH is not a real Python 3.10+ (the Windows Store stub?)" }

# ---- 0. stop the old Docker-era pieces -------------------------------------------------------
Step "0. stop the old governor and the WSL pod"
if (Get-ScheduledTask -TaskName "LCA Core Governor" -ErrorAction SilentlyContinue) {
    Disable-ScheduledTask -TaskName "LCA Core Governor" | Out-Null
}
Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match "core_governor" } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
if ($MigrateFromWsl) {
    # Probe first: a broken WSL service (Wsl/CO_E_SERVER_EXEC_FAILURE) gives exit -1 and a
    # stack trace otherwise. Restarting the service is not destructive; data stays in the distro.
    $prevEap = $ErrorActionPreference; $ErrorActionPreference = "Continue"
    $said = wsl.exe -d $WslDistro -- true 2>&1 | Out-String
    $probe = $LASTEXITCODE; $ErrorActionPreference = $prevEap
    if ($probe) {
        Write-Host ("   wsl said: " + ($said -replace "`0", "").Trim())
        Write-Host "   WSL does not start (exit $probe). Run these, then run this script again:" -ForegroundColor Yellow
        Write-Host "     Restart-Service WslService -Force"
        Write-Host "     # older Windows: Restart-Service LxssManager -Force"
        Write-Host "     wsl --shutdown"
        Write-Host "     wsl -d $WslDistro -- echo ok"
        Write-Host "   If 'echo ok' still fails, restart Windows and try again."
        exit 2
    }
    # The [c] keeps pkill from matching this very bash command line.
    # `down` removes the containers (restart: unless-stopped would bring a second tunnel back),
    # keeps data/ and the ollama volume.
    Wsl-Run "pkill -f '[c]ore_governor.py watch' || true; cd $WslRepo/deploy/core && docker compose --profile ollama down"
    $left = wsl.exe -d $WslDistro -- bash -c "cd $WslRepo/deploy/core && docker compose --profile ollama ps -q"
    if ($LASTEXITCODE -or $left) { throw "the WSL pod is still running; stop it before copying data\" }
    $dd = wsl.exe -d $WslDistro -- bash -c "grep -E '^LCA_DATA_DIR=' $WslRepo/deploy/core/.env | cut -d= -f2-"
    if ($dd -and $dd.Trim() -notin @("./data", "data")) { throw "LCA_DATA_DIR in the WSL .env is not ./data; copy that folder by hand" }
}
Mark "0 stop old" "ok"

# ---- 1. code ---------------------------------------------------------------------------------
Step "1. sync main"
if (git status --porcelain --untracked-files=no) {
    git stash push -m ("setup-native-" + (Get-Date -Format "yyyyMMdd-HHmm")) | Out-Null
    Write-Host "   local edits stashed (git stash list)"
}
git fetch origin; if ($LASTEXITCODE) { throw "git fetch failed" }
git checkout main; if ($LASTEXITCODE) { throw "git checkout main failed" }
git pull --ff-only origin main; if ($LASTEXITCODE) { throw "git pull failed" }
Mark "1 sync" (git log -1 --format="%h %s")

# ---- 2. data + .env --------------------------------------------------------------------------
Step "2. data and .env"
if ($MigrateFromWsl) {
    $wslCore = "\\wsl.localhost\$WslDistro" + ($WslRepo -replace "/", "\") + "\deploy\core"
    if (-not (Test-Path (Join-Path $DataDir "data\lca.db"))) {
        # An older folder holds keys: keep it outside the repo, never under a name git could add.
        if (Test-Path $DataDir) {
            # robocopy /MOVE works across drives (repo on E:, profile on C:); Move-Item does not.
            robocopy $DataDir (Join-Path $LcaHome ("data.old-" + (Get-Date -Format "yyyyMMdd-HHmm"))) /E /MOVE /R:1 /W:1 /NFL /NDL /NJH /NJS | Out-Null
            if ($LASTEXITCODE -ge 8) { throw "could not move the old data\ folder ($LASTEXITCODE)" }
        }
        robocopy "$wslCore\data" $DataDir /E /R:1 /W:1 /NFL /NDL /NJH /NJS | Out-Null
        if ($LASTEXITCODE -ge 8) { throw "robocopy of data\ failed ($LASTEXITCODE)" }
    }
    if (-not (Test-Path $EnvFile)) { Copy-Item "$wslCore\.env" $EnvFile }
}
if (-not (Test-Path $EnvFile)) { Write-Host "MISSING: deploy\core\.env (copy deploy\core\.env.example and fill it in)"; exit 3 }
if ([IO.File]::ReadAllBytes($EnvFile) | Where-Object { $_ -gt 127 }) { throw ".env has non-ASCII characters; fix them by hand first (this script rewrites it as ASCII)" }
$bak = Join-Path $LcaHome "core.env.bak"
Copy-Item $EnvFile $bak -Force
$lines = @(Get-Content $EnvFile | Where-Object {
    $_ -ne "# OLLAMA_MEM_LIMIT=6gOLLAMA_MEM_LIMIT=3g" -and $_ -notmatch "^LCA_OLLAMA_KEEP_ALIVE=" })
$lines += "LCA_OLLAMA_KEEP_ALIVE=2h"
Set-Content -Path $EnvFile -Value $lines -Encoding ascii
foreach ($f in @($EnvFile, $bak)) {
    icacls $f /inheritance:r /grant:r "${env:USERNAME}:(M)" "SYSTEM:(F)" "Administrators:(F)" | Out-Null
}
$vals = @{}
foreach ($l in $lines) { if ($l -match "^([A-Za-z_][A-Za-z0-9_]*)=(.*)$") { $vals[$Matches[1]] = $Matches[2].Trim().Trim('"') } }
$vals.Keys | Sort-Object | ForEach-Object { "   {0,-28} len={1}" -f $_, $vals[$_].Length }
$missing = @("TUNNEL_TOKEN", "GOOGLE_CLIENT_SECRET", "LCA_ISSUANCE_SECRET") | Where-Object { -not $vals[$_] }
if ($missing) { $missing | ForEach-Object { Write-Host "MISSING: $_ in deploy\core\.env" }; exit 3 }
if (-not (Test-Path (Join-Path $DataDir "data\lca.db"))) { Write-Host "   note: no data\data\lca.db yet; the gateway creates a new, empty store" }
Mark "2 env" "ok (secrets present, values not shown)"

# ---- 3. Ollama -------------------------------------------------------------------------------
Step "3. Ollama"
# Set the limits before installing: the installer starts the app, which reads them at start.
$changed = $false
foreach ($kv in @(@("OLLAMA_HOST", "127.0.0.1:11434"), @("OLLAMA_MAX_LOADED_MODELS", "1"), @("OLLAMA_NUM_PARALLEL", "1"))) {
    if ([Environment]::GetEnvironmentVariable($kv[0], "User") -ne $kv[1]) { $changed = $true }
    [Environment]::SetEnvironmentVariable($kv[0], $kv[1], "User"); Set-Item "Env:$($kv[0])" $kv[1]
}
$ollamaDir = Join-Path $env:LOCALAPPDATA "Programs\Ollama"
if (-not (Test-Path (Join-Path $ollamaDir "ollama.exe")) -and -not (Get-Command ollama -ErrorAction SilentlyContinue)) {
    winget install --id Ollama.Ollama -e --silent --accept-source-agreements --accept-package-agreements
    if ($LASTEXITCODE) { throw "winget install Ollama failed ($LASTEXITCODE)" }
    $changed = $true
}
Refresh-Path
if (-not (Get-Command ollama -ErrorAction SilentlyContinue)) { $env:Path += ";$ollamaDir" }
Need ollama "Ollama did not install; get it from https://ollama.com/download/windows"
if ($changed) { Get-Process "ollama*" -ErrorAction SilentlyContinue | Stop-Process -Force; Start-Sleep 2 }
if ((Get-HealthCode "http://127.0.0.1:11434/api/version") -ne 200) {
    $app = Join-Path $ollamaDir "ollama app.exe"
    if (Test-Path $app) { Start-Process $app } else { Start-Process ollama -ArgumentList "serve" -WindowStyle Hidden }
    foreach ($i in 1..30) { Start-Sleep 2; if ((Get-HealthCode "http://127.0.0.1:11434/api/version") -eq 200) { break } }
}
if ((Get-HealthCode "http://127.0.0.1:11434/api/version") -ne 200) { throw "Ollama does not answer on 127.0.0.1:11434" }
$tags = @((Invoke-RestMethod http://127.0.0.1:11434/api/tags).models.name)
if ($tags -notcontains "qwen2.5-coder:1.5b") { ollama pull qwen2.5-coder:1.5b; if ($LASTEXITCODE) { throw "pull failed" } }
if (-not $SkipModelRelease) {
    if (-not (Test-Path $Gguf)) { throw "GGUF not found: $Gguf" }
    python scripts\model_refresh.py check $Gguf --base qwen2.5-coder:1.5b --ollama-host
    if ($LASTEXITCODE) { throw "model check failed" }
    python scripts\model_refresh.py release $Gguf --base qwen2.5-coder:1.5b --ollama-host --apply
    if ($LASTEXITCODE) { throw "model release failed" }
    $reply = ollama run lca-ai:latest "Reply with the single word: ready"
    Write-Host "   lca-ai says: $reply"
}
$tags = @((Invoke-RestMethod http://127.0.0.1:11434/api/tags).models.name)
$other = $tags | Where-Object { $_ -notmatch "^(qwen2\.5-coder:(1\.5b|0\.5b)|lca-[a-z-]+:.*)$" }
if ($other) { Write-Host "   WARNING: models this 8 GB host should not keep: $($other -join ', ') (ollama rm <name>)" }
Mark "3 ollama" ("ok: " + ($tags -join ", "))

# ---- 4. gateway + tunnel ---------------------------------------------------------------------
Step "4. core gateway (127.0.0.1:8421) and tunnel"
python -m pip install --quiet "psutil==7.2.2" "cryptography==50.0.1"
if ($LASTEXITCODE) { throw "pip install failed" }
$start = Join-Path $LcaHome "start-core.ps1"
$log = Join-Path $LcaHome "core.log"
# The loop restarts a crashed gateway (Task Scheduler only retries a failed launch) and rotates
# the log at 10 MB, like the pod's json-file driver.
@"
`$ErrorActionPreference = 'Stop'
Get-Content '$(Sq $EnvFile)' | ForEach-Object {
  if (`$_ -match '^\s*([A-Za-z_][A-Za-z0-9_]*)=(.*)$' -and `$Matches[1] -ne 'TUNNEL_TOKEN') {
    [Environment]::SetEnvironmentVariable(`$Matches[1], `$Matches[2].Trim().Trim('"'), 'Process') } }
`$env:PYTHONUNBUFFERED = '1'
`$env:LCA_TUNNEL_METRICS = '$Metrics'
`$ErrorActionPreference = 'Continue'   # the gateway logs to stderr; 5.1 must not treat that as an error
Set-Location '$(Sq $Repo)'
while (`$true) {
  if ((Test-Path '$(Sq $log)') -and (Get-Item '$(Sq $log)').Length -gt 10MB) { Move-Item '$(Sq $log)' '$(Sq $log).1' -Force }
  python '$(Sq $Repo)\deploy\gateway\app_server.example.py' --project-dir '$(Sq $DataDir)' --host 127.0.0.1 --port 8421 *>> '$(Sq $log)'
  Start-Sleep 5
}
"@ | Set-Content $start -Encoding utf8
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit ([TimeSpan]::Zero) -StartWhenAvailable -MultipleInstances IgnoreNew
$action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$start`""
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
Register-ScheduledTask -TaskName "LCA Core" -Action $action -Trigger $trigger -Settings $settings -RunLevel Limited -Force | Out-Null

# Always restart, so a second run serves the code just pulled.
Stop-ScheduledTask -TaskName "LCA Core" -ErrorAction SilentlyContinue
$mine = [regex]::Escape($start) + "|" + [regex]::Escape($Repo) + ".*app_server\.example\.py.*--port 8421"
Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match $mine } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
# The task is IgnoreNew: a Start while the old run still reads Running is dropped silently
# (seen on the HP: nothing listened on 8421). Wait until it has stopped, then check it started.
foreach ($i in 1..15) { if ((Get-ScheduledTask -TaskName "LCA Core").State -ne "Running") { break }; Start-Sleep 1 }
if ((Get-ScheduledTask -TaskName "LCA Core").State -eq "Running") {
    throw "the LCA Core task did not stop within 15 s; a new start would be ignored (Task Scheduler: End the task, then run this again)"
}
Start-Sleep 2
# Anything still listening on 8421 would keep the port (or, before the gateway bound it
# exclusively, share it and leave /healthz hanging). Name it instead of killing a process we
# did not start.
$held = @(Get-NetTCPConnection -LocalPort 8421 -State Listen -ErrorAction SilentlyContinue)
if ($held.Count) {
    $who = ($held | ForEach-Object { $p = Get-CimInstance Win32_Process -Filter "ProcessId=$($_.OwningProcess)"
        "PID {0} {1}" -f $_.OwningProcess, $(if ($p) { $p.CommandLine } else { "(gone)" }) }) -join "; "
    throw "port 8421 is still in use after stopping LCA Core: $who (stop it, then run this again)"
}
# The gateway binds 8421 with SO_EXCLUSIVEADDRUSE, which Windows refuses while connections the
# old gateway closed still sit in TIME_WAIT (up to ~4 min). Wait them out so the first start binds.
foreach ($i in 1..50) {
    if (-not @(Get-NetTCPConnection -LocalPort 8421 -State TimeWait -ErrorAction SilentlyContinue).Count) { break }
    if ($i -eq 1) { Write-Host "   waiting for old connections on 8421 to close (up to 4 min)" }
    Start-Sleep 5
}
Start-ScheduledTask -TaskName "LCA Core"
foreach ($i in 1..10) { if ((Get-ScheduledTask -TaskName "LCA Core").State -eq "Running") { break }; Start-Sleep 1 }
if ((Get-ScheduledTask -TaskName "LCA Core").State -ne "Running") {
    throw ("the LCA Core task did not start (state: {0}, last result: {1}; see {2})" -f `
        (Get-ScheduledTask -TaskName "LCA Core").State, (Get-ScheduledTaskInfo -TaskName "LCA Core").LastTaskResult, $log)
}
$code = 0
# On the HP (HDD, 8 GB, model loaded) /healthz sometimes stalled ~33 s and then answered in
# 0.1 s; a 15 s probe gave up every time. Give each probe 60 s and the whole wait 10 min.
$deadline = (Get-Date).AddMinutes(10)
while ((Get-Date) -lt $deadline) {
    Start-Sleep 2
    $code = Get-HealthCode "http://127.0.0.1:8421/healthz" 60
    if ($code -eq 200) { break }
}
if ($code -ne 200) {
    Get-Content $log -Tail 20 -ErrorAction SilentlyContinue
    if ($code) { throw "gateway answers /healthz with HTTP $code (see core.log above)" } else { throw "gateway /healthz does not answer" }
}
Mark "4a core" ("ok: /healthz " + ((Invoke-RestMethod http://127.0.0.1:8421/healthz -TimeoutSec 60) | ConvertTo-Json -Compress -Depth 3))

$a = New-ScheduledTaskAction -Execute "cmd.exe" -Argument "/c cd /d `"$Repo`" && python scripts\quota_rollover.py >> `"$LcaHome\quota.log`" 2>&1"
$t = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Wednesday -At "15:05"
Register-ScheduledTask -TaskName "LCA Quota Rollover" -Action $a -Trigger $t -Settings $settings -RunLevel Limited -Force | Out-Null

if (-not $SkipTunnel) {
    if (-not (Get-Command cloudflared -ErrorAction SilentlyContinue)) {
        winget install --id Cloudflare.cloudflared -e --silent --accept-source-agreements --accept-package-agreements
        if ($LASTEXITCODE) { throw "winget install cloudflared failed ($LASTEXITCODE)" }
        Refresh-Path
    }
    Need cloudflared "install it from https://github.com/cloudflare/cloudflared/releases"
    # Windows PowerShell 5.1 turns redirected native stderr into a terminating error under
    # ErrorActionPreference=Stop, so relax it around cloudflared (its output is discarded).
    $ErrorActionPreference = "Continue"
    if ($ReinstallTunnel -and (Get-Service cloudflared -ErrorAction SilentlyContinue)) {
        cloudflared service uninstall *> $null; Start-Sleep 3
    }
    $code = 0
    if (-not (Get-Service cloudflared -ErrorAction SilentlyContinue)) {
        cloudflared service install $vals["TUNNEL_TOKEN"] *> $null
        $code = $LASTEXITCODE
    }
    $ErrorActionPreference = "Stop"
    if ($code -or -not (Get-Service cloudflared -ErrorAction SilentlyContinue)) { throw "cloudflared service install failed ($code)" }
    # Expose the tunnel's metrics on loopback, as in the pod, so /healthz can report the tunnel.
    # Changed through the Service Control Manager (no token on any command line), then checked.
    $svc = Get-CimInstance Win32_Service -Filter "Name='cloudflared'"
    if ($svc.PathName -notmatch "--metrics") {
        if ($svc.PathName -match " tunnel run") {
            $r = Invoke-CimMethod -InputObject $svc -MethodName Change -Arguments @{ PathName = ($svc.PathName -replace " tunnel run", " tunnel --metrics $Metrics run") }
            if ($r.ReturnValue -ne 0) { Write-Host "   WARNING: could not add --metrics to the cloudflared service (code $($r.ReturnValue))" }
        } else { Write-Host "   WARNING: unexpected cloudflared service command; /healthz will not report the tunnel" }
    }
    Remove-Variable svc
    Restart-Service cloudflared
    if ((Get-CimInstance Win32_Service -Filter "Name='cloudflared'").PathName -notmatch "--metrics") {
        Write-Host "   WARNING: cloudflared runs without --metrics $Metrics; /healthz will not report the tunnel"
    }
    $pub = 0
    foreach ($i in 1..15) { Start-Sleep 4; $pub = Get-HealthCode "https://core.lcacode.com/api/health"; if ($pub -eq 200) { break } }
    Mark "4b tunnel" ("service " + (Get-Service cloudflared).Status + "; core.lcacode.com/api/health HTTP $pub")
}
$vals.Clear()

# ---- 5. checks -------------------------------------------------------------------------------
Step "5. checks"
python scripts\check_domain_boundary.py; $b = $LASTEXITCODE
python scripts\doctor.py
python scripts\check_edge.py --only core; $e = $LASTEXITCODE
if ($RunTests) { python -m unittest discover -s tests; $u = $LASTEXITCODE } else { $u = "skipped (use -RunTests)" }
Mark "5 checks" "boundary exit=$b; check_edge exit=$e; unittest exit=$u (doctor: docker SKIP is expected; tunnel, gateway and models are checked natively)"

# ---- 6. backup + bundle ----------------------------------------------------------------------
if (-not $SkipBackup) {
    Step "6a. encrypted backup"
    $pf = Join-Path $env:APPDATA "lca\backup-pass.dpapi"
    if (-not (Test-Path $pf)) {
        New-Item -ItemType Directory -Force (Split-Path $pf) | Out-Null
        $bytes = New-Object byte[] 27
        [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
        ConvertTo-SecureString (([Convert]::ToBase64String($bytes)) -replace "[+/=]", "") -AsPlainText -Force |
            ConvertFrom-SecureString | Set-Content $pf
        Write-Host "   new passphrase stored DPAPI-encrypted in $pf"
        Write-Host "   SAVE IT OFFLINE (run privately, then Clear-Host):"
        Write-Host "   [Net.NetworkCredential]::new('', (Get-Content '$pf' | ConvertTo-SecureString)).Password"
    }
    $env:LCA_BACKUP_PASSPHRASE = [Net.NetworkCredential]::new("", (Get-Content $pf | ConvertTo-SecureString)).Password
    try {
        $out = python -m app.backup --project-dir $DataDir create --keep 14 | Select-Object -Last 1
        if ($LASTEXITCODE) { throw "backup create failed" }
        python -m app.backup --project-dir $DataDir verify $out
        if ($LASTEXITCODE) { throw "backup verify failed" }
    } finally { Remove-Item Env:LCA_BACKUP_PASSPHRASE -ErrorAction SilentlyContinue }
    Mark "6a backup" "ok: $out"
}
if (-not $SkipBundle) {
    Step "6b. backend bundle"
    # Same name the builder uses by default (backend-<first 7 of the sha>.zip), passed explicitly.
    $zip = Join-Path $Repo ("dist\backend-" + (git rev-parse HEAD).Substring(0, 7) + ".zip")
    python scripts\build_backend_bundle.py --out $zip; if ($LASTEXITCODE) { throw "bundle build failed" }
    python scripts\build_backend_bundle.py verify $zip; if ($LASTEXITCODE) { throw "bundle verify failed" }
    Mark "6b bundle" ("$zip  sha256 " + (Get-FileHash $zip -Algorithm SHA256).Hash.ToLower())
}

Write-Host ""; Write-Host "== summary ==" -ForegroundColor Green
$Results.GetEnumerator() | ForEach-Object { "{0,-12} {1}" -f $_.Key, $_.Value }
