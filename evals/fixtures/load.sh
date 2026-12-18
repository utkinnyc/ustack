#!/usr/bin/env bash
# Builds an eval workspace (the current directory) from a fixture, as a git repo.
#   load.sh <fixture> <case dir>
#   <fixture>   a folder next to this script (e.g. notes-app)
# The fixture is committed as one commit dated ten days ago. Then, from the case dir:
#   overlay/    copied on top and committed ("add case files")
#   history.sh  run in the workspace to add later commits (it can use the commit function)
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
fixture="$here/$1"; case_dir="$2"
cp -R "$fixture/." .
git init -q -b main
commit() { git add -A && git -c user.name=Dev -c user.email=dev@example.com commit -q -m "$1"; }
export -f commit
GIT_AUTHOR_DATE="$(date -u -v-10d +%FT%T 2>/dev/null || date -u -d '10 days ago' +%FT%T)" \
GIT_COMMITTER_DATE="$(date -u -v-10d +%FT%T 2>/dev/null || date -u -d '10 days ago' +%FT%T)" \
  commit "Notes app: add and list, plus a web page"
if [[ -d "$case_dir/overlay" ]]; then cp -R "$case_dir/overlay/." . && commit "add case files"; fi
if [[ -f "$case_dir/history.sh" ]]; then bash "$case_dir/history.sh"; fi
