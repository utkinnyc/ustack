# devstack

devstack makes Claude Code work like a careful senior engineer: think before building,
change only what you asked for, prove it works.

Exploring an idea or existing code (explain, trace, product framing, catch-up) is in
[xstack](../xstack/), which hands a settled idea to `plan` as a brief. Resume help is in
[jobstack](../jobstack/); logos and app icons are in [designstack](../designstack/).

## The rules (always on)

[rules/RULES.md](rules/RULES.md) is loaded into every session (and after `/clear` or
compaction) by a `SessionStart` hook, and into every subagent by a `SubagentStart` hook:

1. **Restate the goal** and the smallest change that meets it.
2. **Turn the goal into a check**; done means the check passed.
3. **Touch only what the request needs**; every changed line traces to it; off-limits stays off-limits.
4. **Write the least code that works**; reuse (repo, framework, a well-tested library) before writing; ask before a new dependency.
5. **A question gets an answer, not an edit**; agree before building anything bigger than a small fix.
6. **Root cause before a fix**; after two failed fixes, test the assumption.
7. **Prove it**: show the command and output; label claims verified, inferred or guess; check before saying "can't".
8. **Be brief and plain**; use tables and diagrams where they read faster.
9. **Ask before anything hard to undo or outward-facing.**
10. **Hand wide work to subagents**, and check what they return.
11. **When the user is away, keep going**: reversible choices, commits on a branch, a note of what's done.
12. **Leave no mess**: stop servers and simulators, remove worktrees you created.

Your own instructions always win over these.

## Skills

```mermaid
flowchart LR
  X[xstack: explore / product-manager] -->|brief or product doc| DE[distinguished-engineer]
  X -->|brief| P[plan]
  DE -->|design doc| P
  P -->|docs/plan.md| B[build]
  P -->|docs/plan.md| O[orchestrate]
  B -->|diff| R[review]
  O -->|diff| R
  V[verify] -.->|control CLI| B
  V -.->|control CLI| R
  R --> S[ship]
  S -->|PR merged| D[prod-deploy / apple-testflight]
```

On the side: `debug`, `challenge` (thinking), `lean`, `scaffold` (building), and
`transcripts-to-skills` (improving the skills themselves).

### Thinking

| Skill | What it does |
|---|---|
| `distinguished-engineer` | Technical design: data shape first, a minimal and a fuller approach for each big decision, guardrails for LLM agents, and a parallel build plan. Stops for your pick. |
| `plan` | Writes `docs/plan.md`: goal, "done when" check, non-goals, steps that each name what they serve and how they're checked. Plans straight from an xstack `brief.md` without re-asking its decisions. Stops for a yes. |
| `debug` | Reproduce, find where it first goes wrong, failing test, one fix, proof. Stops after repeated failed fixes to question the assumption. |
| `challenge` | Read-only attempt to break a plan or diff. Keeps only findings proven by a run or specific lines. Changes nothing. |

### Building

| Skill | What it does |
|---|---|
| `verify` | Sets up a control CLI (reusing the app's own) and a Feature Map so agents can drive the real app (backend, CLI, web, iOS/watchOS/tvOS, Android) and prove changes work; keeps both current. |
| `build` | Carries out the approved plan one step at a time: change, run the step's check, tick it off. Stops when the work would go beyond the plan. |
| `orchestrate` | Runs a big plan as one foundation step plus parallel agents in git worktrees, then merges in dependency order and passes an end-to-end smoke test. |
| `lean` | Makes a codebase small enough for one developer to read: measures lines, deletes unused code and fakes, uses the framework's own pieces, one test per behaviour, one-line comments, file-by-file trimming sessions. |
| `scaffold` | Bootstraps a small Next.js web app with the house stack (below) and a private repo. |

### Shipping

| Skill | What it does |
|---|---|
| `review` | Trace table (every changed file → the part of the request it serves; reverts what serves none), the "done when" check, the repo's own checks, secrets and dependency checks. |
| `ship` | Runs `review`, commits only what the change needs, pushes a branch, opens a PR that says why, what and how it was checked. Never merges. |
| `prod-deploy` | Your VPS and first production deploy: server setup, then a deploy kit where the server pulls CI releases with checksum, health check and rollback. Guide mode (you run server commands) by default; it SSHes in only when you say so. |
| `apple-dev-installs` | Your iPhone, iPad, Watch, TV and Mac apps onto your own devices from Xcode or the command line: free vs paid account, Developer Mode, pairing, and install failures. |
| `apple-testflight` | Every platform of your Apple app to TestFlight, then the App Store: paid-account and bundle ID checks, App Store Connect records, a configurable upload script for repeat releases, and fixes for upload failures. |

### Improving

| Skill | What it does |
|---|---|
| `transcripts-to-skills` | Reads your past Claude Code and Codex sessions (only what's new since last run), finds repeated workflows and corrections, and turns them into skills plus eval cases that prove them, in a PR. See [docs/improving.md](../../docs/improving.md). |

## The house web stack (`scaffold`)

Only `scaffold` and the stack checks in `review` and `ship` assume this:

- TypeScript, Next.js (App Router), plain CSS. No Tailwind, shadcn or animations.
  Server components first, minimal client JS.
- One container: Node 24 slim image, `next build` with `output: "standalone"`, SQLite
  via the built-in `node:sqlite` on a mounted volume, background jobs started from
  `instrumentation.ts`.
- Railway (or any Docker host), deployed from GitHub Actions.

## Evals

`evals/` holds cases built from real corrections: a question gets no edits, an off-limits
folder stays untouched, `plan` builds from an xstack brief, and short plain answers. They
run on PRs and weekly; see [docs/improving.md](../../docs/improving.md).

## Install

```
/plugin marketplace add utkinnyc/ustack
/plugin install devstack@ustack
```

**Requirements:** [Claude Code](https://claude.com/claude-code), `git`, and the `gh` CLI
signed in. `scaffold` also needs Node 24 and Docker; its deploy workflow needs a
`RAILWAY_TOKEN` repo secret. `apple-dev-installs` and `apple-testflight` need Xcode.

The rules come with the plugin: disabling devstack in `/plugin` turns them off along with
its skills.
