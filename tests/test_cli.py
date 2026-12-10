import subprocess
import sys


def test_help_runs():
    out = subprocess.run(
        [sys.executable, "-m", "desklab.cli", "--help"], capture_output=True, text=True
    )
    assert out.returncode == 0
    assert "desklab" in out.stdout
