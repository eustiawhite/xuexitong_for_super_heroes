"""学习通标准作业的暂存与正式提交。"""

import html
import json
import re
from typing import Any
from pathlib import Path
from urllib.parse import urlparse, parse_qs
from playwright.async_api import Page, TimeoutError as PlaywrightTimeout
from .archive import file_list, manifest, save, state, fingerprint
from .platform import normalize_space, check_url


def draft_endpoint(url):
    parsed = urlparse(url)
    query = parse_qs(parsed.query, keep_blank_values=True)
    return (
        parsed.scheme == "https"
        and (parsed.hostname or "").endswith(".chaoxing.com")
        and parsed.path.endswith("/work/addStudentWorkNewWeb")
        and query.get("saveStatus") == ["1"]
        and query.get("pyFlag") == ["1"]
    )


async def guard_draft(route):
    request = route.request
    path = urlparse(request.url).path.lower()
    if "/work/" in path and (
        request.method != "GET"
        or "submit" in path
        or "addstudentwork" in path
        or "validate" in path
    ):
        if not draft_endpoint(request.url):
            await route.abort()
            return
    await route.fallback()


class SubmissionService:
    async def send(self, ctx, db, a, expected):
        return await self._run(ctx, db, a, expected, draft=False)

    async def draft(self, ctx, db, a, expected):
        return await self._run(ctx, db, a, expected, draft=True)

    async def _run(self, ctx, db, a, expected, *, draft):
        if a.get("id") in db.trash:
            raise ValueError("此项已移入回收站，请先恢复")
        folder = db.path(a["folder"])
        files = file_list(db.path(a["folder"] + "/submission"))
        if not files or manifest(files) != expected:
            raise ValueError("文件已变动，请重新核对")
        if state(a, files)[0] != "待拍板" or a["kind"] != "work":
            raise ValueError("仅支持待拍板的标准作业")
        url = a["detail_url"]
        check_url(url)
        query = {k.lower(): v[0] for k, v in parse_qs(urlparse(url).query).items()}
        if query.get("workid") != a["work_id"] or "/work/" not in urlparse(url).path:
            raise ValueError("无法核实作业编号，已停止")
        text = next(
            (
                p.read_text(encoding="utf-8-sig")
                for p in files
                if p.name.lower() == "answer.txt"
            ),
            "",
        )
        attachments = [p for p in files if p.name.lower() != "answer.txt"]
        if not attachments and not text.strip():
            raise ValueError("没有可提交内容")
        page = await ctx.new_page()
        result = folder / "result"
        try:
            if draft:
                await page.route("**/*", guard_draft)
            await page.goto(url, wait_until="domcontentloaded")
            await page.wait_for_timeout(1200)
            await self._open_answer_surface(page, {})
            check_url(page.url)
            if await self._looks_submitted(page):
                raise ValueError("页面已提交，停止重复提交")
            if (
                await page.evaluate("Object.keys(window.UE?.instants || {}).length") > 1
                or await page.locator(
                    "textarea:visible, [contenteditable=true]:visible"
                ).count()
                > 1
                or await page.locator("input[id^=answertype]").count() > 1
            ):
                raise ValueError("多题作答请在平台逐题填写")
            ids = page.locator('input[name="workId"], input#workId')
            if await ids.count():
                if await ids.first.input_value() != a["work_id"]:
                    raise ValueError("平台作业编号已改变")
            elif parse_qs(urlparse(page.url).query).get("workId") != [a["work_id"]]:
                raise ValueError("无法核实当前页面的作业编号")
            if draft:
                if attachments and not await page.evaluate(
                    "Object.keys(window.UE?.instants || {}).length"
                ):
                    raise ValueError("此页面无法核实附件草稿，未上传，请在学习通处理")
                button = page.locator(
                    "a[onclick]:visible, button[type=button][onclick]:visible"
                ).filter(has_text=re.compile(r"^\s*(暂时保存|暂存|保存草稿)\s*$"))
                if await button.count() != 1 or not re.fullmatch(
                    r"\s*saveWork\(\s*\);?\s*",
                    await button.get_attribute("onclick") or "",
                ):
                    raise ValueError("未找到可核实的「暂时保存」按钮，未上传")
            else:
                buttons = await self._find_submit_buttons(page)
                if not buttons:
                    raise ValueError("未找到提交按钮，已停止")
            if manifest(file_list(folder / "submission")) != expected:
                raise ValueError("文件内容已变动")
            prior = await self._answer(page)
            receipt = result / "draft.json"
            if prior["present"]:
                saved = (
                    json.loads(receipt.read_text(encoding="utf8"))
                    if receipt.exists()
                    else {}
                )
                if (
                    saved.get("digest") != expected
                    or saved.get("answer") != fingerprint(prior)
                    or saved.get("id") != a["id"]
                ):
                    raise ValueError(
                        "平台已有作答，无法确认与本地文件一致，请在学习通核对"
                    )
                if draft:
                    return "已核对学习通已保存的同一份草稿，未重复上传"
            else:
                if text.strip():
                    filled = await self._fill_text(page, text)
                    if not filled["filled"]:
                        raise ValueError("正文写入失败，已停止")
                uploaded = await self._upload_files(page, attachments)
                if uploaded.get("warning") or len(uploaded["uploaded"]) != len(
                    attachments
                ):
                    raise ValueError("无法确认所有附件已上传，已停止")
            if draft:
                answer = await self._answer(page)
                if (
                    not answer["present"]
                    or len(answer["files"]) != len(attachments)
                    or normalize_space(answer["text"]) != normalize_space(text)
                    or manifest(file_list(folder / "submission")) != expected
                ):
                    raise ValueError(
                        "无法核实草稿正文或附件，请到学习通检查，未点击暂存"
                    )
                try:
                    async with page.expect_response(
                        lambda r: r.request.method == "POST" and draft_endpoint(r.url),
                        timeout=12000,
                    ) as response:
                        await button.click(timeout=6000)
                    reply = await response.value
                    check_url(reply.url)
                    body = await reply.json()
                    if (
                        not reply.ok
                        or not isinstance(body, dict)
                        or body.get("status") not in (True, "true", "1")
                    ):
                        raise ValueError("学习通未确认保存草稿，请核对原页")
                except (PlaywrightTimeout, json.JSONDecodeError) as exc:
                    raise ValueError(
                        "未收到明确的暂存回执，请检查原页，勿直接重试"
                    ) from exc
                save(
                    receipt,
                    dict(
                        id=a["id"],
                        digest=expected,
                        answer=fingerprint(answer),
                        files=[p.name for p in files],
                    ),
                )
                return "学习通已保存草稿，尚未正式提交"
            await self._save_page(page, result, "before_submit")
            if not buttons or manifest(file_list(folder / "submission")) != expected:
                raise ValueError("未找到提交按钮或文件已改变，已停止")
            await buttons[0][0].click()
            await page.wait_for_timeout(900)
            await self._confirm_modal(page)
            await page.wait_for_timeout(1800)
            await self._save_page(page, result, "after_submit")
            if not (
                _success_marker(await page.inner_text("body"))
                or "/work/view" in page.url
            ):
                raise ValueError("提交结果未确认，请在学习通核对，切勿直接重试")
            a["submit_status"] = "submitted"
            db.flush()
            save(
                result / "receipt.json",
                dict(id=a["id"], files=[p.name for p in files], submitted=True),
            )
            return "平台已确认提交"
        except Exception:
            await self._save_page(page, result, "review")
            raise
        finally:
            await page.close()

    async def _answer(self, page):
        # Compare editor data, including attachment identities, before reusing a draft.
        return await page.evaluate("""() => {
            const editor = Object.values(window.UE?.instants || {})[0];
            const field = [...document.querySelectorAll("textarea,[contenteditable=true]")].find(el => el.getClientRects().length);
            const root = editor?.body || field;
            const isText = root?.tagName === 'TEXTAREA';
            const text = isText ? root.value : (root?.innerText || "");
            const files = [...(root?.querySelectorAll('iframe.attach-iframe') || [])].map(
                el => [el.getAttribute("filename"), el.getAttribute("objectid") ||
                  el.getAttribute("objectId") || el.getAttribute("src")]);
            const media = [...(root?.querySelectorAll("img,video,audio,iframe:not(.attach-iframe),object") || [])].map(el => el.outerHTML);
            return {text: text.trim(), files, media, present: !!(text.trim() || files.length || media.length)};
        }""")

    async def _open_answer_surface(self, page: Page, debug: dict[str, Any]) -> None:
        if await self._has_form(page):
            return
        candidates = page.locator("a, button")
        count = await candidates.count()
        for index in range(min(count, 200)):
            element = candidates.nth(index)
            try:
                if not await element.is_visible():
                    continue
                label = normalize_space(await element.inner_text())
            except Exception:
                continue
            if not label:
                continue
            if re.search(r"进入作业|去作答|开始作答|开始作业|做作业|去完成", label):
                if "查看" in label:
                    continue
                debug["opened_by"] = label
                await element.click()
                await page.wait_for_timeout(1200)
                return

    async def _has_form(self, page: Page) -> bool:
        for selector in (
            "input[type=file]",
            "textarea",
            "[contenteditable=true]",
        ):
            if await page.locator(selector).count():
                return True
        return False

    async def _looks_submitted(self, page: Page) -> bool:
        # A submitted work opens the read-only /work/view page, which may not
        # contain the literal "已提交" text.
        if "/work/view" in page.url:
            return True
        try:
            body = normalize_space(await page.inner_text("body"))
        except Exception:
            return False
        has_marker = any(
            marker in body
            for marker in ("已提交", "已交卷", "待批阅", "已批阅", "已完成")
        )
        return has_marker and not await self._has_form(page)

    async def _upload_files(self, page: Page, files: list[Path]) -> dict[str, Any]:
        info: dict[str, Any] = {"count": len(files), "uploaded": []}
        if not files:
            return info

        # 1) A native file input on the answer page.
        inputs = page.locator("input[type=file]")
        count = await inputs.count()
        if count:
            target = inputs.nth(0)
            multiple = await target.get_attribute("multiple")
            selected = files if multiple is not None else files[:1]
            await target.set_input_files([str(p) for p in selected])
            info["uploaded"] = [p.name for p in selected]
            info["multiple"] = multiple is not None
            info["via"] = "input[type=file]"
            if len(selected) < len(files):
                info["warning"] = (
                    f"该上传框不支持多选，只上传了第一个文件 {selected[0].name}；"
                    f"其余 {len(files) - 1} 个文件未上传。"
                )
            return info

        # 2) Chaoxing's UEditor "附件" dialog.  Its uploader lives in an
        # iframe and accepts the file through a WebUploader input.
        editor_info = await self._upload_via_ueditor(page, files)
        if editor_info:
            return editor_info

        # 3) Generic custom upload button + file chooser.
        buttons = page.locator("button, a, .btn")
        for index in range(min(await buttons.count(), 200)):
            element = buttons.nth(index)
            try:
                label = normalize_space(await element.inner_text())
            except Exception:
                continue
            if not label or not re.search(r"上传|选择文件|添加附件", label):
                continue
            try:
                async with page.expect_file_chooser(timeout=5_000) as chooser_info:
                    await element.click()
                chooser = await chooser_info.value
                await chooser.set_files([str(p) for p in files])
                info["uploaded"] = [p.name for p in files]
                info["via"] = label
                return info
            except Exception:
                continue
        info["warning"] = "没有找到文件上传框，可能这份作业是纯文本作答或页面结构不同。"
        return info

    async def _upload_via_ueditor(
        self, page: Page, files: list[Path]
    ) -> dict[str, Any] | None:
        trigger = page.locator(
            ".edui-for-attachment_new, .edui-for-insertfile, "
            '.edui-button[title*="附件"], [title="附件"]'
        )
        if not await trigger.count():
            return None
        try:
            await trigger.first.click()
        except Exception:
            return None

        frame = None
        for _ in range(30):
            for candidate in page.frames:
                if "attachment_new/attachment.html" not in candidate.url:
                    continue
                if await candidate.locator('input[type="file"]').count():
                    frame = candidate
                    break
            if frame:
                break
            await page.wait_for_timeout(300)
        if not frame:
            return {
                "count": len(files),
                "uploaded": [],
                "via": "UEditor 附件",
                "warning": "打开了附件弹窗，但没有找到上传控件。",
            }

        before_iframes = await _count_attach_iframes(page)
        upload_error: Exception | None = None
        try:
            # WebUploader only opens its queue for a native file chooser.
            # Programmatic input.value changes are ignored by this build.
            async with page.expect_file_chooser(timeout=10_000) as chooser_info:
                await frame.locator("#pickfiles").click(force=True)
            chooser = await chooser_info.value
            await chooser.set_files([str(p) for p in files])
        except Exception as exc:
            upload_error = exc
            try:
                file_input = frame.locator("#popLocal_Upload input[type=file]").first
                if await file_input.count() == 0:
                    file_input = frame.locator("#pickfiles input[type=file]").first
                if await file_input.count() == 0:
                    file_input = frame.locator('input[type="file"]').first
                await file_input.set_input_files([str(p) for p in files])
                await page.wait_for_timeout(1200)
            except Exception as exc2:
                return {
                    "count": len(files),
                    "uploaded": [],
                    "via": "UEditor 附件",
                    "warning": f"附件上传控件没有接受文件：{exc2 or upload_error}",
                }

        inserted = False
        for _ in range(60):
            await page.wait_for_timeout(500)
            if frame.is_detached():
                inserted = True
                break
            try:
                if await _count_attach_iframes(page) > before_iframes:
                    inserted = True
                    break
                body = normalize_space(await frame.locator("body").inner_text())
            except Exception:
                # The success path closes the dialog, which detaches the frame.
                inserted = True
                break
            if "上传失败" in body:
                return {
                    "count": len(files),
                    "uploaded": [],
                    "via": "UEditor 附件",
                    "warning": "平台返回上传失败，未继续。",
                }
        if not inserted:
            debug: dict[str, Any] = {}
            try:
                debug["rows"] = await frame.locator(".uploadFileClass").count()
                debug["body"] = normalize_space(
                    await frame.locator("body").inner_text()
                )[:1200]
                debug["editor_iframes"] = await _count_attach_iframes(page)
                debug["frame_detached"] = frame.is_detached()
            except Exception as exc:
                debug["error"] = str(exc)[:500]
            return {
                "count": len(files),
                "uploaded": [],
                "via": "UEditor 附件",
                "warning": "文件已进入上传队列，但没有确认到插入编辑器，未继续。",
                "debug": debug,
            }

        # Local attachments are inserted into the editor automatically by
        # attachmentNew.js, and the dialog closes itself.  No "确定" click is
        # needed (the only 确定 belongs to the hidden cloud-disk tab).
        await page.wait_for_timeout(600)
        if await _count_attach_iframes(page) < before_iframes + len(files):
            raise ValueError("附件未全部插入，已停止")
        return {
            "count": len(files),
            "uploaded": [p.name for p in files],
            "via": "UEditor 附件",
            "auto_inserted": True,
        }

    async def _fill_text(self, page: Page, text: str) -> dict[str, Any]:
        info: dict[str, Any] = {"length": len(text), "filled": []}
        if not text.strip():
            return info

        try:
            ue_count = 0
            for _ in range(20):
                if (
                    not await page.evaluate("!!window.UE")
                    and await page.locator("textarea:visible").count()
                ):
                    break
                ue_count = await page.evaluate(
                    """(text) => {
                        try {
                            if (!window.UE || !UE.instants) return 0;
                            const instants = UE.instants;
                            const ids = Object.keys(instants);
                            if (ids.length !== 1) return 0;
                            for (const id of ids) {
                                const editor = instants[id];
                                if (editor && typeof editor.setContent === "function") {
                                    editor.setContent(text);
                                    if (typeof editor.sync === "function") editor.sync();
                                }
                            }
                            return ids.length;
                        } catch (e) { return -1; }
                    }""",
                    html.escape(text).replace("\n", "<br>"),
                )
                if ue_count and ue_count > 0:
                    info["filled"].append(f"UEditor x{ue_count}")
                    try:
                        preview = await page.evaluate(
                            """() => {
                                if (!window.UE || !UE.instants) return "";
                                for (const id of Object.keys(UE.instants)) {
                                    const editor = UE.instants[id];
                                    if (editor && typeof editor.getContent === "function") {
                                        return (editor.getContent() || "").slice(0, 500);
                                    }
                                }
                                return "";
                            }"""
                        )
                        if preview:
                            info["preview"] = normalize_space(preview)[:300]
                    except Exception:
                        pass
                    return info
                await page.wait_for_timeout(500)
        except Exception:
            pass

        textareas = page.locator("textarea")
        for index in range(min(await textareas.count(), 20)):
            element = textareas.nth(index)
            try:
                if not await element.is_visible():
                    continue
                await element.fill(text)
                info["filled"].append(f"textarea[{index}]")
                return info
            except Exception:
                continue

        editables = page.locator("[contenteditable=true]")
        for index in range(min(await editables.count(), 10)):
            element = editables.nth(index)
            try:
                if not await element.is_visible():
                    continue
                await element.click()
                await page.keyboard.press("Control+A")
                await page.keyboard.insert_text(text)
                info["filled"].append(f"contenteditable[{index}]")
                return info
            except Exception:
                continue

        if not info["filled"]:
            info["warning"] = "没有找到可填写的文本框；如果作业只收附件，可以忽略。"
        return info

    async def _find_submit_buttons(self, page: Page):
        found = []
        for selector in ("button", "a", "input[type=submit]", ".btn"):
            locator = page.locator(selector)
            count = await locator.count()
            for index in range(min(count, 200)):
                element = locator.nth(index)
                try:
                    if not await element.is_visible():
                        continue
                    text = normalize_space(await element.inner_text())
                    if not text:
                        text = normalize_space(
                            await element.get_attribute("value") or ""
                        )
                    if not text:
                        continue
                    if any(
                        bad in text
                        for bad in ("保存", "暂存", "取消", "关闭", "返回", "删除")
                    ):
                        continue
                    if re.fullmatch(r"(确认|立即)?(提交|交卷)(作业|答案)?", text):
                        found.append((element, text))
                except Exception:
                    continue
        return found

    async def _confirm_modal(self, page: Page) -> None:
        containers = (
            "#workpop",
            "#worktoast",
            "#cTipBox",
            ".layui-layer",
            ".modal",
            "[role=dialog]",
            ".dialog",
            ".ant-modal",
            ".confirm",
            ".el-dialog",
            ".maskDiv",
        )
        # Chaoxing can show two stacked confirmations (submit -> time check).
        # The first one appears after `/work/validate` returns, so wait for it
        # instead of checking the hidden #workpop only once.
        for phase in range(4):
            attempts = 20 if phase == 0 else 6
            advanced = False
            for _ in range(attempts):
                for selector in containers:
                    container = page.locator(selector)
                    count = await container.count()
                    for index in range(min(count, 10)):
                        box = container.nth(index)
                        try:
                            if not await box.is_visible():
                                continue
                            buttons = box.locator("button, a, .btn")
                            for button_index in range(min(await buttons.count(), 20)):
                                button = buttons.nth(button_index)
                                label = normalize_space(await button.inner_text())
                                if label in (
                                    "确定",
                                    "确认",
                                    "提交",
                                    "继续",
                                    "是",
                                    "OK",
                                ):
                                    await button.click()
                                    advanced = True
                                    await page.wait_for_timeout(700)
                                    break
                            if advanced:
                                break
                        except Exception:
                            continue
                    if advanced:
                        break
                if advanced:
                    break
                await page.wait_for_timeout(500)
            if not advanced:
                return

    async def _save_page(self, page: Page, result_dir: Path, prefix: str) -> str:
        screenshot = result_dir / f"{prefix}.png"
        try:
            await page.screenshot(path=str(screenshot), full_page=True)
        except Exception:
            pass
        try:
            html = await page.content()
            (result_dir / f"{prefix}.html").write_text(html, encoding="utf-8")
        except Exception:
            pass
        return str(screenshot)


async def _count_attach_iframes(page: Page) -> int:
    """Count attachment cards everywhere (UEditor may live in an iframe)."""
    total = 0
    for frame in page.frames:
        try:
            total += await frame.locator("iframe.attach-iframe").count()
        except Exception:
            continue
    return total


def _success_marker(text: str) -> bool:
    return any(
        marker in text
        for marker in (
            "提交成功",
            "交卷成功",
            "提交完成",
            "作业已提交",
            "已成功提交",
            "已提交",
        )
    ) and not any(bad in text for bad in ("提交失败", "交卷失败"))
