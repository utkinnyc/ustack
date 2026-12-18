#!/usr/bin/env bash
# Two recent changes the user didn't watch: a search command and a fix in the web page.
set -euo pipefail
python3 - <<'PY'
from pathlib import Path
p = Path("notes.py")
s = p.read_text()
s = s.replace('''    elif argv[:1] == ["list"]:''', '''    elif len(argv) >= 2 and argv[0] == "search":
        for n in load():
            if argv[1].lower() in n["text"].lower():
                print(f'{n["id"]}  {n["text"]}')
    elif argv[:1] == ["list"]:''')
s = s.replace("usage: notes.py add TEXT | list", "usage: notes.py add TEXT | list | search WORD")
p.write_text(s)
h = Path("server/handler.py")
h.write_text(h.read_text().replace("all_notes[1:]", "all_notes"))
PY
git add notes.py && git -c user.name=Dev -c user.email=dev@example.com commit -q -m "feat: search notes by word"
git add server/handler.py && git -c user.name=Dev -c user.email=dev@example.com commit -q -m "fix: web page skipped the first note"
