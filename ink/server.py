from contextlib import asynccontextmanager
from pathlib import Path
import asyncio
import os
import secrets
import subprocess
import time

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from .archive import Archive, manifest, file_list, submission_files
from .platform import check_url, NotAuthenticated, AntiSpiderError
from .session import Session
from .sync import Sync, message
from .submit import SubmissionService
from .transfer import stream_resource
from .sections import course_url, TASK_TYPES, HOMEWORK_TYPES

BASE = Path(__file__).resolve().parents[1]
PORT = 8768
ORIGIN = f"http://127.0.0.1:{PORT}"
db = Archive(BASE / "data")
session = Session(db)
job = {"busy": False, "message": "", "errors": []}
runner = None
approval = {}


@asynccontextmanager
async def lifespan(app):
    yield
    if runner and not runner.done():
        runner.cancel()
    await session.close()


app = FastAPI(
    title="给大忙人用的学习通",
    version="beta",
    lifespan=lifespan,
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)


@app.middleware("http")
async def local(request: Request, call_next):
    if (
        request.headers.get("host") != ORIGIN.split("//")[1]
        or request.headers.get("origin", ORIGIN) != ORIGIN
        or (request.method != "GET" and request.headers.get("x-homework-desk") != "1")
    ):
        return JSONResponse({"error": "仅允许本机访问"}, 403)
    response = await call_next(request)
    response.headers.update(
        {
            "Cache-Control": "no-store",
            "X-Frame-Options": "DENY",
            "Content-Security-Policy": "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'none'; form-action 'self'",
        }
    )
    return response


@app.get("/")
async def index():
    return FileResponse(BASE / "web/index.html")


app.mount("/web", StaticFiles(directory=BASE / "web"), name="web")


def default_prompt():
    return (BASE / "AGENT_HOMEWORK_PROMPT.md").read_text(encoding="utf-8-sig").strip()


@app.get("/api/state")
async def snapshot():
    return dict(
        db.snapshot(),
        job=job,
        online=session.connected,
        saved=session.path.exists(),
        task_types=TASK_TYPES,
        homework_types=HOMEWORK_TYPES,
        default_prompt=default_prompt(),
    )


def get_entry(table, uid):
    entry = table.get(uid)
    if not entry or not db.courses[entry["course"]]["selected"]:
        raise ValueError("记录不存在或课程已取消勾选")
    return entry


@app.get("/api/item/{uid}")
async def detail(uid: str):
    a = get_entry(db.items, uid)
    path = db.path(a["folder"] + "/requirement.md")
    return dict(
        db.public_item(a),
        requirement=path.read_text(encoding="utf8") if path.exists() else "请重新同步",
    )


@app.get("/api/attachment/{uid}/{name}")
async def attachment(uid: str, name: str):
    a = get_entry(db.items, uid)
    folder = db.path(a["folder"] + "/attachments")
    path = next((p for p in file_list(folder) if p.name == name), None)
    if not path or name not in a.get("files", []):
        return JSONResponse({"error": "未找到归档附件"}, 404)
    inline = path.suffix.lower() in {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"}
    return FileResponse(
        path,
        filename=name,
        content_disposition_type="inline" if inline else "attachment",
        media_type=None if inline else "application/octet-stream",
        headers={"X-Content-Type-Options": "nosniff"},
    )


def launch(path):
    if not path.exists():
        raise ValueError("本地文件不存在，请先同步")
    if path.is_dir():
        subprocess.Popen(["explorer.exe", str(path)])
    elif path.suffix.lower() in {
        ".exe",
        ".bat",
        ".cmd",
        ".ps1",
        ".vbs",
        ".js",
        ".scr",
        ".lnk",
        ".url",
        ".msi",
        ".com",
        ".hta",
        ".reg",
        ".wsf",
        ".pif",
        ".cpl",
        ".py",
        ".jar",
    }:
        subprocess.Popen(["explorer.exe", "/select,", str(path)])
    else:
        os.startfile(str(path))


def begin(fn, *args):
    global runner
    if job["busy"]:
        raise ValueError("另一个操作正在运行，请稍候")
    job.clear()
    job.update(busy=True, message="正在连接学习通…", errors=[], id=secrets.token_hex(6))

    async def execute():
        try:
            msg = await fn(*args)
            job.update(message=msg or "同步完成", success=not job.get("partial"))
        except asyncio.CancelledError:
            job.update(message="同步已停止，已归档的内容会保留", success=False)
        except Exception as e:
            if isinstance(e, NotAuthenticated):
                session.connected = False
            job.update(message=message(e), success=False)
        finally:
            job["busy"] = False

    runner = asyncio.create_task(execute())
    return {"job": job["id"]}


async def sync():
    job["sync"] = True
    await Sync(db, await session.client(), job).run()
    return "同步完成" + (f" · {len(job['errors'])} 条提醒" if job["errors"] else "")


async def download(x):
    if not x["url"]:
        raise ValueError("平台未提供可下载链接，请进入原页查看")
    c = db.courses[x["course"]]
    folder = db.path(c["folder"] + "/downloads/" + x["id"])
    folder.mkdir(parents=True, exist_ok=True)
    if not x.get("local") or not db.path(x["local"]).is_file():
        cli = await session.client()
        target = await stream_resource(cli.context, x, folder)
        x["local"] = target.relative_to(db.root).as_posix()
        db.index(c)
        db.flush()
    return "已下载 " + db.path(x["local"]).name + "，点击「已下载」查看所在目录"


async def original(url):
    check_url(url)
    await session.client()
    page = await session.ctx.new_page()
    await page.goto(url, wait_until="domcontentloaded")
    await page.bring_to_front()
    return "已在 Edge 打开学习通"


def candidate(uid):
    a = get_entry(db.items, uid)
    if uid in db.trash:
        raise ValueError("此项已移入回收站，请先恢复")
    if not db.courses[a["course"]]["active"] or not a["active"] or a["kind"] != "work":
        raise ValueError("仅支持已选课程中待拍板的普通作业")
    files = submission_files(db.path(a["folder"] + "/submission"))
    if not files:
        raise ValueError(a["title"] + " 没有可交内容，请放入附件或填写 answer.txt")
    if db.public_item(a)["state"] != "待拍板":
        raise ValueError("仅支持已选课程中待拍板的普通作业")
    for path in files:
        if path.name.casefold() == "answer.txt":
            try:
                path.read_text(encoding="utf-8-sig")
            except UnicodeDecodeError as exc:
                raise ValueError("请将 answer.txt 另存为 UTF-8，或只放附件") from exc
        elif not path.stat().st_size:
            raise ValueError(f"{a['title']} 的附件 {path.name} 是空文件，请检查后再试")
    return a, files


def prepare(v):
    ids = v.get("ids", [v.get("id")])
    if (
        not isinstance(ids, list)
        or not ids
        or not all(isinstance(i, str) for i in ids)
        or len(set(ids)) != len(ids)
    ):
        raise ValueError("请勾选需要提交的作业，每份只选一次")
    entries, digests = [], {}
    for uid in ids:
        a, files = candidate(uid)
        digests[uid] = manifest(files)
        entries.append(
            dict(
                id=uid,
                title=a["title"],
                course=db.courses[a["course"]]["name"],
                due_at=a.get("due_at"),
                late=db.public_item(a)["late"],
                attachments_only=all(p.name.casefold() != "answer.txt" for p in files),
                files=[{"name": p.name, "size": p.stat().st_size} for p in files],
            )
        )
    return entries, digests


async def draft(a, digest, allow_clear):
    await session.client()
    return await SubmissionService(allow_clear=allow_clear).draft(
        session.ctx, db, a, digest
    )


async def submit(digests, clear_ids):
    await session.client()
    job.update(total=len(digests), results=[], current=0)
    successes = 0
    for i, (uid, digest) in enumerate(digests.items(), 1):
        a = db.items[uid]
        label = db.courses[a["course"]]["name"] + " · " + a["title"]
        job.update(current=i, message="正在提交 " + label)
        try:
            candidate(uid)
            service = SubmissionService(allow_clear=uid in clear_ids)
            result = await service.send(session.ctx, db, a, digest)
        except (NotAuthenticated, AntiSpiderError) as exc:
            job["results"].append(label + " · " + message(exc))
            raise
        except Exception as exc:
            result = "未确认提交 · " + message(exc)
        else:
            successes += 1
        job["results"].append(label + " · " + result)
    summary = f"已确认提交 {successes} / {len(digests)} 份"
    if successes < len(digests):
        job["partial"] = True
        summary += "，请先在学习通核对未确认项，避免重复提交"
    return summary


def dispatch(op, v):
    uid = v.get("id", "")
    if op == "prefs":
        if "prompt" in v:
            prompt = str(v["prompt"]).strip()
            if not prompt or len(prompt) > 20000:
                raise ValueError("提示词请输入 1 到 20000 个字符")
            if prompt.replace("\r\n", "\n") == default_prompt():
                db.prefs.pop("prompt", None)
            else:
                db.prefs["prompt"] = prompt
        for k in ("show_tasks", "old_first"):
            if k in v:
                db.prefs[k] = bool(v[k])
        db.flush()
        return {}
    if op == "folder":
        if uid:
            a = get_entry(db.items, uid)
            folder = a["folder"]
            if v.get("submission"):
                folder += "/submission"
            if v.get("file"):
                sub = db.path(folder)
                if not v.get("submission") or v["file"] not in [
                    p.name for p in file_list(sub)
                ]:
                    raise ValueError("请选择提交目录中的文件")
                folder += "/" + v["file"]
            launch(db.path(folder))
        else:
            launch(db.root)
        return {}
    if op == "stop" and job["busy"] and job.get("sync"):
        runner.cancel()
        return {}
    if op in ("trash", "restore"):
        if job["busy"] and not job.get("sync"):
            raise ValueError("请等当前操作完成")
        if op == "trash":
            get_entry(db.items, uid)
        db.set_trashed(uid, op == "trash")
        for token, details in list(approval.items()):
            if uid in details[0]:
                del approval[token]
        return {}
    if job["busy"]:
        raise ValueError("请等当前操作完成")
    if op in ("answer", "save-answer"):
        a = get_entry(db.items, uid)
        if uid in db.trash or a["kind"] != "work":
            raise ValueError("请在普通作业详情中编辑正文")
        if op == "answer":
            return db.answer_file(a)[1]
        db.save_answer(a, v.get("text"), v.get("version"))
        for token, (digests, _) in list(approval.items()):
            if uid in digests:
                del approval[token]
        return db.public_item(a)
    if op in ("selection", "sync", "logout", "login", "refresh", "draft"):
        approval.clear()
    if op == "logout":
        return begin(session.logout)
    if op == "login":
        if v:
            raise ValueError("请直接在学习通官方页面登录")
        result = begin(session.login)
        job["message"] = "请在弹出的 Edge 中完成登录或验证"
        return result
    if op == "refresh":
        return begin(session.refresh)
    if op == "sync":
        return begin(sync)
    if op == "verify":
        return begin(original, "https://mooc1.chaoxing.com/antispiderShowVerify.ac")
    if op == "selection":
        selected = set(v["ids"])
        for c in db.courses.values():
            if c["active"]:
                c["selected"] = c["course_key"] in selected
        db.flush()
        return {}
    if op in ("resource", "download", "locate"):
        x = get_entry(db.resources, uid)
        if op == "locate":
            launch(db.path(x["local"]).parent)
            return {}
        if op == "resource":
            return begin(original, x["ref"])
        return begin(download, x)
    if op == "course":
        return begin(original, course_url(db.courses[uid]))
    if op == "original":
        return begin(original, get_entry(db.items, uid)["detail_url"])
    if op == "draft":
        a, files = candidate(uid)
        if "files" in v and v["files"] != [p.name for p in files]:
            raise ValueError("提交目录已变化，请重新核对")
        if v.get("upload") is not True:
            raise ValueError("请先确认上传并暂存")
        allow_clear = (
            v.get("clear_text") is True
            and "files" in v
            and all(p.name.casefold() != "answer.txt" for p in files)
        )
        return begin(draft, a, manifest(files), allow_clear)
    if op == "review":
        entries, digests = prepare(v)
        token = secrets.token_urlsafe(24)
        approval.clear()
        approval[token] = (digests, time.monotonic() + 180)
        return dict(token=token, entries=entries, files=entries[0]["files"])
    if op == "submit":
        expected, expiry = approval.pop(v.get("token"), ({}, 0))
        ids = v.get("ids", [uid])
        if uid in db.trash:
            raise ValueError("此项已移入回收站，请先恢复")
        if (
            v.get("confirmed") is not True
            or ids != list(expected)
            or time.monotonic() > expiry
        ):
            raise ValueError("确认已过期，请重新核对")
        entries, digests = prepare(v)
        if digests != expected:
            raise ValueError("文件已变动，请重新核对")
        allowed = {e["id"] for e in entries if e["attachments_only"]}
        clear_ids = v.get("clear_ids", [])
        if not isinstance(clear_ids, list) or any(
            not isinstance(uid, str) or uid not in allowed for uid in clear_ids
        ):
            raise ValueError("仅交附件的作业清单已变化，请重新核对")
        return begin(submit, digests, set(clear_ids))
    raise ValueError("无此操作")


@app.post("/api/{op}")
async def action(op: str, request: Request):
    try:
        return dispatch(op, await request.json())
    except Exception as e:
        return JSONResponse({"error": message(e)}, 400)
