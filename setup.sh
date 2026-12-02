#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
IMAGE="${PEACH_IMAGE:-pdli/llm-peach:modern-sdk}"
SDK_DIR="${PEACH_SDK_DIR:-$ROOT/peach/sdk}"
RUNTIME_DIR=""

if [ "$#" -eq 2 ] && [ "$1" = "--runtime-dir" ]; then
  RUNTIME_DIR="$2"
elif [ "$#" -eq 1 ] && { [ "$1" = "--help" ] || [ "$1" = "-h" ]; }; then
  echo "Usage: $0 [--runtime-dir <published-peach-directory>]"
  echo "Downloads $IMAGE by default; PEACH_IMAGE overrides the image."
  exit 0
elif [ "$#" -ne 0 ]; then
  echo "Usage: $0 [--runtime-dir <published-peach-directory>]" >&2
  exit 2
fi

command -v dotnet >/dev/null 2>&1 || {
  echo "Error: install a .NET 8 SDK or later before running setup." >&2
  exit 1
}
if ! dotnet --list-sdks | awk -F. '$1 >= 8 { found=1 } END { exit !found }'; then
  echo "Error: a .NET 8 SDK or later is required." >&2
  exit 1
fi
command -v xmllint >/dev/null 2>&1 || {
  echo "Error: install xmllint (libxml2) before running setup." >&2
  exit 1
}
if [ ! -f "$ROOT/agent-reference/llm-peach-sdk.md" ]; then
  echo "Error: agent-reference/llm-peach-sdk.md is missing." >&2
  exit 1
fi
if [ -n "$RUNTIME_DIR" ]; then
  if [ ! -d "$RUNTIME_DIR" ]; then
    echo "Error: published Peach directory '$RUNTIME_DIR' does not exist." >&2
    exit 1
  fi
  RUNTIME_DIR="$(cd "$RUNTIME_DIR" && pwd)"
else
  command -v docker >/dev/null 2>&1 || {
    echo "Error: Docker is required to download the published Peach runtime." >&2
    exit 1
  }
fi
SDK_PARENT="$(dirname "$SDK_DIR")"
mkdir -p "$SDK_PARENT"
SDK_PARENT="$(cd "$SDK_PARENT" && pwd)"
SDK_DIR="$SDK_PARENT/$(basename "$SDK_DIR")"
STAGING="$(mktemp -d "$SDK_PARENT/.sdk-install.XXXXXX")"
CONTAINER_ID=""
cleanup() {
  if [ -n "$CONTAINER_ID" ]; then
    docker rm "$CONTAINER_ID" >/dev/null 2>&1 || true
  fi
  if [ -n "$STAGING" ]; then
    echo "Incomplete setup files preserved in: $STAGING" >&2
  fi
}
trap cleanup EXIT

# Copy the complete distribution, including native dependencies and runtime configs.
# Docker builds supply this directory directly through COPY --from, without nesting Docker.
if [ -n "$RUNTIME_DIR" ]; then
  cp -R "$RUNTIME_DIR/." "$STAGING/"
else
  docker pull "$IMAGE"
  CONTAINER_ID="$(docker create "$IMAGE")"
  docker cp "$CONTAINER_ID:/opt/peach/." "$STAGING/"
  docker rm "$CONTAINER_ID" >/dev/null
  CONTAINER_ID=""
fi

for assembly in Peach.Core Peach.Pro Peach.LLM Peach.LLM.Validations.Common; do
  if [ ! -f "$STAGING/$assembly.dll" ]; then
    echo "Error: published installation is missing '$assembly.dll'." >&2
    exit 1
  fi
done

mkdir -p "$STAGING/Plugins"
cp "$STAGING/Peach.LLM.dll" "$STAGING/Peach.LLM.Validations.Common.dll" "$STAGING/Plugins/"
for launcher in peach pittool; do
  assembly=Peach
  [ "$launcher" != pittool ] || assembly=PitTool
  cat > "$STAGING/$launcher" <<EOF
#!/usr/bin/env bash
set -euo pipefail
LAUNCHER_DIR="\$(cd "\$(dirname "\${BASH_SOURCE[0]}")" && pwd)"
exec dotnet "\$LAUNCHER_DIR/$assembly.dll" "\$@"
EOF
  chmod +x "$STAGING/$launcher"
done

# Probe the downloaded distribution before replacing any existing installation.
(
  cd "$STAGING"
  ./peach --showenv > peach.txt
  ./pittool makexsd
)
for assembly in Peach PitTool Peach.LLM.Validations.DataModel Peach.LLM.Validations.Mutator; do
  for suffix in dll deps.json runtimeconfig.json; do
    if [ ! -f "$STAGING/$assembly.$suffix" ]; then
      echo "Error: published installation is missing '$assembly.$suffix'." >&2
      exit 1
    fi
  done
done
# mktemp creates a private directory; installed runtime files must be readable by workers.
chmod -R a+rX "$STAGING"
if [ -e "$SDK_DIR" ]; then
  BACKUP="$SDK_DIR.backup.$(date +%Y%m%d%H%M%S).$$"
  mv "$SDK_DIR" "$BACKUP"
  echo "Previous SDK preserved in: $BACKUP"
fi
mv "$STAGING" "$SDK_DIR"
STAGING=""
mkdir -p "$ROOT/peach"
cp "$SDK_DIR/peach.txt" "$SDK_DIR/peach.xsd" "$ROOT/peach/"
cp "$ROOT/agent-reference/llm-peach-sdk.md" "$ROOT/peach/README.md"
echo "Installed local .NET 8 Peach runtime and SDK in: $SDK_DIR"
