---
name: transcripts-to-skills
description: Mine the user's past Claude Code and Codex sessions (only what's new since the last run) for workflows and corrections that keep repeating, and turn the ones that generalise into lean, generic skills, rules or checks in their skills repo, left unstaged for review. Use when the user says "go through my transcripts", "make skills out of what I did", "skillify this", "what skills could we make", or when devstack's rule #16 (repeated 3 times) fires.
user-invocable: false
---

# Transcripts to skills

Turn what the user keeps doing, and keeps correcting, into the smallest lasting fix. Most candidates become nothing, or one line somewhere else; a new skill is the exception.

If `devstack:orchestrate` hasn't run in this session, read `../../rules/RULES.md` (from this skill's folder) first: everything written here follows it.

## 1. Find what's new

`scripts/transcripts.py` (run with `python3 -I`; `--help` covers every subcommand):

```sh
T=<this skill>/scripts/transcripts.py
START=$(date -u +%Y-%m-%dT%H:%M:%SZ)             # for `mark --upto` at the end
python3 -I $T list --new                         # sessions with messages not yet processed
python3 -I $T users <id…> --since ledger         # only what the user typed, since the last run
python3 -I $T corrections --since ledger > <scratchpad>/corrections.tsv
python3 -I $T dump <id> --since <ISO> --until <ISO> > <scratchpad>/<topic>.md
```

- First run (no ledger): read everything, oldest first. One session only: its id with `users` and `dump`, and don't `mark` it.
- `corrections` is a keyword filter: keep only rows where the user pushed back on what the agent did.
- Forked or continued sessions repeat earlier messages: count each once.
- Transcripts stay on this machine. Nothing from the scratchpad leaves it.

## 2. Collect candidates

Read the user's messages first; they're short and show intent. Look for workflows repeated across sessions, corrections (the strongest signal), questions the user had to ask, and failures with their fixes. For each, note every session it appears in. Then dump those windows for detail, and trust the artifacts the sessions produced (scripts, configs, merged PRs) over the chat.

## 3. Decide each candidate's form

This is the step that matters. Each candidate gets exactly one outcome:

| The candidate is | Outcome |
|---|---|
| Seen fewer than 3 times (RULES #16) | drop |
| Already in `RULES.md`, or what the model does unprompted | drop |
| True for one project, host or app only | text for that project's `AGENTS.md`, given to the user |
| An invariant for every task | a proposed `RULES.md` line |
| A check that can run deterministically | a script, hook or CI check |
| A multi-step procedure that recurs across projects | a skill, or an edit to the skill that already covers it |

**Generic test:** would it work in someone else's repo with only placeholders changed? If not, it isn't a skill.

Show the table (candidate, sessions seen in, outcome, why) and wait for the user's yes before writing anything.

## 4. Write it lean

- Extend an existing skill whose description fits; a new skill only when it has its own trigger phrases.
- `SKILL.md`: `name` and a description (at most 500 characters) listing the phrases that should trigger it, then only what a model wouldn't do unprompted. Never restate `RULES.md`.
- `references/` only for long material the skill can't work without. Deterministic steps go in scripts: Python 3.9+, standard library only, a `pyproject.toml` (ruff, `mypy --strict`) and unittest tests, matching the repo's other tools and its CI.
- Placeholders (`<app>`, `<host>`, `com.<prefix>.<app>`) for anything of the user's. Nothing you can't trace to a transcript or a verified artifact.

## 5. Prove it

Each kept correction becomes an eval case in the plugin's `evals/<case>/` (copy an existing case's layout): a small synthetic fixture, never the user's data; the kind of prompt that led to the mistake; graders that fail on the mistake. Run it with and without the plugin (`claude plugin eval plugins/<plugin> --case '<case>' --allow-tools Edit Write Bash --runs 1 --no-publish`, plus `--scaffold` when the case has a setup script), after saying how many paid runs it needs and getting a yes. A change that scores no better than without it doesn't go in.

## 6. Hand over

1. Grep the changed files for anything personal seen in the transcripts (IPs, domains, hostnames, emails, team IDs, tokens, the user's name in paths) and replace each with a placeholder.
2. Run the repo's checks and the new scripts' tests.
3. Leave everything unstaged: no `git add`, commit or PR. The user reviews the diff.
4. `python3 -I $T mark <ids…> --upto $START` for the sessions read (or `--all`), so the next run starts from here and anything that arrived meanwhile stays new.
5. Report in one table: each change, the sessions it came from, its eval result, and what was dropped and why.
