# How the plugins get better

One loop for every plugin: real corrections become eval cases, evals show whether a change
helps, and each lesson goes into the strongest form it can take.

```
 your sessions (Claude Code + Codex, on your machine only)
        │  devstack:transcripts-to-skills  (transcripts.py corrections)
        ▼
 corrections ──► synthetic eval case in plugins/<p>/evals/  +  the fix, in one PR
                                   │
        ┌──────────────────────────┼─────────────────────────────┐
        ▼                          ▼                             ▼
  check-skills (free,        evals on the PR (paid,       Monday: one plugin with and
  every PR): structure,      changed plugins, 1 run)      without the plugin (rotating)
  size budgets, scripts
                                   │
                                   ▼
               helps → keep · no gain → cut it · enforceable → make it a check
```

## The parts

| Part | Where | Cost |
|---|---|---|
| Find corrections | `python3 -I plugins/devstack/skills/transcripts-to-skills/scripts/transcripts.py corrections --since ledger` | free, local |
| Turn them into cases and fixes | `devstack:transcripts-to-skills` (leaves changes unstaged) | a session |
| Structure checks | `.github/workflows/check-skills.yml` → `.github/scripts/check_skills.py` | free |
| Behaviour evals | `.github/workflows/evals.yml` (`claude plugin eval`) | see budget |
| Shared test repo | `evals/fixtures/` (a tiny notes app with git history, plus an idea folder) | — |

Transcripts never leave your machine. Eval cases are synthetic copies of the situation,
never your real data, and the privacy check in `transcripts-to-skills` runs before every PR.

## Writing an eval case

Copy a case from the same plugin: `case.yaml` (prompt, tools, graders) and `setup.sh` (builds
the workspace). Prefer graders that check what happened over a judge's opinion:

| To check | Grader |
|---|---|
| it changed no code | `tool_used: Edit`, `min: 0`, `max: 0`, `arm: both` |
| it stayed out of a folder | `tool_used: Edit` with `input_match: 'server/'`, `max: 0` |
| it wrote the right file | `file_exists`, then `regex` with `target: { source: file, path: … }` |
| the right skill fired (or didn't) | `tool_used: Skill` with `input_match`; `arm: with-only` (or `max: 0`, `arm: both`) |
| tone, brevity, judgment | `llm` with PASS and FAIL criteria |

Run one case locally before pushing:

```sh
claude plugin eval plugins/<plugin> --case <case> --scaffold --allow-tools Edit Write Bash --runs 1 --no-publish
```

## Where a lesson goes (strongest first)

1. A script, hook or CI check, if it can be enforced. Nothing fails when an agent skips prose.
2. A line in the skill it belongs to, or in `plugins/devstack/rules/RULES.md` when it applies everywhere.
3. Never only a note. A lesson that comes back after being written down gets moved up a level, not repeated.

## Budget

About $0.36 per agent run (fitstack's Nov 15 run: 13 runs, $4.63). Target: $10 to $20 a week.

| Run | When | Typical cost |
|---|---|---|
| Changed plugins, 1 run per case, plugin only | each PR that touches `plugins/` or `evals/` | $1 to $6 |
| One plugin, with and without, 1 run each | Mondays, rotating | $4 to $12 |

Each plugin's run is capped at $0.60 per agent run (cases × runs × arms).

Set a monthly spend limit (about $80) on the API key in the Claude Console as a backstop.
Evals report, they don't block merges: agent runs vary, so watch the trend across weeks.

## Monthly cut

Once a month, look at the with/without deltas. A rule or skill whose delta stays at zero
while it costs tokens gets removed or shortened. Newer models often do on their own what an
old instruction told them to.
