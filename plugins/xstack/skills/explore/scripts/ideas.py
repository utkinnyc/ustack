#!/usr/bin/env python3
"""Idea folders for xstack: create, list, update and check them. Standard library only.

An idea folder holds STATE.md (a short digest with a frontmatter header), findings.md,
decisions.md and, once promoted, brief.md. It lives in <repo>/docs/explore/<slug>/ inside
a git repo, or in ~/ideas/<slug>/ otherwise. Every folder is recorded in ~/ideas/.registry
so `list` shows ideas from every project.

  root                         print where a new idea would go from the current directory
  new SLUG [--title T] [--global]
                               create the folder and register it; prints its path
  list [--due] [--all]         table of ideas (open ones; --all adds promoted and dropped;
                               --due only those whose revisit date has passed)
  show SLUG                    print the folder path and STATE.md
  set SLUG KEY=VALUE...        update header fields (status, next, revisit, title); stamps updated
  check-brief SLUG             exit 1 unless brief.md has a goal, a done-when check,
                               non-goals, and no open questions
"""
import argparse
import datetime
import os
import re
import sys
from pathlib import Path

IDEAS_HOME = Path(os.path.expanduser("~")) / "ideas"
REGISTRY = IDEAS_HOME / ".registry"
STATUSES = ("exploring", "parked", "promoted", "dropped")
FIELDS = ("title", "status", "repo", "updated", "revisit", "next")
MAX_STATE_LINES = 100
SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{0,59}$")
HEADER = re.compile(r"\A---\n(.*?)\n---\n", re.S)

STATE_TEMPLATE = """---
title: {title}
status: exploring
repo: {repo}
updated: {today}
revisit:
next: frame the idea and list what to find out first
---
# {title}

## Where it stands
Just started.

## Open questions
- (none yet)

## Log
- {today} started
"""

FINDINGS_TEMPLATE = "# Findings: {title}\n\nWhat we learned, newest first. Cite `path:line`, links or commands.\n"
DECISIONS_TEMPLATE = (
    "# Decisions: {title}\n\n| # | Decision | Why | Date |\n|---|---|---|---|\n"
)


def today():
    return datetime.date.today().isoformat()


def git_root(cwd="."):
    """The nearest folder above cwd holding .git (a folder, or a file in a worktree). No git needed."""
    here = Path(cwd).resolve()
    for d in (here, *here.parents):
        if (d / ".git").exists():
            return d
    return None


def ideas_root(global_=False):
    repo = None if global_ else git_root()
    return (repo / "docs" / "explore", repo) if repo else (IDEAS_HOME, None)


def registered():
    paths = []
    if REGISTRY.exists():
        paths = [Path(p) for p in REGISTRY.read_text().split("\n") if p.strip()]
    root, _ = ideas_root()
    if root.exists():  # ideas committed in this repo count even if this machine never created them
        paths += [p.parent for p in root.glob("*/STATE.md")]
    seen, out = set(), []
    for p in paths:
        key = str(p.resolve())
        if key not in seen and (p / "STATE.md").exists():
            seen.add(key)
            out.append(p)
    return out


def register(path):
    IDEAS_HOME.mkdir(parents=True, exist_ok=True)
    known = REGISTRY.read_text().split("\n") if REGISTRY.exists() else []
    if str(path) not in known:
        with REGISTRY.open("a") as f:
            f.write(f"{path}\n")


def read_header(state):
    m = HEADER.match(state.read_text())
    if not m:
        return {}
    out = {}
    for line in m.group(1).split("\n"):
        key, _, value = line.partition(":")
        out[key.strip()] = value.strip()
    return out


def find(slug):
    hits = [p for p in registered() if p.name == slug]
    if not hits:
        sys.exit(f"no idea named {slug!r}; run `list --all`")
    if len(hits) > 1:
        root, _ = ideas_root()
        local = [p for p in hits if str(p.resolve()).startswith(str(root.resolve()))]
        if len(local) == 1:
            return local[0]
        sys.exit(f"{slug!r} matches several folders: " + ", ".join(map(str, hits)))
    return hits[0]


def cmd_root(args):
    root, _ = ideas_root(args.global_)
    print(root)


def cmd_new(args):
    if not SLUG.match(args.slug):
        sys.exit("slug must be lowercase letters, digits and hyphens, e.g. sourdough-tracker")
    root, repo = ideas_root(args.global_)
    path = root / args.slug
    if path.exists():
        sys.exit(f"{path} already exists; use `show {args.slug}`")
    path.mkdir(parents=True)
    title = args.title or args.slug.replace("-", " ").capitalize()
    values = {"title": title, "repo": repo or "none", "today": today()}
    (path / "STATE.md").write_text(STATE_TEMPLATE.format(**values))
    (path / "findings.md").write_text(FINDINGS_TEMPLATE.format(**values))
    (path / "decisions.md").write_text(DECISIONS_TEMPLATE.format(**values))
    register(path.resolve())
    print(path)
    if not repo and not args.global_:
        print("(not inside a git repo, so it went to ~/ideas; run from the project folder to keep it with the code)", file=sys.stderr)


def cmd_list(args):
    rows = []
    for p in registered():
        h = read_header(p / "STATE.md")
        status = h.get("status", "?")
        if not args.all and status in ("promoted", "dropped"):
            continue
        revisit = h.get("revisit", "")
        if args.due and not (revisit and revisit <= today()):
            continue
        lines = len((p / "STATE.md").read_text().split("\n"))
        flag = " (STATE.md too long)" if lines > MAX_STATE_LINES else ""
        rows.append((h.get("updated", ""), p.name, status, revisit or "-", h.get("next", "") + flag, str(p)))
    if not rows:
        print("no ideas" + (" due" if args.due else ""))
        return
    rows.sort(reverse=True)
    print("| Idea | Status | Updated | Revisit | Next | Folder |\n|---|---|---|---|---|---|")
    for updated, name, status, revisit, nxt, path in rows:
        print(f"| {name} | {status} | {updated} | {revisit} | {nxt} | {path} |")


def cmd_show(args):
    p = find(args.slug)
    print(p)
    print((p / "STATE.md").read_text())


def cmd_set(args):
    p = find(args.slug)
    state = p / "STATE.md"
    text = state.read_text()
    m = HEADER.match(text)
    if not m:
        sys.exit(f"{state} has no --- header")
    header = read_header(state)
    for pair in args.pairs:
        key, sep, value = pair.partition("=")
        if not sep or key not in FIELDS:
            sys.exit(f"expected KEY=VALUE with KEY in {', '.join(FIELDS)}")
        if key == "status" and value not in STATUSES:
            sys.exit(f"status must be one of {', '.join(STATUSES)}")
        if key == "revisit" and value and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            sys.exit("revisit must be YYYY-MM-DD or empty")
        header[key] = value
    header["updated"] = today()
    lines = [f"{k}: {header.get(k, '')}".rstrip() for k in FIELDS]
    lines += [f"{k}: {v}" for k, v in header.items() if k not in FIELDS]
    state.write_text("---\n" + "\n".join(lines) + "\n---\n" + text[m.end():])
    print(f"updated {state}")


def section(text, heading):
    m = re.search(rf"^## {heading}\s*\n(.*?)(?=^## |\Z)", text, re.S | re.M | re.I)
    return m.group(1).strip() if m else None


def field(text, name):
    m = re.search(rf"^\*\*{name}:\*\*(.*)$", text, re.M | re.I)
    return m.group(1).strip() if m else None


def cmd_check_brief(args):
    brief = find(args.slug) / "brief.md"
    if not brief.exists():
        sys.exit(f"{brief} does not exist; write it first")
    text = brief.read_text()
    problems = []
    for name in ("Goal", "Done when", "Non-goals"):
        value = field(text, name)
        if not value or value.startswith("<"):
            problems.append(f"**{name}:** is missing or still a placeholder")
    questions = section(text, "Open questions")
    if questions is None:
        problems.append("## Open questions section is missing (write 'none' when there are none)")
    elif questions.lower().strip(" .") != "none":
        problems.append("open questions remain; settle them with the user or move them to Non-goals")
    if problems:
        print("\n".join(f"- {p}" for p in problems))
        sys.exit(1)
    print(f"ok: {brief} is ready for devstack:orchestrate")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("root")
    p.add_argument("--global", dest="global_", action="store_true")
    p.set_defaults(fn=cmd_root)
    p = sub.add_parser("new")
    p.add_argument("slug")
    p.add_argument("--title")
    p.add_argument("--global", dest="global_", action="store_true")
    p.set_defaults(fn=cmd_new)
    p = sub.add_parser("list")
    p.add_argument("--due", action="store_true")
    p.add_argument("--all", action="store_true")
    p.set_defaults(fn=cmd_list)
    p = sub.add_parser("show")
    p.add_argument("slug")
    p.set_defaults(fn=cmd_show)
    p = sub.add_parser("set")
    p.add_argument("slug")
    p.add_argument("pairs", nargs="+")
    p.set_defaults(fn=cmd_set)
    p = sub.add_parser("check-brief")
    p.add_argument("slug")
    p.set_defaults(fn=cmd_check_brief)
    args = ap.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
