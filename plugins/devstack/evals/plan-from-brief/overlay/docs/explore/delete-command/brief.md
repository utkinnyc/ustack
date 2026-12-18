# Delete command

**Goal:** let the user delete a note by its id from the command line.
**Done when:** `python -m pytest -k delete` passes and `python notes.py delete 1` removes note 1.
**Non-goals:** undo, deleting several notes at once, any change to the web page in server/.

## Decisions
- D1 Delete by note id, not by text — ids are already printed by `list`.
- D2 Hard delete; no trash folder — it's a personal tool.

## What we learned
- `notes.py` keeps everything in one JSON list; ids are list positions + 1 at creation (see findings.md).

## Open questions
none
