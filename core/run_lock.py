"""One writer per repository, including CLI and HTTP workers (POSIX)."""
from __future__ import annotations

import fcntl
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class RunLock:
    def __init__(self, root: Path = ROOT) -> None:
        path = root / '.cache' / 'peach-run.lock'
        path.parent.mkdir(parents=True, exist_ok=True)
        self.file = path.open('a+')
        try:
            fcntl.flock(self.file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            self.file.close()
            raise RuntimeError('Another CLI or web pipeline is active in this workspace.') from None

    def close(self) -> None:
        # Do not LOCK_UN: the worker inherits the same open file description.
        self.file.close()

    def __enter__(self) -> RunLock:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()
