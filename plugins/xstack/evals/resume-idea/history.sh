#!/usr/bin/env bash
# Adds a half-finished idea folder, as an earlier explore session would have left it.
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
mkdir -p docs/explore/delete-command
cp "$here/../../../../evals/fixtures/idea-delete-command/"*.md docs/explore/delete-command/
commit "explore: delete command"
