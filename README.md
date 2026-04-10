# Dodo

[中文文档](./README.zh-CN.md)

Dodo is a production-shaped single-agent workspace project for engineering execution scenarios. It combines model inference, tool orchestration, retrieval and memory, context compaction, safety auditing, a FastAPI backend, a CLI, and a Web workbench on top of one shared runtime.

The repository already includes:

- A Python backend kernel built around `RunService + QueryLoop`
- A FastAPI API for sessions, runs, approvals, event streaming, file upload, and memory search
- A CLI for starting runs, approving actions, and inspecting execution details
- A Web workbench with a three-panel layout, live event stream, approval cards, and a rich composer
- Official `openai` Python SDK integration plus an OpenAI-compatible provider layer
- A fail-closed tool system with read/write separation
- Search, memory, and session replay
- Multi-level context compaction
- Safety controls, shell risk checks, and audit events

## Project Goals

Dodo is not designed as a simple chatbot. It is designed as an agent platform that can keep working through multi-step engineering tasks.

Core goals:

- Break tasks into multiple reasoning and tool-use turns
- Stay stable during long-running sessions
- Gate tool execution with safety policies and approvals
- Reuse the same runtime across API, CLI, and Web surfaces
- Switch model providers without rewriting the main agent loop

## Core Capabilities

### 1. Agent Loop

The main loop lives in [src/dodo/core/query_loop.py](/Users/Zhuanz/Develop/project-public/agent4ZK/src/dodo/core/query_loop.py).

High-level flow:

1. Assemble context
2. Load hot memory, topic memory, and session replay
3. Compact context when needed
4. Ask the model for the next action
5. Execute tool batches
6. Persist events, audits, and checkpoints
7. Stop when a terminal condition is reached

Supported model actions:

- `final_answer`
- `tool_use`
- `request_clarification`
- `abort`

### 2. Tool System

Tool definitions and orchestration live in:

- [src/dodo/tools/base.py](/Users/Zhuanz/Develop/project-public/agent4ZK/src/dodo/tools/base.py)
- [src/dodo/tools/registry.py](/Users/Zhuanz/Develop/project-public/agent4ZK/src/dodo/tools/registry.py)
- [src/dodo/tools/scheduler.py](/Users/Zhuanz/Develop/project-public/agent4ZK/src/dodo/tools/scheduler.py)
- [src/dodo/tools/builtin.py](/Users/Zhuanz/Develop/project-public/agent4ZK/src/dodo/tools/builtin.py)

Built-in tools:

- `read_file`
- `search_text`
- `list_files`
- `open_file_chunk`
- `write_file`
- `apply_patch`
- `run_command`
- `search_history`
- `load_topic_memory`
- `load_offloaded_result`

### 3. Read/Write-Separated Concurrency

The scheduler groups adjacent read-only calls into concurrent batches and isolates write calls into exclusive batches.

Current behavior:

- Read-only and concurrency-safe tools run in parallel
- Write tools run strictly in sequence
- Write tools validate context version before execution
- Context modifiers are committed in call order

### 4. Split Prompt Caching

Prompt assembly lives in [src/dodo/core/prompts.py](/Users/Zhuanz/Develop/project-public/agent4ZK/src/dodo/core/prompts.py).

The prompt is split into:

- `core_policy_pack`
- `tool_contract_pack`
- `domain_role_pack`
- `dynamic_boundary`
- `dynamic_suffix`

This keeps the stable prefix cacheable while leaving volatile context at the end.

### 5. Retrieval and Memory

Memory and retrieval live in [src/dodo/memory/service.py](/Users/Zhuanz/Develop/project-public/agent4ZK/src/dodo/memory/service.py).

The current strategy is agentic-search-first:

- Workspace search prefers `ripgrep`
- Topic memory uses token matching and topic priority
- History archives are searchable via JSONL
- New runs can replay previous runs from the same session as `session_replay`

### 6. Three-Layer Memory

The memory model is currently split into:

- Hot memory: `MEMORY.md`
- Warm memory: `data/memory/topics/*.md`
- Cold memory: `data/memory/history/**/*.jsonl`

### 7. Five-Level Context Compaction

Compaction logic lives in [src/dodo/context/compaction.py](/Users/Zhuanz/Develop/project-public/agent4ZK/src/dodo/context/compaction.py).

Supported levels:

- `snip`
- `microcompact`
- `context_collapse`
- `autocompact`
- `reactive_compact`

Large tool results can also be offloaded to object storage so they do not flood the live context window.

### 8. Safety and Auditing

The safety gateway lives in [src/dodo/safety/gateway.py](/Users/Zhuanz/Develop/project-public/agent4ZK/src/dodo/safety/gateway.py).

It currently includes:

- Run-mode enforcement
- A deterministic policy engine
- A YOLO shadow classifier
- Shell risk rules
- Configuration-based rules
- Audit event recording

Extra protections are already in place for `run_command`, including:

- `rm -rf`
- `sudo`
- Unicode whitespace
- `$()` and backtick command substitution
- Pipe-to-shell execution
- `zmodload / eval / exec / source / bash -c / zsh -c`
- Network-affecting commands

## Tech Stack

### Backend

- Python 3.12+
- FastAPI
- Pydantic v2
- SQLAlchemy
- Typer
- Uvicorn
- OpenAI Python SDK

## Directory Structure

```text
apps/
  api/        FastAPI entrypoint
  cli/        CLI entrypoint
src/dodo/
  core/       Main loop, model gateway, run service, type definitions
  tools/      Tool definitions, registry, scheduler
  memory/     Memory and history retrieval
  context/    Context compaction
  safety/     Safety gateway and auditing
  storage/    Cache, object store, runtime repositories
tests/        Unit and integration tests
data/         Local data directory
```

## Model Integration

The model gateway is implemented in [src/dodo/core/model_gateway.py](/Users/Zhuanz/Develop/project-public/agent4ZK/src/dodo/core/model_gateway.py). It uses the official `openai` Python SDK while keeping an OpenAI-compatible provider layer.

Supported connection styles:

- OpenAI official API
- Zhipu GLM via an OpenAI-compatible API
- Local compatible gateways such as Ollama

### 1. Install Backend Dependencies

From the project root:

```bash
.venv/bin/pip install -e '.[dev]'
```

If you do not have a virtual environment yet:

```bash
python3 -m venv .venv
source .venv/bin/activate
.venv/bin/pip install -e '.[dev]'
```

### 2. Create `.env`

Copy the example file:

```bash
cp .env.example .env
```

### 3. OpenAI Configuration

```bash
DODO_MODEL_BASE_URL=https://api.openai.com/v1
DODO_MODEL_NAME=gpt-4.1-mini
DODO_MODEL_API_KEY=sk-...
DODO_MODEL_TIMEOUT_SECONDS=60
DODO_MODEL_PROVIDER=openai
DODO_MODEL_INSTRUCTION_ROLE=auto
DODO_MODEL_RESPONSE_FORMAT=auto
```

### 4. Zhipu GLM Configuration

```bash
DODO_MODEL_BASE_URL=https://open.bigmodel.cn/api/paas/v4/
DODO_MODEL_NAME=glm-4-plus
DODO_MODEL_API_KEY=your-zhipu-key
DODO_MODEL_TIMEOUT_SECONDS=60
DODO_MODEL_PROVIDER=zhipu
DODO_MODEL_INSTRUCTION_ROLE=auto
DODO_MODEL_RESPONSE_FORMAT=auto
```

If a compatible endpoint does not support `response_format={"type":"json_object"}`, downgrade to:

```bash
DODO_MODEL_RESPONSE_FORMAT=none
```

### 5. Local Compatible Gateway Configuration

```bash
DODO_MODEL_BASE_URL=http://localhost:11434/v1
DODO_MODEL_NAME=your-local-model
DODO_MODEL_API_KEY=dev-key
DODO_MODEL_PROVIDER=compatible
```

### 6. Compatibility Settings

The gateway supports:

- `DODO_MODEL_PROVIDER=auto|openai|zhipu|compatible`
- `DODO_MODEL_INSTRUCTION_ROLE=auto|developer|system|user`
- `DODO_MODEL_RESPONSE_FORMAT=auto|json_object|none`
- `DODO_MODEL_EXTRA_BODY_JSON=<json object>`

Behavior notes:

- OpenAI defaults to the `developer` instruction role
- Zhipu and other compatible providers default to `system`
- `response_format=auto` tries `json_object` first and falls back when unsupported

## Startup Guide

### Start the Backend

From the project root:

```bash
cd /Users/Zhuanz/Develop/project-public/agent4ZK
PYTHONPATH=src .venv/bin/uvicorn apps.api.main:app --reload --host 0.0.0.0 --port 8000
```

Health check:

```bash
curl http://127.0.0.1:8000/health
```

### Minimal Local Startup Order

Terminal:

```bash
cd /Users/Zhuanz/Develop/project-public/agent4ZK
PYTHONPATH=src .venv/bin/uvicorn apps.api.main:app --reload --host 0.0.0.0 --port 8000
```

## API Capabilities

The API entrypoint is [src/dodo/api.py](/Users/Zhuanz/Develop/project-public/agent4ZK/src/dodo/api.py).

Current endpoints:

- `GET /health`
- `POST /v1/sessions`
- `GET /v1/sessions`
- `GET /v1/sessions/{session_id}/runs`
- `POST /v1/runs`
- `GET /v1/runs/{run_id}`
- `GET /v1/runs/{run_id}/events`
- `POST /v1/runs/{run_id}/approve`
- `POST /v1/memory/search`
- `POST /v1/files`
- `GET /v1/files/{file_id}/content`

## CLI Capabilities

The CLI entrypoint is [src/dodo/cli.py](/Users/Zhuanz/Develop/project-public/agent4ZK/src/dodo/cli.py).

Examples:

```bash
dodo run "Read the workspace and summarize it."
dodo approve <run_id> --approved
dodo inspect run <run_id>
```

## End-to-End Debug Example

### 1. Create a Session

```bash
curl -X POST http://127.0.0.1:8000/v1/sessions \
  -H 'content-type: application/json' \
  -d '{"metadata":{"title":"demo"}}'
```

### 2. Create a Run

```bash
curl -X POST http://127.0.0.1:8000/v1/runs \
  -H 'content-type: application/json' \
  -d '{"session_id":"<session_id>","input_text":"Read the workspace and summarize it.","mode":"auto"}'
```

### 3. Fetch Run Status

```bash
curl http://127.0.0.1:8000/v1/runs/<run_id>
```

### 4. Stream Events

```bash
curl 'http://127.0.0.1:8000/v1/runs/<run_id>/events?stream=true'
```

## Testing and Validation

Run tests:

```bash
.venv/bin/python -m pytest -q
```

Run compile checks:

```bash
python3 -m compileall src apps tests
```

## Troubleshooting

### 1. OpenAI returns `429 insufficient_quota`

This means:

- The API key is recognized
- The account does not currently have usable quota
- The problem is not the Dodo API layer or backend startup

Typical fixes:

- Check API billing and quota
- Switch to another valid key
- Temporarily use GLM, a local compatible gateway, or `dodo-stub`

### 2. A compatible endpoint does not support `response_format`

Change:

```bash
DODO_MODEL_RESPONSE_FORMAT=auto
```

to:

```bash
DODO_MODEL_RESPONSE_FORMAT=none
```

### 3. Do not commit `.env`

`.env` usually contains real API keys. Keep it out of version control and never place real credentials in example files.
