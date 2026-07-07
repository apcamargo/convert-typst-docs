#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DOCS_DIR="$(dirname "$SCRIPT_DIR")"
CONTENT_DIR="$DOCS_DIR/content"

PREPROC_DIR=$(mktemp -d /tmp/typst-preproc-XXXXXX)
PANDOC_DIR=$(mktemp -d /tmp/typst-pandoc-XXXXXX)
FINAL_DIR=$(mktemp -d /tmp/typst-final-XXXXXX)

trap "rm -rf $PREPROC_DIR $PANDOC_DIR" EXIT

echo "=== Step 0: Dump symbol/emoji data from Typst ==="
SYMBOL_DATA="$SCRIPT_DIR/symbol-data.json"
python3 "$SCRIPT_DIR/dump-symbol-data.py" > /dev/null 2>&1
echo "  $SYMBOL_DATA"

echo ""
echo "=== Step 1: Preprocess .typ files ==="
python3 "$SCRIPT_DIR/preprocess.py" -o "$PREPROC_DIR" "$CONTENT_DIR"

echo ""
echo "=== Step 2: Convert .typ → .md with pandoc ==="
cd "$PREPROC_DIR"
count=0
fail=0
while IFS= read -r -d '' f; do
    rel="${f#$PREPROC_DIR/}"
    out="$PANDOC_DIR/${rel%.typ}.md"
    mkdir -p "$(dirname "$out")"
    if pandoc -f typst -t markdown "$f" -o "$out" 2>/tmp/typst-pandoc-err.txt; then
        ((count++)) || true
    else
        echo "  FAIL: $rel — $(cat /tmp/typst-pandoc-err.txt)"
        ((fail++)) || true
    fi
done < <(find . -name '*.typ' -print0)
echo "  $count OK, $fail FAIL"

echo ""
echo "=== Step 3: Post-process Markdown ==="
python3 "$SCRIPT_DIR/postprocess.py" --data "$SYMBOL_DATA" "$PANDOC_DIR" -o "$FINAL_DIR"

echo ""
echo "=== Done ==="
echo "Output: $FINAL_DIR"
echo ""
echo "Sample files:"
ls "$FINAL_DIR"/*.md "$FINAL_DIR"/*/index.md 2>/dev/null | head -10
