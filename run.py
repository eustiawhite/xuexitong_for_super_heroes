import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import os
import threading
import webbrowser
import asyncio
import uvicorn
from ink.server import app, BASE, PORT, ORIGIN

if __name__ == "__main__":
    tmp = BASE / "data" / "tmp"
    tmp.mkdir(exist_ok=True, parents=True)
    os.environ["TMP"] = os.environ["TEMP"] = str(tmp)
    if "--quiet" not in sys.argv:
        threading.Timer(1.5, webbrowser.open, args=(ORIGIN,)).start()
    config = uvicorn.Config(app, host="127.0.0.1", port=PORT, access_log=False)
    asyncio.run(uvicorn.Server(config).serve())
