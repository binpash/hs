# hs performance work: what was tried, what it did, what is in use

Summary as of 2026-12-20. The detailed write-ups are `PLAN.md` (fstrace daemon
design) and `PERF.md` on branch `daemon-try-sandbox` (steps 1–16, VM
measurements). This file collects all of it in one place, adds the CloudLab nlp
runs, and says which changes the CloudLab runs actually use.

**Compare numbers only within one table.** The dev box is a 4-vCPU arm64 QEMU
VM whose speed drifts 10–50% between days and reboots. CloudLab is a bare-metal
x86 node (kernel 6.8). The VM and CloudLab numbers come from different
benchmark sets (VM: micro/100echos2 + 12 wicked; CloudLab: nlp).

## At a glance

| # | Change | Where it lives | Used in the CloudLab runs? | Impact |
|---|---|---|---|---|
| 1 | run_base without mounts under `/usr`; no hot-path `bpf_printk` in fstrace | hs 673edf1, fstrace d77e439 (in `fstrace-daemon`) | **yes** | VM 100echos2: 45.9 → 31.7 s |
| 2 | fstrace **daemon** (one tracer per run, a pool of slots) | fstrace `daemon`, hs `fstrace-daemon` | **yes** | per command 90–112 → 5–10 ms; VM step-7 set: 287 → 263 s (standalone → daemon) |
| 3 | **getname probe**: replay a deferred path from the kernel's copy | fstrace `daemon-getname` d441ac9 | **yes (latest run)** | CloudLab nlp: hs 355.0 → 297.1 s (sh/hs 0.81× → 0.96×); missed events → 0 |
| 4 | **Trace retries** (`HS_TRACE_RETRIES`, default 2) | hs `fstrace-daemon-retry` 830f841 | yes (latest run) | no effect on CloudLab (no misses left to retry); on the VM it recovered 4 of 4 misses without a reset |
| 5 | **try-sandbox**: try's sandbox set up by one C process | try 22eaaa0 (`hs-try-sandboxing-perf`, local only), hs `daemon-try-sandbox` | **no** | per run: try 53 → 10 ms; VM step-7 set: 254.5 → 159.8 s (−37%) |
| 6 | **Kept sandboxes** (`try -k/-K`, `try release`) | same try branch | **no** (hs doesn't call it) | per command: fresh 27.4 → entered 18.5 ms |
| 7 | Daemon + try-sandbox together | hs `daemon-try-sandbox` | **no** | VM step-7 set: daemon 120 s vs standalone 146 s vs strace 221 s |
| 8 | Proposed `jit.sh` trims (not implemented) | — | — | estimated −15 to −20 ms per iteration |

The CloudLab runs use hs `fstrace-daemon-retry`, which has the **shell
sandbox** (try 7d57213). The try-sandbox work (rows 5–7), the biggest single
improvement measured on the VM, has not been run on CloudLab yet.

## 1. Cheap fixes (in use)

PERF.md steps 1–5 found that the benchmark container's `/lib/modules` and
`/usr/src` mounts forced try to put `/usr` on mergerfs (~40 ms per execution),
and that fstrace had a leftover `bpf_printk` in `sys_enter`. Removing both
(hs 673edf1, fstrace d77e439):

| VM micro/100echos2 | before | after |
|---|---|---|
| hs time | 45.9 s | **31.7 s** |
| executions | 467 | 391 |

## 2. fstrace daemon (in use)

Standalone fstrace spent ~100 ms per command, almost all of it in four
`synchronize_rcu()` waits (creating and deleting the per-command ring buffer
in a hash-of-maps). The daemon keeps one tracer per hs run with a pool of
pre-made slots, so a command only claims a slot.

Per command on the VM (PERF.md step 6), ms:

| | standalone | daemon |
|---|---|---|
| `fstrace -- CMD` | 89.7–111.6 | **5.3–10.5** |
| `fstrace -- try -- CMD` (hs's wrapper) | 251.1–265.8 | **145.7–154.3** |

End to end on the VM, shell sandbox (PERF.md step 7, hs seconds, 13 benchmarks):

| daemon | standalone | strace |
|---|---|---|
| **263** | 287 | 356 |

On CloudLab nlp, the first run went the other way: the daemon was *slower*
than standalone and strace (table in §4). That led to the dropped-event bug below.

## 3. The dropped-event bug (why the first CloudLab run lost)

**Symptom.** CloudLab nlp, daemon: 69 of 3817 commands had missed trace
events (79 events). Each one makes hs discard the command's speculation and
**reset all of speculation**, and the shell then waits while the pipeline
refills. That cost 65 long gaps (54.9 s) after resets, against 1 gap (0.4 s)
under strace. Standalone fstrace had the same problem (61 commands, 47.1 s).
strace cannot drop events, so strace-baseline never resets for this reason.

**Cause.** fstrace reads a syscall's path argument with
`bpf_probe_read_user_str` at `sys_enter`. If the page isn't readable yet
(EFAULT), it already deferred the read to `sys_exit` (the earlier "selinux
path" fix, fstrace d7b4b1a). The remaining misses are cases where **the read
fails at exit too**. They are `openat` on constant strings in a shared
library's read-only data (e.g. libc's `"/usr/lib/locale/locale-archive"`)
from short-lived `sort`/`grep`/`tr`. Reproduced on the VM (kernel 6.12 arm64).
Why the page is still unreadable at exit is not confirmed; candidates are page
migration/compaction and arm64 access-flag aging.

**How often** (VM, nlp 3_3, corrected counters):

| | count | share |
|---|---|---|
| path syscalls | 41,552 | |
| deferred to `sys_exit` | 1,696 | 4.1% (openat 8.6%, execve 9.0%, newfstatat 0.9%) |
| still failed at exit | 0–4 per run | about 1 in 500–1000 deferrals |

(An early "50% deferred" figure was a counting bug: suppressed sandbox-setup
syscalls were counted as deferred but not as entered.)

**Not a regression in fstrace.** Since 53fe4d9 (2026-05-27), hs resets all
speculation on any missed event; before that it re-ran just the command. The
read path itself was always able to fail like this.

## 4. getname probe and trace retries (CloudLab nlp)

**getname probe** (fstrace `daemon-getname` d441ac9). The kernel copies every
path argument into a `struct filename` in `getname_flags()`. A kretprobe on
`getname_flags` (and its GCC-split `getname_flags.part.N`, which `getname()`
calls directly) saves that kernel copy for syscalls whose read was deferred. At
`sys_exit`, fstrace reads the saved copy instead of user memory again. The
installer finds the symbols in `/proc/kallsyms`. If none attach, fstrace still
works but without this fallback. An `fexit/getname_flags` version caught only
~10% of calls because of the split, so it was replaced.

**Trace retries** (hs `fstrace-daemon-retry` 830f841). If a command's trace
fails (missed events, or no trace at all), hs re-runs *that command* up to
`HS_TRACE_RETRIES` times (default 2; `0` turns it off) before falling back to
the full speculation reset. It covers frontier and speculative commands.
Retries apply only when the trace failed, not on other conflicts.

CloudLab x86, nlp (23 scripts), hs seconds; sh is the same column throughout:

| benchmark | sh | daemon (old) | standalone | strace | daemon + getname + retries | daemon + getname, retries off |
|---|---|---|---|---|---|---|
| 1_1 | 15.6 | 13.3 | 10.7 | 11.8 | 11.2 | 11.1 |
| 2_1 | 15.1 | 15.0 | 16.3 | 11.6 | 11.3 | 11.2 |
| 2_2 | 1.8 | 12.6 | 11.3 | 11.3 | 10.8 | 10.7 |
| 3_1 | 16.2 | 13.6 | 11.6 | 11.7 | 11.2 | 11.2 |
| 3_2 | 16.1 | 16.2 | 12.8 | 11.8 | 11.2 | 11.0 |
| 3_3 | 16.8 | 16.1 | 16.4 | 11.9 | 11.2 | 11.3 |
| 4_3 | 17.7 | 16.5 | 16.4 | 13.6 | 12.7 | 12.9 |
| 4_3b | 17.7 | 12.7 | 15.2 | 13.8 | 12.8 | 12.6 |
| 6_1 | 2.9 | 24.1 | 23.7 | 22.5 | 20.4 | 20.4 |
| 6_1_1 | 9.9 | 11.9 | 10.6 | 11.3 | 11.0 | 10.9 |
| 6_1_2 | 15.0 | 12.7 | 12.8 | 11.5 | 11.1 | 11.1 |
| 6_2 | 24.7 | 21.8 | 23.9 | 21.2 | 19.9 | 19.8 |
| 6_3 | 10.2 | 12.1 | 13.3 | 11.3 | 10.8 | 11.1 |
| 6_4 | 11.3 | 13.3 | 14.6 | 11.6 | 11.1 | 11.1 |
| 6_5 | 10.1 | 16.1 | 15.0 | 11.4 | 11.1 | 10.9 |
| 6_7 † | 1.5 | 29.1 | 30.3 | 30.3 | 28.1 | 28.3 |
| 7_1 | 3.2 | 13.8 | 12.8 | 11.3 | 10.8 | 10.8 |
| 7_2 | 6.9 | 13.0 | 11.2 | 11.2 | 10.8 | 10.8 |
| 8.2_1 | 13.0 | 15.6 | 14.4 | 11.6 | 10.9 | 11.0 |
| 8.2_2 | 19.0 | 14.4 | 14.0 | 14.5 | 13.2 | 13.0 |
| 8.3_2 | 17.1 | 12.0 | 14.3 | 13.0 | 12.0 | 12.1 |
| 8.3_3 | 7.5 | 14.3 | 13.5 | 12.6 | 11.5 | 11.6 |
| 8_1 | 17.0 | 14.8 | 12.9 | 13.1 | 12.1 | 11.9 |
| **total** | **286.1** | **355.0** | **347.8** | **315.8** | **297.1** | **296.9** |
| **sh/hs** | | 0.81× | 0.82× | 0.91× | **0.96×** | **0.96×** |

† 6_7 is INVALID in every column: its `grep -c` finds nothing and exits 1
under both sh and hs. Every other result is PASS.

| CloudLab nlp | daemon (old) | daemon + getname (±retries) |
|---|---|---|
| commands with missed events | 69 | **0** |
| speculation resets | 99 | **30** (loop headers only; strace also had 30) |
| retries used | — | 0 |

- **The getname probe accounts for the whole gain.** hs total drops by 58 s,
  matching the ~55 s of post-reset gaps it removed. The daemon now beats
  strace by 19 s (297 vs 316) and is fastest on all 23 scripts except 2_2.
- **Retries did nothing on CloudLab** because no misses were left. On the VM,
  with the getname probe *off*, retries recovered all 4 misses in 3_3 without
  a reset (`HS_TRACE_RETRIES=0`: 3 failures, 4 resets). They remain as a
  safety net for any misses the probe doesn't cover.
- Speedups by sh time: hs wins on scripts where sh takes ≥ 13 s (up to
  1.47×) and loses on short ones (2_2, 6_1, 7_1: 0.05–0.3×).

## 5. try-sandbox and kept sandboxes (built, measured on the VM, not in use)

**Where try's time went** (PERF.md step 8). A `try` run spent ~100 ms
spawning ~130 short programs (`stat`, `mkdir`, `mount`, `umount`, `rm`, …).
The mounts themselves cost little.

**try-sandbox** (`deps/try/utils/try-sandbox.c`, try 22eaaa0). It does try's
whole mount plan from one process: clone into user, mount and pid namespaces,
overlays, devices, binds, chroot. It has no teardown, because the namespaces
die with the command. try uses it when it is on PATH, and
`TRY_SHELL_SANDBOX=1` switches back to the shell version. All checks pass:
mount plans, 9 command behaviours, and fstrace read/write sets. hs's tests
pass 40/40.

Per command, VM (PERF.md steps 9 and 12), median ms:

| | shell sandbox | try-sandbox |
|---|---|---|
| `try -- CMD` | 53.2–86.8 | **10.1–16.2** |
| `fstrace -- try -- CMD` (standalone) | 205.5 | **115.6** |

End to end on the VM, step-7 set (PERF.md step 13, same day):

| | shell sandbox | try-sandbox |
|---|---|---|
| strace | 327.4 | 245.5 |
| fstrace standalone | 254.5 | **159.8** |

Each change alone saves about a quarter, and together they halve hs's time
(2.05×).

**With the daemon** (PERF.md step 16, all with try-sandbox, VM, two rounds):

| daemon | standalone | strace |
|---|---|---|
| **120 s** | 146 s | 221 s |

**Kept sandboxes** (PERF.md step 10). `try -k -D DIR` keeps the namespaces
alive after the command. A later `try -D DIR` enters them (`setns`) instead
of setting up again, and `try release DIR` tears them down. Entered runs cost
18.5 ms against 27.4 ms fresh. hs doesn't use this.

**Not done.** None of this has run on CloudLab. try 22eaaa0 and fstrace
d96e2b0 exist only on the VM. The `daemon-try-sandbox` branch predates the
getname probe and the retries, so running it on CloudLab needs
`fstrace-daemon-retry` merged into it (fstrace → d441ac9), then a push.

## 6. What is left: the per-iteration floor

With the misses gone, CloudLab hs time is almost exactly **loop iterations ×
~73 ms**:

| nlp scripts | loop iterations | hs time |
|---|---|---|
| most | 121 | 10.5–13 s |
| 6_1, 6_2 | 241 | 19.6–20.4 s |
| 6_7 | 361 | 27.7–28.3 s |

Each iteration costs ~13 ms in the scheduler (env compare + commit) and ~60 ms
on the shell side (`jit_runtime/jit.sh`). That sets an ~11 s floor per
script, which is why hs loses on every script that takes sh less than ~11 s.

Shell side per command, VM, nlp 3_3, `jit.sh` instrumented with timestamps,
median ms:

| step | logging off | logging on (`-d 2`) |
|---|---|---|
| `pash_restore_fds.sh` (replay stdout, reopen fds) | 10.1 | 14.2 |
| `pash_declare_vars.sh` (dump vars, functions, fds) | 7.2 | 7.4 |
| `pash_source_declare_vars.sh` (load post-env) | 7.0 | 7.3 |
| `set-diff` and saving options at entry | 5.5 | 6.0 |
| end of `jit.sh`, next command, sending the message | 7.6 | 9.9 |
| **shell total** | **37** | **45** |
| waiting on the scheduler (`nc` + commit) | 17 | 17 |

- **`report/bench` runs hs with logging on** (`-d 2`,
  `report/run_benchmark.py:188`), and sh pays nothing comparable. On the VM
  that adds ~7 ms per command and ~1.8 s per script (3_3: median 19.7 vs
  17.9 s). The CloudLab numbers above all include it. Pass `-- --log disable`
  for a fairer comparison.
- On the wicked set, jit.sh was already 30–48% of wicked 48's time (PERF.md
  steps 14–16) and slower with the daemon than without (~6 s on wicked 48;
  the suspect is the daemon competing for the VM's 4 vCPUs, not yet checked).

Proposed cuts (not implemented; estimated 15–20 ms per command in total):

1. Skip the debug-only `$(declare -p IFS …)` subshells when logging is off.
   `pash_redir_output` becomes a no-op then, but its arguments still run
   (~20 per call).
2. `pash_restore_fds.sh`: glob instead of `$(ls)`, no `cat` for empty output
   files, skip `fd_util -k` when there are no fds.
3. Cache `set-diff` results per (from, to) option pair.
4. `grep` the vars file directly instead of `cat | grep`.
5. A persistent connection to the scheduler instead of one `nc` per message
   (bigger change, ~2–4 ms).

## Branches and commits

| repo | branch | commit | what | pushed |
|---|---|---|---|---|
| hs | `fstrace-daemon` | 5255151 | daemon integration (CloudLab "old" run) | yes |
| hs | `fstrace-daemon-retry` | 830f841, d1a4424, f3edefd | trace retries; fstrace → getname; removes upload script | yes |
| hs | `daemon-try-sandbox` | 9d84653 | daemon + try-sandbox (PERF.md 15–16) | no |
| hs | `hs-try-sandboxing-perf` | 5a5f142 | try-sandbox in hs (PERF.md 8–13) | no |
| fstrace | `daemon` | 7c885eb | daemon mode | yes |
| fstrace | `daemon-getname` | d441ac9 | getname kretprobe | yes |
| fstrace | `daemon-miss-diag` | 2377aa5 | per-site miss counters (diagnostic, not for merging) | no |
| try | `hs-try-sandboxing-perf` | 22eaaa0 | try-sandbox, kept sandboxes | no |
| try | `sys-rbind` | 7d57213 | shell try used by the CloudLab runs | yes |
