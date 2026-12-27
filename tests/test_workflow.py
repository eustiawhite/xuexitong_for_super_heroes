import asyncio
from types import SimpleNamespace

import pytest
from playwright.async_api import async_playwright
from ink import server
from ink.archive import Archive, file_list, manifest
from ink.submit import SubmissionService, draft_endpoint


@pytest.fixture()
def jobs(tmp_path, monkeypatch):
    db = Archive(tmp_path)
    monkeypatch.setattr(server, "db", db)
    monkeypatch.setattr(server, "approval", {})
    monkeypatch.setattr(server, "job", dict(busy=False))
    monkeypatch.setattr(server, "runner", None)
    db.merge_courses([dict(course_key="1", class_id="1", name="课程")])
    for n in range(4):
        a = dict(
            kind="task" if n == 2 else "work",
            title=f"练习{n}",
            category="作业",
            work_id=str(n),
            status="未交",
            detail_url=f"https://mooc1.chaoxing.com/mooc-ans/mooc2/work/task?workId={n}",
        )
        db.commit_item(db.selected()[0], a, dict(text="", markdown=""))
        if n != 3:
            (db.path(a["folder"]) / "submission/answer.txt").write_text(
                "answer", encoding="utf8"
            )
    return list(db.items)


def test_batch_limits(jobs):
    x, y, task, empty = jobs
    for ids in ([], [x, x], [x, task], [empty]):
        with pytest.raises(ValueError):
            server.dispatch("review", dict(ids=ids))
    with pytest.raises(ValueError):
        server.dispatch("draft", dict(id=task, upload=True))
    with pytest.raises(ValueError):
        server.dispatch("draft", dict(id=x))
    for changed in ([y, x], [x]):
        token = server.dispatch("review", dict(ids=[x, y]))["token"]
        with pytest.raises(ValueError, match="过期"):
            server.dispatch("submit", dict(ids=changed, token=token, confirmed=True))
    token = server.dispatch("review", dict(ids=[x, y]))["token"]
    server.dispatch("trash", dict(id=y))
    assert token not in server.approval
    server.dispatch("restore", dict(id=y))
    token = server.dispatch("review", dict(ids=[x, y]))["token"]
    db = server.db
    (db.path(db.items[y]["folder"]) / "submission/answer.txt").write_text("change")
    with pytest.raises(ValueError, match="文件已变动"):
        server.dispatch("submit", dict(ids=[x, y], token=token, confirmed=True))


def test_batch_partial(jobs, monkeypatch):
    sent = []

    async def fake_send(self, ctx, db, a, expected):
        sent.append(a["id"])
        if a["id"] == jobs[0]:
            raise ValueError("未确认")
        return "已提交"

    async def run():
        monkeypatch.setattr(
            server,
            "session",
            SimpleNamespace(ctx=None, client=lambda: asyncio.sleep(0)),
        )
        monkeypatch.setattr(SubmissionService, "send", fake_send)
        ids = jobs[:2]
        review = server.dispatch("review", dict(ids=ids))
        assert [e["id"] for e in review["entries"]] == ids
        payload = dict(ids=ids, token=review["token"], confirmed=True)
        server.dispatch("submit", payload)
        await server.runner
        assert sent == ids and "1 / 2" in server.job["message"]
        assert "未确认" in server.job["results"][0]
        assert "已提交" in server.job["results"][1]
        with pytest.raises(ValueError):
            server.dispatch("submit", payload)

    asyncio.run(run())


def test_save_only_on_verified_mock(jobs):
    db = server.db
    a = db.items[jobs[0]]
    base = db.path(a["folder"])
    digest = manifest(file_list(base / "submission"))
    receipt = base / "result/draft.json"
    remote = dict(answer="", allow=True, button="暂时保存")
    posts = []
    assert draft_endpoint(
        "https://mooc1.chaoxing.com/work/addStudentWorkNewWeb?pyFlag=1&saveStatus=1"
    )
    assert not draft_endpoint(
        "https://mooc1.chaoxing.com/work/addStudentWorkNewWeb?pyFlag=0&saveStatus=1"
    )

    async def run():
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(channel="msedge")
            ctx = await browser.new_context()

            async def mock(route):
                request = route.request
                if request.method == "POST":
                    posts.append(request.url)
                    if remote["allow"]:
                        remote["answer"] = request.post_data
                    await route.fulfill(json=dict(status=remote["allow"]))
                    return
                await route.fulfill(
                    content_type="text/html; charset=utf-8",
                    body="""
                    <input id="workId" value="0">
                    <textarea id="body">ANSWER</textarea>
                    <a href="javascript:;" onclick="saveWork();">LABEL</a>
                    <button onclick="fetch('/submit',{method:'POST'})">提交</button>
                    <script>
                    function saveWork(){
                        fetch('/mooc-ans/work/addStudentWorkNewWeb?saveStatus=1&pyFlag=1',
                            { method:'POST', body:document.querySelector('textarea').value })
                    }
                    </script>""".replace("ANSWER", remote["answer"]).replace(
                        "LABEL", remote["button"]
                    ),
                )

            await ctx.route("**/*", mock)
            service = SubmissionService()
            remote["button"] = "提交"
            with pytest.raises(ValueError, match="暂时保存"):
                await service.draft(ctx, db, a, digest)
            assert not posts and not receipt.exists()
            remote.update(button="暂时保存", allow=False)
            with pytest.raises(ValueError, match="未确认"):
                await service.draft(ctx, db, a, digest)
            assert not receipt.exists()
            remote.update(allow=True)
            assert "已保存草稿" in await service.draft(ctx, db, a, digest)
            assert remote["answer"] == "answer" and receipt.exists()
            assert "未重复上传" in await service.draft(ctx, db, a, digest)
            remote.update(answer="edited")
            with pytest.raises(ValueError, match="已有作答"):
                await service.draft(ctx, db, a, digest)
            assert len(posts) == 2 and all(draft_endpoint(u) for u in posts)
            assert db.public_item(a)["state"] == "待拍板"
            await browser.close()

    asyncio.run(run())


def test_attachment_draft_and_reuse_on_submit(jobs):
    db = server.db
    a = db.items[jobs[0]]
    base = db.path(a["folder"])
    (base / "submission/result.pdf").write_bytes(b"example")
    expected = manifest(file_list(base / "submission"))
    captured = []
    html = """
    <div contenteditable="true" id="answer"></div>
    <a href="javascript:;" onclick="saveWork();">暂时保存</a>
    <button onclick="finish()">提交</button>
    <script>
    const body = document.querySelector("#answer");
    body.innerHTML = localStorage.getItem('draft') || "";
    window.UE = {instants:{abc:{body,setContent: s => body.innerHTML=s}}};
    function saveWork() {
      localStorage.setItem('draft', body.innerHTML);
      fetch('/work/addStudentWorkNewWeb?pyFlag=1&saveStatus=1',{method:'POST'});
    }
    function finish() {
      document.body.innerHTML = '提交成功';
    }
    </script>"""

    class MockEditor(SubmissionService):
        async def _upload_files(self, page, files):
            captured.append([p.name for p in files])
            await page.evaluate("""() => {
              const el = document.createElement("iframe");
              el.className = "attach-iframe";
              el.setAttribute("filename", "result.pdf");
              el.setAttribute("objectid", "file1");
              document.querySelector("#answer").append(el);
            }""")
            return dict(uploaded=captured[-1])

        async def _confirm_modal(self, page):
            assert "提交成功" in await page.inner_text("body")

    async def run():
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(channel="msedge")
            ctx = await browser.new_context()

            async def mock(route):
                if route.request.method == "POST":
                    assert draft_endpoint(route.request.url)
                    return await route.fulfill(json=dict(status=True))
                await route.fulfill(content_type="text/html; charset=utf-8", body=html)

            await ctx.route("**/*", mock)
            service = MockEditor()
            await service.draft(ctx, db, a, expected)
            assert db.public_item(a)["state"] == "待拍板"
            await service.send(ctx, db, a, expected)
            assert db.public_item(a)["state"] == "已提交"
            assert captured == [["result.pdf"]]
            await browser.close()

    asyncio.run(run())
