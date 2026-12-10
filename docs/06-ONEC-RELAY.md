# 06 — 1C CHANNEL: how it is actually wired

Written after the live session on 2026-12-10. Every claim here was read off the machines,
not assumed.

## The three machines

| Role | Where | What it does |
|---|---|---|
| Server | `hardpro-llm` (`192.168.88.202`, public `195.18.17.218`) | runs the daemon, the MCP fleet, the agent |
| Relay | `bshardpror-vps-1`, `195.208.123.14`, Ubuntu 24.04, SpaceWeb VPS | public meeting point; both ends dial out to it |
| 1C host | Windows, `Hoster`, `192.168.1.195`, public `213.59.167.206` | production 1C and the catalog reader |

Both the server and the 1C host sit behind NAT. Neither can reach the other. The VPS is
the only shared public point, so each side opens an SSH session to it.

## The two accounts are not interchangeable

`/etc/ssh/sshd_config.d/97-hardpro-onec-link.conf` on the relay:

```text
Match User hp-onec-hoster,hp-onec-llm
    AuthorizedKeysFile /etc/ssh/hardpro-onec/%u
    GatewayPorts no
    MaxSessions 0

Match User hp-onec-hoster
    AllowTcpForwarding remote
    PermitListen 127.0.0.1:18771 127.0.0.1:18770     # pushed BY the 1C host
    PermitOpen none

Match User hp-onec-llm
    AllowTcpForwarding local
    PermitOpen 127.0.0.1:18771                        # pulled BY the server
    PermitListen none
```

- `hp-onec-hoster` is the **1C host** side: remote forwards only.
- `hp-onec-llm` is the **server** side: local forward only.

Keys live in `/etc/ssh/hardpro-onec/<user>`, not in `~/.ssh`. Shell is `/usr/sbin/nologin`,
so `exec` is impossible by design and `channel 0: open failed` is the normal answer to an
exec attempt.

## The data path

```text
1C host :18771 (reader, mTLS)  ──ssh -R──┐
1C host :80    (IIS, OData)    ──ssh -R──┤
                                          ├── 195.208.123.14
server ──────────────────────── ssh -L ───┘
   127.0.0.1:18771 -> relay:18771 -> 1C host reader
   127.0.0.1:18770 -> relay:18770 -> 1C host IIS
```

The reader binds `192.168.1.195:18771` only — **not** loopback. A remote forward that
targets `127.0.0.1:18771` on the 1C side therefore connects to nothing. That mistake cost
an hour; the forward must target the LAN address.

## What each piece needs on reboot

| Piece | Mechanism | Survives power cut? |
|---|---|---|
| Server side | `hardpro-onec-link.service`, `Restart=always`, `enabled`, `linger=yes` | yes, as soon as the server boots |
| 1C side | Task `HardPro-OnecLink`, SYSTEM, `AtStartup` + `AtLogOn`, `RestartCount 999` | yes, as soon as Windows boots |
| Human | press the power button | required, once, per outage |

## Four traps found the hard way
1. **`AuthorizedKeysFile` override.** Keys placed in `administrators_authorized_keys` are
   ignored; the Match block points at `/etc/ssh/hardpro-onec/%u`.
2. **Account mix-up.** Using `hp-onec-llm` from the 1C host fails, because that account may
   only do *local* forwards. The 1C host must use `hp-onec-hoster`.
3. **Private key ACLs on Windows.** `ssh.exe` refuses a key that others can read:

   ```text
   WARNING: UNPROTECTED PRIVATE KEY FILE
   Permissions for 'C:\ProgramData\HardPro\onec_tunnel' are too open.
   Load key ...: bad permissions
   ```

   Locale-proof fix (group names differ, SIDs do not):

   ```powershell
   icacls C:\ProgramData\HardPro\onec_tunnel /setowner "*S-1-5-18"
   icacls C:\ProgramData\HardPro\onec_tunnel /inheritance:r /grant:r "*S-1-5-18:F"
   ```

   `S-1-5-18` = SYSTEM (the account the task runs as), `S-1-5-32-544` = Administrators.

4. **Two forwards in one session go half-alive.** With `-R 18771 -R 18770` in one ssh
   invocation, a failure on one port prints a warning and the session keeps running on the
   other. Restarting the task then produces several sessions, each holding a different port,
   and the relay ends up with a listener whose client is already dead — the symptom is a
   TCP connect that resets immediately (`curl` reports `000`).

   Fix: **one session per forwarded port**, each with `ExitOnForwardFailure=yes`, two
   Scheduled Tasks (`HardPro-OnecReader`, `HardPro-OnecWeb`). A session that cannot bind its
   single port dies and is retried; a port can never be split between two owners.

## Diagnostics, in the order that actually finds the fault

```powershell
# 1C host: is the client even connecting, and why not
& 'C:\Windows\System32\OpenSSH\ssh.exe' -v -E C:\ProgramData\HardPro\ssh-task.log `
   -N -T -o BatchMode=yes -i C:\ProgramData\HardPro\onec_tunnel `
   -R 127.0.0.1:18771:192.168.1.195:18771 hp-onec-hoster@195.208.123.14
# look for: "remote forward success for", "Permission denied", "bad permissions"
```

```bash
# relay: who is holding which port
ss -ltnp | grep -E ':(18770|18771)\b'
journalctl -u ssh --since '15 min ago' | grep -iE 'accepted publickey|failed'
```

```bash
# server: does the reader answer through the tunnel
python3 probe-reader2.py | grep catalog      # expect HTTP/1.0 200 OK
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:18770/   # expect 200 (IIS)
```

5. **The reader runs as LOCAL SERVICE, and it is single-threaded.** `HardPro-Onec-Reader`
   launches `onec_reader_windows.py` under the `LOCAL SERVICE` service account, which is
   what lets it decrypt the DPAPI-stored 1C password and open a COM connection
   (`V83.COMConnector`, user `HP_Manager_Read`). Running the same file by hand as
   `hoster\user` starts, accepts a connection, and dies with no output — the identity is
   part of the contract, not a detail.

   It is a plain `HTTPServer`, so **one** request that hangs on a COM/1C call blocks every
   later request. The observable symptom is exactly what we chased: TLS handshake succeeds,
   then either silence or an immediate EOF, and nothing in any log because the task
   discards the process output.

6. **The reader is silent by construction.** `Endpoint.log_message` is overridden to `pass`,
   the task's stdout is discarded, and `do_GET` catches every exception into a bare 503
   (then sets `retail = None`, so the next request fails the same way). `finish_request`
   sends a raw `HTTP/1.1 503` when `Retail()` cannot be constructed — which is what happens
   when the DPAPI password or the COM session fails. There is no error text anywhere; the
   only way to see the cause is to run the same file under the same account with output
   captured.

   Verified on the box: the reader's `private/reader-ca.pem` and the server's
   `~/.config/hardpro-onec/ca.pem` are byte-identical (SHA256 `B5544A61…56EC`), and the
   server's client certificate is issued by that CA with CN `hardpro-manager-ubuntu`. So the
   trust chain is not the fault; the failure is above TLS.

## What is still open
- `ONEC_URL` / `ONEC_USER` / `ONEC_PASSWORD` for `util/onec-mcp`: the web publication is
  reachable now (IIS answers 200 through the tunnel), only the base path and a service user
  are missing. `ONEC_MODE=readonly` until a write path is named.
- `GatewayPorts` is `no` on the relay and `permitlisten` pins `127.0.0.1`, so the forwarded
  ports are not exposed to the internet. Verified with `ss`: both bind loopback.
