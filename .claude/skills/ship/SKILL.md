---
name: ship
description: Take a finished change on its branch to a pull request with green CI — README and docstrings updated, version raised with a DEVLOG entry when the package changed, checks run, pull request opened, CI seen through. Use when a change is done and tested, or when the user asks for the pull request.
---

# /ship — from a finished change to a pull request with green CI

1. **Up to date.** `git fetch origin main`, then `git merge --no-edit origin/main`. On a conflict
   in `pyproject.toml` or `DEVLOG.md`, keep main's entries and put this change's version above
   main's.
2. **Documents.** Bring the docstrings and the model's usage section in `README.md` in line with
   the change. Delete an item from `DEVELOPMENT.md` when the change resolves it, and add one for
   anything deliberately left open.
3. **Version**, only when something under `src/` or the dependencies changed. Raise it in
   `pyproject.toml` from main's by the table in `CLAUDE.md`, and add an entry at the top of
   `DEVLOG.md`: `## X.Y.Z — YYYY-MM-DD`, then a few lines on what changed for a caller and why.
4. **Checks.** `pytest`, `ruff check .`, `ruff format --check .` and `mypy`, or the `test-runner`
   agent. Run the `main()` of each changed module too. Fix a failure on the branch; never skip or
   silence it.
5. **Pull request.** Commit, push, and open it to `main`: what changed and why, how it was
   checked, and what a caller must change if the bump is `major`.
6. **CI.** Follow the run to the end. When it fails, read the log, fix the cause on the branch and
   push again.
7. **Report** the link, the CI result and anything left open. The user merges.
