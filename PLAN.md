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

Phase 0:
- hs (better-benchmarks, uncommitted; strace-baseline, committed): a missing
  or empty `.missed` file, or a count above 0, means an incomplete trace. An
  incomplete frontier command is discarded and run unsafe; an incomplete
  speculative command is discarded and speculation reset. strace-baseline
  treats a missing strace output file the same way.
- fstrace (branch `phase0-counting`, not merged into `rust`): global
  `lost_events` counter, counting at every silent-drop site, and the tracee is
  killed if fstrace fails before releasing it.
- Finding: counting exposes real losses. Reading a path at sys_enter fails with
  EFAULT (page not yet faulted in) about once per command, e.g. `git clone`
  misses 7 and `find /` misses 1, so fstrace's test-find and test-repoclone
  now fail. Until that is fixed, hs would reset speculation after almost every
  command, so `phase0-counting` stays unmerged.
