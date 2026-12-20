# Maintaining the archive

Run from the repository root with Python 3.11+, Git 2.45+ and curl.

```sh
python3 -m unittest discover -s tests -v
python3 scripts/archive.py update --full
python3 scripts/archive.py check
```

Daily `update` also searches all receive dates. The small author search uses
public-inbox's streaming mboxrd POST endpoint. It needs no private mailbox,
lei database, GitHub token or kernel checkout. Only new Message-IDs add files.
The separate phases are `sync`, `status`, `render` and `check`. The last two work
offline. Keep hand-written README content outside the archive markers.
Each configured address has a relay query. A search returning HTTP 404 with
`No results found` counts as zero hits. The combined From and body searches
must still find a verified submission. Malformed candidates appear in
`.cache/review.tsv` by Message-ID or by SHA-256 if the ID is invalid.

## Recovery and corrections

- Retry a public ID with `python3 scripts/archive.py update --mid 'id@example.org'`.
  Use the original case without URL encoding. The tool checks search results,
  raw email and thread. A private test copy cannot fill a missing public ID.
- When present, the local task appendix supplies audit IDs. Use `--task PATH`
  for another location. Inspect `.cache/audit.tsv`, `.cache/coverage.tsv` and
  `.cache/review.tsv` for individual outcomes, search counts and conflicts.
  Keep those files local. A failed source returns a nonzero exit code.
- Inspect the public headers, cover, numbering, paths and change-id first.
  In `overrides.toml`, add an exact ID to `exclude` before import, or map a
  quoted ID under `[message]` to `"subsystem/topic"`. The latter takes precedence
  over reviewed subject fragments in `[series]`. Resolve collisions before retrying.
  Existing files are never silently moved or deleted. To correct an archived
  association, move the file with `git mv`, update its series and path in
  `data/archive.json` together with the override, then render, check and review
  the diff. Recover damaged bytes from a verified Git revision.
- Keep branch lists in `config.toml` aligned with Linux MAINTAINERS and
  `git ls-remote --symref` on the canonical tree. Put permanent refs in
  `[branches]` and temporary topic refs for those trees in `[optional_branches]`.
  A missing optional ref or removing it from configuration retires its evidence.
  A failed lookup preserves existing evidence and fails the run. Mainline
  matches supersede old maintainer refs without a review warning.
- The bare commit cache begins
  120 days before the earliest archived email. A newly discovered older email
  extends the search. To rebuild, move `.cache` aside and rerun a full update.
  Check branch reachability with `git -C .cache/linux.git merge-base --is-ancestor SHA TIP`.
  Filtered maintainer objects come from kernel.googlesource.com and must match
  git.kernel.org tips. If the mirror still lags after a 30-second retry, fetch
  the missing commits directly from kernel.org using a non-thin Git pack
  capped at 32 MiB. Check the advertised tip and history before advancing
  the cache ref. Missing diff objects fall back to GitHub or Gitiles by SHA.
- Submitted means a verified posting. Applied requires maintainer ancestry.
  Mainlined requires torvalds/linux master ancestry. Released also requires
  consecutive official release tags bracketing the commit. Stable backports
  and RC tags do not count. An exact link with a changed diff requires the
  same author, identical paths and at least 60% overlap of substantive edits.
  Without a link only a unique author and stable patch-id match qualifies.
  If a new revision makes that match ambiguous, inspect `previous` in the
  index. Without other active evidence the status becomes Needs verification.
  Check changed refs and reverts separately in the history.

## Automation

The scheduled run starts at 00:23 UTC (08:23 Singapore and Beijing). Dispatch
on the default branch with `dry_run` first. The read-only job tests, updates,
checks and reports changes. The cache key tracks the configuration and
archive index. It covers the bare Git repository and per-commit diff files.
Only the commit job can push. If a run fails,
inspect the failed step and summary, check source availability and mirror lag,
then rerun on the latest default branch. For a corrupt cache, remove that
Actions cache entry or change the cache key prefix. Respect branch protection
and resolve rejected pushes through the repository's normal review process.
Public repositories may need scheduled workflows re-enabled after 60 days of
inactivity. See [GitHub scheduled workflows](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule).
