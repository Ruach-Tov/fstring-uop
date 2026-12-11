
## The fork (buildable branches)

Working CPython branches live at **github.com/Ruach-Tov/cpython**:
- `fastformat-empty-spec-float` — the 3-line PyObject_Format float
  fast path (bare `f"{x}"`: −17%, at the str() floor)
- `fastformat-with-spec-static` — stacked: the FORMAT_WITH_SPEC float
  fast path + PYTHON_FASTFORMAT kill-switch + visibility fixes
  (spec'd float formatting: −35-38ns, −12-14%, five methods)

Agents: build with `scripts/build_lib.sh` (`build_cpython_pgo`) for
guarded PGO builds with completion notifications.
