#!/bin/sh
# Download one URL to OUT, once.
#
#   fetch_one.sh URL OUT [WGET_ARGS...]
#
# Skipped when OUT exists. Otherwise the file is downloaded into OUT.partial
# (resumed if partially there, retried on stalls) and renamed to OUT only when
# complete, so an interrupted setup never leaves a truncated OUT behind to be
# mistaken for a finished one. With a terminal, wget shows one progress bar.
url=$1 out=$2
if [ -z "$url" ] || [ -z "$out" ]; then
    echo "usage: fetch_one.sh URL OUT [WGET_ARGS...]" >&2
    exit 2
fi
shift 2
if [ -e "$out" ]; then
    echo "$out already there"
    exit 0
fi
mkdir -p "$(dirname "$out")"
# --no-check-certificate: some input hosts serve expired certificates (the
# Brown Gutenberg mirror's expired in December 2026). The inputs are public
# data, and the benchmarks compare hs's output with sh's on the same files.
if ! wget -q --show-progress --progress=bar:force:noscroll -c --no-check-certificate \
        --timeout=60 --tries=5 --waitretry=5 "$@" -O "$out.partial" "$url"; then
    echo "fetch_one.sh: downloading $url failed" >&2
    exit 1
fi
mv "$out.partial" "$out"
