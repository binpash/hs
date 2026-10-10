#!/usr/bin/env python3
"""Make benchmark inputs bigger by repeating their content.

    inflate.py size  FILE SIZE [SIZE ...] [-i]
    inflate.py times FILE N [N ...] [-i]
    inflate.py tree  SRC DST SIZE [--glob '*.html'] [--jobs N]

size   Repeat FILE's content (doubling, then topping up) until it is exactly
       SIZE bytes; SIZE takes K/M/G suffixes. Writes SIZE-<name> in the
       current directory for each SIZE. A FILE already at least SIZE is copied
       as it is.
times  Repeat FILE's content N times. Writes Nx-<name> in the current
       directory for each N.
tree   Mirror SRC to DST, inflating every file matching --glob to SIZE as
       `size` does and copying the rest unchanged; one process per core.

-i replaces FILE itself instead (one SIZE or N only).

Prints one line per input, naming everything it wrote; errors go to stderr
with exit status 1. The setups call this from inside their hs/<suite> image
(report/setup_base mounts this directory over the image's copy, so it is
always the checkout's version) or, with --local, from the checkout.
"""
import argparse
import fnmatch
import os
import shutil
import sys
from concurrent.futures import ProcessPoolExecutor

UNITS = {"K": 1 << 10, "M": 1 << 20, "G": 1 << 30}


class InflateError(Exception):
    pass


def to_bytes(size):
    """Convert a size string (like '5M') to bytes; no unit means bytes."""
    unit = size[-1].upper()
    try:
        n = int(size[:-1]) * UNITS[unit] if unit in UNITS else int(size)
    except ValueError:
        n = 0
    if n <= 0:
        raise InflateError(f"size must be a positive number of bytes with an optional K/M/G suffix, not '{size}'")
    return n


def to_count(times):
    try:
        n = int(times)
    except ValueError:
        n = 0
    if n <= 0:
        raise InflateError(f"times must be a positive integer, not '{times}'")
    return n


def read_input(path):
    """The content of an existing, non-empty file."""
    if not os.path.isfile(path):
        raise InflateError(f"input file '{path}' not found")
    with open(path, "rb") as f:
        content = f.read()
    if not content:
        raise InflateError(f"input file '{path}' is empty")
    return content


def repeated_to(content, target):
    """content doubled while it fits, then topped up to exactly target bytes.
    Content already at least target bytes is returned as it is."""
    if len(content) >= target:
        return content
    while len(content) * 2 <= target:
        content += content
    return content + content[:target - len(content)]


def write(path, data):
    with open(path, "wb") as f:
        f.write(data)


def inflate_size(path, sizes, inplace=False):
    """Inflate path to each size; returns a description of what was written."""
    targets = [(s, to_bytes(s)) for s in sizes]
    if inplace and len(targets) != 1:
        raise InflateError("-i takes exactly one size")
    content = read_input(path)
    if inplace:
        size, target = targets[0]
        if len(content) >= target:
            return [f"unchanged (already >= {size})"]
        write(path, repeated_to(content, target))
        return [f"{size} in place"]
    written = []
    for size, target in targets:
        out = f"{size}-{os.path.basename(path)}"
        if len(content) >= target:
            shutil.copyfile(path, out)
            written.append(f"{out} (copied: already >= {size})")
        else:
            write(out, repeated_to(content, target))
            written.append(out)
    return written


def inflate_times(path, counts, inplace=False):
    """Repeat path's content each count times; returns what was written."""
    counts = [to_count(n) for n in counts]
    if inplace and len(counts) != 1:
        raise InflateError("-i takes exactly one count")
    content = read_input(path)
    if inplace:
        write(path, content * counts[0])
        return [f"{counts[0]}x in place"]
    written = []
    for n in counts:
        out = f"{n}x-{os.path.basename(path)}"
        write(out, content * n)
        written.append(out)
    return written


def _tree_job(job):
    src, dst, target = job
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    if target is None:
        shutil.copyfile(src, dst)
        return 0
    with open(src, "rb") as f:
        content = f.read()
    # An empty file has nothing to repeat: it stays empty.
    write(dst, repeated_to(content, target) if content else content)
    return 1


def inflate_tree(src, dst, size, glob="*.html", jobs=None):
    """Mirror src to dst, inflating files matching glob to size."""
    target = to_bytes(size)
    if not os.path.isdir(src):
        raise InflateError(f"input directory '{src}' not found")
    work = []
    for root, _, files in os.walk(src):
        rel = os.path.relpath(root, src)
        for name in files:
            work.append((os.path.join(root, name),
                         os.path.normpath(os.path.join(dst, rel, name)),
                         target if fnmatch.fnmatch(name, glob) else None))
    with ProcessPoolExecutor(jobs or os.cpu_count()) as pool:
        n = sum(pool.map(_tree_job, work, chunksize=64))
    return [f"{dst} ({n} files inflated to {size}, {len(work) - n} copied as-is)"]


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="mode", required=True)
    for mode, what in (("size", "SIZE"), ("times", "N")):
        p = sub.add_parser(mode)
        p.add_argument("file")
        p.add_argument("amounts", nargs="+", metavar=what)
        p.add_argument("-i", dest="inplace", action="store_true", help="replace FILE itself")
    p = sub.add_parser("tree")
    p.add_argument("src")
    p.add_argument("dst")
    p.add_argument("size")
    p.add_argument("--glob", default="*.html")
    p.add_argument("--jobs", type=int)
    a = ap.parse_args()

    try:
        if a.mode == "size":
            name, written = a.file, inflate_size(a.file, a.amounts, a.inplace)
        elif a.mode == "times":
            name, written = a.file, inflate_times(a.file, a.amounts, a.inplace)
        else:
            name, written = a.src, inflate_tree(a.src, a.dst, a.size, a.glob, a.jobs)
    except (InflateError, OSError) as e:
        print(f"inflate.py: {e}", file=sys.stderr)
        return 1
    print(f"{name} -> {', '.join(written)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
