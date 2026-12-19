---
name: explore
description: The front door for exploring: an idea, a technology, or code that already exists. Keeps each exploration in an idea folder (STATE.md, findings, decisions) so half-finished ideas can be listed and resumed, routes to the right xstack skill, and promotes a settled idea into a brief for devstack:orchestrate. Changes no project code. Use for /explore, "I want to explore…", "is this feasible", "what ideas do I have going", "resume <idea>", "where was I on…", or "promote/ready to build <idea>".
---

# Explore

Exploring is for understanding, not building. In this skill and everything it routes to:

- **Change no project files.** Write only inside the idea folder. Building starts in devstack, after `promote`.
- **A question gets an answer, not an edit,** even when the fix looks obvious. Offer to promote instead.
- **Show, briefly.** Tables, one diagram where a flow is easier to see than read, plain words.

The idea folder script is `scripts/ideas.py`. Run it with `python3 -I` **from the project folder** (it finds the repo from the current directory; never `cd` into the skill folder):

```sh
I=<this skill>/scripts/ideas.py
python3 -I $I list [--due] [--all]    # ideas from every project; --due: revisit date passed
python3 -I $I new <slug> [--title T] [--global]
python3 -I $I show <slug>
python3 -I $I set <slug> status=parked next="…" revisit=YYYY-MM-DD
python3 -I $I check-brief <slug>
```

A folder lives in `<repo>/docs/explore/<slug>/` inside a git repo, else in `~/ideas/<slug>/` (`--global` forces that). It holds:

| File | What goes in | Who writes it |
|---|---|---|
| `STATE.md` | Header (status, next step, revisit date) + where it stands, open questions, a dated log. **Under 100 lines**: a digest, not an archive | every session, last |
| `findings.md` | What we learned, newest first, each with its source (`path:line`, link, command output) | as you learn |
| `decisions.md` | Numbered decisions with the reason and date | when the user decides |
| `brief.md` | The hand-off to devstack | `promote` only |

## 1. Route the request (first match wins)

| The user… | Do |
|---|---|
| asks what ideas they have, or what's due | `list` (add `--due`), show the table, ask which to open |
| names an existing idea ("resume…", "where was I") | **Resume** (section 3) |
| says promote / ready to build / "let's implement" | **Promote** (section 4) |
| wants to understand existing code or a concept | `xstack:explain` |
| wants to follow one input through the code | `xstack:code-trace` |
| asks what changed or what was done | `xstack:catch-up` |
| brings a product idea (who, why, scope, MVP) | **Start** (section 2), then `xstack:product-manager` |
| brings a technical question ("is X feasible", "how would we…", compare tools) | **Start**, then research (section 2) |

A quick factual question needs no folder: answer it, then offer one line: "Save this as an idea?".

## 2. Start

1. Pick a short slug and run `new`. One line to the user: the folder path.
2. Restate the goal in one line and list what you need to find out (3 to 5 items) into `STATE.md`'s open questions.
3. Find what exists before inventing: the repo itself, then libraries, tools and prior art (search the web or GitHub when the question is about the outside world). Settle what a quick experiment can settle by running it in a scratch directory, not the project.
4. Record each finding with its source in `findings.md`. Present them as a short table or diagram, your recommendation, and 1 to 4 numbered questions with your default for each.
5. Record what the user decides in `decisions.md`.

## 3. Resume

Read `STATE.md`, then `decisions.md`, then the newest findings. Treat them as true: don't redo settled work or re-ask decided questions. Reply with where it stands (3 lines), the next step, and the open questions. Then continue from the next step.

## 4. Promote

1. Write `brief.md` from the decisions and findings:

```markdown
# <title>

**Goal:** <what to build, in the user's words>
**Done when:** <the check: a command, test or observable result>
**Non-goals:** <what this deliberately won't do, including deferred items>

## Decisions
- D1 <decision> — <why>

## What we learned
- <finding that shapes the build> (see findings.md)

## Open questions
none
```

2. Run `check-brief <slug>`. If it fails, ask the user the missing questions (numbered, with defaults) instead of guessing. Do not promote with open questions.
3. When it passes: `set <slug> status=promoted next="devstack:orchestrate"`, then tell the user to run `devstack:orchestrate` with the brief path. Don't start planning or building in this skill.

## 5. Before you stop (every session)

Update `STATE.md`: where it stands, the open questions, one dated log line, and the header via `set` (`next=`, and `status=parked revisit=YYYY-MM-DD` when the user sets it aside; ask for a revisit date or a trigger like "when the API ships"). Keep it under 100 lines by moving detail to `findings.md`.
