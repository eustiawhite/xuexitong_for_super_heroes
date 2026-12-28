"""Build runtime.zip from public artifacts only. Requires Python 3.12 and pip."""

import hashlib
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from urllib.request import urlretrieve
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
LOCK = ROOT / "tools/runtime.lock"
PYTHON = "python-3.12.10-embed-amd64.zip"
PYTHON_URL = "https://www.python.org/ftp/python/3.12.10/" + PYTHON
PYTHON_HASH = "4acbed6dd1c744b0376e3b1cf57ce906f9dc9e95e68824584c8099a63025a3c3"


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def download(folder):
    urlretrieve(PYTHON_URL, folder / PYTHON)
    subprocess.run(
        [
            sys.executable, "-m", "pip", "download", "--only-binary=:all:",
            "--platform=win_amd64", "--python-version=3.12", "--implementation=cp",
            "--abi=cp312", "--require-hashes", "--no-deps", "--dest", str(folder),
            "-r", str(LOCK),
        ],
        check=True,
    )


def package(folder, output):
    python = folder / PYTHON
    wheels = sorted(folder.glob("*.whl"))
    expected = sorted(
        line.split("--hash=sha256:")[1]
        for line in LOCK.read_text(encoding="ascii").splitlines()
        if line and not line.startswith("#")
    )
    if digest(python) != PYTHON_HASH or sorted(map(digest, wheels)) != expected:
        raise ValueError("Runtime inputs do not match the pinned distributions")

    # Avoid machine-specific paths, pip launchers, caches and local site-packages.
    names = set()
    with ZipFile(output, "w") as bundle:
        for source in [python, *wheels]:
            with ZipFile(source) as archive:
                for item in sorted(archive.infolist(), key=lambda i: i.filename):
                    if item.is_dir():
                        continue
                    name = item.filename
                    if ":" in name or "\\" in name or any(
                        part in ("", ".", "..") for part in name.split("/")
                    ):
                        raise ValueError(name)
                    content = archive.read(item)
                    if source != python:
                        # All pinned wheels install directly into site-packages
                        # except for greenlet's C header.
                        if ".data/headers/" in name:
                            name = "Include/" + name.split(".data/headers/")[1]
                        elif ".data/" in name:
                            raise ValueError("Unsupported wheel layout: " + name)
                        else:
                            name = "Lib/site-packages/" + name
                    elif name == "python312._pth":
                        content = b"python312.zip\n.\nLib\\site-packages\n..\nimport site\n"
                    if name.casefold() in names:
                        raise ValueError("Duplicate runtime file: " + name)
                    names.add(name.casefold())
                    info = ZipInfo(name)
                    info.create_system = 0
                    bundle.writestr(info, content, compress_type=ZIP_DEFLATED)
    print(f"{len(names)} files, SHA256 {digest(output)}")


if __name__ == "__main__":
    with TemporaryDirectory() as tmp:
        folder = Path(tmp)
        if len(sys.argv) == 1:
            download(folder)
        elif len(sys.argv) == 2:
            folder = Path(sys.argv[1])
        else:
            sys.exit("Usage: build_runtime.py [directory with verified inputs]")
        package(folder, ROOT / "runtime.zip")
