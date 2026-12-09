"""Build a source-free application tree (run with uv and Nuitka installed)."""
from __future__ import annotations

import argparse
import importlib.machinery
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
PACKAGES = {
    "core": "core", "pipeline": "pipeline", "prompts": "prompts",
    "peach_dsl": "peach_dsl", "chat_backend": "chat-backend",
}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "build/compiled")
    args = parser.parse_args()
    output = args.output.resolve()
    # Never delete a caller-supplied output directory implicitly.
    output.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory(prefix="fuzz-agent-nuitka-") as temporary:
        staging = Path(temporary)
        for package, source in PACKAGES.items():
            destination = staging / package
            shutil.copytree(ROOT / source, destination, ignore=shutil.ignore_patterns(
                "__pycache__", "*.egg-info", "pyproject.toml"))
            (destination / "__init__.py").touch(exist_ok=True)
            subprocess.run([
                sys.executable, "-m", "nuitka", "--module", str(destination),
                f"--include-package={package}", "--nofollow-imports",
                "--disable-ccache", "--remove-output", "--no-pyi-file",
                f"--output-dir={output}",
            ], cwd=staging, check=True)
            if not any((output / f"{package}{suffix}").is_file()
                       for suffix in importlib.machinery.EXTENSION_SUFFIXES):
                raise RuntimeError(f"Missing compiled package: {package}")

    for resource in ("agent-reference", "examples", "scripts/validation"):
        shutil.copytree(ROOT / resource, output / resource)
    for resource in ("core/log_viewer.html", "chat-backend/knowledge.md",
                     "peach_dsl/sdk.pyi", "peach_dsl/py.typed"):
        relative = resource.replace("chat-backend/", "chat_backend/")
        target = output / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / resource, target)
    (output / "peach_dsl/__init__.pyi").write_text("from .sdk import *\n", encoding="utf-8")
    # uv run --no-sync uses the preinstalled environment without local source projects.
    (output / "pyproject.toml").write_text(
        '[project]\nname = "fuzz-agent-runtime"\nversion = "0.1.0"\n'
        'requires-python = ">=3.10"\ndependencies = []\n'
        '[tool.uv]\npackage = false\n', encoding="utf-8")
    forbidden = [path for path in output.rglob("*")
                 if path.suffix in {".py", ".pyc", ".c", ".o"}]
    if forbidden:
        raise RuntimeError(f"Source/build files in runtime tree: {forbidden}")


if __name__ == "__main__":
    main()
