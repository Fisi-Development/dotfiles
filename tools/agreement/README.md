# Stage the shared agreement

D1 adds an offline builder and drift check. D2 supplies an encrypted introduction.
The existing encrypted agreement remains the default. Neither the builder nor
the introduction is inside the deployment tree. There is no activation hook.

Use a private scratch clone with Git history including
`92933edd361e3a7f80c9b4403b62cf5862ea28de`, Python 3.11+, age, chezmoi and the
host's existing chezmoi identity. Keep temporary storage private and outside
the checkout. Run from the repository root.

```sh
python3 -B -m unittest discover -s tests -p test_agreement_stage.py
python3 -B tools/agreement/stage.py
python3 -B tools/agreement/stage.py --stage
```

The default command reads the installed targets and the pinned Git objects.
It rejects changes to the agreement, scoped instructions, worker boundary,
policy inputs, profile support, hooks and link templates. It checks personal
links, installed hub copies and generated overrides separately from work
instructions. It requires the standard base profiles on the inspection host.
A stale digest or a changed protected input stops staging. Reconcile it with
its owner before rebuilding. A changed base needs a new review of the source
ranges, the private result and its digest.

The candidate keeps the original command references, goal ownership, shipping,
environment, platform and harness rules, policy pointer and private owner block
from the pinned source. The encrypted introduction condenses general guidance
and keeps named workflows explicit. Claude retains its shared import and
runtime notes. Work Codex and the headless worker retain their independent
instructions. No policy, classifier, skill, hook, fleet digest or runtime setting
is installed or regenerated.

`--stage` prints a new private directory. Set `pair` to that path. Both trees
contain only `home/encrypted_AGENTS.md.age`. Encryption is randomized. Retain
the exact pair used for review. The rollback file is the original Git blob.
The verifier renders each encrypted file with chezmoi in isolation, compares
bytes in memory and reports only metadata. Keep decrypted content out of
reports, tests, logs and diffs.

```sh
python3 -B tools/agreement/stage.py --pair "$pair"
```

## Separate activation and rollback gates

Staging confers no release approval. Require evidence from the skills rebuild,
a review of the private candidate on an authorized personal host, and the
repository rollout gates. The only proposed source replacement is the file
above from `candidate/`. Preserve the original blob in `rollback/`. Before
replacing anything, check the pair against the current source and live target.
Stop on drift, including any edit since the check. Never restore an entire
checkout or copy the agreement into a work profile.

Use the same pair and the following read-only checks at each authorized step.
The flags declare expected states and never change them.

| Checkpoint | Arguments after `--pair "$pair"` |
| --- | --- |
| Before activation or after rollback | none |
| Candidate source, original target | `--source candidate` |
| Candidate installed and fleet overrides refreshed | `--source candidate --target candidate` |
| Original source restored, candidate still installed | `--target candidate` |

After any separately approved replacement, follow the repository's targeted
rollout for the shared agreement, refresh hub copies where necessary and run
fleet memory sync. Verify fresh sessions, named workflows and account isolation
before claiming activation. Existing sessions can keep the previous text.
A rendering check cannot establish runtime behavior or classifier enforcement.
