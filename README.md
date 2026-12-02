# fuzz-agent

基于 LLM 的协议生成核心与对话后端。读取用户上传的协议规范和原始数据包，生成 Peach DataModel 与协议感知变异器，完成编译、校验和修复，最终提供协议 DLL 与 DataModel XML 的下载包。

## 环境要求

- macOS 或 Linux，Python 3.10+；`.python-version` 默认选择 Python 3.13。
- `uv`，用于管理 Python 版本、依赖和运行环境。
- 支持 .NET 8 的 .NET SDK，以及 .NET 8 运行时。
- `xmllint`（libxml2），用于校验生成的 Peach XML。
- Docker，用于下载已发布的 Peach .NET 8 构建。

## 安装与配置

在仓库根目录运行：

```bash
uv sync --locked
./setup.sh
```

`setup.sh` 默认从 Docker Hub 下载 `pdli/llm-peach:modern-sdk`，将镜像内 `/opt/peach` 的完整运行时、编译依赖及校验器安装到 `peach/sdk/`，并生成 XML schema 和类型目录。无需本地 Peach 源码。可通过镜像标签或 digest 指定版本：

```bash
PEACH_IMAGE=pdli/llm-peach:modern-sdk ./setup.sh
```

模型配置通过并列的 `generate` 和 `embedding` 对象分别设置聊天/生成模型和规范检索模型。每个对象包含独立的 `url`、`model` 和可选 `api_key`，可连接本地 OpenAI 兼容服务。创建配置时必须提供两者；更新同名配置时必须提供 `generate`，省略 `embedding` 会保留原值，不能用 `null` 清除。后端不读取 `.env` 或模型环境变量，两种模型不互相继承凭据。消息开始处理时固定所选配置，由该轮启动的生成任务沿用同一配置。

## 启动

从仓库根目录启动后端：

```bash
uv run python -m chat_backend --port 8000
```

服务绑定 `127.0.0.1:8000`，使用单个 API 进程；由宿主应用连接后端，必要时通过同源代理转发。每次生成在独立工作进程中运行，仓库写入由锁串行化。不要对同一数据目录启动多个 API 进程。

会话、上传文件和运行归档默认存储在 `.cache/peach-chat/`，可通过 `PEACH_CHAT_DATA_DIR` 指定其他位置。`logs/` 保存生成日志和检查点，`llm/peach/` 保存生成源码及产物，`.cache/rag/` 保存规范检索缓存。这些目录及配置的数据目录需要可写，运行数据不纳入 Git。

## 代码结构

| 目录或文件 | 用途 |
| --- | --- |
| `core/` | Agent、配置、RAG、工具、状态与 Peach 运行时调用 |
| `pipeline/` | 协议提取、DataModel 生成、变异器生成及校验流程 |
| `peach_dsl/` | 类型化 DataModel DSL、编译器与错误映射 |
| `prompts/` | 生成、诊断和修复所用提示词 |
| `chat-backend/` | 对话后端、调度、上传、事件流与产物归档 |
| `agent-reference/` | 生成 Agent 必须读取的 DSL、SDK 和变异基线参考 |
| `examples/ExampleEscapedUInt.cs` | 自定义 DataElement 的接口实现参考 |
| `scripts/validation/validate_datamodel.sh` | 生成流程调用的 DataModel 往返校验入口 |
| `scripts/validation/validate_mutators.sh` | 生成流程调用的变异器校验入口 |
| `setup.sh` | 安装本地 Peach SDK 和运行时 |

两个校验脚本属于生成流程的运行组件，必须随核心代码一起部署。

## Docker

使用支持 BuildKit 的 Docker / Buildx 和 Docker Compose 2.24+。构建时自动拉取 `pdli/llm-peach:modern-sdk`，直接安装其预构建产物。宿主机只需 Docker 和本仓库，无需 Peach 源码，也无需预先运行 `uv sync` 或 `setup.sh`。

```bash
docker compose build --pull
docker compose up -d
docker compose ps
docker compose logs -f
```

服务默认映射到 `http://127.0.0.1:8000`。可用 `FUZZ_AGENT_PORT=8001 docker compose up -d` 修改宿主端口。`generate` 和 `embedding` 模型配置仍由宿主应用通过接口设置。

指定其他兼容的 Peach 镜像标签或 digest 时：

```bash
PEACH_IMAGE=pdli/llm-peach:modern-sdk docker compose build --pull
```

也可直接构建镜像：

```bash
docker build --pull -t fuzz-agent:latest .
```

镜像包含 Python 3.13、uv、Node/Pyright、.NET 8 SDK、Peach 校验器和 `xmllint`；运行时生成 C# 仍需 SDK。默认以非 root 用户运行，容器内监听 `0.0.0.0:8000`，保留单 API 进程。

Compose 使用三个命名卷保存 `/app/.cache`（会话、上传、RAG 和写锁）、`/app/logs`（日志与检查点）和 `/app/llm`（生成源码及产物）。`docker compose down` 保留这些数据；`docker compose down -v` 会删除它们。容器部署时保留默认数据路径，或为自定义路径配置相应卷。构建上下文排除了本地凭据、虚拟环境、SDK 和运行数据。

Dockerfile 通过多阶段构建从 Peach 镜像复制运行时，再调用 `setup.sh --runtime-dir` 完成安装和检查；构建阶段无需运行嵌套 Docker。Python 依赖按 [uv Docker 集成方式](https://docs.astral.sh/uv/guides/integration/docker/)使用锁文件安装。
