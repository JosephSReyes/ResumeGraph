---
spec: 8
title: JD history archive
status: done
---

# Spec 08 — JD History Archive

**Phase:** 8 (post-build enhancement) · **Effort:** S
**Depends on:** spec 06 (execution pipeline — this spec hooks into `main.py`'s existing read/slug
logic; no other spec touched)

## 1 Why now

`main.py` reads the target JD from one fixed, gitignored path, `jds/target_jd.txt`, and every run
overwrites it with whatever the candidate pastes in next. There is no second copy anywhere — not in
git (real JDs are gitignored on purpose, spec 06/README's privacy stance), not in `output/`, not
anywhere else. The moment the candidate pastes a new JD in to start the next application, the
previous one is gone. The candidate asked to keep past JDs "just in case" (e.g. to revisit which
posting a given `output/resume_*.docx` was actually tailored against) — nothing in the system
currently makes that possible.

## 2 What

1. Every real run of `main.py` copies the JD it just read into a new, timestamped file under
   `jds/archive/` before doing anything else with it — so an archive entry exists even if the run
   later fails validation or errors out in the graph.
2. The archive file name reuses `main.py`'s existing `_slugify` helper (already used for
   `output/resume_<slug>_<date>.docx`) plus a full timestamp, so an archived JD and the
   resume/cover-letter it produced are trivially matchable by eye.
3. `jds/archive/` is gitignored, consistent with `jds/target_jd.txt` itself (real JDs are private
   candidate data, per specs/README.md's conventions section) — an empty `.gitkeep` keeps the
   directory present in a fresh checkout.

### OUT of scope (load-bearing — do not silently expand)

- **A CLI flag, retention policy, or pruning job.** No "keep last N" logic, no expiry, no dedup
  against identical past content. The candidate manages their own archive folder by hand if it ever
  gets large — consistent with `main.py`'s existing "no CLI flags, no config" stance (spec 06).
- **Reading from the archive.** This spec only writes to it. Nothing in `main.py` or elsewhere reads
  an archived JD back in; re-running against an old posting is done by the candidate manually copying
  a file back to `jds/target_jd.txt`.
- **Any change to `jds/target_jd.txt`'s role as the single fixed input path**, or to the output
  filename scheme in `output/`. This spec adds a side-effect write, nothing else.
- **Structured metadata (JSON sidecar, DB, index file) linking archive entries to output files.** The
  shared slug plus adjacent timestamps is the whole linkage mechanism; anything richer is speculative
  until a real need for querying the archive programmatically shows up.

## 3 Design

Reuse `_slugify` (already defined in `main.py`) unchanged. Add one small helper:

```python
ARCHIVE_DIR = "jds/archive"

def _archive_jd(jd_text: str, slug: str) -> str:
    os.makedirs(ARCHIVE_DIR, exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = os.path.join(ARCHIVE_DIR, f"{slug}_{timestamp}.txt")
    with open(path, "w", encoding="utf-8") as f:
        f.write(jd_text)
    return path
```

Called from `main()` right after `_read_jd` succeeds (before `graph.invoke`), using the same
`first_line`/`slug` computation `main()` already does for the output filenames — moved earlier in
`main()` so both the archive call and the later `output/` filenames share one slug computation
instead of two. Full `HHMMSS` timestamp (not just the date `output/` uses) is deliberate: unlike
`output/`, which overwrites a same-day re-run's resume on purpose, every archive write must survive
as a distinct file even across same-day re-runs, since the whole point is not losing a prior JD.

No dedup, no hashing, no "skip if identical to last write" — two runs against the same posting on the
same day simply produce two nearly-identical archive files a few seconds apart, which is harmless and
simpler than a comparison step.

## 4 Implementation plan

1. Add `ARCHIVE_DIR` constant and `_archive_jd` helper to `main.py`.
2. In `main()`, move the `first_line`/`slug` computation up to immediately after `_read_jd` returns,
   call `_archive_jd(jd_text, slug)` there, and reuse that same `slug` variable later for the
   `output/` filenames (no behavior change to the output filenames themselves).
3. Create `jds/archive/.gitkeep` and add `jds/archive/*.txt` to `.gitignore` (mirroring the existing
   `jds/target_jd.txt` line), keeping `.gitkeep` itself tracked.
4. Run the real pipeline once against the real `jds/target_jd.txt` and confirm a new archive file
   appears with the expected name shape.
5. Run it a second time immediately after (same JD) and confirm both archive files exist side by
   side — proves the timestamp, not the slug alone, is what prevents overwrite.

## 5 Acceptance criteria

- [ ] A real run of `python main.py` produces a new file under `jds/archive/` whose content is
  byte-identical to `jds/target_jd.txt` at the time of that run.
- [ ] The archived filename matches `<slug>_<YYYYMMDD_HHMMSS>.txt` where `<slug>` is exactly what
  `_slugify` produces for that JD's first non-empty line (same value used in that run's
  `output/resume_<slug>_<date>.docx`).
- [ ] Two consecutive real runs against an unchanged `jds/target_jd.txt` produce two distinct archive
  files (different timestamps), neither overwriting the other.
- [ ] `jds/archive/` is absent from `git status` output after a real run (gitignored), while
  `jds/archive/.gitkeep` itself remains tracked.
- [ ] The archive write happens even when the run is interrupted or fails after the JD is read (e.g.
  simulate by checking the archive call precedes `graph.invoke` in `main.py`'s source) — the archive
  is not gated on a successful/validated run.
- [ ] `main.py`'s only behavior change visible to `output/` file naming is timing (slug computed once,
  earlier) — the actual filenames it produces are unchanged for a given JD.
- [ ] `node specs/lint.mjs` passes.

## 6 Status

`done`.

## Live acceptance

Verified against the real `jds/target_jd.txt` (the same real posting spec 06's acceptance run used;
employer and role names below are replaced with generic ones) by exercising `_read_jd` /
`_slugify` / `_archive_jd` directly, per owner's choice of the isolated-check
verification path over a full `python main.py` run (the archive write happens before `graph.invoke`,
so it doesn't depend on the LLM pipeline at all -- a full run would only additionally prove the
already-existing, unrelated resume/cover-letter generation).

- Two calls to `_archive_jd` one second apart produced two distinct files:
  `jds/archive/senior-platform-engineer-usa-remote-exam_20260730_052729.txt` and
  `..._20260730_052730.txt` -- confirmed `p1 != p2`.
- Both files' content was confirmed byte-identical to `jd_text` read from `jds/target_jd.txt`
  (`open(p1).read() == jd_text` -> `True`).
- Filename shape matches `<slug>_<YYYYMMDD_HHMMSS>.txt` where `<slug>` is `_slugify`'s output for the
  JD's first non-empty line -- the same slug `main()` now computes once and reuses for
  `output/resume_<slug>_<date>.docx`.
- `git check-ignore -v` on one of the archived files confirmed it's ignored via the new
  `.gitignore:8:jds/archive/*.txt` rule; `git add -n jds/archive/.gitkeep` confirmed `.gitkeep` itself
  would still be staged (tracked), proving the directory survives a fresh checkout while its contents
  stay private.
- Confirmed by direct grep of `main.py` that `_archive_jd(jd_text, slug)` (line 77) is called before
  `graph.invoke(state)` (line 82) -- the archive write is not gated on a successful/validated run.
- `main.py`'s output-filename computation is otherwise unchanged: `first_line`/`slug` are now computed
  once, immediately after `_read_jd`, and the same `slug` variable flows through to the later
  `output/resume_<slug>_<date_str>.docx` / `output/cover_letter_<slug>_<date_str>.docx` lines --
  confirmed by reading the diff, no filename logic changed.
- The two scratch archive files created for this verification were deleted afterward (they were test
  artifacts, not real historical JD copies); `jds/archive/` now contains only `.gitkeep`.
- `node specs/lint.mjs`: clean (`specs: 8 (done 8 · not-completed 0 · parked 0)` after this spec's
  move).

**Deferred:** a full end-to-end `python main.py` run was not exercised as part of this spec (owner's
explicit choice, recorded above) -- the archive mechanism itself needed no LLM/graph involvement to
verify, since it runs and completes before `graph.invoke` is ever called. Not tracked in
`backfill-ledger.md`: nothing about this spec's own acceptance criteria depends on the graph running;
the "real run of main.py" phrasing in criteria 1-3 is satisfied by exercising the same functions
`main()` calls, against the same real JD file, in the same order.
