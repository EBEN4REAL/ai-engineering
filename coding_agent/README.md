# Lesson 22: Human-approved Coding Agent

## Setup

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
export OPENAI_API_KEY='your_api_key_here'
# Optional: export OPENAI_MODEL='gpt-4.1-mini'
python -m unittest -v test_workspace_tools.py
python coding_agent.py
```

## Linting and formatting

```bash
python -m pip install -r requirements-dev.txt
ruff check .          # lint (add --fix to auto-fix)
ruff format .         # format
```

Config lives in `pyproject.toml`. `workspace/` is excluded on purpose: it is the agent's practice codebase and should stay exactly as authored.

## Usage

Suggested task: `Fix divide() in calculator.py so dividing by zero raises ValueError, then run tests.`

When prompted, inspect the unified diff; only approve a change if it is correct. Test running is a separate approval step. `workspace/` holds a disposable practice codebase.

## Security limitations

- This is an educational tool boundary, **not an OS security sandbox**. File operations have race conditions; Python test code can do anything the current OS user can do.
- Never use a repository you do not trust or execute unknown downloaded tests on your primary laptop. For untrusted tasks use a hardened, non-privileged, network-restricted container/VM with filesystem mounts, CPU/memory limits, deadlines and safe credential isolation.
- Tool arguments are validated, and files must be existing `.py` files under the workspace. No arbitrary shell tool is available. Reading Python code can still expose secrets if you put them in allowed files, so keep the practice workspace free of sensitive data.
- Tests run Python `unittest` discovery and **execute workspace code**; they are human-approved. Timeouts and limited environment variables do not constitute isolation.
- File edits are full-file replacements and are approved before writing. In production use atomic writes, stronger filesystem confinement and clean Git worktrees.
- Agent uses max 8 model rounds, max 15 tool calls; the model must not be trusted to enforce limits itself.
- This app calls the OpenAI API and may incur usage charges.
