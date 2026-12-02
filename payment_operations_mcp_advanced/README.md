# Lesson 21 — Payment Operations MCP Server

A local-only read-only MCP demonstration, not a remote/multi-user production service.

## Install

Use Python 3.11+ inside a venv:

```bash
python -m pip install -r requirements.txt
```

## Run

```bash
python -m pytest -q test_service.py
python -m pytest -q test_mcp.py
python client.py
python agent_mcp.py  # requires OPENAI_API_KEY; optional OPENAI_MODEL
```

The MCP server can be inspected with `mcp dev server.py` if you install the MCP CLI extra: `pip install 'mcp[cli]'`.

## Architecture

- `service.py` — fictional payment data, Pydantic result types, and ownership checks
- `server.py` — MCP adapter: two read-only tools, a resource, and a reusable prompt
- `client.py` — MCP client smoke test without LLM usage
- `agent_mcp.py` — MCP Client-backed LangChain tools used by a LangGraph StateGraph
- `test_service.py` — deterministic authorization tests
- `test_mcp.py` — async protocol-level tests

`server.py` **binds a fixed fictional identity** (`customer-001`) at startup for local instruction only. This is NOT authentication. Do not expose this application as a remotely accessible multi-user endpoint. A remote service must validate caller credentials at the transport boundary, derive a principal per request, enforce per-resource authorization, and securely manage downstream credentials. No real customer data or actual financial side effects are implemented.

The `agent_mcp.py` example uses the MCP protocol via the official SDK `Client(mcp)` in-process. For a separately deployed MCP server, replace that transport and establish authentication before using it. The graph is intentionally simple: it has no persisted state or human approval, unlike the Lesson 19 graph. You can integrate these MCP-backed read-only wrappers into that existing graph.
