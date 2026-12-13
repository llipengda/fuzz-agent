# AGENTS.md

## Scope

fuzz-agent contains the protocol-generation core and conversation backend. It
reads protocol specifications and raw packets, generates Peach DataModels and
C# mutators, validates and repairs them, and exports the final protocol DLL and
DataModel XML. This repository intentionally excludes test suites, API
documentation, frontend applications, experiments, and preloaded protocol data.

## Shared source

`shared/` pins `fuzz-agent-core`. Clone with `--recurse-submodules` or run
`git submodule update --init --recursive` before setup or packaging. Relative
links expose shared files at their existing package paths. Make shared edits
in the standalone Core checkout and follow `shared/README.md` to update pins.
Core owns the chat backend and both model policies. The API and its workers
select `model_config.use_policy("web")` at startup. A Web worker uses its
selected profile for both endpoints.

## Environment and commands

All Python commands must use uv. Run code with `uv run`; manage dependencies
with `uv add`, `uv remove`, and `uv sync`. Do not invoke system Python or pip.

Run these commands from the repository root:

```bash
uv sync --locked
./setup.sh
# Optional: PEACH_IMAGE=<compatible-image:tag-or-digest> ./setup.sh
uv run python -m chat_backend --port 8000
```

The host needs a .NET SDK supporting .NET 8, the .NET 8 runtime, and xmllint.
`setup.sh` downloads `pdli/llm-peach:modern-sdk` through Docker and installs the
complete `/opt/peach` distribution to `peach/sdk/`
and installs `peach/peach.xsd`, `peach/peach.txt`, and `peach/README.md`.
`PEACH_SDK_DIR` overrides the SDK location; the root-level Peach metadata must
still be installed. CoreCLR reflection loads SDK assemblies at import time.

The backend binds to loopback and uses one API process. It runs generation in
fresh worker interpreters, with a repository-wide writer lock. Keep the working
directory at the repository root because pipeline paths are relative to it.
The implementation uses POSIX process and file-locking APIs.

`Dockerfile` copies the published runtime from the `PEACH_IMAGE` build argument
and installs it with `setup.sh --runtime-dir`; it requires no local Peach source
checkout or nested Docker daemon. Keep the .NET SDK in the final image for
generated C# compilation. The container starts Uvicorn on `0.0.0.0:8000`, while the local
Python module entry point remains loopback-only. Keep `.cache`, `logs`, and
`llm` persistent together and retain one API process per data directory.

## Architecture

- `core/`: agents, configuration, RAG, scoped tools, logging, state, compilation,
  DataModel previews and local Peach validator execution.
- `pipeline/base.py`: orchestration, agent calls, checkpoints and retry loops.
- `pipeline/peach.py` and `pipeline/peach_steps/`: the six generation stages.
- `peach_dsl/`: typed DataModel DSL, compiler, Pyright validation and error maps.
- `prompts/`: task prompts and shared instructions.
- `chat-backend/`: API, session storage, uploads, chat-owned dispatch queue,
  worker supervision, stage summaries and ZIP export. Installed as `chat_backend`.
- `chat-backend/knowledge.md`: product knowledge loaded for every chat turn.
- `agent-reference/`: required DSL, SDK and random-mutation baseline references.
- `scripts/validation/validate_datamodel.sh` and `validate_mutators.sh`:
  production validation entry points called by the pipeline. These are runtime
  dependencies, not optional test-suite files.
- `examples/ExampleEscapedUInt.cs`: required custom DataElement API reference.

Preserve the internal interaction adapter used by the pipeline and backend;
the repository does not provide a separate interactive pipeline entry point.

## Python and state conventions

Avoid `typing.Any` when practical. Prefer concrete types, unions, `TypedDict`,
`Protocol`, type variables, or explicit JSON-compatible recursive types. Keep
unavoidable untyped third-party boundaries narrow and document them.

`core.config` contains mutable module-level state. Call
`build_config_from_args()` before configuration getters. The backend worker
sets the protocol, specification paths, packet directory and language.

Pipeline checkpoints use atomic writes to `logs/<protocol>/pipeline_state.json`.
Generated artifacts live under `llm/peach/<protocol>/`. Each agent invocation
has its own thread-safe token-usage tracker. Preserve scoped tool permissions,
worker cleanup and writer-lock ownership when changing orchestration.

Session data defaults to `.cache/peach-chat/`; `PEACH_CHAT_DATA_DIR` overrides
it. Keep model credentials and runtime data out of Git. Model profiles contain
parallel `generate` and `embedding` objects, each with its own URL, model and
credentials. The backend does not load `.env` or use model environment variables.
New profiles require both endpoints; updates must provide `generate` and may omit
`embedding` to preserve its saved value, but cannot clear it with null. Snapshot
both endpoints when message processing starts and pass them to its generation worker.
Do not persist credentials in public run records, events or checkpoints, or
expose them in model-list responses.

## DataModel and mutator ownership

DataModel agents must read `agent-reference/peach-dsl.md` and validate edits
using `Validate_Peach_DSL_Module` or `Validate_Peach_DSL`. Editable sources are
`datamodel_dsl/shared_model.py` and `datamodel_dsl/family_<id>.py` inside each
generated protocol directory. `root.py` and `datamodel.xml` are deterministic
derived artifacts: never hand-edit them.

Packet assessment agents are read-only and compare semantic value against
`agent-reference/random-mutation-baseline.md`. Keep selection reasons in the
packet's `.assessment.json`. The host owns `.g.cs` partial classes and
`mutator_manifest.json`; implementation agents may edit only the assigned
packet's `.semantic.cs`. The manifest selects active source pairs and exact
interfaces. Missing required methods must fail compilation.

Generated code uses C# 12 and targets .NET 8. Read
`agent-reference/llm-peach-sdk.md` for SDK contracts. Use `elem.SetValue(rawValue)`
for all mutations, without a Variant wrapper. Do not assign `MutatedValue`
directly or manually toggle TypeTransform. Use the C# example for custom
DataElement API patterns, not as a real protocol wire-format specification.

## Validation and chat policy

DataModel validation parses each raw sample, serializes it again, and compares
bytes. The DataModel script converts failure reports to compact DSL paths;
the diagnosis agent performs root-cause analysis. For a diagnosed custom
DataElement issue, repair only the identified existing C# sources, then rebuild,
check registrations and rerun validation before diagnosing remaining failures.

Mutator results use `[P]`, `[N]` and `[-]`. `[N]` means ERROR > 0 or PASS = 0;
`[P]` is accepted even with some FAIL or UNCHANGED iterations; `[-]` is skipped.
Do not substitute the legacy mutator report format.

The chat-owned dispatch queue schedules workers and streams stage summaries.
Only completed packet extraction and completed DataModel generation plus
validation require user confirmation, with Continue as the default action.
Resolve stage-start and implementation questions automatically. Automatically
repair each `[N]` mutator for up to three rounds. Persistently disable mutators
without an editable repair target or still invalid after three rounds, rebuild,
and retest affected packets before continuing. Keep internal evidence in stage
records and present concise assistant summaries.

The backend exports a ZIP only when both the final protocol DLL and
`datamodel.xml` exist. Preserve resume, interruption, safe-boundary cancellation
and archived-input recovery behavior when modifying the workflow.
