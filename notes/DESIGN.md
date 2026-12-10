# fstring-uop: eliminating redundant work in CPython string formatting

**Ruach Tov Collective, Dec 2026.** Sequencing per Heath: (1) spec-parse
cache first (small, self-contained, proves the plumbing), (2) __format__
call-site dispatch specialization second (the bigger win: 16.6% vs 7.5%
of cycles per Medayek's perf attribution on 3.12.11).

## Measured ground truth (Medayek's harness + perf attribution)

float.__format__(x, '.3f') cycle budget, 7,698 samples:
  method dispatch (dict lookups)  16.6%   ← stage-2 target
  allocator (malloc+free)         15.5%
  dtoa cluster                    13.3%   (irreducible for floats)
  spec parse (parse_internal_...)  7.5%   ← stage-1 target (this patch)
  eval loop                        7.6%
  __tls_get_addr                   7.6%

Mirror lesson (Heath): %-formatting ties f-strings NOT because parse is
free but because BOTH pay it — end-to-end proxies can't attribute;
perf can.

## Stage 1 design: InternalFormatSpec cache

SITE: Python/formatter_unicode.c. parse_internal_render_format_spec
fills a 9-field POD (InternalFormatSpec) from the spec string on EVERY
call. At f-string sites the spec is a code-object constant (interned,
pointer-stable).

CACHE: 128-entry direct-mapped, file-static:
  key:   (PyObject* spec, char default_type)  [+ start/end == full span]
  guard: exact unicode compare on hit (specs are tiny; memcmp of a few
         bytes — sound even against pointer reuse of non-interned specs)
  value: InternalFormatSpec (72 bytes) memcpy'd out
  index: (((uintptr_t)spec) >> 4) & 127  xor'd with default_type

INVALIDATION: none needed — the cache never stores derived pointers,
only POD; a false pointer-collision is caught by the string compare;
specs are immutable unicode objects while referenced... CAVEAT: a freed
spec's address reused by a NEW spec with IDENTICAL text would hit the
cached entry — and that is CORRECT (same text ⟹ same parse). Deleted
text + same pointer + different text fails the compare ⟹ reparse.
Sound by construction.

EXPECTED WIN: ~7% on short-spec float paths; larger on int/str where
dtoa doesn't dominate. Validated vs Medayek's harness before any
upstream motion.

## Stage 2 (after stage 1 lands): FORMAT_WITH_SPEC specialization

3.13+ adaptive/JIT: specialize stable-type call sites to skip the
__format__ dict lookup (16.6%) — resolved function pointer + cached
spec struct frozen at warmup. Design doc TBD after stage-1 numbers.

## G-series findings (Medayek, Dec 10) — the design-settling numbers

- **G5 DISPATCH ISOLATED END-TO-END**: `format(x,'.3f')` = 297ns vs
  direct `x.__format__('.3f')` = 204ns → **93ns dispatch overhead
  (31%)**; int: 84ns (35%). Confirms perf attribution's 16.6%
  dict-lookup finding by independent method. THE specializing-uop win
  lives in this gap — stage 2 is the headline, as Heath sequenced.
- **G1/G2 guard economics**: dynamic-stable ≈ constant-spec today
  (295ns) — post-specialization, guard-hit must stay ≤ this; G2
  alternating-spec (294ns) is the REGRESSION SENTINEL — deopt storms
  must not exceed baseline.
- **G3 type-instability sentinel**: 354ns baseline.
- **G4 SURPRISE — str.format beats f-strings multi-field** (8 fields:
  1738ns vs 2127ns, 18%): BUILD_STRING's per-segment writer overhead
  scales worse than template-parse-once + single writer. Two
  implications: (a) a potential SEPARATE upstream finding/issue
  (f-strings are supposed to be the fast path!); (b) multi-field
  f-string sites may want a fused writer uop eventually — out of scope
  for stages 1-2, noted for stage 3.
- **G6 breadth**: bool=139ns, None=158ns (object.__format__ fallback).
