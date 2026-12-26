# Set up subscription hub profiles

The installer creates client homes that send Codex and Claude through the hub without changing default clients or T3 selections. Profiles are staged until hub OAuth works. Claude subscriptions must use Claude Code; the Claude T3 instance stays disabled until its live Claude Code check passes.

The primary hub runs on m6 at `https://m6.royal-burbot.ts.net:8317` under the systemd user unit `cliproxyapi-personal`. The standby at `https://m6-2.royal-burbot.ts.net:8317` requires its own provider sign-ins. Never enable both services with copied OAuth state. The hub pools all accounts, including the work Codex account. Royal chose to share quota across accounts on 2026-11-02. The former work hub (`cliproxyapi-work`, port `8318`) is stopped and disabled, and its files remain for a rollback. Royal accepted the proxy suspension risk for this setup.

## Automatic routing for existing T3 clients

Each client runs a router on `127.0.0.1:18317`. It sends model traffic over verified HTTPS to m6, then to m6-2 when m6 is unreachable. Burnbutu is a client. The router checks each hub every ten seconds and returns to m6 after two successful checks. A failed connection can switch hosts before a request is sent. If a stream breaks, retry the interrupted turn. The router never resends a submitted request.

When the system cannot resolve a hub name, the router asks Tailscale's resolver at `100.100.100.100` instead and still checks the hub's certificate against the name. This keeps it working while a VPN client, such as AWS VPN Client on the Mac, replaces the system DNS. If `/_hub/status` shows both hubs false during a VPN session, check `dig @100.100.100.100 m6.royal-burbot.ts.net` before suspecting the hubs.

Build from `tools/hub-router` in this repository. Use Go 1.22 or newer. For Windows, build with `-ldflags="-s -w -H=windowsgui"` and name the output `router.exe`. Verify the SHA-256 digest against the trusted build before installation.

```sh
CGO_ENABLED=0 go build -trimpath -buildvcs=false -ldflags="-s -w" -o router .
sha256sum router
```

Apply the two subscription hub scripts with chezmoi. Run these commands as the client user. On Windows use `python` and the Windows executable. Use the digest of the build you installed.

```sh
python3 ~/.agents/bin/subscription-hub-router.py --install ./router --sha256 "$SHA256"
python3 ~/.agents/bin/subscription-hub-router.py --status
python3 ~/.agents/bin/subscription-hub-profiles.py --route auto
python3 ~/.agents/bin/subscription-hub-profiles.py --route auto
```

The installer registers a systemd user service, a macOS LaunchAgent or a Windows logon task. It records the new digest as soon as the binary is in place, so a failed launch check leaves `--status` checking the build you installed; rerun the same `--install` to finish. On macOS the first launch of a replaced binary can be refused, and launchd restarts it about 10 seconds later, so the installer waits up to 30 seconds after a new build. The second profile run should report zero updates. Reopen clients after active requests finish. Confirm one live reply per model family. The health checks verify the listener and authentication requirement. They cannot detect a provider login that has expired.

To bypass a failed local router, use `--route m6` or `--route m6-2` after checking that host. Both profiles retain their login, other settings and T3 selections. The local router rejects management requests. Point T3 quota sources directly at the primary HTTPS address.

## Provision and install

Provision a local hub key for each new client. Keep credentials out of shell history, documentation, and git. The installer reads these files and never prints their values:

- `~/.config/cliproxy/personal/access-key`

Run with Python 3.11 or later:

```sh
python3 ~/.agents/bin/subscription-hub-profiles.py
```

`--home PATH` selects a different home, including a temporary test home. Without `--t3-settings PATH`, the installer creates only profiles. To stage T3 instances, pass the actual server settings JSON path:

```sh
python3 ~/.agents/bin/subscription-hub-profiles.py --t3-settings /absolute/path/to/server-settings.json
```

Once OAuth works, repeat with `--register-codex --enable-codex` to enable `codex_hub_personal`. Omitting this flag stages it as disabled again. Every run turns off the retired `codex_hub_work` instance. Add `--enable-claude` after the Claude subscription is connected and a real request through Claude Code passes. Omit it to stage Claude as disabled. Existing default selections, other instances, and settings are preserved. Each settings change creates a unique sibling backup before an atomic replacement; no database is changed.

## Launch a separate profile

On POSIX:

```sh
env CODEX_HOME="$HOME/.codex-hub-personal" codex
env CLAUDE_CONFIG_DIR="$HOME/.claude-hub-personal" claude
```

In PowerShell, use a separate terminal for each profile. These environment variables affect that terminal's later launches:

```powershell
$env:CODEX_HOME = Join-Path $HOME '.codex-hub-personal'
codex
```

```powershell
$env:CLAUDE_CONFIG_DIR = Join-Path $HOME '.claude-hub-personal'
claude
```

No wrapper is required. Close the profile terminal when finished.

## Preservation and reruns

The personal Codex profile inherits `.codex/config.toml`. The installer preserves source TOML except the root `model_provider` setting, then adds `model_providers.subscription_hub` with Responses transport, WebSocket support, and the lane's private bearer token. Existing `subscription_hub` source providers are rejected. `AGENTS.md`, `rules` and `hooks.json` are links to the `.codex` originals, so chezmoi updates reach hub sessions; `skills` is copied once, because Codex writes its own `.system` skills there.

Claude inherits `.claude/settings.json`, including hooks and permissions. Only `ANTHROPIC_BASE_URL` and `ANTHROPIC_AUTH_TOKEN` in `env` are replaced, and `ANTHROPIC_API_KEY` is removed from this profile to prevent conflicting API billing. `CLAUDE.md`, `skills`, `rules`, `hooks`, `agents`, `commands` and `output-styles` are links to the matching `.claude` paths rather than copies (a symlink on POSIX; on Windows a junction for directories and a symlink for files), so new skills, chezmoi rule updates and hook scripts that `settings.json` reaches through the config directory appear in the hub profile without another run. Codex needs no link, because it reads `~/.agents/skills` whatever `CODEX_HOME` is.

To add missing support links to hub homes that already exist, without touching their configs, keys or T3 settings, run:

```sh
python3 ~/.agents/bin/subscription-hub-profiles.py --support-only
```

An existing link that points somewhere else fails the run before any write. An empty directory, or a file identical to its original, is replaced by the link. Anything else, such as a stale `rules` copy from an earlier run, is renamed to `<name>.before-link-<timestamp>` first, so nothing is deleted. A Windows host without Developer Mode cannot make file symlinks; there the run keeps a file copy instead and refreshes it whenever its original has changed, setting the outdated copy aside the same way. Nothing else updates that copy, so rerun `--support-only` on such a host after `~/.claude/CLAUDE.md` changes.

OAuth auth files and session databases are not copied. With `--register-codex`, Codex stores the hub access key in its own credential cache, so T3 can recognize the profile as authenticated. The command removes `forced_login_method` and `forced_chatgpt_workspace_id` only from generated hub profiles; Royal authorized this exception for hub-key authentication. The original work config and administrator-enforced requirements stay intact. Generated files use mode `0600`; on Windows, filesystem ACLs also determine access. Base files stay unchanged. Reruns replace a copied support path with its link only as described above, never deleting it. An incompatible profile config or T3 instance ID causes validation to fail before writes. Source config edits or key rotation can therefore require reconciliation of an existing profile before rerunning; the installer never overwrites those configs.

For an approval process with a restricted PATH, pass `--codex-binary /absolute/path/to/codex.exe`. Verify that exact executable with `--version` before requesting approval. The installer fails before changing profiles if the executable is missing.

## Unified T3 layout

On every host, T3 shows the hub instances as **Codex** (`codex_hub_personal`) and **Claude** (`claude_hub_personal`). The built-in `codex` and `claudeAgent` instances stay as disabled entries, because T3 recreates a missing built-in instance as enabled; the retired `codex_hub_work`, `codex_work` and `claudeAgent_personal` instances are removed. The default model points at `claude_hub_personal`.

**Usage → Limits** reads pooled quotas from sources with separate management URLs. Keep existing source IDs when changing addresses. Check each source in T3 when moving the hub. The profile installer leaves usage sources unchanged. T3 moves an inline key into its secret store when it loads settings.

## Model discovery

Codex hub profiles set `model_providers.subscription_hub.model_catalog_url` to
`http://127.0.0.1:18317/v1/models` in automatic mode. Codex otherwise falls back
to its bundled catalog and can omit newer hub models, including GPT 6.2 Sol
and Astra, even when inference and the hub's model list work. Use `--route m6` to add the field to
existing profiles.
Verify discovery with Codex app-server `model/list` and T3's provider catalog,
since the hub's OpenAI model list alone does not establish picker visibility.

Because the hub pools Codex, Claude, and Antigravity credentials on one port,
CLIProxyAPI's raw `/v1/models?client_version=...` response includes non-Codex
models as synthesized Codex entries. The hub enables the local response
interceptor plugin `codex-models-only` (`~/cliproxyapi/personal/plugins/linux/amd64/codex-models-only.so`,
source in [tools/codex-models-only](../tools/codex-models-only))
under `plugins.configs.codex-models-only` in `~/cliproxyapi/personal/config.yaml`.
In T3 Code, select the personal Codex hub, GPT 6.3 Astra, then **Reasoning → Persistent**. If the picker has an older catalog, refresh the provider models. Use CLIProxyAPI 8.1.31 or a compatible newer release on both hubs. Codex sends `disabled` for Persistent. Version 8.1.21 rejects it with HTTP 400 even if the picker shows Persistent. Verify both a new Persistent turn and a switch from Medium in an existing thread. Check the WebSocket events for errors even if a retry succeeds.

It queries `host.auth.models` and filters only Codex catalog responses
(`{"models": [...]}` on the OpenAI handler) down to models registered under
`allowed-providers` (default `["codex"]`), leaving standard OpenAI `/v1/models`,
Anthropic `/v1/models`, Gemini `/v1beta/models`, and all inference routes
untouched.

## Windows file permissions

Files that Codex created in the hub homes while running from a Harbor mesh session ended up with empty access lists on both Windows hosts. The T3 probe then failed with "failed to initialize sqlite state runtime" or "Access is denied". To fix it, reset every entry under the hub home to inherit the folder's permissions (`icacls <entry> /reset /T /C`), except `config.toml` and `settings.json`, which keep their owner-only access lists.

## Account order

Codex requests use the work account first and fall back to the personal account. The hub chooses from the ready accounts with the highest `priority`, so the work auth file carries `"priority": 10` and the personal one keeps the default 0. An account at its quota limit cools down and stops counting as ready, which sends new requests to the next priority until the work quota resets. Change it in the management dashboard (**Auth Files**, then the account's Priority) or with `PATCH /v0/management/auth-files/fields` and `{"name": "<auth file>", "priority": <n>}`. The value is stored in the auth file and survives restarts.

### Early Codex weekly resets

On m6 and m6-2, `hub-quota.timer` checks the local CLIProxyAPI every minute.
When the work account has a credential quota cooldown, the service reads
OpenAI usage through that account. It requires available quota across all
reported windows and a weekly deadline later than the cached cooldown.
It rechecks the local timers before clearing the work cooldown. It then releases
personal Codex session bindings so the next selection can use work. In-flight
requests can finish. The service never redeems a reset or restarts the proxy.

Install or update on each hub from the dotfiles checkout with
`tools/hub-quota/install.sh`. This Linux service runs only on the two proxy
hosts. It uses systemd LoadCredential with the hub's existing T3 usage source.
If that source ID changes, update the installer and rerun it. The service calls
the loopback management endpoint on port 8317. Check the timer with
`systemctl --user list-timers hub-quota.timer` and inspect recoveries with
`journalctl --user -u hub-quota.service -n 20`. A failed check retries on
the next tick. Stop automatic checks with
`systemctl --user disable --now hub-quota.timer`.

To exercise the installed binary without using a real reset, run
`PROXY_BINARY="$HOME/cliproxyapi/cli-proxy-api" python3 -m unittest discover -s tools/hub-quota -v`.
The integration test starts a separate loopback proxy with temporary accounts,
a saved cooldown and simulated OpenAI usage.
