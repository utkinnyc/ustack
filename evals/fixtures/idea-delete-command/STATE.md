---
title: Delete command
status: exploring
repo: .
updated: 2026-12-10
revisit:
next: decide soft delete (trash) or hard delete
---
# Delete command

## Where it stands
We know how notes are stored and that deleting by id fits the CLI. One choice is left
before this can be built.

## Open questions
- Soft delete (move to a trash list, can undo) or hard delete (gone for good)?

## Log
- 2026-12-08 started; read notes.py and server/handler.py
- 2026-12-10 decided to delete by id (D1)
