#!/usr/bin/env bash
# Builds the notes-app workspace (see evals/fixtures/load.sh at the repo root).
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec bash "$here/../../../../evals/fixtures/load.sh" notes-app "$here"
