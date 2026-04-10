# Dodo

[English README](./README.md)

Dodo 是一个面向工程执行场景的单 Agent 工作台项目。它把模型推理、工具调用、检索记忆、上下文压缩、安全审计、FastAPI 服务端、CLI 和 Web 工作台统一在一套运行时内核上，目标是提供一套可运行、可扩展、可调试的 Agent 基础设施。

当前仓库已经具备以下能力：

- Python 后端内核：统一的 `RunService + QueryLoop`
- FastAPI API：会话、运行、审批、事件流、文件上传、记忆检索
- CLI：命令行触发 run、审批、查看执行详情
- Web 工作台：三栏布局、事件流、审批卡片、rich composer
- 大模型接入：官方 `openai` Python SDK + OpenAI-compatible 兼容层
- Agent 工具系统：读写分离、只读并发、写操作串行
- 检索与记忆：agentic search、topic memory、history replay
- 上下文治理：多级压缩和大结果外置存储
- 安全控制：YOLO shadow、安全策略、shell 风险拦截、审计事件

## 项目目标

Dodo 不是一个只会聊天的问答系统，而是一套面向工程任务的 Agent 平台。

核心目标：

- 把任务拆成多轮推理和工具调用
- 在长会话中保持上下文稳定
- 用安全策略和审批控制工具执行
- 让 API、CLI 和 Web 共用同一套内核
- 在不重写主循环的前提下切换模型提供方

## 核心能力

### 1. Agent 循环

后端主循环位于 [src/dodo/core/query_loop.py](/Users/Zhuanz/Develop/project-public/agent4ZK/src/dodo/core/query_loop.py)。

主要流程：

1. 组装上下文
2. 加载热记忆、topic memory、session replay
3. 按需压缩上下文
4. 调用模型生成下一步动作
5. 执行工具批次
6. 记录事件、审计和 checkpoint
7. 在满足终止条件时收敛

支持的模型动作：

- `final_answer`
- `tool_use`
- `request_clarification`
- `abort`

### 2. 工具系统

工具定义和调度位于：

- [src/dodo/tools/base.py](/Users/Zhuanz/Develop/project-public/agent4ZK/src/dodo/tools/base.py)
- [src/dodo/tools/registry.py](/Users/Zhuanz/Develop/project-public/agent4ZK/src/dodo/tools/registry.py)
- [src/dodo/tools/scheduler.py](/Users/Zhuanz/Develop/project-public/agent4ZK/src/dodo/tools/scheduler.py)
- [src/dodo/tools/builtin.py](/Users/Zhuanz/Develop/project-public/agent4ZK/src/dodo/tools/builtin.py)

内置工具包括：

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

### 3. 读写分离并发

调度器会把相邻只读工具合并成并发批次，把写工具拆成独占批次。

当前行为：

- 只读且并发安全的工具会并发执行
- 写工具严格串行
- 写工具执行前会检查上下文版本
- context modifier 会按调用顺序提交

### 4. Prompt 分段缓存

Prompt 组装位于 [src/dodo/core/prompts.py](/Users/Zhuanz/Develop/project-public/agent4ZK/src/dodo/core/prompts.py)。

当前拆分为：

- `core_policy_pack`
- `tool_contract_pack`
- `domain_role_pack`
- `dynamic_boundary`
- `dynamic_suffix`

这样可以最大化稳定前缀缓存命中，同时把动态上下文限制在尾部。

### 5. 检索与记忆

记忆与检索位于 [src/dodo/memory/service.py](/Users/Zhuanz/Develop/project-public/agent4ZK/src/dodo/memory/service.py)。

当前采用 agentic search-first 策略：

- 工作区搜索优先走 `ripgrep`
- topic memory 采用关键词命中和主题优先级
- history archive 支持 JSONL 搜索
- 新 run 启动时可以回放同一 session 的历史摘要

### 6. 三层记忆框架

当前记忆分层如下：

- 热记忆：`MEMORY.md`
- 温记忆：`data/memory/topics/*.md`
- 冷记忆：`data/memory/history/**/*.jsonl`

### 7. 五级上下文压缩

压缩逻辑位于 [src/dodo/context/compaction.py](/Users/Zhuanz/Develop/project-public/agent4ZK/src/dodo/context/compaction.py)。

支持的层级：

- `snip`
- `microcompact`
- `context_collapse`
- `autocompact`
- `reactive_compact`

同时支持把大工具输出卸载到对象存储，避免单次结果把上下文撑爆。

### 8. 安全与审计

安全网关位于 [src/dodo/safety/gateway.py](/Users/Zhuanz/Develop/project-public/agent4ZK/src/dodo/safety/gateway.py)。

当前能力包括：

- run mode 控制
- deterministic policy engine
- YOLO shadow classifier
- shell 风险规则
- 配置规则
- 审计事件记录

对 `run_command` 已额外拦截：

- `rm -rf`
- `sudo`
- Unicode whitespace
- `$()` 和反引号命令替换
- pipe-to-shell 执行
- `zmodload / eval / exec / source / bash -c / zsh -c`
- 网络相关命令

## 技术栈

### 后端

- Python 3.12+
- FastAPI
- Pydantic v2
- SQLAlchemy
- Typer
- Uvicorn
- OpenAI Python SDK

## 目录结构

```text
apps/
  api/        FastAPI 入口
  cli/        CLI 入口
src/dodo/
  core/       主循环、模型网关、运行服务、类型定义
  tools/      工具定义、注册、调度
  memory/     记忆与历史检索
  context/    上下文压缩
  safety/     安全网关与审计
  storage/    缓存、对象存储、运行时仓库
tests/        单测与集成测试
data/         本地数据目录
```

## 大模型接入

模型网关位于 [src/dodo/core/model_gateway.py](/Users/Zhuanz/Develop/project-public/agent4ZK/src/dodo/core/model_gateway.py)。当前采用官方 `openai` Python SDK，同时保留 OpenAI-compatible 兼容模式。

支持的接法：

- OpenAI 官方接口
- 智谱 GLM OpenAI-compatible 接口
- 本地兼容网关，例如 Ollama

### 1. 安装后端依赖

在项目根目录执行：

```bash
.venv/bin/pip install -e '.[dev]'
```

如果还没有虚拟环境，可以先创建：

```bash
python3 -m venv .venv
source .venv/bin/activate
.venv/bin/pip install -e '.[dev]'
```

### 2. 创建 `.env`

先从示例文件复制：

```bash
cp .env.example .env
```

### 3. OpenAI 官方配置

```bash
DODO_MODEL_BASE_URL=https://api.openai.com/v1
DODO_MODEL_NAME=gpt-4.1-mini
DODO_MODEL_API_KEY=sk-...
DODO_MODEL_TIMEOUT_SECONDS=60
DODO_MODEL_PROVIDER=openai
DODO_MODEL_INSTRUCTION_ROLE=auto
DODO_MODEL_RESPONSE_FORMAT=auto
```

### 4. 智谱 GLM 配置

```bash
DODO_MODEL_BASE_URL=https://open.bigmodel.cn/api/paas/v4/
DODO_MODEL_NAME=glm-4-plus
DODO_MODEL_API_KEY=your-zhipu-key
DODO_MODEL_TIMEOUT_SECONDS=60
DODO_MODEL_PROVIDER=zhipu
DODO_MODEL_INSTRUCTION_ROLE=auto
DODO_MODEL_RESPONSE_FORMAT=auto
```

如果某个兼容端不支持 `response_format={"type":"json_object"}`，可以降级为：

```bash
DODO_MODEL_RESPONSE_FORMAT=none
```

### 5. 本地兼容网关配置

```bash
DODO_MODEL_BASE_URL=http://localhost:11434/v1
DODO_MODEL_NAME=your-local-model
DODO_MODEL_API_KEY=dev-key
DODO_MODEL_PROVIDER=compatible
```

### 6. 兼容层配置说明

当前支持以下参数：

- `DODO_MODEL_PROVIDER=auto|openai|zhipu|compatible`
- `DODO_MODEL_INSTRUCTION_ROLE=auto|developer|system|user`
- `DODO_MODEL_RESPONSE_FORMAT=auto|json_object|none`
- `DODO_MODEL_EXTRA_BODY_JSON=<json object>`

行为说明：

- OpenAI 官方默认使用 `developer` 角色
- 智谱和其他兼容网关默认使用 `system` 角色
- `response_format=auto` 会优先尝试 `json_object`，不支持时自动回退

## 启动流程

### 启动后端

在项目根目录执行：

```bash
cd /Users/Zhuanz/Develop/project-public/agent4ZK
PYTHONPATH=src .venv/bin/uvicorn apps.api.main:app --reload --host 0.0.0.0 --port 8000
```

健康检查：

```bash
curl http://127.0.0.1:8000/health
```

### 最简本地启动顺序

终端：

```bash
cd /Users/Zhuanz/Develop/project-public/agent4ZK
PYTHONPATH=src .venv/bin/uvicorn apps.api.main:app --reload --host 0.0.0.0 --port 8000
```

## API 能力

后端 API 入口位于 [src/dodo/api.py](/Users/Zhuanz/Develop/project-public/agent4ZK/src/dodo/api.py)。

当前接口包括：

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

## CLI 能力

CLI 入口位于 [src/dodo/cli.py](/Users/Zhuanz/Develop/project-public/agent4ZK/src/dodo/cli.py)。

示例：

```bash
dodo run "Read the workspace and summarize it."
dodo approve <run_id> --approved
dodo inspect run <run_id>
```

## 一次完整联调示例

### 1. 创建 session

```bash
curl -X POST http://127.0.0.1:8000/v1/sessions \
  -H 'content-type: application/json' \
  -d '{"metadata":{"title":"demo"}}'
```

### 2. 创建 run

```bash
curl -X POST http://127.0.0.1:8000/v1/runs \
  -H 'content-type: application/json' \
  -d '{"session_id":"<session_id>","input_text":"Read the workspace and summarize it.","mode":"auto"}'
```

### 3. 查询 run 状态

```bash
curl http://127.0.0.1:8000/v1/runs/<run_id>
```

### 4. 实时查看事件流

```bash
curl 'http://127.0.0.1:8000/v1/runs/<run_id>/events?stream=true'
```

## 测试与验证

运行测试：

```bash
.venv/bin/python -m pytest -q
```

编译检查：

```bash
python3 -m compileall src apps tests
```

## 常见问题

### 1. OpenAI 返回 `429 insufficient_quota`

这表示：

- API key 可识别
- 账号当前没有可用额度
- 问题不在 Dodo API 层，也不在后端启动流程

处理方式：

- 检查 OpenAI API 账户余额和计费
- 更换另一个有效 key
- 或临时切到 GLM / 本地兼容网关 / `dodo-stub`

### 2. 兼容网关不支持 `response_format`

把：

```bash
DODO_MODEL_RESPONSE_FORMAT=auto
```

改成：

```bash
DODO_MODEL_RESPONSE_FORMAT=none
```

### 3. 不要提交 `.env`

`.env` 通常包含真实 API key，不要提交到仓库，也不要把真实 key 写入示例文件。
