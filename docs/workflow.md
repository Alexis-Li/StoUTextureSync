# Development workflow

## Where information belongs

| Question | Source |
| --- | --- |
| What is still required? | [Product issue #1](https://github.com/Alexis-Li/StoUTextureSync/issues/1) for scope, priorities and product decisions |
| What comes first and why? | [Roadmap](roadmap.md) for sequencing, dependencies and how to choose between approaches |
| What remains for this task? | Its issue body for acceptance, current status, blockers and next action. Link child issues for their progress. |
| What was reviewed and tested? | The PR for the change, review and local checks. The owning issue for host acceptance and the integration result. |
| What can I use? | [English](../README.md) and [Chinese](../README_CN.md) manuals for behavior, setup, limits and recovery |
| How does sync work? | [Architecture](architecture.md) for responsibilities and boundaries, [glossary](../CONTEXT.md) for terms, [decisions](adr/) for technical choices and their evidence |
| How can I reproduce a result? | [Plug-in measurements](../tools/host/README.md) and [prototype probes](../prototypes/m0/README.md) for their respective samples and methods |
| What ships? | [Changelog](../CHANGELOG.md) |

Update the owning text in place with the change. Link to evidence where it
lives. Keep the two manuals aligned. Use Git and issue edit history for old
wording. Distinguish implemented, reviewed, merged, host-verified and released.

## Plan the change

- Agree changes to product scope, acceptance or important trade-offs with the
  user. Make ordinary implementation choices directly. A durable decision
  belongs in one ADR linked from the relevant issue.
- Milestones link to #1. Split out a child issue only for independently
  testable work. Identify dependencies, exclusions, existing requirement IDs
  and observable `AC-xx` criteria. Never reuse IDs. Give reasons for dropped items.
- For a local fix, trace the caller and affected behavior and choose a focused
  check. For a change across modules, public interfaces, host contracts or
  resource ownership, review the design once before coding. Cover reuse,
  ownership, failure recovery, compatibility and how to observe each AC.
  Reference existing decisions. Probe unproven host capabilities first.
- Plan scripted checks with reproducible inputs. For manual acceptance, say
  who must judge what and why. Preserve the specified sample and acceptance
  criteria. Report blockers before changing scope.

## Delivery and review

Start from the active integration branch, otherwise `main`. For small wording,
link, formatting, rule or template edits that leave decisions, code, tests,
CI, packaging and version untouched, run the [relevant checks](../AGENTS.md#verification)
and commit directly there. No separate PR or review report is needed.

For all other changes, use this process.

1. Create `feature/<topic>` or `fix/<topic>` and target the integration branch.
   Keep the branch focused on its PR. Isolate concurrent writers and preserve
   uncommitted work.
2. Deliver one reviewable change as **待审核**. Use `Refs #<issue>`, avoiding
   automatic closure. Record the target, full base and head SHAs, covered
   AC and finding IDs, behavior, checks and gaps in the PR. Link this record
   from the issue instead of copying it.
3. An independent reviewer reads the issue and comments, complete diff,
   affected callers, failure paths and evidence. Publish the reviewed range,
   reviewer, scope, verdict and blockers on the PR. A reviewer using the
   author's account identifies themselves in a review comment.
4. Keep each `R-xxx` ID unique within the issue. Record the trigger, impact,
   evidence, blocking decision and completion condition. Confirm the cause
   before fixing it. Retest the failure and affected behavior. Add a regression
   check if a bug recurs or a fix is rejected. Revisit the design if fixes
   repeat or ownership changes. Never weaken checks to make a failure pass.
   An independent recheck closes the finding. Style preferences and suggestions
   outside the agreed scope do not block delivery.
5. Every merge requires a published independent review of the **exact latest
   head SHA**. Recheck the target and changes since review, including conflict
   resolutions. Reuse unaffected evidence. Review and retest affected behavior.
   Merge with `gh pr merge --match-head-commit <reviewed-head>`. Verify the
   integration result and record its full SHA with the PR link on the issue.
6. After merge, run `git fetch --prune origin`. Confirm remote branch cleanup.
   Switch a reused checkout to the target. Remove only clean, inactive task
   worktrees and local branches contained in the target. Preserve dirty or
   unmerged work and report pending cleanup.

Follow the task's authorization for commits, pushes, PRs, reviews, merges,
tracker edits, closure and deletion. Continue authorized work across handoffs
and in public repositories without asking again. Never rewrite shared history.

## Host acceptance

Use Painter 11.0 and the official Unreal Editor 5.7.4 for affected events,
export, UI, lifecycle, publication timing and reimport. Verify the actual
plug-in for product acceptance. Keep prototype results scoped to their probes.

Identify the tested build by its full commit SHA or the package's SHA-256
digest. Mark each affected AC or probe as passed, failed or unverified.
List untested hosts and scenarios.

Record host builds, OS, relevant machine conditions, neutral sample and preset
identifiers, Texture Sets, Tiles, sizes, reproducible steps and observations.
Include counts, units and requested statistics. Separate file publication,
UE reimport and viewport visibility. Identify new runs and explain why any
reused evidence still applies.

Keep required sanitized logs with their results. Keep reusable fixtures,
measurements and reproduction instructions beside the relevant tests or
probes. Keep private assets and machine paths out of published material.

## Issue updates and closure

- Use `gh` from this clone. Read the issue and all pages of comments before
  editing. Preserve user decisions. Correct stale text at its source and use
  comments for distinct decisions, findings or evidence.
- One writer per issue combines contributions and publishes updates in sequence.
  Before each write, verify the issue or comment ID and author, then reconcile
  concurrent edits with the latest text. Use UTF-8 body files and read the
  saved text and links back. After a timeout, check before retrying.
- On request or closure, consolidate duplicate text in place. Preserve useful
  evidence and incoming links. Verify replacements before removing any
  authorized, redundant material.
- Close explicitly after integration, once all blocking findings are resolved
  and every AC is met or covered by a recorded user decision to change scope.
  Child tasks target their integration branch. Milestones require `main` and
  matching host evidence. Research closes against its evidence and decision.
- At milestone closure, move delivered behavior to the manuals and detailed
  contracts to tests and code. Trim delivered items in #1 to links. Keep open
  requirements there until delivered, dropped by decision or assigned elsewhere.

## Release

Only release work changes `__version__` in `plugins/stou_texture_sync/__init__.py`.
For user-visible changes add the issue number, effect and any upgrade action
under `Unreleased`. Use panel terms and omit empty groups. Order the groups
`Upgrade notes`, `Added`, `Changed`, `Fixed`, `Removed`.

1. Run `python tools/version.py` to inspect the version. Run
   `python tools/version.py set <version>` with a greater `MAJOR.MINOR.PATCH`
   to update it and move unreleased entries under the dated version.
2. Run `python tools/package_sp.py`. The archive
   `dist/StoUTextureSync-<version>-SP.zip` contains the runtime Python files
   and LICENSE in one `stou_texture_sync/` folder.
3. Verify installation from that archive, reload and removal in Painter before
   publishing. Record the tested package, version and source SHA. Use a
   `v<version>` tag. Any future UE component shares the repository and product
   version and has separate installation instructions.
