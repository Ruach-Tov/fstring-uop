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
