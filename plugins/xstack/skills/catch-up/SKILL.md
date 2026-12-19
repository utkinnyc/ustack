---
name: catch-up
description: Catch the user up on what was done, in plain words: since their last message in this chat, on a branch or repo since a date, in a PR, or on an idea. What changed, why it matters to them, one small diagram when a flow changed, and every item waiting on them. Read-only. Use for "catch me up", "what did you do", "what changed", "I don't understand what happened", "where are we", or after long or unattended work.
user-invocable: false
---

# Catch-up

The user often returns to work they didn't watch, or watched without following. Give them back the picture in under a minute of reading. Change nothing.

## 1. Pick the window

| The user asks about… | Read |
|---|---|
| this chat ("what did you do") | your own actions since their last message |
| a repo or branch | `git log --since=<date> --stat` (default: last 7 days), `git diff <base>...HEAD --stat`, open PRs (`gh pr list`) |
| a PR | `gh pr view <n>` and its diff |
| an idea | its folder via `xstack:explore` (`STATE.md`, `decisions.md`, newest `findings.md`) |

Read the actual diff and files before describing them. Never summarise from commit titles alone.

## 2. Reply in this shape

```markdown
**In one line:** <what is different now, in the user's terms>

| What changed | Why it matters to you | Where |
|---|---|---|
| <plain words, no jargon> | <the effect: what now works, breaks or costs> | `path:line` or PR link |

<one small diagram only if a flow or structure changed: before → after>

**Waiting on you**
1. <decision or action> — what you need to know to decide: <one line> — my pick: <default>

**Not done / unverified:** <anything claimed but not checked, or "nothing">
```

## Rules

- **Group, don't list.** 89 changed files become 3 to 6 rows by purpose ("the login flow", "tests for it", "generated files: ignore"). Say how many files each row covers.
- **Plain words.** Explain any term the user would have to look up, in passing. If they say they don't understand, re-explain with a toy example, not more detail.
- **Honest status.** Separate what was verified (ran, saw output) from what was only written. Name failing checks.
- **Short.** Under 25 lines before the questions. Every item waiting on the user must be answerable from the reply alone.
