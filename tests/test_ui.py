"""本机浏览器烟雾测试，全部路由接到测试目录，禁止外网和提交。"""

import asyncio
import httpx
from playwright.async_api import async_playwright
from ink import server
from ink.archive import Archive
from ink.session import Session


def test_setup_select_detail_confirm(tmp_path, monkeypatch):
    db = Archive(tmp_path)
    monkeypatch.setattr(server, "db", db)
    monkeypatch.setattr(server, "session", Session(db))
    monkeypatch.setattr(server, "approval", {})
    db.merge_courses(
        [
            dict(name="模拟课程", course_key="1", class_id="2", course_id="4", cpi="7"),
            dict(name="空课程", course_key="2", class_id="3", course_id="5", cpi="7"),
        ]
    )
    db.update_resources(
        db.courses["1"],
        [
            dict(
                name="讲义.pdf",
                path="课件",
                source="data",
                rid="9",
                size="4 MB",
                url="",
            ),
        ],
        "data",
    )
    for kind in ("task", "work"):
        a = dict(
            kind=kind,
            category="作业" if kind == "work" else "分组任务",
            title="测试" + kind,
            work_id="12",
            status="未交",
            due_at="2099-01-02T12:00+08:00" if kind == "task" else "2099-01-01T12:00+08:00",
        )
        folder = db.item_folder(db.selected()[0], a)
        (folder / "attachments/示意.png").write_bytes(
            (server.BASE / "web/eustia.png").read_bytes()
        )
        md = """## 测试%s

题量: 1
满分: 100

作答时间:*11-09 10:34*至*12-27 23:30*

### 示例要求

- **演示** 和 `demo`

| 项目 | 分数 |
| --- | --- |
| 文档 | 40 |

> 说明

```py
print("hello")
```

![示意图](attachments/示意.png)
![远程](https://example.org/blocked.png)
[网页](https://example.org)
[不安全](javascript:alert(1))
<img src=x onerror="alert(1)">
""" % kind
        db.commit_item(db.selected()[0], a, dict(markdown=md, text="示例要求"))
    submission = db.path(a["folder"]) / "submission"
    (submission / "answer.txt").write_bytes(b" ")
    (submission / "report.pdf").write_bytes(b"mock")

    async def run():
        async with (
            async_playwright() as p,
            httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app)) as client,
        ):
            br = await p.chromium.launch(channel="msedge")
            page = await br.new_page()
            page.set_default_timeout(4000)
            calls = []
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))

            async def local(route):
                request = route.request
                calls.append(request.url)
                if not request.url.startswith(
                    server.ORIGIN + "/"
                ) or request.url.endswith("/submit"):
                    await route.abort()
                    return
                res = await client.request(
                    request.method,
                    request.url,
                    headers=request.headers,
                    content=request.post_data_buffer,
                )
                await route.fulfill(
                    status=res.status_code, body=res.content, headers=dict(res.headers)
                )

            await page.route("**/*", local)
            await page.add_init_script("""Object.defineProperty(navigator, "clipboard", {
                value: { writeText: async value => {window.copied = value} }
            })""")
            await page.goto(server.ORIGIN)

            async def click(action):
                await page.locator(f'[data-act="{action}"]').first.click()

            assert await page.title() == f"{server.app.title} · {server.app.version}"
            assert await page.locator("#setup .brand small").is_visible()
            await click("joke")
            assert "恶作剧完毕" in await page.locator(".secret").inner_text()
            assert not await page.locator('input[type="password"], #account').count()
            assert await page.locator("#meme").evaluate("img => img.naturalWidth > 0")
            assert not await page.locator("#preferences, #nickname, #photo, #portrait, #prefBtn").count()
            assert await page.locator('link[rel="icon"]').get_attribute("href") == "/web/eustia.ico"
            assert not await page.locator('#setup img[src*="eustia"]').count()
            assert await page.locator("#setup img").count() == 1
            await click("enter")
            await page.locator("#desk").wait_for()
            server.session.path.write_text("{}", encoding="utf8")
            await page.reload()
            await page.locator("#setup").wait_for()
            assert await page.locator("#meme").is_visible()
            await page.locator("#welcome .primary").click()
            await page.locator("#desk").wait_for()
            assert not any(url.endswith(("/api/login", "/api/prefs")) for url in calls)
            assert await page.locator("#desk .brand img").evaluate(
                "img => img.src.endsWith('/web/eustia.png') && img.naturalWidth > 0"
            )
            await click("config")
            assert await page.locator("#logout").is_visible()
            await click("enter")
            await page.locator("#desk").wait_for()
            await click("resources")
            await page.locator(".course-folder").first.wait_for()
            assert await page.locator(".course-folder").count() == 2
            assert not await page.locator(".material").count()
            await click("browse")
            await page.get_by_text("讲义.pdf").wait_for()
            await click("resources")
            await page.locator(".course-folder").last.click()
            await page.get_by_text("本课暂无资料").wait_for()
            await click("items")
            await page.locator(".tag.task").wait_for()
            unsubmitted = page.locator('[data-state="未提交"]')
            assert await unsubmitted.is_checked()
            assert await page.locator("#filters input:checked").count() == 1
            assert await page.locator(".row.work").count() == 1
            assert not await page.locator(".pick input:checked").count()
            await page.locator('[data-state="待拍板"]').check()
            names = page.locator(".row.work strong")
            assert await names.all_text_contents() == ["测试task", "测试work"]
            await click("clear")
            assert not await page.locator("#filters input:checked").count()
            assert await names.all_text_contents() == ["测试task", "测试work"]
            await page.locator("#sort").select_option("1")
            assert await names.all_text_contents() == ["测试task", "测试work"]
            assert await page.locator("#desk .brand small").is_visible()
            assert "不会进行未批准的提交" in await page.locator(".busy-tip").inner_text()
            for name in ("copyHelp", "promptHelp", "submitHelp"):
                tip = page.locator("#" + name)
                hint = page.locator(f'.info-trigger[aria-describedby="{name}"]')
                assert await tip.is_hidden()
                await hint.hover()
                assert await tip.is_visible()
                box = await tip.bounding_box()
                assert box["x"] >= 0 and box["x"] + box["width"] <= page.viewport_size["width"]
                await page.locator("#picked").hover()
                assert await tip.is_hidden()
                await hint.click()
                assert await tip.is_visible()
                await page.keyboard.press("Escape")
                assert await tip.is_hidden()
            await page.locator(".work .pick input").first.check()
            assert not await page.locator("#drawer").is_visible()
            await page.locator("#pickAll").check()
            await click("copy")
            assert await page.evaluate("window.copied") == "测试task\n测试work"
            await click("withPrompt")
            clip = await page.evaluate("window.copied")
            assert "作业完成说明" in clip and "submission/" in clip
            assert "不要创建 answer.txt" in clip and "文件本身不会作为附件上传" in clip
            assert "除非题目或用户明确要求" in clip
            assert clip.count(".\\draft.bat " + a["id"]) == 1
            await click("editPrompt")
            await page.locator("#promptText").fill("自定义说明")
            await click("savePrompt")
            await page.locator("#promptEditor").wait_for(state="hidden")
            assert Archive(tmp_path).prefs["prompt"] == "自定义说明"
            await click("withPrompt")
            assert (await page.evaluate("window.copied")).startswith("自定义说明")
            await click("editPrompt")
            await click("resetPrompt")
            await click("savePrompt")
            await page.locator("#promptEditor").wait_for(state="hidden")
            assert "prompt" not in Archive(tmp_path).prefs
            await click("withPrompt")
            assert await page.evaluate("window.copied") == clip
            await click("submitPicked")
            await page.locator("#confirm").wait_for()
            assert "已跳过 1 项" in await page.locator("#confirm").inner_text()
            preview = await page.locator("#confirm").inner_text()
            assert "仅交附件" in preview and "清除旧正文" in preview
            assert "report.pdf" in preview and "answer.txt" not in preview
            assert await page.locator(".review-entry").count() == 1
            await click("cancel")
            await page.locator("#search").fill("测试task")
            assert await page.locator("[data-act=submitPicked]").is_disabled()
            await page.locator("#search").fill("")
            assert await page.locator(".pick input:checked").count() == 1
            await page.locator("#taskHint").hover()
            await page.locator("#taskInfo").wait_for()
            assert "分组任务（35）" in await page.locator("#typeGroups").inner_text()
            await page.keyboard.press("Escape")
            await page.locator("#taskInfo").wait_for(state="hidden")
            await (
                page.locator(".work", has_text="测试task")
                .locator("[data-act=trash]")
                .click()
            )
            await page.locator(".tag.task").wait_for(state="detached")
            await page.locator("#toast [data-act=restore]").click()
            await page.locator(".tag.task").wait_for()
            await page.locator("#tasks").uncheck()
            await page.locator(".tag.task").wait_for(state="detached")
            await click("trash")
            await page.locator(".row.work").wait_for(state="detached")
            await click("bin")
            assert (
                "学习通上的提交状态不会改变"
                in await page.locator("#binHelp").inner_text()
            )
            await page.locator(".discarded [data-act=restore]").click()
            await page.locator(".discarded").wait_for(state="detached")
            await click("items")
            assert await unsubmitted.is_checked()
            assert not await page.locator(".row.work").count()
            await page.get_by_role("button", name="显示全部状态").click()
            await click("detail")
            req = page.locator("#req")
            await req.locator("h3").wait_for()
            assert await req.locator("h3").inner_text() == "示例要求"
            assert await req.locator("em").all_inner_texts() == ["11-09 10:34", "12-27 23:30"]
            assert await req.locator("li strong").inner_text() == "演示"
            assert await req.locator("table td").last.inner_text() == "40"
            assert await req.locator("blockquote").inner_text() == "说明"
            assert "hello" in await req.locator("pre code").inner_text()
            assert not await req.locator("h1, h2, [onerror], script").count()
            assert "resources.json" not in await req.inner_text()
            assert "测试work" not in await req.inner_text()
            assert await req.locator("a").count() == 1
            assert await req.locator("a").get_attribute("rel") == "noopener noreferrer"
            assert await req.locator("img").count() == 1
            await req.locator("img").evaluate("img => img.decode()")
            assert not any("example.org" in url for url in calls)
            blocked = await client.get(server.ORIGIN + "/api/attachment/" + a["id"] + "/answer.txt")
            assert blocked.status_code == 404
            actions = page.locator("#detailFiles .buttons")
            edit = actions.locator('[data-act="editAnswer"]')
            review = actions.locator('[data-act="review"]')
            assert await edit.count() == await review.count() == 1
            assert abs((await edit.bounding_box())["y"] - (await review.bounding_box())["y"]) < 3
            await edit.click()
            field = page.locator("#answerText")
            await field.wait_for()
            assert await field.input_value() == " "
            text = "这是正文\nkernel='rbf' & <input>"
            await field.fill(text)
            await page.keyboard.press("Control+s")
            await page.locator("#answerEditor").wait_for(state="hidden")
            assert (submission / "answer.txt").read_text(encoding="utf8") == text
            await page.locator('#detailFiles .file[data-act="editAnswer"]').click()
            await field.wait_for()
            assert await field.input_value() == text
            await click("clearAnswer")
            assert await field.input_value() == ""
            assert (submission / "answer.txt").read_text(encoding="utf8") == text
            page.once("dialog", lambda dialog: dialog.dismiss())
            await page.keyboard.press("Escape")
            assert await field.is_visible()
            await click("saveAnswer")
            await page.locator("#answerEditor").wait_for(state="hidden")
            assert (submission / "answer.txt").read_bytes() == b""
            assert (submission / "report.pdf").read_bytes() == b"mock"
            assert "仅交附件" in await page.locator("#detailFiles").inner_text()
            dialogs = []

            async def cancel_draft(dialog):
                dialogs.append(dialog.message)
                await dialog.dismiss()

            page.once("dialog", cancel_draft)
            await click("draft")
            assert "清除旧正文" in dialogs[0] and "report.pdf" in dialogs[0]
            assert "answer.txt" not in dialogs[0]
            assert not any(url.endswith("/draft") for url in calls)
            await click("review")
            commit = page.locator("[data-act=commit]")
            assert await commit.is_disabled()
            await page.locator("#agree").check()
            assert await commit.is_enabled()
            await click("cancel")
            await click("close")
            await click("courses")
            await click("none")
            await page.locator(".card input:not(:checked)").first.wait_for()
            assert not db.selected() and not db.snapshot()["items"]
            assert not errors
            assert all(
                url.startswith(server.ORIGIN + "/") and not url.endswith("/submit")
                for url in calls
            )
            await br.close()

    asyncio.run(run())
