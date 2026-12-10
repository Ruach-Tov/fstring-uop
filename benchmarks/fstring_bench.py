#!/usr/bin/env python3
"""f-string / format-spec benchmark harness.

Methodology: Medayek (Ruach Tov Collective)
Purpose: Pin baselines for format-spec parse overhead before optimization.

ORACLE PROPERTIES:
  B1: f-string and bound-.format converge within noise for same spec+type
      (confirms parse-inside-__format__)
  B2: Spec complexity monotonicity (more spec features ≥ cost)
  B3: Float path dominated by dtoa not spec-parse for long precision
      (Amdahl ceiling check)
  B4: Cross-version 3.12 vs 3.13 deltas documented

WARMUP DISCIPLINE:
  - 3 warmup rounds discarded before measurement
  - 5 measurement rounds of N iterations each
  - Reports: min, mean, median, stdev, p95
  - Each cell run in its own timeit context (no cross-contamination)

ENVIRONMENT FINGERPRINT:
  - Python version + build
  - CPU model + core count
  - Governor/scaling
  - OS + kernel
  - Timestamp
"""

import sys
import os
import timeit
import statistics
import platform
import json
import datetime
from decimal import Decimal


# ============================================================
# Configuration
# ============================================================

WARMUP_ROUNDS = 3
MEASURE_ROUNDS = 5
ITERATIONS_PER_ROUND = 2_000_000  # 2M per round


# ============================================================
# Environment fingerprint
# ============================================================

def get_environment():
    """Capture environment for reproducibility."""
    env = {
        "python_version": sys.version,
        "python_executable": sys.executable,
        "platform": platform.platform(),
        "processor": platform.processor(),
        "cpu_count": os.cpu_count(),
        "timestamp": datetime.datetime.utcnow().isoformat() + "Z",
    }

    # Nix store path + build flags (PGO/LTO matter for formatter benchmarks)
    env["python_store_path"] = sys.executable
    try:
        import sysconfig
        config_args = sysconfig.get_config_var('CONFIG_ARGS') or ''
        env["python_pgo"] = 'pgo' in config_args.lower()
        env["python_lto"] = 'lto' in config_args.lower()
        env["python_config_args"] = config_args[:200]  # truncate
    except Exception:
        pass

    # CPU model from /proc/cpuinfo
    try:
        with open("/proc/cpuinfo") as f:
            for line in f:
                if "model name" in line:
                    env["cpu_model"] = line.split(":")[1].strip()
                    break
    except (FileNotFoundError, PermissionError):
        pass

    # Governor
    try:
        gov_path = "/sys/devices/system/cpu/cpu0/cpufreq/scaling_governor"
        with open(gov_path) as f:
            env["cpu_governor"] = f.read().strip()
    except (FileNotFoundError, PermissionError):
        env["cpu_governor"] = "unknown"

    return env


# ============================================================
# Benchmark definitions
# ============================================================

# Test values
FLOAT_VAL = 3.141592653589793
INT_VAL = 123456789
STR_VAL = "hello world"
DECIMAL_VAL = Decimal("3.141592653589793")

# Dynamic spec variables for G1
_SPEC_3F = ".3f"
_SPEC_D = "d"
_SPEC_6F = ".6f"

BENCHMARKS = {
    # --- FLOAT ---
    "float_no_spec": {
        "type": "float", "spec": "none",
        "fstring": lambda: f"{FLOAT_VAL}",
        "format_bound": lambda: format(FLOAT_VAL),
        "str_format": lambda: "{}".format(FLOAT_VAL),
        "percent": lambda: "%s" % FLOAT_VAL,
    },
    "float_precision_3f": {
        "type": "float", "spec": ".3f",
        "fstring": lambda: f"{FLOAT_VAL:.3f}",
        "format_bound": lambda: format(FLOAT_VAL, ".3f"),
        "str_format": lambda: "{:.3f}".format(FLOAT_VAL),
        "percent": lambda: "%.3f" % FLOAT_VAL,
    },
    "float_width_10_3f": {
        "type": "float", "spec": "10.3f",
        "fstring": lambda: f"{FLOAT_VAL:10.3f}",
        "format_bound": lambda: format(FLOAT_VAL, "10.3f"),
        "str_format": lambda: "{:10.3f}".format(FLOAT_VAL),
        "percent": lambda: "%10.3f" % FLOAT_VAL,
    },
    "float_fill_align": {
        "type": "float", "spec": "*>15.3f",
        "fstring": lambda: f"{FLOAT_VAL:*>15.3f}",
        "format_bound": lambda: format(FLOAT_VAL, "*>15.3f"),
        "str_format": lambda: "{:*>15.3f}".format(FLOAT_VAL),
        "percent": None,  # %-format can't do fill/align
    },
    "float_sign_thousands": {
        "type": "float", "spec": "+,.3f",
        "fstring": lambda: f"{FLOAT_VAL:+,.3f}",
        "format_bound": lambda: format(FLOAT_VAL, "+,.3f"),
        "str_format": lambda: "{:+,.3f}".format(FLOAT_VAL),
        "percent": None,
    },
    "float_long_precision_20f": {
        "type": "float", "spec": ".20f",
        "fstring": lambda: f"{FLOAT_VAL:.20f}",
        "format_bound": lambda: format(FLOAT_VAL, ".20f"),
        "str_format": lambda: "{:.20f}".format(FLOAT_VAL),
        "percent": lambda: "%.20f" % FLOAT_VAL,
    },

    # --- INT ---
    "int_no_spec": {
        "type": "int", "spec": "none",
        "fstring": lambda: f"{INT_VAL}",
        "format_bound": lambda: format(INT_VAL),
        "str_format": lambda: "{}".format(INT_VAL),
        "percent": lambda: "%d" % INT_VAL,
    },
    "int_width_15d": {
        "type": "int", "spec": "15d",
        "fstring": lambda: f"{INT_VAL:15d}",
        "format_bound": lambda: format(INT_VAL, "15d"),
        "str_format": lambda: "{:15d}".format(INT_VAL),
        "percent": lambda: "%15d" % INT_VAL,
    },
    "int_thousands": {
        "type": "int", "spec": ",d",
        "fstring": lambda: f"{INT_VAL:,d}",
        "format_bound": lambda: format(INT_VAL, ",d"),
        "str_format": lambda: "{:,d}".format(INT_VAL),
        "percent": None,
    },
    "int_hex": {
        "type": "int", "spec": "#x",
        "fstring": lambda: f"{INT_VAL:#x}",
        "format_bound": lambda: format(INT_VAL, "#x"),
        "str_format": lambda: "{:#x}".format(INT_VAL),
        "percent": lambda: "%#x" % INT_VAL,
    },

    # --- CEILING PROXY (%-fmt vs f-string: practical optimization ceiling) ---
    "CEILING_float_3f": {
        "type": "float", "spec": ".3f (ceiling)",
        "fstring": lambda: f"{FLOAT_VAL:.3f}",
        "percent": lambda: "%.3f" % FLOAT_VAL,
        "format_bound": None, "str_format": None,
    },
    "CEILING_int_d": {
        "type": "int", "spec": "d (ceiling)",
        "fstring": lambda: f"{INT_VAL:d}",
        "percent": lambda: "%d" % INT_VAL,
        "format_bound": None, "str_format": None,
    },
    "CEILING_str_s": {
        "type": "str", "spec": "s (ceiling)",
        "fstring": lambda: f"{STR_VAL}",
        "percent": lambda: "%s" % STR_VAL,
        "format_bound": None, "str_format": None,
    },

    # --- GUARD/DEOPT CELLS (G1-G6) ---

    # G1: Dynamic-stable spec (same object every call)
    "G1_dynamic_stable_float": {
        "type": "float", "spec": "dynamic-stable .3f",
        "fstring": lambda: f"{FLOAT_VAL:{_SPEC_3F}}",
        "format_bound": lambda: format(FLOAT_VAL, _SPEC_3F),
        "str_format": None, "percent": None,
    },
    "G1_dynamic_stable_int": {
        "type": "int", "spec": "dynamic-stable d",
        "fstring": lambda: f"{INT_VAL:{_SPEC_D}}",
        "format_bound": lambda: format(INT_VAL, _SPEC_D),
        "str_format": None, "percent": None,
    },

    # G2: Dynamic-unstable spec (alternating — deopt sentinel)
    "G2_dynamic_unstable_float": {
        "type": "float", "spec": "unstable .3f/.6f",
        "fstring": None,  # can't alternate in lambda easily
        "format_bound": None,  # handled by special runner
        "str_format": None, "percent": None,
    },

    # G3: Type-unstable site (alternating float/int)
    "G3_type_unstable": {
        "type": "mixed", "spec": "type-unstable",
        "fstring": None,  # handled by special runner
        "format_bound": None,
        "str_format": None, "percent": None,
    },

    # G5: Direct protocol — x.__format__('.3f')
    "G5_direct_float": {
        "type": "float", "spec": ".3f (direct)",
        "fstring": lambda: FLOAT_VAL.__format__(".3f"),
        "format_bound": lambda: format(FLOAT_VAL, ".3f"),
        "str_format": None, "percent": None,
    },
    "G5_direct_int": {
        "type": "int", "spec": "d (direct)",
        "fstring": lambda: INT_VAL.__format__("d"),
        "format_bound": lambda: format(INT_VAL, "d"),
        "str_format": None, "percent": None,
    },

    # G6: bool/None __format__
    "G6_bool": {
        "type": "bool", "spec": "none",
        "fstring": lambda: f"{True}",
        "format_bound": lambda: format(True),
        "str_format": None, "percent": None,
    },
    "G6_none": {
        "type": "None", "spec": "none",
        "fstring": lambda: f"{None}",
        "format_bound": lambda: format(None),
        "str_format": None, "percent": None,
    },

    # --- STR ---
    "str_no_spec": {
        "type": "str", "spec": "none",
        "fstring": lambda: f"{STR_VAL}",
        "format_bound": lambda: format(STR_VAL),
        "str_format": lambda: "{}".format(STR_VAL),
        "percent": lambda: "%s" % STR_VAL,
    },
    "str_width_20": {
        "type": "str", "spec": "20s",
        "fstring": lambda: f"{STR_VAL:20}",
        "format_bound": lambda: format(STR_VAL, "20"),
        "str_format": lambda: "{:20}".format(STR_VAL),
        "percent": lambda: "%-20s" % STR_VAL,
    },
    "str_fill_center": {
        "type": "str", "spec": "*^30",
        "fstring": lambda: f"{STR_VAL:*^30}",
        "format_bound": lambda: format(STR_VAL, "*^30"),
        "str_format": lambda: "{:*^30}".format(STR_VAL),
        "percent": None,
    },
}


# ============================================================
# Runner
# ============================================================

def bench_one(fn, n_iters, n_warmup, n_rounds):
    """Run one benchmark with warmup discipline.

    Returns dict with min, mean, median, stdev, p95, all_ns.
    """
    # Warmup — discard
    for _ in range(n_warmup):
        timeit.timeit(fn, number=n_iters)

    # Measurement
    times_s = []
    for _ in range(n_rounds):
        t = timeit.timeit(fn, number=n_iters)
        times_s.append(t)

    # Convert to ns/op
    times_ns = [t / n_iters * 1e9 for t in times_s]

    return {
        "min_ns": min(times_ns),
        "mean_ns": statistics.mean(times_ns),
        "median_ns": statistics.median(times_ns),
        "stdev_ns": statistics.stdev(times_ns) if len(times_ns) > 1 else 0,
        "p95_ns": sorted(times_ns)[int(len(times_ns) * 0.95)] if len(times_ns) >= 20 else max(times_ns),
        "rounds": times_ns,
        "n_iters": n_iters,
    }


def run_special_cells(n_iters, n_warmup, n_rounds):
    """Run G2/G3/G4 cells that need custom loops."""
    results = {}

    # G2: Dynamic-unstable spec (alternating .3f/.6f)
    specs = [_SPEC_3F, _SPEC_6F]
    def g2_fn():
        x = FLOAT_VAL
        s = specs
        for i in range(100):
            format(x, s[i & 1])

    print(f"  [G2] dynamic_unstable_float...", end=" ", flush=True)
    r = bench_one(lambda: g2_fn(), n_iters // 100, n_warmup, n_rounds)
    results["G2_dynamic_unstable_float"] = {
        "type": "float", "spec": "unstable .3f/.6f",
        "methods": {"format_bound": r},
    }
    print(f"{r['mean_ns']:.1f} ns/op (±{r['stdev_ns']:.1f})")

    # G3: Type-unstable (alternating float/int)
    vals = [FLOAT_VAL, INT_VAL]
    def g3_fn():
        v = vals
        for i in range(100):
            format(v[i & 1], _SPEC_D if isinstance(v[i & 1], int) else _SPEC_3F)

    print(f"  [G3] type_unstable...", end=" ", flush=True)
    r = bench_one(lambda: g3_fn(), n_iters // 100, n_warmup, n_rounds)
    results["G3_type_unstable"] = {
        "type": "mixed", "spec": "type-unstable",
        "methods": {"format_bound": r},
    }
    print(f"{r['mean_ns']:.1f} ns/op (±{r['stdev_ns']:.1f})")

    # G4: Multi-field templates (2, 4, 8 interpolations)
    for n_fields in [2, 4, 8]:
        x = FLOAT_VAL
        if n_fields == 2:
            fn_fs = lambda: f"{x:.3f} {x:.3f}"
            fn_sf = lambda: "{:.3f} {:.3f}".format(x, x)
        elif n_fields == 4:
            fn_fs = lambda: f"{x:.3f} {x:.3f} {x:.3f} {x:.3f}"
            fn_sf = lambda: "{:.3f} {:.3f} {:.3f} {:.3f}".format(x, x, x, x)
        else:
            fn_fs = lambda: f"{x:.3f} {x:.3f} {x:.3f} {x:.3f} {x:.3f} {x:.3f} {x:.3f} {x:.3f}"
            fn_sf = lambda: "{:.3f} {:.3f} {:.3f} {:.3f} {:.3f} {:.3f} {:.3f} {:.3f}".format(x, x, x, x, x, x, x, x)

        name = f"G4_multi_{n_fields}field"
        results[name] = {"type": "float", "spec": f"{n_fields}-field .3f", "methods": {}}

        print(f"  [G4] {name} fstring...", end=" ", flush=True)
        r = bench_one(fn_fs, n_iters, n_warmup, n_rounds)
        results[name]["methods"]["fstring"] = r
        print(f"{r['mean_ns']:.1f} ns/op (±{r['stdev_ns']:.1f})")

        print(f"  [G4] {name} str_format...", end=" ", flush=True)
        r = bench_one(fn_sf, n_iters, n_warmup, n_rounds)
        results[name]["methods"]["str_format"] = r
        print(f"{r['mean_ns']:.1f} ns/op (±{r['stdev_ns']:.1f})")

    return results


def run_all():
    """Run all benchmarks, return structured results."""
    env = get_environment()
    results = {}

    methods = ["fstring", "format_bound", "str_format", "percent"]
    total = sum(1 for b in BENCHMARKS.values() for m in methods if b.get(m) is not None)
    done = 0

    for name, bench in BENCHMARKS.items():
        results[name] = {
            "type": bench["type"],
            "spec": bench["spec"],
            "methods": {},
        }
        for method in methods:
            fn = bench.get(method)
            if fn is None:
                continue
            done += 1
            print(f"  [{done}/{total}] {name}.{method}...", end=" ", flush=True)
            r = bench_one(fn, ITERATIONS_PER_ROUND, WARMUP_ROUNDS, MEASURE_ROUNDS)
            results[name]["methods"][method] = r
            print(f"{r['mean_ns']:.1f} ns/op (±{r['stdev_ns']:.1f})")

    # Run special cells (G2/G3/G4)
    special = run_special_cells(ITERATIONS_PER_ROUND, WARMUP_ROUNDS, MEASURE_ROUNDS)
    results.update(special)

    return {"environment": env, "config": {
        "warmup_rounds": WARMUP_ROUNDS,
        "measure_rounds": MEASURE_ROUNDS,
        "iterations_per_round": ITERATIONS_PER_ROUND,
    }, "results": results}


# ============================================================
# Output
# ============================================================

def print_table(data):
    """Print a human-readable results table."""
    results = data["results"]
    env = data["environment"]

    print("\n" + "=" * 80)
    print("f-string / format-spec BENCHMARK RESULTS")
    print("=" * 80)
    print(f"Python:  {env['python_version'].split()[0]}")
    print(f"CPU:     {env.get('cpu_model', 'unknown')}")
    print(f"Cores:   {env.get('cpu_count', '?')}")
    print(f"Time:    {env['timestamp']}")
    print(f"Config:  {data['config']['iterations_per_round']//1_000_000}M iters × "
          f"{data['config']['measure_rounds']} rounds, "
          f"{data['config']['warmup_rounds']} warmup")
    print("=" * 80)

    # Header
    print(f"\n{'Benchmark':<30} {'f-string':>10} {'format()':>10} "
          f"{'str.format':>10} {'%-fmt':>10}  B1-delta")
    print("-" * 92)

    for name, bench in results.items():
        methods = bench["methods"]
        vals = {}
        for m in ["fstring", "format_bound", "str_format", "percent"]:
            if m in methods:
                vals[m] = f"{methods[m]['mean_ns']:.1f}"
            else:
                vals[m] = "—"

        # B1 check: fstring vs format_bound delta
        b1 = ""
        if "fstring" in methods and "format_bound" in methods:
            fs = methods["fstring"]["mean_ns"]
            fb = methods["format_bound"]["mean_ns"]
            delta_pct = (fs - fb) / fb * 100
            b1 = f"{delta_pct:+.1f}%"

        print(f"{name:<30} {vals['fstring']:>10} {vals['format_bound']:>10} "
              f"{vals['str_format']:>10} {vals['percent']:>10}  {b1}")

    # B2 check: monotonicity
    print("\n--- Oracle Checks ---")
    # Float spec complexity: none < .3f < 10.3f < *>15.3f < +,.3f
    float_specs = ["float_no_spec", "float_precision_3f", "float_width_10_3f",
                   "float_fill_align", "float_sign_thousands"]
    fs_times = []
    for s in float_specs:
        if s in results and "fstring" in results[s]["methods"]:
            fs_times.append((s, results[s]["methods"]["fstring"]["mean_ns"]))

    monotonic = all(fs_times[i][1] <= fs_times[i+1][1] * 1.1  # 10% tolerance
                    for i in range(len(fs_times)-1))
    print(f"B2 (spec complexity monotonicity): {'PASS' if monotonic else 'FAIL'}")
    for s, t in fs_times:
        print(f"    {s}: {t:.1f} ns")

    # B3: long precision dominated by dtoa
    if "float_precision_3f" in results and "float_long_precision_20f" in results:
        short = results["float_precision_3f"]["methods"]["fstring"]["mean_ns"]
        long = results["float_long_precision_20f"]["methods"]["fstring"]["mean_ns"]
        overhead_ratio = long / short
        print(f"B3 (Amdahl/dtoa ceiling): .3f={short:.1f}ns, .20f={long:.1f}ns, "
              f"ratio={overhead_ratio:.2f}x — "
              f"{'dtoa-dominated (ceiling bounded)' if overhead_ratio > 1.5 else 'parse-dominated (optimization headroom)'}")


def main():
    print("f-string benchmark harness — Medayek methodology")
    print(f"Python {sys.version}")
    print()

    data = run_all()
    print_table(data)

    # Save JSON
    out_path = os.path.join(os.path.dirname(__file__), "results.json")
    with open(out_path, "w") as f:
        json.dump(data, f, indent=2)
    print(f"\nFull results saved to {out_path}")


if __name__ == "__main__":
    main()
