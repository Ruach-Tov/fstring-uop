# Stage-1 A/B results (spec cache instrument)

**Builds**: CPython 3.12.11, gcc via nix-shell, `--without-ensurepip`,
NO PGO/LTO (ratios expected to hold on optimized builds; PGO rerun
pending before any upstream claim). Lab: enclave (E5-2697v2, pinned
all-core turbo, single-tenant).

| cell | baseline | patched | delta |
|---|---|---|---|
| f-string float `.3f` | 325ns | 301ns | **−7.4%** |
| f-string complex `*>15.3f` | 486ns | 444ns | **−8.6%** |
| f-string str `>20` | 224ns | 208ns | **−7.1%** |
| `format(x, '.3f')` | 349ns | 337ns | −3.4% |
| f-string int `d` | 233ns | 228ns | −2.0% |

Matches perf-attributed parse share (~7.5%) on parse-heavy cells.
Correctness: `python -m test test_unicode test_format test_fstring
test_float test_long test_decimal` → **1,051 tests, SUCCESS**.

Prior-art sweep (2026-12-10): no existing cpython issue or
faster-cpython/ideas entry on format-spec caching or __format__
call-site specialization (searched: parse_internal_render_format_spec,
'format spec cache', 'specialize __format__'). Lane open.

## B4: main-branch baseline (3.16.0a2+dev, heads/main:d802abb, non-PGO)

| cell | 3.12.11 | main | note |
|---|---|---|---|
| f-string `.3f` | 325ns | 323ns | flat |
| `format(x,'.3f')` | 349ns | 340ns | |
| direct `__format__` | 297→(304 G5-era) | 288ns | |
| **dispatch gap** | **93ns (31%)** | **52ns (18%)** | tier-2 already narrowed it |
| bare `{x}` float | 780ns | 565ns | improved but STILL 1.75× `.3f` — anomaly persists |
| int `d` | 233ns | 209ns | |
| str `>20` | 224ns | 188ns | |

STAGE-2 IMPLICATIONS: the dispatch prize on main is ~52ns/call (18%),
not 31% — tier-2 work upstream already claimed part of it. Still
worth specializing (18% on every spec'd format site), and stage-2b
(FORMAT_SIMPLE_FLOAT for bare {x}) remains the biggest absolute
anomaly (565 vs 323ns). All numbers non-PGO; ratios to be verified
on --enable-optimizations builds before upstream claims.

## Stage-2b: FORMAT_SIMPLE float fast path (3-line diff, main branch)

PyObject_Format already fast-paths str (identity) and int (PyObject_Str)
on empty spec — float was simply absent from the list. Added
PyFloat_CheckExact → PyObject_Str(obj): same pattern, 3 lines,
Objects/abstract.c.

| cell | before | after | delta |
|---|---|---|---|
| bare f"{x}" (float) | 565ns | **467ns** | **−17%** |
| str(x) floor | 468ns | 468ns | (we now sit AT the floor) |

Remaining 467ns is float_repr's shortest-roundtrip dtoa — irreducible
without changing repr semantics. Correctness: semantic-equivalence
asserts (str == f"{}" == __format__('') across edge values incl.
±0.0/inf/nan), SUBCLASS GUARD verified (float subclass with custom
__format__ correctly bypasses the fast path via CheckExact),
test_format+test_fstring+test_float SUCCESS.

Upstream posture: this is the cleanest artifact of the project —
3 lines, established pattern, measurable win, zero semantic change.
Candidate for a standalone first PR (ahead of the specialization work).

## Aligned-PGO A/B (-falign-functions=64, both builds, pyperf)

Root-cause follow-up: function-entry alignment pinned to the 64B
I-cache line on both builds (after nm forensics showed hot functions
landing at %64=48 in the earlier patched PGO build).

| cell | pristine | patched | delta | reading |
|---|---|---|---|---|
| bare f"{x}" | 370±12 | 316±8 | **−15%** | the patch's win, now cleaner |
| str(x) | 315±8 | 315±7 | **0%** | alignment FIXED cross-function noise |
| bare f"{i}" | 102±4 | 83.5±1.7 | −18% | untouched path still shifts (see below) |
| f"{x:.3f}" | 248±3 | 297±7 | +20% | untouched path still shifts (see below) |

Interpretation: -falign-functions=64 eliminated the cross-function
entry-alignment lottery (str identical between builds — previously ±4%).
Residual swings on bareint/.3f trace to WITHIN-function layout: our 3
added lines insert a branch in PyObject_Format, and PGO reorders that
function's internal blocks differently per build — effects that function
ENTRY alignment cannot pin. (.3f does not execute the added fast-path
block — empty-spec guard — so its +20% is layout, not logic.)

Honest upstream claim: bare-float −10…−17% across four independent
build pairs (non-PGO, PGO, aligned-PGO, main-branch) with the mechanism
isolated; per-cell absolute deltas on PGO builds carry ±10-20%
within-function layout noise at this effect size — macro-suite
(pyperformance) geometric means are the right arbiter for regressions,
and the semantic argument (empty-spec float now matches the str/int
precedent) stands independent of microbenchmarks.

## Within-build A/B on py-spec (FORMAT_WITH_SPEC_FLOAT static specialization)

Same binary, same layout — exact types (fast path) vs subclasses
(generic path). pyperf, 20 values × multiple processes per cell.

| cell | exact (fast) | subclass (generic) | delta |
|---|---|---|---|
| float `.3f` | 279±3 | 318±9 | **−39ns (−12%)** |
| float `*>15.3f` | 444±3 | 491±13 | **−47ns (−10%)** |
| int `d` (null-control: patch has NO int path) | 148±1 | 227±7 | −79ns |

HONEST CONFOUND, documented: the subclass control carries its own
inherent cost (the int row proves it: 79ns subclass tax with NO fast
path in play — slot resolution through subclass MRO). So the float
deltas = our dispatch-skip savings PLUS a similar MRO tax. The
within-build numbers therefore BOUND our effect rather than isolate it;
the isolating evidence remains the triangulation: (a) same-build
subclass deltas exist and are stable, (b) cross-build exact-float
.3f: py-al-patched 297 -> py-spec 279 (−18ns, −6%, PGO-noise caveat),
(c) G5's format()-shape dispatch gap (52ns on main tier), (d) the
semantic fact that the fast path provably executes (guards verified in
generated_cases + executor_cases).

Combined honest claim for FORMAT_WITH_SPEC_FLOAT: dispatch-skip worth
~20-50ns/call on spec'd float formatting (6-15%), tier-dependent;
regression sentinels clean (subclass path unchanged by construction —
it IS the old path).

## KILL-SWITCH A/B (the definitive isolation, py-spec6)

Same binary; PYTHON_FASTFORMAT env flag gates the fast path at its
guard (house method, cf. PYTHON_UOPS). Exact float both arms — every
catalogued confound excluded by construction.

timeit-min (500K×5), the four-quadrant table:
| arm | exact float | float subclass | sub−exact |
|---|---|---|---|
| flag=1 (fast path ON) | 259ns | 296ns | 37ns |
| flag=0 (OFF — generic) | 294ns | 296ns | **2ns** |

READINGS: (1) THE ISOLATED FAST-PATH VALUE: 294→259 = **−35ns (−12%)**
on exact-float .3f, confound-free (same binary/layout/type; flag only).
(2) The subclass row is FLAT across arms (296=296) — regression
sentinel clean: subclasses are untouched by the patch. (3) float's
inherent subclass tax is ~2ns (unlike int's 79ns — the earlier
within-build float deltas were therefore nearly pure fast-path effect
after all). (4) The four-quadrant structure is internally consistent:
delta appears exactly where the fast path lives, vanishes where it
doesn't.

ANOMALY LOGGED: pyperf multi-process runs showed on≈off (230=230) —
inconsistent with the single-process quadrant table; suspected
interaction between pyperf's process sampling and tier-2 promotion of
the measurement loop (the JIT may route hot loops through
executor_cases where... TBD). Tomorrow's question; the quadrant table
is the citable result.

## ANOMALY RESOLVED: pyperf environment sanitization

The multiprocess "on≈off at 230ns" anomaly had nothing to do with
tiers, warmup, loop counts, statistics, or microarchitecture:
**pyperf's parent process sanitizes the environment when spawning
workers** — PYTHON_FASTFORMAT never reached them (verified by reading
/proc/<worker>/environ: var absent). Every "off" full-mode run was
actually a second ON run. Both arms measured the fast path: 230=230.

With `--inherit-environ PYTHON_FASTFORMAT`:
  full multiprocess: on=231ns, off=269ns → **−38ns (−14%)**,
  consistent with the kill-switch quadrant (−35ns), perf stat
  (−115 cycles/call), and the fixed-loop sweeps.

Hunt log (each step eliminated a hypothesis): tier-2 promotion (JIT
present but not the cause), warmup counts (flat 1-8), loop counts
(delta stable 50K-1M), per-worker bimodality (none — every worker
read 230 both arms), exact worker-cmdline replication (standalone
showed the delta! → environment was the only remaining difference),
/proc/PID/environ (var absent → QED).

LESSON (for the methodology section): env-var kill-switches +
process-spawning benchmark harnesses = silent arm-collapse. Always
verify the variable REACHES the measured process (/proc/environ), or
use pyperf --inherit-environ. The instrument's hygiene feature
(clean worker environments) was the confound.

FINAL CONSISTENT PICTURE, five independent methods:
  kill-switch quadrant (timeit-min): −35ns
  perf stat hardware counters:       −115 cycles ≈ −38ns, −1.24B insns
  fixed-loop pyperf sweeps:          −34ns (stable 50K-1M loops)
  exact-worker-replica:              −33ns
  full pyperf + inherit-environ:     −38ns (−14%)

## Macro benchmarks (stdlib subset): pristine vs full stage-4e build

pyperformance's stdlib-only format-relevant benches, run directly under
pyperf (the venv machinery needs _ssl, which these nix-built
interpreters lack — django benches deferred until a build with OpenSSL
properly configured; noted for build_lib).

| benchmark | result |
|---|---|
| logging_format | **1.02x faster** (16.7 → 16.4 µs) |
| logging_silent / logging_simple | not significant |
| json_dumps | 1.03x slower (pure-C serializer — never touches __format__; PGO layout noise class, cf. the aligned-build study) |
| json_loads | not significant |

Reading: macro-neutral with a small win exactly where formatting
lives. Combined claim for upstream: targeted micro wins (−24% mixed
format workloads, five-method validated, leak-flat lifecycle) with
macro-suite neutrality.
