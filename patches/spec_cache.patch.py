import sys
f = sys.argv[1]
src = open(f).read()

# 1. Add cache structures before the parse function:
old_anchor = '''/*
  ptr points to the start of the format_spec, end points just past its end.
  fills in format with the parsed information.
  returns 1 on success, 0 on failure.
  if failure, sets the exception
*/
static int
parse_internal_render_format_spec(PyObject *obj,'''
cache_code = '''/* ── RUACH-TOV STAGE-1 INSTRUMENT: InternalFormatSpec cache ──
   Measurement prototype: direct-mapped cache keyed on (spec object
   pointer, default_type), guarded by exact text compare on hit.
   Sound under pointer reuse: identical text ⟹ identical parse;
   different text at same pointer fails the compare ⟹ reparse.
   Stats exported via _format_spec_cache_stats() for the harness. */
#define SPEC_CACHE_SIZE 128
typedef struct {
    PyObject *spec;          /* key: borrowed pointer, NEVER deref'd
                                without text verification */
    char default_type;
    char default_align;
    Py_ssize_t start, end;
    /* guard: a copy of the spec text (specs are tiny) */
    Py_UCS4 text[16];
    Py_ssize_t text_len;     /* -1 = empty slot; >16 chars = uncacheable */
    InternalFormatSpec parsed;
} SpecCacheEntry;

static SpecCacheEntry spec_cache[SPEC_CACHE_SIZE];
static unsigned long long spec_cache_hits = 0;
static unsigned long long spec_cache_misses = 0;
static unsigned long long spec_cache_uncacheable = 0;

static inline Py_ssize_t
spec_cache_index(PyObject *spec, char default_type)
{
    return ((((uintptr_t)spec) >> 4) ^ (uintptr_t)default_type)
           & (SPEC_CACHE_SIZE - 1);
}

/*
  ptr points to the start of the format_spec, end points just past its end.
  fills in format with the parsed information.
  returns 1 on success, 0 on failure.
  if failure, sets the exception
*/
static int
parse_internal_render_format_spec(PyObject *obj,'''
assert src.count(old_anchor) == 1
src = src.replace(old_anchor, cache_code)

# 2. Add lookup at function entry + fill on success. The function body
#    starts after the signature; find the opening:
old_entry = '''{
    Py_ssize_t pos = start;
    int kind = PyUnicode_KIND(format_spec);
    const void *data = PyUnicode_DATA(format_spec);'''
new_entry = '''{
    Py_ssize_t pos = start;
    int kind = PyUnicode_KIND(format_spec);
    const void *data = PyUnicode_DATA(format_spec);

    /* ── stage-1 cache lookup ── */
    Py_ssize_t spec_len = end - start;
    Py_ssize_t ci = -1;
    if (spec_len <= 16) {
        ci = spec_cache_index(format_spec, default_type);
        SpecCacheEntry *e = &spec_cache[ci];
        if (e->text_len == spec_len && e->spec == format_spec
            && e->default_type == default_type
            && e->default_align == default_align
            && e->start == start && e->end == end) {
            /* verify text guard */
            int ok = 1;
            for (Py_ssize_t i = 0; i < spec_len; i++) {
                if (e->text[i] != PyUnicode_READ(kind, data, start + i)) {
                    ok = 0; break;
                }
            }
            if (ok) {
                spec_cache_hits++;
                *format = e->parsed;
                return 1;
            }
        }
        spec_cache_misses++;
    } else {
        spec_cache_uncacheable++;
    }
    /* ── end cache lookup; fall through to parse ── */'''
assert src.count(old_entry) == 1
src = src.replace(old_entry, new_entry)

# 3. Fill the cache at every successful return. The function's success
#    exits: find 'return 1;' occurrences within this function... safer:
#    rename the function to _uncached and add a caching wrapper.
#    SIMPLER: patch the single final 'return 1;' — check how many:
# Actually: wrap instead. Rename original, add wrapper:
src = src.replace('''static int
parse_internal_render_format_spec(PyObject *obj,''',
'''static int
parse_internal_render_format_spec_impl(PyObject *obj,''', 1)

# the lookup code we injected is now inside _impl — WRONG. Move approach:
# revert strategy: keep lookup in impl? No — cleanest: the wrapper does
# lookup + call impl + fill. Rebuild: undo entry injection by replacing
# back:
src = src.replace(new_entry, old_entry)

wrapper = '''static int
parse_internal_render_format_spec_impl(PyObject *obj,'''
assert src.count(wrapper) == 1

# add wrapper AFTER the impl function. Find the impl's end: the function
# ends before '/* Do the padding...' comment? Locate next top-level fn:
anchor2 = '''/* Do the padding, and return a pointer to where the caller-supplied
   content goes. */'''
assert src.count(anchor2) == 1
wrapper_fn = '''static int
parse_internal_render_format_spec(PyObject *obj,
                                  PyObject *format_spec,
                                  Py_ssize_t start, Py_ssize_t end,
                                  InternalFormatSpec *format,
                                  char default_type,
                                  char default_align)
{
    Py_ssize_t spec_len = end - start;
    int kind = PyUnicode_KIND(format_spec);
    const void *data = PyUnicode_DATA(format_spec);

    if (spec_len > 16) {
        spec_cache_uncacheable++;
        return parse_internal_render_format_spec_impl(
            obj, format_spec, start, end, format,
            default_type, default_align);
    }

    Py_ssize_t ci = spec_cache_index(format_spec, default_type);
    SpecCacheEntry *e = &spec_cache[ci];
    if (e->text_len == spec_len && e->spec == format_spec
        && e->default_type == default_type
        && e->default_align == default_align
        && e->start == start && e->end == end) {
        int ok = 1;
        for (Py_ssize_t i = 0; i < spec_len; i++) {
            if (e->text[i] != PyUnicode_READ(kind, data, start + i)) {
                ok = 0; break;
            }
        }
        if (ok) {
            spec_cache_hits++;
            *format = e->parsed;
            return 1;
        }
    }
    spec_cache_misses++;
    if (!parse_internal_render_format_spec_impl(
            obj, format_spec, start, end, format,
            default_type, default_align))
        return 0;
    /* fill */
    e->spec = format_spec;
    e->default_type = default_type;
    e->default_align = default_align;
    e->start = start;
    e->end = end;
    e->text_len = spec_len;
    for (Py_ssize_t i = 0; i < spec_len; i++)
        e->text[i] = PyUnicode_READ(kind, data, start + i);
    e->parsed = *format;
    return 1;
}

/* Do the padding, and return a pointer to where the caller-supplied
   content goes. */'''
src = src.replace(anchor2, wrapper_fn)

open(f, 'w').write(src)
print('patch applied')
