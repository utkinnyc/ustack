"""Notes: add and list short notes, stored in notes.json."""
import json
import sys
from datetime import datetime
from pathlib import Path

STORE = Path("notes.json")


def load():
    return json.loads(STORE.read_text()) if STORE.exists() else []


def save(notes):
    STORE.write_text(json.dumps(notes, indent=2))


def add(text):
    notes = load()
    note = {"id": len(notes) + 1, "text": text, "created": datetime.now().isoformat(timespec="minutes")}
    save(notes + [note])
    return note


def main(argv):
    if len(argv) >= 2 and argv[0] == "add":
        print(add(" ".join(argv[1:]))["id"])
    elif argv[:1] == ["list"]:
        for n in load():
            print(f'{n["id"]}  {n["created"]}  {n["text"]}')
    else:
        print("usage: notes.py add TEXT | list")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
