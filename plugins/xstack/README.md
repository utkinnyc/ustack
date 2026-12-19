# xstack

Explore before you build. xstack is for the part of the work where you are still finding
out: an idea, a tool, or code that already exists. It changes no project code. When an idea
is settled it becomes a brief that [devstack](../devstack/) plans and builds from.

```
 /explore "idea"  →  docs/explore/<idea>/   STATE.md · findings.md · decisions.md
      park it, resume it next week, list what's due
 /explore promote →  brief.md  ──►  devstack:orchestrate → change → PR → deploy
```

## Skills

| Skill | What it does |
|---|---|
| `explore` | The front door. Starts an idea folder, routes to the skill below that fits, resumes a half-finished idea from its folder, lists ideas across projects (and which are due to revisit), and promotes a settled idea to a brief. A script refuses a brief with open questions. |
| `explain` | Teaches a codebase or concept briefly, grounded in the code, with analogies to languages you know; answers "why is it like this?" from commits and PRs. |
| `code-trace` | Follows one real input through the code: numbered calls with `file:line`, a toy value at each step, database touches, failure cases; rendered as an HTML page. |
| `product-manager` | Frames the product (who, why, core jobs, premises), works through topics one at a time with a decision log in the idea folder, writes the product doc. No code. |
| `catch-up` | What was done, in plain words: in this chat, on a branch or repo since a date, in a PR, or on an idea. Grouped changes, one diagram if a flow changed, and what's waiting on you. |

## Idea folders

| Where | When |
|---|---|
| `<repo>/docs/explore/<idea>/` | You're inside a git repo (commit it, or add it to `.gitignore`) |
| `~/ideas/<idea>/` | No repo yet |

`~/ideas/.registry` remembers every folder, so `explore` lists ideas from all projects.
`STATE.md` stays under 100 lines: status (exploring, parked, promoted, dropped), the next step,
an optional revisit date, open questions and a dated log. The script behind it:

```sh
python3 -I skills/explore/scripts/ideas.py list --due
```

## Evals

`evals/` checks that exploring changes no code, a resumed idea doesn't re-ask decided
questions, promote stops on open questions, catch-up explains real changes plainly, and a
plain build request isn't routed to explore. See [docs/improving.md](../../docs/improving.md).

## Install

```
/plugin marketplace add utkinnyc/ustack
/plugin install xstack@ustack
```

Works on its own; install devstack too to build from a brief. The skills `explain`,
`code-trace` and `product-manager` moved here from devstack.
