"""Subprocess collection independent of terminal rendering."""
from __future__ import annotations

import subprocess
from core.interaction import get_interaction


def run_output(cmd: list[str], *, title: str = '') -> subprocess.CompletedProcess[str]:
    port = get_interaction()
    lines: list[str] = []
    with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1) as process:
        assert process.stdout is not None
        try:
            for line in process.stdout:
                lines.append(line.rstrip('\n'))
                if port:
                    port.check_cancelled()
                    port.emit('output', {'title': title, 'text': line.rstrip()[:4000]})
            process.wait()
        except BaseException:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
            raise
    return subprocess.CompletedProcess(cmd, process.returncode, '\n'.join(lines))
