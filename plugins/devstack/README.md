# devstack

devstack makes Claude Code work like a careful senior engineer: small reversible changes,
only what was asked, proof that it works.

Exploring an idea or existing code (explain, trace, product framing, catch-up) is in
[xstack](../xstack/), which hands a settled idea to devstack. Resume help is in
[jobstack](../jobstack/); logos and app icons are in [designstack](../designstack/).

## The rules

[rules/RULES.md](rules/RULES.md): small isolated PRs, understand before changing, strict
scope, root cause first, done means verified, layered tests, owning mistakes, brief answers
with evidence, permission before anything risky, and turning repeated work into rules,
skills or checks. Your own instructions always win over them.

- **Main session:** `orchestrate` loads them; it is devstack's entry point
  (`/devstack:orchestrate`).
- **Subagents:** a `SubagentStart` hook ([hooks/](hooks/)) gives every subagent the rules,
  telling it to report back instead of asking you.

## Skills

```mermaid
flowchart LR
  U[task] --> O[orchestrate: load rules, route, size]
  O -->|one change| D[direct, one PR]
  O -->|plan with independent parts| W[parallel worktrees → merge → end-to-end test]
  O --> PD[prod-deploy]
  O --> AT[apple-testflight]
  O --> AI[apple-dev-installs]
  O --> T[transcripts-to-skills]
```

| Skill | What it does |
|---|---|
| `orchestrate` | Entry point: loads the rules, routes the task to a skill below or does it directly, and runs a plan with independent parts as parallel agents in git worktrees, merged in dependency order and checked end to end. |
| `prod-deploy` | Your VPS and its apps through a tested `prod-deploy` CLI: server setup, merge to main = deploy (CI release, the server pulls it, checksum, health check, rollback, DB backups), DNS steps for new domains. Guide mode (you run the commands) by default; hands-on only when you say so. |
| `apple-dev-installs` | Your iPhone, iPad, Watch, TV and Mac apps onto your own devices from Xcode or the command line: free vs paid account, Developer Mode, pairing, and install failures. |
| `apple-testflight` | Every platform of your Apple app to TestFlight, then the App Store: paid-account and bundle ID checks, App Store Connect records, a configurable upload script, and fixes for upload failures. |
| `transcripts-to-skills` | Reads your past Claude Code and Codex sessions (only what's new since the last run), finds what keeps repeating, and turns the parts that generalise into lean skills, rules or checks, with eval cases. Project-specific lessons go to that project's `AGENTS.md`. Changes are left unstaged for you. See [docs/improving.md](../../docs/improving.md). |

## Tools

The Python tools (`prod-deploy`, `transcripts.py`, the hook) need only Python 3.9+ and its
standard library. Each folder has a `pyproject.toml` and tests; CI runs them on 3.9 and the
latest Python with ruff and `mypy --strict` (`.github/workflows/python-tools.yml`).

## Evals

`evals/` holds cases built from real corrections (a question gets no edits, an off-limits
folder stays untouched, short plain answers). They run on PRs and weekly; see
[docs/improving.md](../../docs/improving.md).

## Install

```
/plugin marketplace add utkinnyc/ustack
/plugin install devstack@ustack
```

**Requirements:** [Claude Code](https://claude.com/claude-code), `git`, the `gh` CLI signed
in, and Python 3.9+. `apple-dev-installs` and `apple-testflight` need Xcode. Install the
whole plugin: the skills reach the rules by relative path.

Disabling devstack in `/plugin` turns off its rules, hook and skills together.
