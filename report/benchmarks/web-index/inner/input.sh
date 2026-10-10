#!/bin/bash
# Fetch the 100MB and 1GB wikipedia samples and their index files. Each is
# skipped when already extracted, so rerunning ./setup is cheap. The full
# (>200 GB) and 10G sets are left out on purpose; see git history for URLs.
set -e
BENCH_TOP=${BENCH_TOP:-$(git rev-parse --show-toplevel)}
RESOURCES_DIR=${RESOURCES_DIR:-$BENCH_TOP/report/resources/web-index}
BASE=https://atlas.cs.brown.edu/data/wikipedia
mkdir -p "$RESOURCES_DIR"

fetch() {  # size: 100m or 1g
    # Created once: the index and the articles are each fetched under a
    # .partial name and renamed when complete, so a present one is finished.
    local size=$1
    if [ -d "$RESOURCES_DIR/articles$size" ] && [ -s "$RESOURCES_DIR/index$size.txt" ]; then
        echo "wikipedia$size already present, skipping"
        return
    fi
    echo "Downloading wikipedia$size"
    "$BENCH_TOP/report/util/fetch_one.sh" "$BASE/index$size.txt" "$RESOURCES_DIR/index$size.txt" --no-check-certificate
    if [ ! -d "$RESOURCES_DIR/articles$size" ]; then
        local partial="$RESOURCES_DIR/articles$size.partial"
        rm -rf "$partial"
        mkdir -p "$partial"
        wget -q --show-progress --progress=bar:force:noscroll --no-check-certificate -O - "$BASE/wikipedia$size.tar.gz" \
            | tar -xzf - -C "$partial"
        # articles$size last: its presence is what marks the size as done.
        find "$partial" -mindepth 1 -maxdepth 1 ! -name "articles$size" -exec mv -t "$RESOURCES_DIR" {} +
        mv "$partial/articles$size" "$RESOURCES_DIR/articles$size"
        rmdir "$partial"
    fi
}

fetch 100m
fetch 1g
