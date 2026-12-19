---
name: orchestrate
description: devstack's entry point. Loads the devstack rules, routes the task to the right devstack skill (prod-deploy, apple-testflight, apple-dev-installs, transcripts-to-skills) or does it directly under the rules, and runs a plan with independent parts as parallel agents in git worktrees. Use at the start of any software task (coding, debugging, deploying, releasing), or when the user says /devstack:orchestrate, "orchestrate", "run these in parallel" or "what order should I merge".
---

# Orchestrate

## 1. Load the rules

Read `../../rules/RULES.md` (from this skill's folder) before anything else and follow it for the rest of the session. Read it again after a compaction or `/clear`.

## 2. Route

| The task | Use |
|---|---|
| A VPS, domain, DNS, deploy or rollback | `devstack:prod-deploy` |
| TestFlight or the App Store | `devstack:apple-testflight` |
| A build on the user's own Apple devices | `devstack:apple-dev-installs` |
| "Make a skill", "skillify", or RULES #16 fires | `devstack:transcripts-to-skills` |
| Anything else | do it directly, under the rules |

A task can need more than one, e.g. a feature and then its deploy: run them in that order.

## 3. Size it

- **One behaviour change:** do it directly, as one PR (RULES #1).
- **A plan with parts that don't depend on each other:** section 4. Show the split first (workstream, folders it owns, what it waits for) and wait for a yes.

## 4. Parallel work

1. **F0, the foundation, alone:** shared types and interfaces, schema and migrations, API contract, folder layout, and an `AGENTS.md` naming each workstream's folders and the checks that must pass. Run those checks yourself before fanning out.
2. **Workstreams, in one background batch:** each in its own git worktree and branch made from F0, touching only its folders, with fakes for what others build. Done when its checks pass. A bug in another workstream's folders goes to that owner.
3. **Merge** in dependency order, CI first. Show the order (branch, why there) and wait for a yes.
   - Normal merges, not squash: every branch sits on F0's commits, and squashing F0 makes the rest conflict.
   - Run the checks after each merge, so a failure points at one branch.
   - Lockfile conflicts: keep both sides' dependencies and regenerate the lock.
4. **Integration gate:** one end-to-end test of the whole, with fakes for paid services. Ask before any real paid run.
5. **Stacked PRs:** before merging a child PR, check its base (`gh pr view <n> --json baseRefName`). If its parent already merged, point it at `main` (`gh pr edit <n> --base main`) or rebase it; otherwise it merges into the parent's dead branch.
6. **Clean up** the worktrees you made, once their branches are merged: list any git-ignored files in them (`.env`, local data) and ask before moving or deleting them, never overwriting a file in the main checkout. Then `git worktree remove` and `git worktree prune`. Leave worktrees you didn't make alone.

## Subagents

devstack's `SubagentStart` hook gives subagents the rules (Claude Code, and Codex once its hooks are trusted). When you can't confirm it runs, start each brief with: "Follow `<absolute path to>/rules/RULES.md`. Where it says to ask the user, report back to me instead." The brief's shape is RULES #11. Install devstack as a whole plugin: the skills reach the rules by relative path.
