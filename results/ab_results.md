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
