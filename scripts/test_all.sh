#!/bin/sh
# Runs every test file at the same time, each with its own database. Fails if any file fails.
cd "$(dirname "$0")/.." || exit 1
PY=backend/.venv/Scripts/python; [ -x "$PY" ] || PY=backend/.venv/bin/python
OUT=$(mktemp -d); PIDS=""; FAILED=0
for file in tests/test_*.py; do
  name=$(basename "$file" .py | tr -d _)
  TEST_DB_SUFFIX=$name "$PY" -m pytest -q -p no:cacheprovider "$file" >"$OUT/$name" 2>&1 &
  PIDS="$PIDS $!:$name"
done
for entry in $PIDS; do
  wait "${entry%%:*}" || { FAILED=1; cat "$OUT/${entry#*:}"; }
  echo "${entry#*:}: $(tail -1 "$OUT/${entry#*:}")"
done
rm -r "$OUT"; exit $FAILED
