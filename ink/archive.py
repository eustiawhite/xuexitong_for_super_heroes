"""单用户本机归档。索引更新与用户的 submission 目录分离。"""

from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
from tempfile import NamedTemporaryFile
from .platform import CN_TZ, slugify, is_completed_status, normalize_space

# Earlier versions saved a literal copy of the default on “恢复默认”.
# Only migrate exact copies of the bundled templates, preserving custom prompts.
PREVIOUS_DEFAULT_PROMPTS = {
    "4d26f5910c7ae50d53af724b0e688d264c3921015ef9d2c629903007ecfe2a25",
    "43b2510a4688f3453dca25d32ee3a134b3fc241004aaeae69fc4f35c8369e825",
}


def now():
    return datetime.now(CN_TZ)


def fingerprint(*parts):
    return sha256(
        json.dumps(parts, ensure_ascii=False, sort_keys=True).encode()
    ).hexdigest()[:18]


def save(path, value):
    path.parent.mkdir(exist_ok=True, parents=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(
        json.dumps(value, ensure_ascii=False, indent=2)
        if not isinstance(value, str)
        else value,
        encoding="utf-8",
    )
    tmp.replace(path)


def course_order(courses, reverse=False):
    today = now().date().isoformat()
    result = [
        dict(
            c,
            ended=bool(c.get("ended") or (c.get("end_date") and c["end_date"] < today)),
        )
        for c in courses
    ]
    result.sort(key=lambda c: c.get("start_date", ""), reverse=not reverse)
    return sorted(result, key=lambda c: (c["ended"], not c.get("start_date")))


def file_list(folder):
    if not folder.is_dir():
        return []
    return sorted(
        [
            p
            for p in folder.iterdir()
            if p.is_file()
            and p.name.lower() != "readme.txt"
            and not p.name.startswith("~$")
            and p.name.lower() not in ("thumbs.db", "desktop.ini")
            and not p.is_symlink()
            and p.resolve().is_relative_to(folder.resolve())
        ],
        key=lambda p: p.name.casefold(),
    )


def submission_files(folder):
    """Only a nonblank answer.txt participates in a submission or its digest."""
    files = file_list(folder)
    for p in files:
        if p.name.casefold() == "answer.txt":
            try:
                if not normalize_space(p.read_text(encoding="utf-8-sig")):
                    return [f for f in files if f != p]
            except (UnicodeDecodeError, OSError):
                # Still show invalid files so the user can correct them at review.
                pass
    return files


def state(a, files, at=None):
    overdue = bool(
        a.get("due_at") and (at or now()) > datetime.fromisoformat(a["due_at"])
    )
    done = (
        a.get("submit_status") == "submitted"
        or a.get("done")
        or is_completed_status(a.get("status"))
    )
    return (
        "已提交" if done else "待拍板" if files else "已截止" if overdue else "未提交"
    ), overdue


def file_hashes(files):
    parts = []
    for path in files:
        with path.open("rb") as f:
            digest = sha256()
            for block in iter(lambda: f.read(1024 * 1024), b""):
                digest.update(block)
        parts.append((path.name, digest.hexdigest()))
    return parts


def manifest(files):
    return fingerprint(file_hashes(files))


class Archive:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.db = self.root / "catalog.json"
        self.store = (
            json.loads(self.db.read_text(encoding="utf8"))
            if self.db.exists()
            else dict(
                courses={},
                items={},
                resources={},
                prefs={
                    "show_tasks": True,
                    "old_first": False,
                },
            )
        )
        self.courses = self.store["courses"]
        self.items = self.store["items"]
        # Keep user decisions separate from the rows replaced during sync.
        self.trash = self.store.setdefault("trash", {})
        self.resources = self.store["resources"]
        self.prefs = self.store["prefs"]
        # Older installations had a profile and a first-run flag.
        self.prefs.pop("name", None)
        self.prefs.pop("ready", None)
        prompt = self.prefs.get("prompt")
        if isinstance(prompt, str):
            normalized = prompt.replace("\r\n", "\n").strip()
            if sha256(normalized.encode()).hexdigest() in PREVIOUS_DEFAULT_PROMPTS:
                self.prefs.pop("prompt")

    def flush(self):
        save(self.db, self.store)

    def set_trashed(self, uid, hidden):
        if uid not in self.items:
            raise ValueError("找不到这份作业或任务")
        if (uid in self.trash) == hidden:
            return
        previous = self.trash.copy()
        if hidden:
            self.trash[uid] = now().isoformat(timespec="microseconds")
        else:
            del self.trash[uid]
        try:
            self.flush()
        except OSError:
            self.trash = self.store["trash"] = previous
            raise

    def path(self, rel):
        path = (self.root / rel).resolve()
        if not path.is_relative_to(self.root):
            raise ValueError("目录越界")
        return path

    def answer_file(self, a):
        folder = self.root / a["folder"] / "submission"
        if self.path(folder) != folder or not folder.is_dir():
            raise ValueError("提交目录不可用，请检查 submission 文件夹")
        matches = [p for p in folder.iterdir() if p.name.casefold() == "answer.txt"]
        path = matches[0] if matches else folder / "answer.txt"
        if len(matches) > 1 or path.is_symlink() or (matches and not path.is_file()):
            raise ValueError("请确认提交目录下只有一个普通文件 answer.txt")
        if not matches:
            return path, {"text": "", "version": "missing"}
        raw = path.read_bytes()
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise ValueError("请先将 answer.txt 另存为 UTF-8 再编辑") from exc
        return path, {"text": text, "version": sha256(raw).hexdigest()}

    def save_answer(self, a, text, version):
        if not isinstance(text, str):
            raise ValueError("缺少正文内容")
        path, old = self.answer_file(a)
        if old["version"] != version:
            raise ValueError("answer.txt 已被其他程序修改。请先复制当前编辑内容，再重新打开核对")
        if not normalize_space(text):
            text = ""
        if old["text"] == text:
            return
        # Ignore unfinished writes in submission lists, including after a crash.
        tmp = NamedTemporaryFile(dir=path.parent, prefix="~$", delete=False)
        staged = Path(tmp.name)
        try:
            with tmp:
                tmp.write(text.encode("utf-8"))
            staged.replace(path)
        finally:
            staged.unlink(missing_ok=True)

    def merge_courses(self, records):
        if not records:
            raise ValueError("没有读取到课程，保留本地记录，请重新登录或核对权限")
        for c in self.courses.values():
            c["active"] = False
        for row in records:
            key = row["course_key"]
            old = self.courses.get(key, {})
            folder = (
                old.get("folder")
                or "courses/" + slugify(row["name"], 24) + "_" + row["class_id"]
            )
            self.courses[key] = dict(
                old,
                **row,
                folder=folder,
                selected=old.get("selected", True),
                active=True,
            )
        self.flush()

    def visible(self):
        return course_order(
            [c for c in self.courses.values() if c["active"]], self.prefs["old_first"]
        )

    def selected(self):
        return [self.courses[c["course_key"]] for c in self.visible() if c["selected"]]

    def item_folder(self, c, a):
        uid = fingerprint(c["course_key"], a["kind"], a["work_id"])
        folder = self.items.get(uid, {}).get("folder") or (
            c["folder"]
            + "/"
            + a["kind"]
            + "s/"
            + slugify(a["title"], 28)
            + "_"
            + slugify(a["work_id"], 20)
        )
        a.update(id=uid, course=c["course_key"], folder=folder)
        base = self.path(folder)
        for sub in ["submission", "attachments", "result"]:
            self.path(folder + "/" + sub).mkdir(parents=True, exist_ok=True)
        readme = base / "submission/README.txt"
        if not readme.exists():
            save(
                readme,
                "把最终文件放在此处。只交附件时可不建或留空 answer.txt。在线正文用 UTF-8 的 answer.txt。仅处理本层文件，README.txt 不上传。正式提交前请在作业清单中核对并确认。",
            )
        return base

    def commit_item(self, c, a, req):
        base = self.item_folder(c, a)
        old = self.items.get(a["id"], {})
        if old.get("submit_status") == "submitted" and not any(
            x in a["status"] for x in ("退回", "打回", "待修改", "未提交", "未完成")
        ):
            a["submit_status"] = "submitted"
        a["synced"] = now().isoformat(timespec="seconds")
        a["active"] = True
        docs = file_list(base / "attachments")
        a["files"] = [p.name for p in docs]
        header = f"# {a['title']}\n\n{c['name']} · {a['category']} · 截止 {a.get('due_at') or '未注明'}\n\n"
        save(
            base / "requirement.md",
            header
            + req["markdown"]
            + "\n\n## 附件\n\n"
            + "\n".join("- " + p.name for p in docs)
            + "\n\n课程资料见 ../../resources.json，下载命令见项目 README。",
        )
        save(base / "requirement.txt", req["text"])
        save(base / "meta.json", dict(a, course_name=c["name"]))
        self.items[a["id"]] = a
        self.flush()

    def update_resources(self, c, rows, source):
        key = c["course_key"]
        new = {
            k: v
            for k, v in self.resources.items()
            if v["course"] != key or v["source"] != source
        }
        for entry in rows:
            uid = fingerprint(key, source, entry["rid"])
            old = self.resources.get(uid, {})
            new[uid] = dict(entry, id=uid, course=key, local=old.get("local", ""))
        self.store["resources"] = self.resources = new
        self.index(c)
        self.flush()

    def index(self, c):
        rows = [
            dict(
                self.public_resource(x),
                command=f".\\fetch.bat {x['id']}" if x["url"] else "请在平台查看",
            )
            for x in self.resources.values()
            if x["course"] == c["course_key"]
        ]
        save(self.path(c["folder"]) / "resources.json", rows)

    def public_resource(self, x):
        local = x.get("local")
        return dict(
            id=x["id"],
            course=x["course"],
            name=x["name"],
            path=x["path"],
            size=x["size"],
            downloadable=bool(x["url"]),
            local=local if local and self.path(local).is_file() else "",
        )

    def public_item(self, a):
        files = submission_files(self.path(a["folder"] + "/submission"))
        status, late = state(a, files)
        return {
            **{
                k: a.get(k)
                for k in (
                    "id",
                    "course",
                    "kind",
                    "category",
                    "active_type",
                    "folder",
                    "title",
                    "due_at",
                    "due_text",
                    "status",
                    "files",
                    "synced",
                    "warning",
                )
            },
            "state": status,
            "late": late,
            "submission": [f.name for f in files],
        }

    def snapshot(self):
        allowed = {c["course_key"] for c in self.selected()}
        return dict(
            prefs=self.prefs,
            courses=self.visible(),
            items=[
                self.public_item(a)
                for a in self.items.values()
                if a["course"] in allowed and a["active"] and a["id"] not in self.trash
            ],
            trash=[
                dict(
                    self.public_item(a),
                    course_name=self.courses[a["course"]]["name"],
                    removed_at=removed_at,
                    active=a["active"],
                    selected=a["course"] in allowed,
                )
                for uid, removed_at in reversed(self.trash.items())
                if (a := self.items.get(uid)) is not None
            ],
            resources=[
                self.public_resource(x)
                for x in self.resources.values()
                if x["course"] in allowed
            ],
        )
