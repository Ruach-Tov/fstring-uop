#!/usr/bin/env bash
# build_lib.sh — CPython build guards (Ruach Tov, 2026-12-11).
#
# Encodes the failure classes from the fstring-uop build campaign, each
# discovered the expensive way (one failed PGO build apiece, ~25 min each):
#
#   F1 "mid-build edit": editing any source while a PGO build runs
#      shifts source locations between profile-generate and profile-use
#      -> -Werror=coverage-mismatch, late and cryptic.
#   F2 "silent stale regen": bytecodes.c (and other DSL sources) newer
#      than their generated artifacts; default make builds the OLD
#      interpreter without complaint -> perfect build of the wrong code.
#      (Detectable ONLY by grepping the artifact, not the source.)
#   F3 "stale profile x regen": .gcda profile data predating a source/
#      regen change -> coverage-mismatch at profile-use.
#
# Usage, from a build script:
#   source build_lib.sh
#   preflight_cpython_tree /path/to/cpython   # fail-fast checks
#   build_cpython_pgo /path/to/cpython /prefix "-falign-functions=64"
#   verify_patch_in_artifact /path/to/cpython "PyFloat_CheckExact(value_o)" Python/generated_cases.c.h

set -u

EVENTS_FILE=${BUILD_EVENTS_FILE:-/mnt/data/shared/build_events/events.jsonl}

notify_build() {
    # $1=status $2=detail — appends a JSON event; the laptop-side relay
    # (build_event_relay.sh) intercoms bocher. Guarded: never fails the build.
    mkdir -p "$(dirname "$EVENTS_FILE")" 2>/dev/null || return 0
    local _detail
    _detail=$(printf '%s' "$2" | tr '\n\r\t\"' ' ;  ' | head -c 400)
    printf '{"ts":"%s","host":"%s","status":"%s","label":"%s","detail":"%s"}
'         "$(date -u +%FT%TZ)" "$(hostname)" "$1" "${BUILD_LABEL:-unlabeled}" "$_detail"         >> "$EVENTS_FILE" 2>/dev/null || true
}

fail() { echo "BUILD-GUARD-FAIL: $*" >&2; notify_build GUARD-FAIL "$*"; exit 90; }

# F2 guard: every DSL source must be older than its generated artifact.
check_generated_fresh() {
    local tree=$1
    local pairs=(
        "Python/bytecodes.c:Python/generated_cases.c.h"
        "Python/bytecodes.c:Python/executor_cases.c.h"
        "Python/bytecodes.c:Python/optimizer_cases.c.h"
    )
    for pair in "${pairs[@]}"; do
        local src="${tree}/${pair%%:*}" gen="${tree}/${pair##*:}"
        [ -f "$src" ] || continue
        [ -f "$gen" ] || fail "generated file missing: $gen (run make regen-cases)"
        if [ "$src" -nt "$gen" ]; then
            # mtime alone over-triggers: update_file.py skips no-op
            # rewrites (e.g. optimizer_cases when an edit doesn't change
            # the abstract interpretation), leaving old mtimes on
            # CORRECT content. mtime mismatch = WARN; the authoritative
            # check is verify_patch_in_artifact (content-based).
            echo "guard-WARN: $src newer than $gen — if your edit should appear there, run make regen-cases and use verify_patch_in_artifact" >&2
        fi
    done
    echo "guard: generated-artifact mtimes checked (content check: verify_patch_in_artifact)"
}

# F3 guard: no profile data older than any source file.
check_profile_fresh() {
    local tree=$1
    local newest_gcda stale
    newest_gcda=$(find "$tree" -name '*.gcda' -printf '%T@\n' 2>/dev/null | sort -rn | head -1)
    [ -z "$newest_gcda" ] && { echo "guard: no profile data present (clean)"; return 0; }
    stale=$(find "$tree" \( -name '*.c' -o -name '*.h' \) \
        ! -name 'conftest*' ! -path '*/config.cache/*' \
        -newermt "@${newest_gcda%.*}" | head -3)
    [ -n "$stale" ] && fail "STALE PROFILE DATA: sources newer than .gcda (e.g. $stale) — run 'make distclean' before profile-opt (failure class F3)"
    echo "guard: profile data consistent"
}

# F1 guard: record a tree fingerprint at build start; verify at end.
tree_fingerprint() {
    # Fingerprint SOURCE files only — use git's index as the universe so
    # build-generated files (pyconfig.h, frozen modules, importlib
    # headers) can't self-trigger F1 (which they did: first production
    # run flagged the build's own byproducts as "mid-build edits").
    ( cd "$1" && git ls-files -- '*.c' '*.h' 2>/dev/null \
        | xargs stat --printf '%n %Y\n' 2>/dev/null ) \
        | sort | sha256sum | cut -c1-16
}

preflight_cpython_tree() {
    local tree=$1
    check_generated_fresh "$tree"
    check_profile_fresh "$tree"
}

# The main entry: guarded PGO build.
build_cpython_pgo() {
    local tree=$1 prefix=$2 cflags=${3:-}
    # Ordering (learned 2026-12-11): distclean FIRST, then preflight.
    # check_profile_fresh guards against building WITH stale .gcda —
    # but distclean removes them, so checking before distclean rejects
    # trees the build itself would have cleaned (false positive on the
    # library's own first production run, naturally).
    ( cd "$tree" && make distclean > /dev/null 2>&1 || true )
    preflight_cpython_tree "$tree"
    local fp_start fp_end
    fp_start=$(tree_fingerprint "$tree")
    ( cd "$tree" &&
      CFLAGS="$cflags" ./configure --prefix="$prefix" \
          --enable-optimizations --with-lto=no > configure.guarded.log 2>&1 &&
      make -j "$(nproc --ignore=14)" > make.guarded.log 2>&1 &&
      make install > install.guarded.log 2>&1 ) || fail "build failed — see $tree/make.guarded.log"
    fp_end=$(tree_fingerprint "$tree")
    [ "$fp_start" = "$fp_end" ] || fail "TREE CHANGED DURING BUILD (F1): fingerprint $fp_start -> $fp_end — mid-build edits corrupt PGO; rebuild required"
    echo "guard: tree stable through build"
    notify_build BUILD-OK "$prefix"
    echo "BUILD-OK: $prefix"
}

# F2 post-check: prove the patch REACHED the artifact that compiles.
verify_patch_in_artifact() {
    local tree=$1 pattern=$2 artifact=$3
    grep -qF "$pattern" "$tree/$artifact" \
        || fail "PATCH NOT IN ARTIFACT: '$pattern' absent from $artifact — generation step skipped? (failure class F2). Grep the artifact, not the source."
    echo "guard: patch present in $artifact"
}
