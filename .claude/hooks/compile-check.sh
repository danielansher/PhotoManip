#!/bin/bash
# PostToolUse hook: after Claude edits a source/*.java file, compile the
# whole source/ tree and report failures back as feedback (the tool has
# already run, so this can only inform, not block).
set -u

command -v jq >/dev/null 2>&1 || exit 0

input=$(cat)
file_path=$(jq -r '.tool_input.file_path // empty' <<<"$input")

case "$file_path" in
  */source/*.java) ;;
  *) exit 0 ;;
esac

project_dir="${CLAUDE_PROJECT_DIR:-$(cd "$(dirname "$file_path")/.." && pwd)}"
build_dir=$(mktemp -d)
trap 'rm -rf "$build_dir"' EXIT

errors=$(cd "$project_dir/source" && javac -d "$build_dir" *.java 2>&1 1>/dev/null | grep -v '^Picked up .*JAVA_TOOL_OPTIONS')

if [ -n "$errors" ]; then
  echo "javac reported errors after this edit:" >&2
  echo "$errors" >&2
  exit 2
fi

exit 0
