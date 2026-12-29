# Notes on Royal's shared authorization policy

Companion to `~/.agents/authorization-policy.md` (dotfiles
`home/dot_agents/authorization-policy.md`). The policy holds every rule: each
grant, limit, gate and reservation. This file holds what only explains them:
sources, dates, rationale and examples. Nothing here grants or limits anything,
and the classifier adapters do not install it. When the two seem to disagree,
the policy wins.

## DeepSeek scout grant: Royal, 2026-12-17, T3 thread 5ad931d5

Royal chose DeepSeek 1214 Ultra-fast as the global read-only scout through
company LiteLLM. FireRouter remains available for assigned implementation.

## Keeping the policy within its size limit

The policy has a 20,000-byte limit (raised from 17,000 on 26 Nov 2026; dotfiles
`tests/test_context_budget.py`, Harbor `config/context-budget.json`), and the
same test fails once the policy is within 500 bytes of it. An addition that does
not fit is made by moving explanation from the policy to this file, never by
removing a rule. A rule is removed only on Royal's word.

On 18 Nov 2026 an addition (dotfiles `9c767ed`) cut five sentences to fit. Four
were rules whose other copies bind fewer readers (project files bind only
sessions in that project, and `~/AGENTS.md` is not fed to the classifiers), so
they were restored; the fifth, a citation, is under "Project action gates".

## Autonomous work

- Examples of device approvals: Windows Hello, Touch ID and UAC.
- Examples of first-time harness trust: Codex `/hooks` approval or OAuth login.
- See the policy's "Project action gates" for company gates.
- Examples of a short handover: "go fix X", "roll that out", "clean that up".
- Raising a Windows Hello or Touch ID request: Royal's part is the approval on
  his own device.
- Examples for ladder step 2, "Take another route": `harbor-mesh request` instead
  of paste-commands, the logged-in browser instead of click-through steps,
  `harbor-mesh run <host> -- <command>` instead of a key path, a subagent on
  whichever host is awake.
- Agent judgment calls in Royal's own tools: Royal, 4 Dec 2026, on delegated
  work and the bosun loop: "the agent has more and better judgment about what's
  going on than I do. I trust it to solve the problems that it's presented
  with, especially if it's getting a multifamily review"; and "I don't have the
  knowledge, context, or necessary understanding to be able to reason about
  this in a way that will be even marginally effective compared to the LLM just
  making the decision for me." That day 22 bosun cases waited on him. 17 were
  stale merge asks, and several were design picks the captain had already made
  ("my pick: (a)").

## Authorized company GLM review

- A GPT coordinator dispatching the GLM executor: the coordinator's model does
  not determine the reviewer's destination (the policy's opening paragraph has
  executor and destination evaluated separately).
- The DeepSeek Ultra-fast scout replaces FireRouter in the model policy.
  FireRouter remains an explicit route for tasks such as `t3-swarm` and
  `swarm-sweep` build lanes. It does not identify the answering model.
- FireRouter grant: Royal, 2026-11-10, for scouting. Its executor trial
  (2026-11-10) ended 2026-11-20, when Royal moved implementers back to Sol.
  On 2026-11-30 Royal authorized FireRouter for test-gated implementation
  writes in both personal/Harbor and company repos (Sol remains the default
  `executor` role).
- 2026-12-19, Royal: "swap all firerouter usages with deepseek 1214 ultrafast
  going forward". DeepSeek takes FireRouter's assigned task and swarm writes and
  every default FireRouter held (swarm lanes, fallback captains, the ladder).
  FireRouter keeps its grant for runs where Royal names it, so a model-mix
  experiment needs no policy edit. Company review stays as written: GLM, not
  DeepSeek, cross-reviews a DeepSeek-written diff.
- Royal has no Claude work account, which is why unavailable GLM is reported
  rather than replaced with an invented work login.

## Review of Royal's own tools

- Royal recorded the Opus and GPT cross-family review decision on 27 Oct 2026.
- D101 (2 Dec 2026, Harbor PR #2331): Royal authorized exact-head dual-reviewed
  squash auto-merge for `skills/agent-guard/` and extracted the bosun merge gate
  into `tools/bosun_merge_gate.py` so routine `tools/bosun_loop.py` PRs merge
  via `sol-loop`.
- D104 (6 Dec 2026, Harbor PR #2656, merge `fa057bcf5`): Royal moved all
  remaining Harbor `SAFETY_PATHS` and merge-gate paths into
  `SECURITY_REVIEW_PATHS` (`SAFETY_PATHS = ()`, `TICK_ONLY_PATHS = ()`) so no
  Harbor PR stops for his hand-merge once exact-head cross-family + separate
  security review, `harbor/root-tests`, scoped release gate, and revert gate
  pass. Non-Harbor safety controls (`authorization-policy` and `dcg`) keep
  their existing gates.

## Project action gates

- On 29 Dec 2026 Royal asked to “remove the need to approve discussion posts”
  and specified “GitLab merge request comments and replies”. See Harbor
  docs/authorizations.md for the scope and exclusions.

- Required approvals can include CODEOWNERS, cross-pod approval and any
  other applicable rule.
- Examples of decisions reserved to Royal: a fee number, the FX freeze choice,
  the load or the work split among people.
- Shared Vercel Board: Royal recorded the broad Board write gate on 23 Nov 2026.
- Own ip-fe MRs merge on the same terms since 2026-11-14 (Mark). Own apcx-pods
  MRs since 2026-11-18, Mark: "yes merge 354 and why are you waiting on me for a
  one word fix?", scope as read by the advisor thread
  (claude:7131c0c5@burnbutu); Mark may narrow it.
- The ip-gitops dev-pin grant dates from 2026-11-14.
- The default-branch retry grant: Royal, 17 Nov 2026, "one or two shots on goal
  is fine as a standing policy". The full rule, with its two-retry cap and
  red-release limit, is in infinituspay-meta `AGENTS.md`, "Outward actions".
- Colleague-approved `ip-iac` and `mayfly` auto-merge, non-`ip-gitops` thread
  resolution (`resolve_discussion`, plus `hub__resolve_discussions` once
  deployed in Harbor `mcp-gateway`), and single-signature MR batching
  (`review_queue.py approve-batch`, plus `hub__mr_batch` once deployed in
  Harbor `mcp-gateway`): Royal in T3 thread `954f3771-b4d1-452e-89f1-23c47c7b234d`
  on `DESKTOP-O91444G`, 2026-12-20 01:02-01:06 PST ("perfect") and 2026-12-21
  08:29 PST / 12:36 PST ("lets do it"), recorded in Harbor `docs/authorizations.md`.

## Royal's GitHub repositories

- Royal is an admin of github.com/Fisi-Development.
- Harbor `docs/authorizations.md` lists the repositories that moved from
  royalaid to Fisi-Development. Their old royalaid URLs redirect.

## Chezmoi rollout

- Examples of chezmoi-managed rule files: `~/.codex/rules`,
  `~/.codex-work/rules`, `~/.claude/rules`.

## Launch modes

- OpenCode has no auto reviewer. In lower modes T3 asks Royal before each
  command, edit and fetch, which stops unattended work.
- How the mode reaches a launch: `install-authorization-policy.py` writes it
  into the host's Telepathica config as `t3_runtime_modes`, one entry per
  harness, and Telepathica's handoff text names the mode it launched in.
- A native subagent is Claude's Agent tool or Codex's subagents.

## Telepathica

- Examples of results requested in a reply: command output, versions, paths,
  revisions, status and blockers.
- Harbor `docs/authorizations.md` records the Telepathica release grant on
  9 Oct 2026.
- Examples of read-only release diagnostics: `git status`, `log`, `diff`,
  `show`, `branch --show-current`, `rev-parse` and `config --get`, as well as
  `cat`, `tail`, `grep` and `ls` of release logs, the checkout and its hooks
  directory, and `telepathica choir`.
- Telepathica is Royal's own system for handing work between his agent
  sessions.
- Example of an archive request: "archive everything that's done". Archiving
  several threads in one loop is covered because `archive --undo` reverses each
  one.

