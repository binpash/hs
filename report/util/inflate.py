#!/usr/bin/env python3
"""Make benchmark inputs bigger by repeating their content.

    inflate.py size  FILE SIZE [SIZE ...] [-o OUT]
    inflate.py times FILE N [N ...] [-o OUT]
    inflate.py tree  SRC DST (--size SIZE | --times N) [--glob '*.html'] [--jobs N]

size   Repeat FILE's content (doubling, then topping up) until it is exactly
       SIZE bytes; SIZE takes K/M/G suffixes. Writes SIZE-<name> in the
       current directory for each SIZE, or OUT (one SIZE only). A FILE
       already at least SIZE is copied as it is.
times  Repeat FILE's content N times. Writes Nx-<name> in the current
       directory for each N, or OUT (one N only).
tree   Mirror SRC to DST, inflating every file matching --glob as `size` or
       `times` does and copying the rest unchanged; one process per core.

Everything is created once: an output that already exists is left alone,
and each output is written under a .partial name and renamed when complete,
so an interrupted setup never leaves a truncated input behind. Inputs are
never modified.

Prints one line per input, naming everything it wrote or found already
there; errors go to stderr with exit status 1. The setups call this from inside their hs/<suite> image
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
    """Write path atomically: under a .partial name, renamed when complete."""
    partial = f"{path}.partial"
    with open(partial, "wb") as f:
        f.write(data)
    os.replace(partial, path)


def copy(src, path):
    partial = f"{path}.partial"
    shutil.copyfile(src, partial)
    os.replace(partial, path)


def inflate_size(path, sizes, out=None):
    """Inflate path to each size; returns a description of each output."""
    targets = [(size, to_bytes(size)) for size in sizes]
    if out is not None and len(targets) != 1:
        raise InflateError("-o takes exactly one size")
    content = read_input(path)
    written = []
    for size, target in targets:
        dst = out or f"{size}-{os.path.basename(path)}"
        if os.path.exists(dst):
            written.append(f"{dst} (already there)")
        elif len(content) >= target:
            copy(path, dst)
            written.append(f"{dst} (copied: already >= {size})")
        else:
            write(dst, repeated_to(content, target))
            written.append(dst)
    return written


def inflate_times(path, counts, out=None):
    """Repeat path's content each count times; returns each output."""
    counts = [to_count(n) for n in counts]
    if out is not None and len(counts) != 1:
        raise InflateError("-o takes exactly one count")
    content = read_input(path)
    written = []
    for n in counts:
        dst = out or f"{n}x-{os.path.basename(path)}"
        if os.path.exists(dst):
            written.append(f"{dst} (already there)")
        else:
            write(dst, content * n)
            written.append(dst)
    return written


def _tree_job(job):
    src, dst, grow = job
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    if grow is None:
        shutil.copyfile(src, dst)
        return 0
    with open(src, "rb") as f:
        content = f.read()
    with open(dst, "wb") as f:
        f.write(grow(content))
    return 1


class _ToSize:
    def __init__(self, target):
        self.target = target

    def __call__(self, content):
        # An empty file has nothing to repeat: it stays empty.
        return repeated_to(content, self.target) if content else content


class _Times:
    def __init__(self, n):
        self.n = n

    def __call__(self, content):
        return content * self.n


def inflate_tree(src, dst, size=None, times=None, glob="*.html", jobs=None):
    """Mirror src to dst, inflating files matching glob to size or times
    over. dst is built as dst.partial and renamed when complete."""
    if (size is None) == (times is None):
        raise InflateError("tree takes exactly one of --size and --times")
    grow, how = ((_ToSize(to_bytes(size)), f"to {size}") if size is not None
                 else (_Times(to_count(times)), f"{times}x"))
    if not os.path.isdir(src):
        raise InflateError(f"input directory '{src}' not found")
    if os.path.exists(dst):
        return [f"{dst} (already there)"]
    partial = f"{dst.rstrip('/')}.partial"
    shutil.rmtree(partial, ignore_errors=True)
    work = []
    for root, _, files in os.walk(src):
        rel = os.path.relpath(root, src)
        for name in files:
            work.append((os.path.join(root, name),
                         os.path.normpath(os.path.join(partial, rel, name)),
                         grow if fnmatch.fnmatch(name, glob) else None))
    os.makedirs(partial)
    with ProcessPoolExecutor(jobs or os.cpu_count()) as pool:
        n = sum(pool.map(_tree_job, work, chunksize=64))
    os.replace(partial, dst)
    return [f"{dst} ({n} files inflated {how}, {len(work) - n} copied as-is)"]


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="mode", required=True)
    for mode, what in (("size", "SIZE"), ("times", "N")):
        p = sub.add_parser(mode)
        p.add_argument("file")
        p.add_argument("amounts", nargs="+", metavar=what)
        p.add_argument("-o", dest="out", metavar="OUT", help="write OUT (one amount only)")
    p = sub.add_parser("tree")
    p.add_argument("src")
    p.add_argument("dst")
    how = p.add_mutually_exclusive_group(required=True)
    how.add_argument("--size")
    how.add_argument("--times")
    p.add_argument("--glob", default="*.html")
    p.add_argument("--jobs", type=int)
    a = ap.parse_args()

    try:
        if a.mode == "size":
            name, written = a.file, inflate_size(a.file, a.amounts, a.out)
        elif a.mode == "times":
            name, written = a.file, inflate_times(a.file, a.amounts, a.out)
        else:
            name, written = a.src, inflate_tree(a.src, a.dst, a.size, a.times, a.glob, a.jobs)
    except (InflateError, OSError) as e:
        print(f"inflate.py: {e}", file=sys.stderr)
        return 1
    print(f"{name} -> {', '.join(written)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
