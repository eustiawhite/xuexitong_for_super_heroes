import asyncio
import json
from types import SimpleNamespace

import pytest
from playwright.async_api import async_playwright
from ink import server
from ink.archive import Archive, file_list, manifest, fingerprint, submission_files
from ink.submit import SubmissionService, check_prior, draft_endpoint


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


def test_local_answer_editor(jobs, monkeypatch):
    db = server.db
    uid = jobs[3]
    folder = db.path(db.items[uid]["folder"]) / "submission"
    answer = folder / "answer.txt"
    request = dict(id=uid)
    empty = server.dispatch("answer", request)
    assert empty["text"] == "" and not answer.exists()

    def save(text, version):
        return server.dispatch("save-answer", dict(request, text=text, version=version))

    assert save(" \u200b", empty["version"])["state"] == "未提交"
    assert not answer.exists()
    assert save("文字", empty["version"])["state"] == "待拍板"
    assert answer.read_text(encoding="utf8") == "文字"
    with pytest.raises(ValueError, match="其他程序"):
        save("过期的更改", empty["version"])
    preview = server.dispatch("review", request)
    current = server.dispatch("answer", request)
    assert save("", current["version"])["state"] == "未提交"
    assert preview["token"] not in server.approval and not answer.read_bytes()
    answer.write_bytes(b"\xff")
    with pytest.raises(ValueError, match="UTF-8"):
        server.dispatch("answer", request)
    assert answer.read_bytes() == b"\xff"
    with pytest.raises(ValueError, match="普通作业"):
        server.dispatch("answer", dict(id=jobs[2]))
    monkeypatch.setitem(server.job, "busy", True)
    with pytest.raises(ValueError, match="当前操作"):
        save("冲突", current["version"])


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


@pytest.mark.parametrize("body", [None, b"", b" ", "\ufeff\u200b \r\n\u00a0".encode()])
def test_optional_answer_and_approval(jobs, body):
    db = server.db
    a = db.items[jobs[3]]
    folder = db.path(a["folder"]) / "submission"
    answer = folder / "answer.txt"
    if body is not None:
        answer.write_bytes(body)
    assert db.public_item(a)["state"] == "未提交"
    request = dict(id=a["id"])
    with pytest.raises(ValueError, match="没有可交内容"):
        server.dispatch("review", request)
    pdf = folder / "report.pdf"
    pdf.write_bytes(b"")
    with pytest.raises(ValueError, match="空文件"):
        server.dispatch("review", request)
    pdf.write_bytes(b"pdf")
    assert db.public_item(a)["submission"] == ["report.pdf"]
    assert db.public_item(a)["state"] == "待拍板"
    entry = server.dispatch("review", request)
    assert entry["entries"][0]["attachments_only"]
    assert entry["files"] == [{"name": "report.pdf", "size": 3}]
    answer.write_text("added after approval", encoding="utf8")
    with pytest.raises(ValueError, match="文件已变动"):
        server.dispatch("submit", dict(request, token=entry["token"], confirmed=True))


def test_clear_consent_is_per_work_and_requires_preview(jobs, monkeypatch):
    db = server.db
    x, y = jobs[:2]
    sub = db.path(db.items[x]["folder"]) / "submission"
    (sub / "answer.txt").write_bytes(b" ")
    (sub / "report.pdf").write_bytes(b"mock")
    monkeypatch.setattr(server, "begin", lambda fn, *args: args[-1])
    draft = dict(id=x, upload=True)
    assert not server.dispatch("draft", draft)
    assert not server.dispatch("draft", dict(draft, clear_text=True))
    assert server.dispatch("draft", dict(draft, files=["report.pdf"], clear_text=True))

    def submit(ids):
        token = server.dispatch("review", dict(ids=[x, y]))["token"]
        return server.dispatch(
            "submit", dict(ids=[x, y], confirmed=True, token=token, clear_ids=ids)
        )

    assert submit([]) == set()
    assert submit([x]) == {x}
    with pytest.raises(ValueError, match="仅交附件"):
        submit([y])


def test_receipt_cannot_authorize_different_content_or_cards(jobs):
    db = server.db
    a = db.items[jobs[0]]
    folder = db.path(a["folder"]) / "submission"
    doc = folder / "report.pdf"
    doc.write_bytes(b"original")
    prior = dict(
        present=True, text="answer", files=[[doc.name, "original-card"]], media=[]
    )
    old = dict(
        id=a["id"],
        answer=fingerprint(prior),
        digest=manifest(file_list(folder)),
        files=[p.name for p in file_list(folder)],
    )
    assert check_prior(old, a["id"], manifest([doc]), prior, [doc], "")
    for changed in (
        dict(prior, files=[[doc.name, "other-card"]]),
        dict(prior, text="web edit"),
    ):
        with pytest.raises(ValueError, match="平台已有作答"):
            check_prior(old, a["id"], manifest([doc]), changed, [doc], "")
    with pytest.raises(ValueError, match="回执"):
        check_prior({}, a["id"], manifest([doc]), prior, [doc], "")
    newer = dict(old, attachment_digest=manifest([doc]))
    assert check_prior(newer, a["id"], manifest([doc]), prior, [doc], "")
    (folder / "answer.txt").write_bytes(b" ")
    blank = dict(prior, text="")
    blank_receipt = dict(
        old, answer=fingerprint(blank), digest=manifest(file_list(folder))
    )
    assert not check_prior(blank_receipt, a["id"], manifest([doc]), blank, [doc], "")
    doc.write_bytes(b"replaced")
    for receipt in (old, newer):
        with pytest.raises(ValueError, match="附件已变动"):
            check_prior(receipt, a["id"], manifest([doc]), prior, [doc], "")


@pytest.mark.parametrize("mode", ["new", "legacy-save", "legacy-submit"])
def test_attachment_only_end_to_end(jobs, mode):
    db = server.db
    a = db.items[jobs[0]]
    base = db.path(a["folder"])
    folder = base / "submission"
    answer = folder / "answer.txt"
    original = "kernel='rbf' & <sample>"
    answer.write_bytes((original + "\r\n").encode())
    (folder / "file.pdf").write_bytes(b"mock")
    old_digest = manifest(file_list(folder))
    receipt = base / "result/draft.json"
    answer.write_bytes(b"" if mode == "new" else b" ")
    expected = manifest(submission_files(folder))
    before = dict(text=original, files=[["file.pdf", "oid"]], media=[], present=True)
    if mode != "new":
        receipt.write_text(
            json.dumps(
                dict(
                    id=a["id"],
                    answer=fingerprint(before),
                    digest=old_digest,
                    files=["answer.txt", "file.pdf"],
                )
            ),
            encoding="utf8",
        )
    remote = dict(html="", posts=0, uploads=0, submitted=0)
    html = """
      <div contenteditable="true" id="editor"></div>
      <textarea hidden name="answer1"></textarea>
      <a href="javascript:;" onclick="saveWork();">暂时保存</a>
      <button onclick="finish()">提交</button>
      <script>
        const body=document.querySelector("#editor");
        body.innerHTML=INITIAL;
        const field=document.querySelector("textarea");
        field.value=body.innerHTML;
        const editor={body,getContent(){return body.innerHTML},sync(){field.value=body.innerHTML}};
        window.UE={instants:{a:editor}};
        function saveWork(){
          editor.sync();
          fetch("/work/addStudentWorkNewWeb?pyFlag=1&saveStatus=1",
                {method:"POST",body:field.value});
        }
        function finish(){
          window.final=field.value;
          document.body.innerHTML="提交成功"
        }
      </script>"""
    card = '<div class="editor-iframe"><iframe class="attach-iframe" filename="file.pdf" objectid="oid"></iframe></div>'
    if mode != "new":
        remote["html"] = card + "<p>\u200bkernel='rbf' &amp; &lt;sample&gt;\ufeff</p>"

    class Mock(SubmissionService):
        async def _upload_files(self, page, files):
            remote["uploads"] += 1
            assert [p.name for p in files] == ["file.pdf"]
            await page.evaluate(
                "s=>document.querySelector('#editor').innerHTML=s", card + "\u200b"
            )
            return dict(uploaded=["file.pdf"], via="UEditor 附件")

        async def _confirm_modal(self, page):
            final = await page.evaluate("window.final")
            assert "kernel" not in final and final.count("attach-iframe") == 1
            remote["submitted"] += 1

    async def run():
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(channel="msedge")
            ctx = await browser.new_context()

            async def route_handler(route):
                if route.request.method == "POST":
                    assert draft_endpoint(route.request.url)
                    remote["html"] = route.request.post_data
                    remote["posts"] += 1
                    return await route.fulfill(json={"status": True})
                return await route.fulfill(
                    content_type="text/html; charset=utf-8",
                    body=html.replace("INITIAL", json.dumps(remote["html"])),
                )

            await ctx.route("**/*", route_handler)
            svc = Mock(allow_clear=True)
            if mode == "legacy-save":
                with pytest.raises(ValueError, match="确认清除"):
                    await Mock().draft(ctx, db, a, expected)
                assert not remote["posts"]
            if mode != "legacy-submit":
                await svc.draft(ctx, db, a, expected)
                assert remote["posts"] == 1 and remote["submitted"] == 0
                assert (
                    "kernel" not in remote["html"]
                    and remote["html"].count("attach-iframe") == 1
                )
                assert (
                    json.loads(receipt.read_text(encoding="utf8"))["attachment_digest"]
                    == expected
                )
                assert "未重复上传" in await svc.draft(ctx, db, a, expected)
            await svc.send(ctx, db, a, expected)
            assert remote["submitted"] == 1
            assert remote["posts"] == int(mode != "legacy-submit")
            assert remote["uploads"] == int(mode == "new")
            assert db.public_item(a)["state"] == "已提交"
            await browser.close()

    asyncio.run(run())


def test_ueditor_quotes_and_invisible_spaces():
    async def run():
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(channel="msedge")
            page = await browser.new_page()
            await page.set_content("""
                <div id="editor" contenteditable="true"></div>
                <script>
                const body=document.querySelector('#editor');
                window.UE={instants:{a:{body,setContent(s){
                    window.sent=s;
                    body.innerHTML='\\u200b'+s+'\\ufeff';
                }}}};
                </script>""")
            service = SubmissionService()
            text = "kernel='rbf' & <input>"
            assert (await service._fill_text(page, text))["filled"]
            assert (
                await page.evaluate("window.sent") == "kernel='rbf' &amp; &lt;input&gt;"
            )
            assert (await service._answer(page))["text"] == text
            await browser.close()

    asyncio.run(run())
