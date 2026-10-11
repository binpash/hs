# Plan: fstrace daemon

**Target:** fstrace's cost per command drops from ~100 ms to a few ms, with every event either recorded or counted as missed.

**What stays the same:** `run_command.sh`'s interface. A thin `fstrace run` client keeps today's flags, its exit-status behaviour, and the `.r`/`.w`/`.missed` files the scheduler reads.

| Phase | Repo | Work |
|---|---|---|
| **0. Fix uncounted losses first** (worth doing even without the daemon) | hs | `read_missed()`: a missing or unparsable `.missed` means **missed**, never 0 |
| | fstrace | Count every silent drop: a failed `pid_set` update on fork (`bpf.c:495`), and a slot lookup that returns nothing (`bpf.c:164–171`). These need a global "lost" counter, since there's no slot to count them in. |
| **1. Daemon mode** | fstrace | `fstrace daemon --socket S --slots N`: creates N ring buffers and missed counters up front, inserts them into the outer maps keyed by slot, and polls them all in one loop |
| | fstrace | BPF: `pid_set` values become slot numbers instead of tracer pids, keeping the exec-marker suppress bit; fork propagation is unchanged |
| | fstrace | Move the global state (`CTXT` fd tables, `LOGS`, `SETS`, `RUNNING` in `main.rs`) into per-slot state. This is the largest refactor. |
| | fstrace | One writer thread or queue per slot for its `.r`/`.w` FIFOs, so a slow reader in the scheduler can't stall polling for the other commands |
| **2. Client** | fstrace | `fstrace run --socket S [same flags] -- cmd` forks the command stopped, sends its pid, output paths and flags, and waits for "registered". The daemon claims a slot, resets its missed counter, writes `pid_set`, and reads the initial fd table from `/proc/<pid>/fd` as fstrace does today. The client then releases the command and waits for it. On exit it tells the daemon, which drains the slot, **always** writes `.missed`, releases the slot and replies with the count. The client exits with the command's status. |
| **3. Slot lifecycle** | fstrace | **Release:** delete every `pid_set` entry pointing at the slot, including descendants learned from fork events. Add a generation number to the slot value and to each event, so events from a leftover descendant can never land in the next command's trace; drop them and count them as missed. |
| | fstrace | **Exhaustion:** grow the pool (that command pays today's ~40 ms once) up to a raised limit, then queue. Log both. |
| | fstrace | **Failures:** if the client is killed (the scheduler kills node process groups), the daemon sees the socket close and cleans up the slot. If the daemon dies, the client gets an error, writes no `.missed`, and phase 0 turns that into "missed", so hs re-runs the command. |
| **4. hs integration** | hs | The `hs` script starts the daemon once per run, where it installs the BPF programs today (`hs:514–530`), exports the socket path, and stops the daemon at exit. `run_command.sh` calls `fstrace run --socket …`. The executor and the FIFOs are unchanged. |
| | hs | Benchmark harness: loading the programs stays outside the timing. Daemon startup happens once per run and counts as hs time. |
| **5. Tests** | both | Correctness: fstrace's own tests (`deps/fstrace/tests/run-tests.sh`) in both modes with identical traces; hs's tests; the full bench list must PASS |
| | both | Failure cases, each of which must show up as missed > 0 and never as a silent pass: window-16 concurrency, `--slots 1` (forces growth and queueing), killing a client mid-command, killing the daemon mid-run, and a background process that outlives its command |
| | both | Performance: the per-command microbenchmark (now ~100 ms of fstrace cost, target a few ms), micro/100echos2, wicked and dgsh, then the full list against strace-baseline |

**Kept as they are:** try (the compiled helper is on hold) and option 8, skipping the sandbox for builtins.

## Status (2026-10-11)

**Phase 0: done.** Phases 1–5 not started.

- hs (better-benchmarks ca11610, merged here; strace-baseline ec5422a): a
  missing or empty `.missed` file means fstrace did not finish. Such a
  frontier command is discarded and run unsafe, and speculation is reset; such
  a speculative command is discarded and run again. A count above 0 resets
  speculation (frontier) or discards the run (speculative). strace-baseline
  treats a missing strace output file the same way, and has the `has_fs_deps`
  fix (e1eeb5b).
- fstrace (`rust` 7029435..b537aac, submodule pointer here and in
  better-benchmarks):
  - Every event that cannot be recorded is counted; a tracee is killed if
    fstrace fails before releasing it.
  - Counting exposed real losses: a path not yet resident in memory cannot be
    read at sys_enter (EFAULT), about one event per command, silently dropped
    before. Such an entry is now deferred and written at sys_exit, or for a
    successful execve at sched_process_exec from `bprm->filename`. `git clone`
    7 → 0 missed, `find /` 1 → 0; this also restored `statfs
    /sys/fs/selinux`, which every libselinux program does.
  - Path-based xattr calls are traced, as strace's `%file` does: `ls -latr`
    now gives the same 80 path syscalls as `strace --trace=fork,clone,%file`.
  - `lost_events` is per tracer. As one global counter charged to every
    running tracer, it turned the events of killed speculative commands
    (their processes outlive their tracer by a few ms; ~6,400 events in
    wicked_cool_shell_scripts/40) into misses for the frontier: a reset loop.
- Sample (100echos, nlp/1_1, wicked 27/40/42/48): all PASS. One speculative
  run in nlp/1_1 missed 1 event (an unreadable path even after the retry) and
  was re-run.

Known gaps, not part of phase 0:
- fstrace's correctness harness fails on formatting differences against
  strace output, not on missing events.
- fd-based metadata writes (`fchmod`, `fchown`, `ftruncate`, `f*xattr`) are
  not traced (strace's `%file` does not include them either).

For phases 1 and 3: lost events are now per tracer and become per slot; and
commands whose processes outlive their tracer are routine, so the slot
generation number in phase 3 is required, not optional.
