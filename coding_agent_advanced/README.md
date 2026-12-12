# Lesson 22A — Repository Intelligence

Upgrade to Lesson 22's coding agent. **Read-only exploration; no file edits, subprocess execution, Git operations, or network tools.**

## Requirements

- **Python 3.9+**: check with `python3 --version`.
- **Git 2.x**: check with `git --version`. `git_editor.py` runs the `git` command, so Git must be
  installed on your system; it can't be installed with pip. On macOS, run `xcode-select --install`
  or `brew install git`.
- **Python packages**: listed in `requirements.txt` and installed in the setup step below.

## Setup

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python repo_agent.py --offline
```

Optional model-assisted planning:

```bash
export OPENAI_API_KEY='your key'
python repo_agent.py --task 'Find why the payment endpoint accepts malformed IDs and propose a tested fix'
```

Run offline safety/unit tests:

```bash
python -m pytest -q test_repo_tools.py
```

The workspace includes a deliberately flawed `validate_payment_id()` function. **Do not fix it in 22A**: this module only investigates and plans. In 22B we will apply a patch safely using Git worktrees.

## Boundaries and limitations

- Use a trusted, disposable local repository only. Read-only does not make this safe for malicious directories, secrets, symlink races, or hostile device mounts.
- Only Python source, README.md, and pyproject.toml are indexed. Hidden dirs, `.venv`, `.git`, test caches, symlink files/dirs, and oversized files are skipped.
- Literal search is capped at 25 matches. Files are read in numbered line windows.
- Python imports are analyzed statically with the `ast` module; dynamic imports, re-exports, namespace packages and external package resolution are not guaranteed.
- LLM-generated plan paths are checked against the set of inspected paths; that does not guarantee the plan's claims are true. Review the evidence.
- Files are untrusted data; a repository may contain prompt-injection instructions.
- An API client is needed only for the model-assisted plan. This project does not run generated code.
