"""单用户本机归档。索引更新与用户的 submission 目录分离。"""

from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
from .platform import CN_TZ, slugify, is_completed_status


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


def manifest(files):
    parts = []
    for path in files:
        with path.open("rb") as f:
            digest = sha256()
            for block in iter(lambda: f.read(1024 * 1024), b""):
                digest.update(block)
        parts.append((path.name, digest.hexdigest()))
    return fingerprint(parts)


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
                "把最终文件放在此处。answer.txt 为 UTF-8 作答正文。仅处理本层文件，README.txt 不上传。正式提交前请在作业清单中核对并确认。",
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
        files = file_list(self.path(a["folder"] + "/submission"))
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
