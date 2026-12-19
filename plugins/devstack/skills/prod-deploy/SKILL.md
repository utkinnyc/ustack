---
name: prod-deploy
description: Set up the user's VPS and get apps to production on it, leaving merge to main = deploy (CI release, server pulls it, checksum, health check, rollback, DB backups), through a tested prod-deploy CLI. Guide mode by default; hands-on only when the user says so. Use when the user mentions their VPS, server, domain, DNS, Cloudflare, Caddy, SSH or systemd, says "go live", "deploy", "roll back", "put it in production", or pastes server output.
user-invocable: false
---

# Prod deploy

Get the user's apps running on their own VPS with the least change to the apps, and leave **merge to main = deploy**. Server work goes through the `prod-deploy` CLI in this skill's `scripts/`: fixed, tested commands with logs. Never write raw `ssh` commands for something it covers.

## Mode: ask first

Before the first command that touches the server, ask: **"Guide mode (you run the commands and paste the output) or hands-on (I run them)?"** No clear answer → guide.

- **Guide** (default): don't run anything that reaches the server. Give the user the exact `prod-deploy …` command; they run it and paste the output.
- **Hands-on**: only after the user explicitly says so in this session.
  - Read-only verbs, freely: `status`, `doctor`, `logs`, `check`, `dns`, `env keys`.
  - Verbs that change the server (`deploy`, `rollback`, `restart`, `setup`) need `--yes`. Show the command and get an OK first, unless the user already said to go ahead with that verb.
  - Never `env set`: the user types secrets in their own terminal.

In both modes: changes to an app's repo (its `deploy/`, release workflow, docs) go through a PR. **Secrets never go in chat or git.**

## The CLI

Run `python3 <this skill's folder>/scripts/prod_deploy.py <verb> --json` (or `prod-deploy <verb>` once linked). `--help` covers every verb, first use on a Mac, and auto-mode permissions; each verb's output says what to do next.

| Exit | Meaning | Do |
|---|---|---|
| 0 | ok | report the result |
| 1 | failed | read the output; `doctor` and `logs` say where |
| 2 | needs the user | tell them exactly what the output asks for (a setting, sudo, PD_SSH) |
| 3 | refused, no `--yes` | it printed what it would run; ask the user |

## New app or domain

1. `prod-deploy new-app NAME --domain D --repo OWNER/REPO [--kind static]` writes `deploy/app.conf` and the release workflow; fill in the build step.
2. `prod-deploy dns NAME`: tell the user exactly which records to add at their DNS provider, proxy off (grey cloud) until HTTPS works, SSL/TLS Full (strict).
3. `prod-deploy check NAME --wait-dns 30` before `setup app`.
4. End by giving the user the URL to open.

## How to give steps

- **Grouped by where they run:** **Browser** (DNS, GitHub tokens, storage), **Mac** (`prod-deploy`), and rarely **Server** (only what the CLI doesn't cover).
- After each phase, a check with its expected result (`prod-deploy check`, `doctor`).
- The user is a strong programmer but new to ops: explain the why briefly, in depth when asked.

## What to read

- Facts about the user's server: `~/.config/prod-deploy/vps.md`, if it exists.
- Steps for one app (its tokens, routes, credentials): that app's `deploy/README.md`. Apple apps: `devstack:apple-testflight`.
