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

After phase 0 (2026-10-25, fstrace 1f6206b): `futimesat` is traced (it was
misspelled `futimeat`); empty and NULL paths of the `*at` syscalls resolve to
the dirfd's file (`AT_EMPTY_PATH`, `futimens`); `linkat` records its new name;
`bpf_probe_read_user_str` returns 0 for `""`, so the BPF side now counts its
NUL to keep `""` distinct from NULL. New test: `tests/short/test-empty-path.sh`.

## Before phase 1

In this order:

1. **Make the correctness harness pass.** *Done (bb51f48).* `tests/correctness` diffs fstrace's
   syscall names against strace's, and fails only on formatting: fstrace's
   `log for pid … tid …` lines, strace's `<... resumed>` and `--- SIG… ---`
   lines. Filter those, so the suite is a regression check.
2. **Benchmarks on 1f6206b.** More writes are now recorded (`futimens`,
   `linkat`'s new name), so speculation may reset more often. Run the
   six-benchmark sample, then the full list, which has never run with
   phase 0; it is also phase 1's performance baseline.
3. **fd-only metadata writes.** *Done (e477a0b; test `tests/short/test-fd-write.sh`).* `fchmod`, `fchown`, `ftruncate`, `fallocate`,
   `fsetxattr`, `fremovexattr`, and `ioctl` `FS_IOC_SETFLAGS`/`FSSETXATTR`
   (chattr) are not traced. Each writes the file its fd refers to
   (`resolve_at` with a NULL path). Matters when the fd was not opened for
   writing. strace's `%file` does not include them either.
4. **Symlinks are not followed** (confirmed). *Skipped (2026-11-07): resolving in
   the kernel (`fentry` + `bpf_d_path`) adds too much to fstrace; a known gap.* fstrace records the path as
   given, and the scheduler does not resolve it. `cat link` records only
   `link`, not its target, so a speculative command writing the target does
   not conflict with it; writes through a symlinked directory likewise.
   Resolving in userspace afterwards races with the commands that change the
   links; the robust fix takes the resolved path from the kernel where the
   file is opened. Needs a design decision.
5. **`/proc/self/fd/N`, `/dev/fd/N`, `/proc/self/cwd`** *Done (59a58d1), in
   userspace from the fd tables and cwds; test `tests/short/test-proc-fd.sh`.* are recorded literally,
   under `/proc`, which the scheduler ignores. Same family as 4: glibc's
   `fchmodat` fallback and the `O_TMPFILE` + `linkat` idiom use them.

Not planned: the x86-64-only syscalls commented out in `dep_tracer.rs`
(`stat`, `chmod`, `unlink`, …), unless fstrace has to run on x86-64.
Housekeeping: push fstrace `rust` and the hs branches; move Docker's storage
off `/home` (each suite image is ~7 GB of 40 GB).

## Phase 1 (2026-11-10, fstrace `daemon` 9439fab, 0d282d6)

Done, with a minimal phase 2 client so it can be tested.

- 9439fab: the global state (`CTXT`, `SETS`, `LOGS`, stream outputs) is one
  `Trace`, owned by the thread processing its events.
- 0d282d6: `fstrace daemon --socket PATH --slots N` and
  `fstrace --socket PATH [usual flags] -- cmd`. Slot keys have bit 30 set, so
  they never equal a pid and the BPF programs are unchanged; one thread per
  slot. The client passes the outputs' fds (SCM_RIGHTS); the daemon traces
  only the client's child (SO_PEERCRED). Processes still running when the
  command exits are removed from pid_set and counted as missed; a killed
  client frees its slot.
- Per command: fstrace ~110 ms standalone, ~5-10 ms through the daemon; with
  try 251-266 ms -> 146-154 ms. `tests/short/test-daemon.sh`.

Left for phases 2-4: the full client (anything else today's fstrace does
that the client does not), a slot generation number (phase 3: a leftover
process removed from pid_set cannot reach the next command today, but one
that forks at the wrong moment could), growing the pool, a daemon that dies,
and hs starting the daemon (phase 4).

## Phases 2-5 (2026-11-10, fstrace `daemon` d96e2b0, hs ebc222f)

- 2: the client is `fstrace --socket` (phase 1); no further changes needed
  for run_command.sh.
- 3: slot generations (BPF drops a stale process's events and removes it),
  a pool growing from --slots to --max-slots (48) then queueing, SIGTERM
  shutdown, parallel slot setup (16 slots: 74 ms); a panic fails one trace
  instead of aborting the daemon; suppressed leftover processes are not
  missed.
- 4: hs starts the daemon after loading the programs and stops it at exit;
  run_command.sh passes --socket; HS_FSTRACE_DAEMON=0 opts out. Fixed a hang:
  cleanup_server's bare `wait` waited for the daemon.
- 5: fstrace's tests standalone and through a daemon; test-daemon.sh (exit
  statuses, 100 commands in a row, more commands than slots, growth,
  leftovers, generations via bpftool, killed client, SIGTERM); hs's
  test_orch.sh 40/40 with and without the daemon; micro/100echos2 and 12
  wicked scripts PASS: 263 s total with the daemon, 287 s standalone, 356 s
  strace-baseline (fstrace-perf PERF.md step 7).

Not done: killing the daemon mid-run under hs (covered in fstrace's tests:
the client fails without a missed count); the full benchmark list (needs a
bigger machine).

For phases 1 and 3: lost events are now per tracer and become per slot; and
commands whose processes outlive their tracer are routine, so the slot
generation number in phase 3 is required, not optional.
