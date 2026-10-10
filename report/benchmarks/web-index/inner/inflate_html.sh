#!/bin/bash
# Build articles100m1m (every article of articles100m inflated to 1 MB), the
# input of web-index-100m1m.
# (A 500K variant used to be built too; no benchmark size reads it.)
set -e
BENCH_TOP=${BENCH_TOP:-$(git rev-parse --show-toplevel)}
RESOURCE_DIR=${RESOURCES_DIR:-$BENCH_TOP/report/resources/web-index}

# inflate.py builds it as articles100m1m.partial and renames it when complete,
# and skips it when it already exists.
python3 "$BENCH_TOP/report/util/inflate.py" tree \
    "$RESOURCE_DIR/articles100m" "$RESOURCE_DIR/articles100m1m" --size 1M --glob '*.html'
