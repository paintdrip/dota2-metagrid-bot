"""CLI output must also work in Task Scheduler, pipes and non-Russian Windows."""
import os
from pathlib import Path
import subprocess
import sys

import pytest


@pytest.mark.parametrize("args,code,stream,needle", [
    (["--help"], 0, "stdout", "Ежедневное обновление"),
    (["--mode", "неизвестно"], 2, "stderr", "неизвестно"),
])
def test_redirected_cyrillic_is_utf8_on_a_western_codepage(args, code, stream, needle):
    program = Path(__file__).resolve().parents[1] / "metagrid.py"
    p = subprocess.run([sys.executable, str(program), *args], capture_output=True,
                       env={**os.environ, "PYTHONIOENCODING": "cp1252:strict"}, timeout=15)
    assert p.returncode == code, p.stderr
    assert needle in getattr(p, stream).decode("utf-8")
