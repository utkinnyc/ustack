# Findings: Delete command

- Notes live in one JSON list in `notes.json`; `add` gives each note `id = len(notes) + 1` (`notes.py:19`). Deleting a note and then adding one can reuse an id.
- `list` already prints ids, so users can see what to delete (`notes.py:27`).
- The web page in `server/handler.py` only reads notes; it needs no change for delete.
