import asyncio
from unittest.mock import Mock

import pytest

import run
from ink import server as api


def test_open_after_server_is_reachable(monkeypatch, free_tcp_port):
    # Fetch the actual page instead of starting a desktop browser.
    monkeypatch.setattr(run, "PORT", free_tcp_port)
    origin = f"http://127.0.0.1:{free_tcp_port}"
    monkeypatch.setattr(run, "URL", origin + "/")
    monkeypatch.setattr(api, "ORIGIN", origin)
    edge = Mock()
    monkeypatch.setattr(run, "open_edge", edge)

    async def check():
        server = run.WorkbenchServer()
        attempts = []

        def visit(url):
            attempts.append((url, server.started, run.already_running()))
            return True

        monkeypatch.setattr(run.webbrowser, "open", visit)
        task = asyncio.create_task(server.serve())
        try:
            async with asyncio.timeout(6):
                while not attempts:
                    await asyncio.sleep(0.05)
            assert attempts == [(origin + "/", True, True)]
            assert server.visited.is_set()
            edge.assert_not_called()
        finally:
            server.should_exit = True
            await task

    asyncio.run(check())


@pytest.mark.parametrize("same_app", [True, False])
def test_busy_port_only_reopens_known_workbench(monkeypatch, same_app):
    async def occupied(self):
        raise SystemExit(1)

    default = Mock(return_value=True)
    monkeypatch.setattr(run.WorkbenchServer, "serve", occupied)
    monkeypatch.setattr(run, "already_running", lambda: same_app)
    monkeypatch.setattr(run.webbrowser, "open", default)
    if same_app:
        asyncio.run(run.serve())
        default.assert_called_once_with(run.URL)
    else:
        with pytest.raises(SystemExit):
            asyncio.run(run.serve())
        default.assert_not_called()


def test_rejected_or_silently_ignored_open(monkeypatch):
    async def check():
        for accepted in (False, True):
            visited = asyncio.Event()
            default = Mock(return_value=accepted)
            fallback = Mock()
            monkeypatch.setattr(run.webbrowser, "open", default)
            monkeypatch.setattr(run, "open_edge", fallback)
            await run.open_workbench(visited, timeout=0.05)
            default.assert_called_once_with(run.URL)
            fallback.assert_called_once_with()

    asyncio.run(check())
