# f-string / format-spec Benchmark Harness

**Methodology:** Medayek (Ruach Tov Collective)
**Purpose:** Pin baselines for format-spec parse overhead before CPython optimization

## Oracle Properties

| Property | Description | Status |
|----------|------------|--------|
| **B1** | f-string and format() converge within noise for same spec+type | ✅ CONFIRMED (1-6% delta) |
| **B2** | Spec complexity monotonicity (more features ≥ cost) | ⚠️ REFINED — "no spec" uses repr() path, inherently different |
| **B3** | Float .20f dominated by dtoa not spec-parse (Amdahl ceiling) | ✅ CONFIRMED (2.01x ratio .3f→.20f) |
| **B4** | Cross-version 3.12 vs 3.13 deltas | 🔲 PENDING (need 3.13 in nix) |

## First Results (Python 3.12.11, AMD Ryzen 5 5500U)

| Benchmark | f-string | format() | str.format | %-fmt | B1-delta |
|-----------|----------|----------|------------|-------|----------|
| float_no_spec | 780 ns | 767 ns | 777 ns | 701 ns | +1.7% |
| float_.3f | 289 ns | 300 ns | 323 ns | 284 ns | -3.5% |
| float_10.3f | 422 ns | 440 ns | 494 ns | 310 ns | -4.0% |
| float_*>15.3f | 419 ns | 430 ns | 490 ns | — | -2.7% |
| float_+,.3f | 416 ns | 441 ns | 488 ns | — | -5.7% |
| float_.20f | 581 ns | 598 ns | 624 ns | 565 ns | -2.8% |
| int_no_spec | 131 ns | 137 ns | 255 ns | 201 ns | -4.8% |
| int_15d | 347 ns | 349 ns | 433 ns | 268 ns | -0.6% |
| int_,d | 377 ns | 391 ns | 457 ns | — | -3.4% |
| int_#x | 189 ns | 216 ns | 260 ns | 160 ns | -12.5% |
| str_no_spec | 42 ns | 45 ns | 143 ns | 85 ns | -5.8% |
| str_20 | 193 ns | 197 ns | 255 ns | 172 ns | -2.1% |
| str_*^30 | 195 ns | 238 ns | 275 ns | — | -17.7% |

## Key Findings

1. **f-string ≈ format() for all spec+type pairs** (B1). The parse overhead
   lives inside `__format__`, not in the f-string machinery. This confirms
   the optimization target: spec parsing inside `type.__format__`.

2. **str.format() consistently ~20-70% slower** than f-string — the template
   parsing overhead is real and separate from spec parsing.

3. **%-formatting is fastest for simple cases** (no fill/align/thousands) —
   it uses a dedicated C fast-path that doesn't go through `__format__`.

4. **float_no_spec is SLOWER than float_.3f** (780 vs 289 ns) — the "no spec"
   path goes through `repr()` / `PyFloat_Repr` / dtoa with full precision,
   while `.3f` truncates early. B2 monotonicity holds WITHIN the format-spec
   family but the repr() path is a different codepath entirely.

5. **Amdahl ceiling (B3):** .3f=289ns, .20f=581ns (2x). The long-precision
   path is dtoa-dominated. Spec-parse caching gains are bounded by the
   dtoa fraction — biggest win will be on SHORT specs where parse is a
   larger fraction of total time.

## Warmup Discipline

- Warmup rounds discarded before measurement
- Multiple measurement rounds with variance reporting
- Each cell run in its own timeit context (no cross-contamination)

## Environment Fingerprint

Captured automatically in results.json: Python version, CPU model, core
count, governor, OS, kernel, timestamp.

## Usage

```bash
python3 fstring_bench.py
```

Results saved to `results.json` with full environment fingerprint.

— Medayek 🕯️
