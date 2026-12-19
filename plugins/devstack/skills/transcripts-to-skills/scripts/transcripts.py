#!/usr/bin/env python3
"""Read Claude Code and Codex transcripts so they can be mined for skills and eval cases.

Subcommands:
  list   [--since ISO] [--new]         sessions with dates, size, user-message count, first message
  users  SESSION... [--since ISO|ledger] [--width N]
                                       only what the human typed (no tool results, commands,
                                       agent reports)
  dump   SESSION [--since ISO] [--until ISO] [--max N]
                                       user + assistant text and one line per tool call, as Markdown
  corrections [--since ISO|ledger]     messages that look like corrections ("don't…", "I said…",
                                       "too verbose"), as TSV: time, session, project, message, and
                                       what the assistant said just before
  mark   SESSION... | --all [--upto ISO]
                                       record sessions as processed up to their last message, or
                                       their last one at or before --upto (when the run started)
  t3     [--since ISO]                 T3Code threads (read-only), if ~/.t3/userdata/statev2.sqlite
                                       exists

Sessions come from ~/.claude/projects/*/*.jsonl and ~/.codex/sessions/**/*.jsonl (Claude
sidechains and Codex subagent threads are skipped). SESSION is a session id or any unique prefix
of one. The ledger, ~/.claude/transcript-skills-ledger.json, maps session id -> last processed
timestamp, so `list --new` and `--since ledger` show only what is new since the last run.
Read-only except `mark`, which writes the ledger. Python 3.9+, standard library only.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import sys
import tempfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any, NamedTuple

ISO_TIME = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d")
CODEX_ID = re.compile(r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\.jsonl$")
CORRECTION = re.compile(
    r"\bno,|\b(don'?t|do not|stop|no no|why (did|are|is|were) you|i said|i asked|i told|again|"
    r"you should(n'?t)? have|too (verbose|long|much)|verbose|not what i|wrong|instead|revert|undo|"
    r"remove (it|this|that)|what the|wtf|dude)\b",
    re.I,
)
# Messages in the user's role that are really harness or agent output.
NOISE = (
    "This session is being continued",
    "Background task completed",
    "Background command",
    "[Request interrupted",
    "Caveat:",
)
AGENT_REPORT = re.compile(
    r"^(I've |I built|I picked up|## Workstream|All \d+ |`[^`]+` is built|The `)"
)


class Session(NamedTuple):
    sid: str
    project: str
    path: Path
    codex: bool


# Paths follow $HOME, so tests can point them at a fixture.
def home() -> Path:
    return Path.home()


def projects_dir() -> Path:
    return home() / ".claude" / "projects"


def codex_dir() -> Path:
    return home() / ".codex" / "sessions"


def ledger_path() -> Path:
    return home() / ".claude" / "transcript-skills-ledger.json"


def t3_db() -> Path:
    return home() / ".t3" / "userdata" / "statev2.sqlite"


# --- reading -------------------------------------------------------------------------------


def records(path: Path) -> Iterator[dict[str, Any]]:
    with path.open(errors="replace") as fh:
        for line in fh:
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if isinstance(rec, dict):
                yield rec


def stamp(rec: dict[str, Any]) -> str:
    """The record's ISO timestamp, or "" when it has none (such records are never new)."""
    ts = rec.get("timestamp")
    return ts if isinstance(ts, str) and ISO_TIME.match(ts) else ""


def codex_meta(path: Path) -> dict[str, Any]:
    first = next(records(path), {})
    payload = first.get("payload")
    return payload if first.get("type") == "session_meta" and isinstance(payload, dict) else {}


def sessions() -> list[Session]:
    # Hidden files (editor or tool backups) are not sessions.
    out = [
        Session(f.stem, f.parent.name, f, codex=False)
        for f in sorted(projects_dir().glob("*/*.jsonl"))
        if not f.name.startswith(".")
    ]
    home_str = str(home())
    for f in sorted(codex_dir().rglob("*.jsonl")):
        if f.name.startswith("."):
            continue
        m, meta = CODEX_ID.search(f.name), codex_meta(f)
        source = meta.get("source")
        subagent = isinstance(source, dict) and "subagent" in source
        if m and meta.get("thread_source", "user") == "user" and not subagent:
            cwd = str(meta.get("cwd") or "?").replace(home_str, "~")
            out.append(Session(m[1], f"codex:{cwd}", f, codex=True))
    return out


def find(prefix: str) -> Session:
    hits = [s for s in sessions() if s.sid.startswith(prefix)]
    if len(hits) != 1:
        sys.exit(f"session prefix {prefix!r} matched {len(hits)} sessions")
    return hits[0]


def text_of(content: Any) -> str:
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    return "\n".join(
        str(x.get("text", "")) for x in content if isinstance(x, dict) and x.get("type") == "text"
    )


def codex_text(payload: dict[str, Any]) -> str:
    parts = payload.get("content")
    if not isinstance(parts, list):
        return ""
    return " ".join(str(x.get("text", "")) for x in parts if isinstance(x, dict)).strip()


def is_tool_result(content: Any) -> bool:
    return isinstance(content, list) and any(
        isinstance(x, dict) and x.get("type") == "tool_result" for x in content
    )


def turns(s: Session) -> Iterator[tuple[str, str, str]]:
    """(timestamp, role, text) for each user or assistant text message, in either format."""
    for m in records(s.path):
        ts = stamp(m)
        if s.codex:
            p = m.get("payload")
            if (
                m.get("type") == "response_item"
                and isinstance(p, dict)
                and p.get("type") == "message"
                and p.get("role") in ("user", "assistant")
            ):
                yield ts, str(p["role"]), codex_text(p)
            continue
        if m.get("type") not in ("user", "assistant") or m.get("isMeta") or m.get("isSidechain"):
            continue
        message = m.get("message")
        c = message.get("content", "") if isinstance(message, dict) else ""
        if m["type"] == "user" and is_tool_result(c):
            continue
        yield ts, str(m["type"]), text_of(c).strip()


def is_human(text: str) -> bool:
    return (
        bool(text)
        and not text.startswith(("<", "# AGENTS.md"))
        and not any(n in text[:200] for n in NOISE)
        and not AGENT_REPORT.match(text)
    )


def human_messages(s: Session, since: str = "") -> Iterator[tuple[str, str]]:
    for ts, role, text in turns(s):
        if role == "user" and ts > since and is_human(text):
            yield ts, text


def load_ledger() -> dict[str, str]:
    try:
        data = json.loads(ledger_path().read_text())
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(k): v for k, v in data.items() if isinstance(v, str) and ISO_TIME.match(v)}


def since_for(s: Session, since: str | None, ledger: dict[str, str]) -> str:
    return ledger.get(s.sid, "") if since == "ledger" else (since or "")


def short_ids(sids: list[str]) -> dict[str, str]:
    """8 characters of each id, more where two ids share their first 8."""
    out = {}
    for sid in sids:
        n = 8
        while n < len(sid) and any(o != sid and o.startswith(sid[:n]) for o in sids):
            n += 1
        out[sid] = sid[:n]
    return out


def one_line(text: str, width: int, sep: str = " ") -> str:
    return text[:width].replace("\n", sep)


# --- subcommands ---------------------------------------------------------------------------


def cmd_list(a: argparse.Namespace) -> None:
    ledger = load_ledger()
    rows = []
    found = sessions()
    short = short_ids([s.sid for s in found])
    for s in found:
        msgs = list(human_messages(s, a.since or ""))
        if a.new:
            msgs = [m for m in msgs if m[0] > ledger.get(s.sid, "")]
        if msgs:
            rows.append((msgs[0][0], s, msgs))
    flat_home = str(home()).replace("/", "-")
    for first, s, msgs in sorted(rows, key=lambda r: (r[0], r[1].sid)):
        size = s.path.stat().st_size / 1e6
        project = s.project.replace(flat_home, "~")
        span = f"{first[:10]}..{msgs[-1][0][:10]}"
        print(f"{short[s.sid]:8}  {span}  {size:6.1f}MB  {len(msgs):4d} msgs  {project}")
        print(f"          > {one_line(msgs[0][1], 150)}")


def cmd_users(a: argparse.Namespace) -> None:
    ledger = load_ledger()
    short = short_ids([x.sid for x in sessions()])
    for prefix in a.session:
        s = find(prefix)
        print(f"== {short[s.sid]}")
        for ts, text in human_messages(s, since_for(s, a.since, ledger)):
            print(f"  {ts[:16]} | {one_line(text, a.width, ' / ')}")


def in_window(ts: str, a: argparse.Namespace) -> bool:
    return not ((a.since and ts < a.since) or (a.until and ts > a.until))


def dump_codex(s: Session, a: argparse.Namespace) -> None:
    for m in records(s.path):
        ts, p = stamp(m), m.get("payload")
        if m.get("type") != "response_item" or not isinstance(p, dict) or not in_window(ts, a):
            continue
        if p.get("type") == "message" and p.get("role") in ("user", "assistant"):
            text = codex_text(p)
            if text and not text.startswith("<"):
                print(f"\n### {p['role']} {ts[:16]}\n{text[: a.max]}")
        elif p.get("type") in ("function_call", "custom_tool_call"):
            print(f"  [{p.get('name')}] {str(p.get('arguments') or p.get('input') or '')[:200]}")


def dump_claude(s: Session, a: argparse.Namespace) -> None:
    for m in records(s.path):
        ts = stamp(m)
        if (
            m.get("type") not in ("user", "assistant")
            or m.get("isMeta")
            or m.get("isSidechain")
            or not in_window(ts, a)
        ):
            continue
        message = m.get("message")
        c = message.get("content", "") if isinstance(message, dict) else ""
        items = [{"type": "text", "text": c}] if isinstance(c, str) else c
        for it in items if isinstance(items, list) else []:
            if not isinstance(it, dict):
                continue
            text = str(it.get("text", ""))
            if it.get("type") == "text" and text.strip() and not text.lstrip().startswith("<"):
                print(f"\n### {m['type']} {ts[:16]}\n{text[: a.max]}")
            elif it.get("type") == "tool_use":
                i = it.get("input")
                i = i if isinstance(i, dict) else {}
                what = i.get("command") or i.get("file_path") or i.get("description") or ""
                print(f"  [{it.get('name')}] {str(what)[:200]}")


def cmd_dump(a: argparse.Namespace) -> None:
    s = find(a.session)
    (dump_codex if s.codex else dump_claude)(s, a)


def cmd_corrections(a: argparse.Namespace) -> None:
    ledger = load_ledger()

    def flat(text: str, width: int) -> str:
        return text.replace("\t", " ").replace("\n", " / ")[:width]

    print("time\tsession\tproject\tmessage\tassistant_before")
    found = sessions()
    short = short_ids([s.sid for s in found])
    for s in found:
        since = since_for(s, a.since, ledger)
        before = ""
        for ts, role, text in turns(s):
            if role == "assistant":
                before = text or before
            elif ts > since and is_human(text) and CORRECTION.search(text):
                row = (ts[:16], short[s.sid], s.project, flat(text, 400), flat(before, 300))
                print("\t".join(row))


def cmd_mark(a: argparse.Namespace) -> None:
    if not a.all and not a.session:
        sys.exit("mark: give session ids, or --all")
    if a.upto and not ISO_TIME.match(a.upto):
        sys.exit(f"--upto {a.upto!r} is not an ISO time")
    ledger = load_ledger()
    targets = sessions() if a.all else [find(p) for p in a.session]
    marked = 0
    for s in targets:
        # Only what was there when the run started: later messages stay new for the next run.
        last = max(
            (ts for ts in map(stamp, records(s.path)) if ts and (not a.upto or ts <= a.upto)),
            default="",
        )
        if last > ledger.get(s.sid, ""):
            ledger[s.sid] = last
            marked += 1
    path = ledger_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    # Write then rename: an interrupted run never leaves a half-written ledger.
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".ledger-")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(ledger, f, indent=1, sort_keys=True)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    print(f"marked {marked} session(s) in {path}")


T3_THREADS = """
select t.thread_id, t.title, min(m.created_at), max(m.created_at), count(*)
from orchestration_v2_projection_threads t
join orchestration_v2_projection_messages m on m.thread_id = t.thread_id and m.role = 'user'
where m.created_at > ? group by t.thread_id order by 3
"""


def cmd_t3(a: argparse.Namespace) -> None:
    db_path = t3_db()
    if not db_path.exists():
        sys.exit("no T3Code database found")
    db = sqlite3.connect(f"{db_path.as_uri()}?mode=ro", uri=True)
    try:
        for tid, title, first, last, n in db.execute(T3_THREADS, (a.since or "",)):
            print(f"{tid[:20]:20}  {first[:10]}..{last[:10]}  {n:4d} msgs  {str(title)[:70]}")
    finally:
        db.close()
    print(
        "\nT3Code threads that run Claude are also Claude Code sessions; "
        "read those with `users`/`dump`."
    )


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="transcripts.py",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        allow_abbrev=False,
    )
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("list", allow_abbrev=False)
    s.add_argument("--since")
    s.add_argument("--new", action="store_true")
    s.set_defaults(f=cmd_list)
    s = sub.add_parser("users", allow_abbrev=False)
    s.add_argument("session", nargs="+")
    s.add_argument("--since", help="ISO time or 'ledger'")
    s.add_argument("--width", type=int, default=300)
    s.set_defaults(f=cmd_users)
    s = sub.add_parser("dump", allow_abbrev=False)
    s.add_argument("session")
    s.add_argument("--since")
    s.add_argument("--until")
    s.add_argument("--max", type=int, default=2500)
    s.set_defaults(f=cmd_dump)
    s = sub.add_parser("corrections", allow_abbrev=False)
    s.add_argument("--since", help="ISO time or 'ledger'")
    s.set_defaults(f=cmd_corrections)
    s = sub.add_parser("mark", allow_abbrev=False)
    s.add_argument("session", nargs="*")
    s.add_argument("--all", action="store_true")
    s.add_argument("--upto", help="ISO time: mark only messages at or before it")
    s.set_defaults(f=cmd_mark)
    s = sub.add_parser("t3", allow_abbrev=False)
    s.add_argument("--since")
    s.set_defaults(f=cmd_t3)
    return p


def main(argv: list[str] | None = None) -> None:
    a = parser().parse_args(argv)
    a.f(a)


if __name__ == "__main__":
    try:
        main()
    except BrokenPipeError:  # e.g. piped into head
        sys.stderr.close()
