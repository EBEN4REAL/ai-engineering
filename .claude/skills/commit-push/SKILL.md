---
name: commit-push
description: Commit the pending work in this repo as small, logical commits and push to origin main. Use when the user asks to commit, "add proper commits", "provide necessary commits", or push the code.
---

# Commit and push

This is a solo learning repo, and the user commits straight to `main`. Don't create
branches or pull requests. Push to `origin main`.

## 1. Look before staging

Run `git fetch -q origin` and `git status -sb --untracked-files=all`. Then:

- **Stuck git:** if `.git/index.lock` exists, check `ps` for a running `git` process
  before doing anything. A long-running `git add` usually means a huge file (below).
  Only remove the lock once no git process is running.
- **Huge files:** find files over 10 MB, skipping `.git`, `.venv` and `node_modules`.
  Never stage them, because GitHub rejects files over 100 MB. Tell the user about them.
- **Secrets:** `.env` must be ignored (`git check-ignore -v`). Grep new files for
  API keys and tokens. Placeholder values in `.env.example` or a README are fine.
- **New project folder:** it needs a `.gitignore` covering `.env`, `.venv/`,
  `__pycache__/`, tool caches (`.pytest_cache/`, `.ruff_cache/`, `.mypy_cache/`) and
  `.DS_Store`. Also ignore files the code creates at runtime, such as SQLite
  checkpoint databases, model weights and logs.

## 2. Leave these out

- The root `.DS_Store` and `.vscode/changelists.json`. They're OS and editor
  state, even though they're tracked.
- **Temporary debug prints** (for example `print("X => ", value)`). Commit the file
  without them, but leave them in the user's working copy:

  ```bash
  grep -v 'print("X => "' path.py | git hash-object -w --stdin   # prints a blob hash
  git update-index --add --cacheinfo 100644,<hash>,path.py
  ```

  Diff the blob (`git cat-file -p <hash>`) against the file to confirm that only the
  debug lines differ. `git commit -- <paths>` commits the working-tree version, so
  stage exactly what you want and run a plain `git commit`.

  This is only the default. If you've already reported the debug prints and the user
  asks you to commit again, commit them: the user wants them in the history.
- If the user staged files themselves, keep what they staged unless it's in this list.

## 3. Check the code

In each changed project, using that project's `.venv/bin/python`:

- `python -m py_compile` on changed `.py` files.
- Run the tests (`pytest -q` or `unittest`). Don't run anything that calls a paid API
  such as OpenAI.
- `ruff check .` if `pyproject.toml` has `[tool.ruff]`.

Report failures and bugs, such as a debug line that would crash, but don't change the
user's code to fix them unless they ask. If a debug line would crash, leaving it out
(step 2) is enough.

## 4. Split into commits

Make one commit per logical piece, ordered so each commit only imports files that
earlier commits added. The usual order is:

1. Project setup: `.gitignore`, `requirements*.txt`, `pyproject.toml`, `.env.example`
2. Data, or the practice `workspace/`
3. Core modules
4. Modules that import them, plus their tests (tests go with whatever they import)
5. API or CLI entry points
6. `README.md`
7. `.claude/` skills

Message format: an imperative subject line under 72 characters (for example "Add
read-only repository inspection tools"), then a blank line, then a short body saying
what the code does and why. Wrap the body at about 72 characters. End every message
with the attribution trailer Claude Code provides.

## 5. Push

Run `git push origin main`. If the push is rejected because the remote has new
commits, run `git pull --rebase origin main` and push again. Never force-push.
Afterwards, confirm with `git status -sb` that local `main` matches `origin/main`.

## 6. Report

- A table of the commits (short hash, subject, files).
- What you checked and the results (tests passed, ruff, what you didn't run and why).
- What you left out and why (debug prints, `.DS_Store`, big files).
- Any bugs you noticed, with `file:line` links. Offer to fix them; don't fix them yet.
