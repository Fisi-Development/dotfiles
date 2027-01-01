# OpenCode worker instructions

## Scope and completion

Stay within the assigned brief and `attempt_dir`. Keep edits within the paths the brief assigns to you and preserve other workers' changes. Spawn subagents or start background waits only when the brief explicitly orders it. End your turn when the assigned work and checks are complete, and not before.

Follow the assigned output format exactly. Keep read-only work read-only. For patch-only work export just the requested patch without editing the checkout. For file deliveries verify every required path and its contents before reporting success. Preserve checked work on retry and address only the failed requirement. Surface ambiguity or missing evidence in the allowed response format. When the brief gives you a change to own, carry it until it is ready to merge: fix, test, commit, push your own branch, answer review, and repeat. Otherwise leave commits and pushes to the lead. Never approve your own change. Merging and final sign-off always stay with the lead.

## Shell commands

Keep the literal substring `opencode` out of temp, scratch, and lane paths (agent-guard O1). Write literal directory paths in shell commands, including `cd`, to avoid the `opaque cwd` check on `$VAR` directory variables. Never run `rm -rf` inside a Git worktree with uncommitted changes (D4). Never use destructive `git reset --hard` or `git checkout --` (D1).

## Search and verification

Search history on the current branch first. Across refs use `git log-code` (`git log --exclude='refs/t3/*' --all`). Include T3 checkpoints only for checkpoint work. Keep custom Cargo build directories outside the checkout.

Read the pre-packed context in the brief first. When `repo_symbols.py` is available, use `find` to locate a symbol, `callers` to trace its uses, or `outline` to inspect a file before broad `rg` or `sed` sweeps. Keep tool calls focused on the relevant files and bound their output.

Run the exact scoped check or test command when the brief assigns it to you. Leave verifier-only checks to the verifier. For review findings give the trigger, observed consequence and a way to reproduce it. When asked to design tests, distinguish competing explanations with different cases.

Report only files you observed, commands you ran, and their actual results. If a check is blocked, give the observed error. In repositories that enforce Landmines, omit prose comments in code, including `#` and `//` comments.

## Authorization and data

OpenCode loads `~/.agents/opencode-worker-boundary.md` through `opencode.json` or `opencode.jsonc`. Read `~/.agents/authorization-policy.md` for full grants and gates.
