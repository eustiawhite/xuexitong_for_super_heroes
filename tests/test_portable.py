"""Check the actual Windows entry points without a login or a running server."""

import os
from pathlib import Path
import shutil
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows batch installation")


def launch(folder):
    system = Path(os.environ["SystemRoot"])
    env = dict(
        os.environ,
        PATH=os.pathsep.join(map(str, [system / "System32", system / "System32/WindowsPowerShell/v1.0"])),
        PIP_NO_INDEX="1",
        HTTP_PROXY="http://127.0.0.1:1",
        HTTPS_PROXY="http://127.0.0.1:1",
    )
    return subprocess.run(
        ["cmd.exe", "/d", "/c", "start.bat"],
        input=b"\r\n",
        capture_output=True,
        cwd=folder,
        env=env,
        timeout=120,
    )


def test_offline_first_launch_and_reuse(tmp_path):
    folder = tmp_path / "解压 目录"
    folder.mkdir()
    for name in ("install.bat", "start.bat"):
        shutil.copyfile(ROOT / name, folder / name)
    # Only exercise the launcher here. Do not open a browser or bind a real port.
    (folder / "run.py").write_text(
        "from pathlib import Path\n"
        "import sys, fastapi, playwright.async_api\n"
        "assert Path(sys.executable).samefile('.runtime/python.exe')\n"
        "print('APP_STARTED')\n",
        encoding="utf8",
    )
    archive = folder / "runtime.zip"
    archive.write_bytes(b"incomplete")
    failed = launch(folder)
    assert failed.returncode and b"APP_STARTED" not in failed.stdout
    assert not (folder / ".runtime").exists()

    shutil.copyfile(ROOT / "runtime.zip", archive)
    first = launch(folder)
    assert first.returncode == 0 and b"APP_STARTED" in first.stdout, first.stderr
    marker = folder / ".runtime/.bundle"
    created = marker.stat().st_mtime_ns
    again = launch(folder)
    assert again.returncode == 0 and b"APP_STARTED" in again.stdout, again.stderr
    assert marker.stat().st_mtime_ns == created
