# LAN link: laptop → i5-7400 (data only)

The Data Center Unit in Agent HQ (`tools/agent-dashboard`) builds a status payload on the
laptop. After you approve **LAN sync** in the dashboard queue, `tools/agent-dashboard/lan_send.py`
signs it and sends it to `receiver.ps1` on the desktop. The receiver checks the signature and
writes the JSON to a folder. **It never executes anything it receives.**

```
laptop (HP i3, WSL)                          desktop (i5-7400, Windows)
lan_send.py  --POST, HMAC-signed-->  receiver.ps1 on <desktop LAN IP>:8445/lca/
outbound only, no listener                   firewall: laptop IP only → C:\LCA\inbox\*.json
```

Not part of the product: nothing here is built into an image or published through the tunnel.

## What is sent

`{"v":1, "kind":"status", "node", "ts", "system": {cpu, load, memory, disk}, "departments": {...}}`
— counts and health only. No file contents, no keys, no `.env` values. Preview it with
`python3 tools/agent-dashboard/lan_send.py --dry-run` or the **Preview** button in Agent HQ.

## Variables (names only — you set the values)

| Name | Where | What |
|---|---|---|
| `LCA_LAN_RECEIVER_URL` | laptop | `http://<desktop LAN IP>:8445/lca/` |
| `LCA_LAN_HMAC_KEY` | laptop **and** desktop | the same random string, 32+ characters |
| `LCA_LAN_NODE_ID` | laptop | a short name, e.g. `hp-laptop` (default `laptop`) |

On the laptop, put them in `tools/agent-dashboard/state/lan.env` (git-ignored) or export them
before starting the dashboard. Never paste the key into chat, a note or a commit.

## Set up the desktop (Admin PowerShell, once)

1. Find the two addresses: on the desktop `ipconfig` (IPv4 of the LAN adapter), on the laptop
   `ipconfig` in Windows (not the WSL address). Give both a DHCP reservation in the router so
   they do not change.

2. Generate the key on the desktop and keep it in the user environment (not in a file in
   the repo):

   ```powershell
   $b = New-Object byte[] 32
   [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($b)
   $k = -join ($b | ForEach-Object { $_.ToString('x2') }); Remove-Variable b
   [Environment]::SetEnvironmentVariable('LCA_LAN_HMAC_KEY', $k, 'User')
   $k | Set-Clipboard; Remove-Variable k
   ```

   Paste it into the laptop's `state/lan.env` as `LCA_LAN_HMAC_KEY=...`, then clear the clipboard.

3. Allow only the laptop through the firewall (replace both addresses):

   ```powershell
   New-NetFirewallRule -DisplayName 'LCA LAN receiver' -Direction Inbound -Protocol TCP `
     -LocalPort 8445 -LocalAddress 192.168.1.20 -RemoteAddress 192.168.1.30 -Action Allow -Profile Private
   ```

   The network must be set to **Private** in Windows settings. Do not add a rule for `Any`.

4. Copy `receiver.ps1` to `C:\LCA\receiver.ps1` and start it in Admin PowerShell:

   ```powershell
   Set-ExecutionPolicy -Scope Process Bypass
   C:\LCA\receiver.ps1 -LanIp 192.168.1.20 -AllowedSender 192.168.1.30 -Port 8445 -OutDir C:\LCA\inbox
   ```

   It refuses `0.0.0.0`, `+`, `*` and public addresses. Admin is needed because Windows only
   lets administrators listen on a LAN address (or add an URL ACL once:
   `netsh http add urlacl url=http://192.168.1.20:8445/lca/ user=%USERNAME%`).

## Test

From the laptop: dashboard → Agent HQ → Data Center Unit → **Build LAN payload**, then
**LAN sync** → approve in the queue. The receiver prints `204 saved hp-laptop-<ts>-<nonce>.json`
and `C:\LCA\inbox\hp-laptop-latest.json` holds the latest status.

| Receiver says | Meaning |
|---|---|
| `401 bad signature` | the keys differ on the two machines |
| `401 clock skew` | clocks differ by more than 5 minutes: sync Windows time |
| `403 sender not allowed` | `-AllowedSender` is not the laptop's address |
| `409 replayed nonce` | the same request arrived twice; it is ignored |

## Undo

```powershell
Remove-NetFirewallRule -DisplayName 'LCA LAN receiver'
[Environment]::SetEnvironmentVariable('LCA_LAN_HMAC_KEY', $null, 'User')
```

Stop the receiver with Ctrl+C. The receiver keeps the newest 500 payload files (`-Keep`) and
deletes older ones in its own `-OutDir` only.
