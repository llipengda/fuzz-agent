# fuzz-agent

基于 LLM 的协议生成核心与对话后端。读取用户上传的协议规范和原始数据包，生成 Peach DataModel 与协议感知变异器，完成编译、校验和修复，最终提供协议 DLL 与 DataModel XML 的下载包。

## 环境要求

- macOS 或 Linux，Python 3.10+；`.python-version` 默认选择 Python 3.13。
- `uv`，用于管理 Python 版本、依赖和运行环境。
- 支持 .NET 8 的 .NET SDK，以及 .NET 8 运行时。
- `xmllint`（libxml2），用于校验生成的 Peach XML。
- `llm-peach` 源码，默认放在相邻的 `../llm-peach` 目录。

## 安装与配置

在仓库根目录运行：

```bash
uv sync --locked
./setup.sh
```

`setup.sh` 从 `llm-peach` 发布 Peach 运行时、编译依赖及校验器到 `peach/sdk/`，并生成 XML schema 和类型目录。也可以指定源码位置：

```bash
./setup.sh --source /path/to/llm-peach
```

复制配置示例并填写服务端的 embedding 模型、地址和凭据：

```bash
cp .env.example .env
```

RFC 检索使用 `LLM_EMBEDDING_MODEL`、`LLM_EMBEDDING_BASE_URL` 和 `LLM_EMBEDDING_API_KEY`。未单独配置地址和密钥时，可使用 `OPENAI_BASE_URL` 和 `OPENAI_API_KEY`。聊天与生成模型由宿主应用配置和选择，与服务端 embedding 配置分别管理。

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
