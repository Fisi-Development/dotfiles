# Maintain shared agent instructions

Edit `~/AGENTS.md` for shared working preferences. Personal Codex links to that file, and `~/.claude/CLAUDE.md` imports it with `@~/AGENTS.md`. OpenCode uses a regular file at `~/.config/opencode/AGENTS.md` with instructions for headless workers.

## Git history and build output

Use `git log` for the current branch and `git log-code -S text -- path` across refs. The alias places `--exclude='refs/t3/*'` before `--all` so Git skips checkpoint snapshots while retaining feature branches and tags. To investigate snapshots, use an explicit checkpoint ref or plain `git log --all`.

Keep custom Cargo output outside the checkout. The global Git ignore file also excludes untracked `guard-rs/target-*/` build trees from new snapshots. Chezmoi appends the rule to the existing home ignore file when configured by the Git template, otherwise to Git's default ignore file. Existing checkpoints and tracked files stay intact.

## Parallel work and persistence

Claude imports the shared agreement and Neon reads it through `~/.gemini/AGENTS.md`. Codex loads the generated override. Keep delegation guidance in the shared agreement so all three see the same rule. For large independent batches, use `t3-swarm` within available capacity.

Run `python3 ~/.agents/bin/codex_settings.py --check` (Windows uses `python`) to verify the 128-subagent ceiling. The apply hook preserves an existing `max_threads` alias. New configurations use `agents.max_concurrent_threads_per_session`. Codex 0.177.4 V2 counts the parent separately, giving 129 slots in a fresh session. For sustained tasks, select Persistent mode in a supported session or use `/goal` where available. This preference does not change permissions.

### Bounded assignments

The shared agreement and scoped work Codex instructions carry the same delegation rules. Resolve the light, scout and reviewer roles from the installed policy. Keep decisions and sign-off with the lead. A reproducible example and independent acceptance check distinguish a bounded task from open-ended implementation. OpenCode workers verify required files and respect read-only, patch-only and structured reply contracts. These instructions change no provider grant. Follow the company gateway, payload and review limits in the canonical policy.

After a rollout, check the selected roles, required tools and the actual worker instructions as well as the generated Codex overrides. Existing coordinator sessions keep their prior instructions. Leave running lanes and saved contracts intact.

## Why Claude imports `~/AGENTS.md` by its real path

Claude Code (checked on 2.1.302) has an `instructionFiles` setting whose default, `claude-md-or-agents-md`, loads AGENTS.md files as project instructions when no CLAUDE.md exists in the cwd's ancestors. Almost every session runs under the home folder, so in a repo without its own CLAUDE.md (Harbor, scratch folders) it picks up `~/AGENTS.md` too. It skips a file whose path is already loaded, but compares paths without resolving symlinks, and it compares content only against project files, not the user CLAUDE.md's imports.

The import used to be `@~/.codex/AGENTS.md`, a symlink to the same file, so those sessions loaded the agreement twice (about 4.8k tokens extra). Importing `@~/AGENTS.md` makes the paths match and the walk-up copy is dropped. Keep the import rather than relying on the walk-up load: sessions outside the home folder (`C:\ProgramData\...`, `C:\hfi-green`) and repos with their own CLAUDE.md get the agreement only through it.

To check, run a one-shot session from a folder under home with no CLAUDE.md and ask it to list its `Contents of` headers; `~/AGENTS.md` should appear once.

## Source layout

`.chezmoiroot` selects `home/` as the deployable source directory. The repository's root `AGENTS.md`, `CLAUDE.md`, and `docs/` stay outside that directory.

| Source entry | Deployed path | Purpose |
| --- | --- | --- |
| `home/encrypted_AGENTS.md.age` | `~/AGENTS.md` | Shared working agreement |
| `home/dot_agents/standing-alignment.md` | `~/.agents/standing-alignment.md` | Standing judgment policy reached from Goal ownership |
| `home/private_dot_codex/symlink_AGENTS.md.tmpl` | `~/.codex/AGENTS.md` | Link to the shared agreement |
| `home/dot_codex-work/AGENTS.md` | `~/.codex-work/AGENTS.md` | Authorization pointer, inline Goal ownership rule (consulting `standing-alignment.md` on holds/disputes/tradeoffs), and work-safe owner-context rules |
| `home/dot_config/opencode/AGENTS.md` | `~/.config/opencode/AGENTS.md` | Headless worker instructions |
| `home/private_dot_gemini/symlink_AGENTS.md.tmpl` | `~/.gemini/AGENTS.md` | Link to the shared agreement for Antigravity (paired with `GEMINI.md` fleet memory) |
| `home/private_dot_claude/encrypted_CLAUDE.md.age` | `~/.claude/CLAUDE.md` | Shared import and Claude-specific notes |

The symlink templates use `.chezmoi.homeDir`, so they resolve against each machine's home directory. The symlinks point to the live agreement. Chezmoi stores its encrypted snapshot until the next `add`.

## Codex directory permissions

`home/private_dot_codex` maps to `~/.codex` with mode `0700` so only the owner can access it. Keep the private mapping during rollback: a plain revert would map `~/.codex` back to 0755, and today's own-tools-sync would apply that. Roll back by restoring files under `home/private_dot_codex`, never by reverting the rename. Nothing enforces this until own-tools-sync refuses mode-widening applies (fleet dropout buildout B7).

`~/.config/opencode` and `~/.gemini` are left unchanged here. Once own-tools-sync gains that mode check (B7), its automatic lane will hold them as `mode-would-loosen` until their permissions are audited.

## Size limits

The limits are 20 KB for `~/AGENTS.md`, 20 KB for the authorization policy, 16 KB for a repository `AGENTS.md`, and 4 KB (4,000 bytes) for the headless OpenCode worker instructions. `tests/test_context_budget.py` names any source that exceeds its limit and checks that the authorization policy has at least 500 bytes of headroom. The test measures the encrypted agreement from its age framing without the key. Move dated incidents and tool recipes to the owning skill, runbook, or decision and leave a one-line pointer. Harbor's `meta/plans/2026-11-07-always-loaded-demotion.md` records earlier moves.

## Fleet memory

`~/.agents/fleet-memory.md` is not managed by chezmoi. Harbor's `tools/fleet_memory.py sync` (own-tools-sync's `fleet-memory` entry, every 15 minutes) renders it on each host from the Claude Code feedback memories shared through Chartroom's `meta/memory/` (Harbor `docs/fleet-memory.md`). `~/.claude/CLAUDE.md` imports it with `@~/.agents/fleet-memory.md`; Claude Code skips the import while the file does not exist. Codex has no import, so the same sync writes `AGENTS.override.md` in each Codex home whose `AGENTS.md` is the shared agreement: the agreement followed by the digest. Codex reads an override in place of `AGENTS.md`. The work home's scoped `AGENTS.md` gets none.

The override is a copy, so a change to `~/AGENTS.md` reaches Codex at the next sync, not at once. After applying `~/AGENTS.md`, run `python3 ~/git/harbor/tools/fleet_memory.py sync` (`python` on Windows) to refresh it. Never edit an override by hand; `fleet_memory.py uninstall` removes the digest and every generated override on a host.

## Capture local edits

After editing the agreement, update its encrypted source:

```sh
chezmoi add --encrypt ~/AGENTS.md
```

Use `--template-symlinks` to capture the Codex symlink. After the OpenCode worker file has been deployed, capture local edits with a plain `chezmoi add`.

```sh
chezmoi add --template-symlinks ~/.codex/AGENTS.md
chezmoi add ~/.config/opencode/AGENTS.md
```

Review the source diff before committing. Keep decrypted instruction snapshots outside the repository.

## Apply on another machine

Restore the existing age identity before applying encrypted files. On Windows, creating the Codex symlink requires Developer Mode or an elevated shell.

Review and apply only the instruction targets:

```sh
chezmoi diff ~/AGENTS.md ~/.agents/standing-alignment.md ~/.codex/AGENTS.md ~/.config/opencode/AGENTS.md ~/.claude/CLAUDE.md
chezmoi apply --parent-dirs --dry-run --verbose ~/AGENTS.md ~/.agents/standing-alignment.md ~/.codex/AGENTS.md ~/.config/opencode/AGENTS.md ~/.claude/CLAUDE.md
chezmoi apply --parent-dirs ~/AGENTS.md ~/.agents/standing-alignment.md ~/.codex/AGENTS.md ~/.config/opencode/AGENTS.md ~/.claude/CLAUDE.md
chezmoi verify ~/AGENTS.md ~/.agents/standing-alignment.md ~/.codex/AGENTS.md ~/.config/opencode/AGENTS.md ~/.claude/CLAUDE.md
```

Use the equivalent home paths in the active host's shell. A broad apply also changes unrelated managed configuration. On a host with the old OpenCode symlink, the targeted diff should show chezmoi replacing the link with a regular file at the same path.

OpenCode refreshes global instructions before the next model request. Start a new Codex session to load updated global guidance. Work Codex carries its own inline Goal ownership summary and points to `~/.agents/standing-alignment.md` only when handling holds, disputes, or reversible-alternative tradeoffs, keeping its other instructions, configuration, and authentication separate without requiring upfront reads of `~/AGENTS.md`. The work file is deployed only where the work home exists, under the existing chezmoi ignore rule.

T3 configures `codex` and `codex_work` as separate provider homes. Updating files alone does not establish that a live provider session reloaded them. For an existing thread, provide a scoped refresh directing it to reread the changed Goal ownership section and applicable skill references, then verify its next action. A fresh session must demonstrate both loading and behavior before claiming activation. Repository-specific instructions still apply.

## Migration from the previous layout

The September 2026 refactor moved deployable files into `home/` without changing their destination paths. The Codex path became a symlink to the shared `home/encrypted_AGENTS.md.age`. The Git history retains the earlier instruction versions and the September 5 rebuild notes.

The first shared snapshot (`98b0b08`) was a refactor of the Mac's `~/AGENTS.md`, not of the Windows-authored `dot_codex/encrypted_AGENTS.md.age` it replaced, so it dropped rules that the September 5 rebuild had kept on purpose. The next commit restored them in the new style: the `:(` fix request, skill precedence, push and merge authorization, PR check follow-through, the Windows host section, and the Codex-specific section. When merging instruction changes from another host, compare against the snapshot being replaced as well as the live file on the host doing the edit.

The HTML before-and-after board is saved as `docs/agents-refactor-board.html.age`. It embeds instruction text, so it uses the same encryption as the source snapshots. From the repository root, decrypt it to a local file:

```sh
chezmoi decrypt docs/agents-refactor-board.html.age --output ~/agents-refactor-board.html
```

Open the resulting HTML file in a browser.
