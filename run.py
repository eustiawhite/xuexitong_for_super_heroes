import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import os
import http.client
import webbrowser
import asyncio
from contextlib import suppress
import uvicorn
from ink.server import app, BASE, PORT, ORIGIN


URL = ORIGIN + "/"


def open_edge():
    for key in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
        if not os.environ.get(key):
            continue
        exe = Path(os.environ[key]) / "Microsoft/Edge/Application/msedge.exe"
        if exe.is_file():
            try:
                os.startfile(str(exe), arguments=URL)
                return
            except OSError:
                continue
    os.startfile("microsoft-edge:" + URL)


async def open_workbench(visited, timeout=8):
    try:
        async with asyncio.timeout(timeout):
            if await asyncio.to_thread(webbrowser.open, URL):
                if visited is not None:
                    await visited.wait()
                return
    except (TimeoutError, OSError, webbrowser.Error):
        pass
    if visited is not None and visited.is_set():
        return
    print("默认浏览器未响应，正在尝试用 Microsoft Edge 打开工作台。", flush=True)
    try:
        await asyncio.to_thread(open_edge)
        if visited is not None:
            await asyncio.wait_for(visited.wait(), timeout)
    except (TimeoutError, OSError):
        print(f"请手动将以下地址粘贴到浏览器地址栏：{URL}", flush=True)


class WorkbenchServer(uvicorn.Server):
    def __init__(self, quiet=False):
        self.quiet = quiet
        self.visited = asyncio.Event()
        config = uvicorn.Config(
            self.workbench, interface="asgi3", host="127.0.0.1", port=PORT, access_log=False
        )
        super().__init__(config)

    async def workbench(self, scope, receive, send):
        if scope["type"] == "http" and scope["method"] == "GET" and scope["path"] == "/":
            self.visited.set()
        await app(scope, receive, send)

    async def main_loop(self):
        # Uvicorn only enters this loop after binding its listening socket.
        if self.quiet:
            return await super().main_loop()
        print(f"工作台已启动，请保持此窗口打开。手动访问地址：{URL}", flush=True)
        launch = asyncio.create_task(open_workbench(self.visited))
        try:
            await super().main_loop()
        finally:
            launch.cancel()
            with suppress(asyncio.CancelledError):
                await launch


def already_running():
    # Don't open an unrelated program that happens to occupy the same port.
    conn = http.client.HTTPConnection("127.0.0.1", PORT, timeout=2)
    try:
        expected = (BASE / "web/index.html").read_bytes()
        conn.request("GET", "/")
        response = conn.getresponse()
        return response.status == 200 and response.read(len(expected) + 1) == expected
    except (OSError, http.client.HTTPException):
        return False
    finally:
        conn.close()


async def serve(quiet=False):
    server = WorkbenchServer(quiet)
    try:
        await server.serve()
    except SystemExit as exc:
        if server.started or quiet or not exc.code:
            raise
        if not await asyncio.to_thread(already_running):
            print(f"工作台未能启动。请检查端口 {PORT} 是否被占用，或查看上方错误提示。")
            raise
        print(f"工作台已在运行，正在重新打开 {URL}", flush=True)
        await open_workbench(None)


if __name__ == "__main__":
    tmp = BASE / "data" / "tmp"
    tmp.mkdir(exist_ok=True, parents=True)
    os.environ["TMP"] = os.environ["TEMP"] = str(tmp)
    asyncio.run(serve(quiet="--quiet" in sys.argv))
