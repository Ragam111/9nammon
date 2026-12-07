<#
.SYNOPSIS
  LCA LAN receiver for the i5-7400 desktop: accepts signed status payloads from the laptop
  and writes them as JSON files. DATA ONLY: it never runs anything it receives.

.DESCRIPTION
  - Listens on http://<LanIp>:<Port>/lca/ only. 0.0.0.0, '+', '*' and public addresses are refused.
  - Accepts POST /lca/v1/payload from -AllowedSender only (the Windows Firewall rule in
    deploy/lan/README.md limits it to the same address).
  - Checks X-LCA-Signature = v1=hex(HMAC-SHA256(key, "<ts>`n<nonce>`n" + body)), a clock skew of
    at most 300 s, and that a nonce is used once.
  - Accepts JSON with "v": 1 and "kind": "status", at most 64 KB, and saves the bytes unchanged
    to -OutDir. Nothing in the payload is evaluated, imported or executed.
  - The key comes from the LCA_LAN_HMAC_KEY environment variable (User or Machine scope).
    It is never printed.

.EXAMPLE
  # Admin PowerShell on the i5-7400
  .\receiver.ps1 -LanIp 192.168.1.20 -AllowedSender 192.168.1.30 -Port 8445 -OutDir C:\LCA\inbox
#>
[CmdletBinding()]
param(
  [Parameter(Mandatory = $true)] [string] $LanIp,
  [Parameter(Mandatory = $true)] [string] $AllowedSender,
  [ValidateRange(1024, 65535)] [int] $Port = 8445,
  [string] $OutDir = "C:\LCA\inbox",
  [ValidateRange(10, 100000)] [int] $Keep = 500
)

Set-StrictMode -Version 2
$ErrorActionPreference = 'Stop'
$MaxBytes = 65536
$MaxSkew = 300

function Test-PrivateIPv4([string] $Text) {
  $ip = $null
  if (-not [System.Net.IPAddress]::TryParse($Text, [ref] $ip)) { return $false }
  if ($ip.AddressFamily -ne [System.Net.Sockets.AddressFamily]::InterNetwork) { return $false }
  $b = $ip.GetAddressBytes()
  return ($b[0] -eq 10) -or ($b[0] -eq 172 -and $b[1] -ge 16 -and $b[1] -le 31) -or ($b[0] -eq 192 -and $b[1] -eq 168)
}

if (-not (Test-PrivateIPv4 $LanIp)) { throw "LanIp must be this PC's private LAN IPv4 (not 0.0.0.0, +, * or a public address)" }
if (-not (Test-PrivateIPv4 $AllowedSender)) { throw "AllowedSender must be the laptop's private LAN IPv4" }

$key = [Environment]::GetEnvironmentVariable('LCA_LAN_HMAC_KEY', 'Process')
if (-not $key) { $key = [Environment]::GetEnvironmentVariable('LCA_LAN_HMAC_KEY', 'User') }
if (-not $key) { $key = [Environment]::GetEnvironmentVariable('LCA_LAN_HMAC_KEY', 'Machine') }
if (-not $key -or $key.Length -lt 32) { throw "Set LCA_LAN_HMAC_KEY (32+ characters) first; see deploy/lan/README.md" }
$hmac = New-Object System.Security.Cryptography.HMACSHA256 (, [Text.Encoding]::UTF8.GetBytes($key))
$key = $null

New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
$seen = @{}

function Get-Signature([string] $Ts, [string] $Nonce, [byte[]] $Body) {
  $prefix = [Text.Encoding]::UTF8.GetBytes("$Ts`n$Nonce`n")
  $data = New-Object byte[] ($prefix.Length + $Body.Length)
  [Array]::Copy($prefix, 0, $data, 0, $prefix.Length)
  [Array]::Copy($Body, 0, $data, $prefix.Length, $Body.Length)
  return (-join ($hmac.ComputeHash($data) | ForEach-Object { $_.ToString('x2') }))
}

function Test-SameText([string] $A, [string] $B) {
  if ($A.Length -ne $B.Length) { return $false }
  $diff = 0
  for ($i = 0; $i -lt $A.Length; $i++) { $diff = $diff -bor ([int][char]$A[$i] -bxor [int][char]$B[$i]) }
  return $diff -eq 0
}

function Send-Status($Ctx, [int] $Code, [string] $Why) {
  $Ctx.Response.StatusCode = $Code
  $Ctx.Response.ContentLength64 = 0
  $Ctx.Response.Close()
  Write-Host ("{0} {1} {2} {3}" -f (Get-Date -Format s), $Ctx.Request.RemoteEndPoint.Address, $Code, $Why)
}

function Read-Body($Req) {
  $buf = New-Object byte[] ($MaxBytes + 1)
  $total = 0
  while ($total -le $MaxBytes) {
    $n = $Req.InputStream.Read($buf, $total, $buf.Length - $total)
    if ($n -le 0) { break }
    $total += $n
  }
  if ($total -gt $MaxBytes) { return $null }
  $out = New-Object byte[] $total
  [Array]::Copy($buf, $out, $total)
  return , $out
}

$listener = New-Object System.Net.HttpListener
$listener.Prefixes.Add("http://${LanIp}:${Port}/lca/")
$listener.Start()
Write-Host "LCA LAN receiver on http://${LanIp}:${Port}/lca/ (sender $AllowedSender, data only, Ctrl+C to stop)"

try {
  while ($listener.IsListening) {
    $ctx = $listener.GetContext()
    $req = $ctx.Request
    try {
      if ($req.RemoteEndPoint.Address.ToString() -ne $AllowedSender) { Send-Status $ctx 403 'sender not allowed'; continue }
      if ($req.Url.AbsolutePath -ne '/lca/v1/payload') { Send-Status $ctx 404 'unknown path'; continue }
      if ($req.HttpMethod -ne 'POST') { Send-Status $ctx 405 'POST only'; continue }
      if ($req.ContentLength64 -gt $MaxBytes) { Send-Status $ctx 413 'too large'; continue }

      $ts = [string] $req.Headers['X-LCA-Timestamp']
      $nonce = [string] $req.Headers['X-LCA-Nonce']
      $sig = [string] $req.Headers['X-LCA-Signature']
      if ($ts -notmatch '^\d{9,11}$' -or $nonce -notmatch '^[0-9a-f]{32}$' -or $sig -notmatch '^v1=[0-9a-f]{64}$') {
        Send-Status $ctx 400 'missing or malformed signature headers'; continue
      }
      $nowS = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds()
      if ([Math]::Abs($nowS - [int64]$ts) -gt $MaxSkew) { Send-Status $ctx 401 'clock skew'; continue }
      if ($seen.ContainsKey($nonce)) { Send-Status $ctx 409 'replayed nonce'; continue }

      $body = Read-Body $req
      if ($null -eq $body) { Send-Status $ctx 413 'too large'; continue }
      if (-not (Test-SameText (Get-Signature $ts $nonce $body) $sig.Substring(3))) { Send-Status $ctx 401 'bad signature'; continue }

      $doc = [Text.Encoding]::UTF8.GetString($body) | ConvertFrom-Json
      if ($doc.v -ne 1 -or $doc.kind -ne 'status') { Send-Status $ctx 422 'only v1 status payloads'; continue }
      $node = [string] $doc.node
      if ($node -notmatch '^[A-Za-z0-9][A-Za-z0-9_-]{0,31}$') { Send-Status $ctx 422 'bad node id'; continue }

      $seen[$nonce] = $nowS
      foreach ($k in @($seen.Keys)) { if ($nowS - $seen[$k] -gt 2 * $MaxSkew) { $seen.Remove($k) } }

      $file = Join-Path $OutDir ("{0}-{1}-{2}.json" -f $node, $ts, $nonce.Substring(0, 8))
      [IO.File]::WriteAllBytes($file, $body)
      [IO.File]::WriteAllBytes((Join-Path $OutDir "$node-latest.json"), $body)
      Get-ChildItem $OutDir -Filter '*-*-*.json' | Where-Object { $_.Name -notlike '*-latest.json' } |
        Sort-Object LastWriteTime -Descending | Select-Object -Skip $Keep | Remove-Item -Force
      Send-Status $ctx 204 "saved $([IO.Path]::GetFileName($file))"
    } catch {
      try { Send-Status $ctx 400 'rejected' } catch { }
    }
  }
} finally {
  $listener.Stop()
  $listener.Close()
  $hmac.Dispose()
}
