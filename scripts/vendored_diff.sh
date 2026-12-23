#!/usr/bin/env bash
# Differences between LexiCare's original modules and the copy in src/cmdoc/lexicare (read-only on LexiCare).
# Expected: only the edits listed in src/cmdoc/lexicare/VENDORED.md.
set -uo pipefail
D="$(cd "$(dirname "$0")/.." && pwd)"
L="${LEXICARE_BACKEND:-$HOME/Documents/Projects/LexiCare_new/backend}"
for f in "$D"/src/cmdoc/lexicare/*.py; do
  b="$(basename "$f")"; [ "$b" = "__init__.py" ] && continue
  out="$(diff -u "$L/core/$b" "$f")" && echo "identical  $b" || { echo "EDITED     $b"; echo "$out" | sed -n '3,$p' | grep '^[-+]' ; }
done
for f in imaging_references.json finding_classifier.npz; do
  cmp -s "$L/core/data/$f" "$D/src/cmdoc/lexicare/data/$f" && echo "identical  data/$f" || echo "DIFFERENT  data/$f"
done
cmp -s "$L/data/loinc_neuromed_subset.json" "$D/src/cmdoc/data/loinc_neuromed_subset.json" \
  && echo "identical  data/loinc_neuromed_subset.json" || echo "DIFFERENT  data/loinc_neuromed_subset.json"
