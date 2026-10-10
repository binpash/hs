#!/bin/sh
# The inputs of the nlp suites, created once.
#
#   nlp_inputs.sh DIR                  nlp: the books as downloaded
#   nlp_inputs.sh DIR size SIZE        nlp1m, nlp10m, nlp100m
#   nlp_inputs.sh DIR times N          nlp10x, nlp100x, nlp1000x
#
# DIR ends up holding what the benchmarks read: pg/ (120 Gutenberg books),
# genesis and exodus, each inflated as inflate.py's size or times mode would.
# Inflated suites keep the downloads in DIR/orig and build the inflated copies
# next to them, so the downloads are never modified and every step can skip
# whatever already exists: rerunning setup, from this checkout or another one
# sharing the data directory, fetches and writes nothing new.
set -e
util=$(cd "$(dirname "$0")" && pwd)
dir=$1 mode=$2 amount=$3
if [ -z "$dir" ] || { [ -n "$mode" ] && [ -z "$amount" ]; }; then
    echo "usage: nlp_inputs.sh DIR [size SIZE | times N]" >&2
    exit 2
fi
mkdir -p "$dir"
cd "$dir"

if [ -d pg ] && [ -f genesis ] && [ -f exodus ]; then
    echo "nlp inputs already in $dir"
    exit 0
fi

src=.
[ -n "$mode" ] && src=orig
base=https://atlas-group.cs.brown.edu/data/gutenberg
"$util/fetch_one.sh" "$base/books.txt" "$src/book_links.txt"
"$util/fetch_one.sh" "$base/8/0/0/8001/8001.txt" "$src/genesis"
"$util/fetch_one.sh" "$base/3/3/4/2/33420/33420-0.txt" "$src/exodus"
# 120 small files: fetched concurrently instead of one wget at a time.
head -n 120 "$src/book_links.txt" | sed "s|^|$base/|" | "$util/fetch_parallel.sh" "$src/pg"

if [ -n "$mode" ]; then
    python3 "$util/inflate.py" "$mode" orig/genesis "$amount" -o genesis
    python3 "$util/inflate.py" "$mode" orig/exodus "$amount" -o exodus
    python3 "$util/inflate.py" tree orig/pg pg "--$mode" "$amount" --glob '*'
fi
