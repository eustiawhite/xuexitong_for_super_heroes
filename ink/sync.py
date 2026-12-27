import asyncio
import html
import re
from .archive import save, now, fingerprint
from .platform import (
    extract_links,
    extract_requirement,
    parse_work_detail,
    is_completed_status,
    AntiSpiderError,
    NotAuthenticated,
    ChaoxingError,
    check_url,
    build_requirement_html,
)


def message(e):
    if isinstance(e, (ValueError, ChaoxingError, OSError)):
        return str(e).splitlines()[0][:200]
    if "Timeout" in str(e):
        return "请求超时，请检查网络后重试"
    return "页面或网络异常（" + type(e).__name__ + "）"


class Sync:
    def __init__(self, archive, client, job):
        self.db, self.client, self.job = archive, client, job

    def warn(self, label, e):
        if isinstance(e, (AntiSpiderError, NotAuthenticated)):
            raise e
        self.job["errors"].append(label + " · " + message(e))

    async def run(self):
        courses = self.db.selected()
        if not courses:
            raise ValueError("请先勾选课程")
        self.job.update(total=len(courses), current=0)
        for index, c in enumerate(courses):
            if index and index % 8 == 0:
                self.job["message"] = "已同步 8 门，稍候继续"
                await asyncio.sleep(15)
            self.job.update(current=index + 1, message=c["name"] + " · 读取课程页")
            try:
                home = await self.client.fetch_course_page(c)
            except Exception as e:
                self.warn(c["name"], e)
                continue
            for kind, label in [("work", "作业"), ("task", "任务"), ("data", "资料")]:
                self.job["message"] = c["name"] + " · " + label
                try:
                    await self.client._sleep()
                    if kind == "data":
                        rows, teacher = await self.client.resources(c, home)
                        self.db.update_resources(c, rows, "data")
                        if teacher:
                            self.db.update_resources(
                                c, await self.client.courseware(c), "ware"
                            )
                    else:
                        await self.section(c, home, kind)
                except Exception as e:
                    self.warn(c["name"] + " · " + label, e)
            self.db.courses[c["course_key"]]["synced"] = now().isoformat(
                timespec="minutes"
            )
            self.db.flush()

    async def section(self, c, home, kind):
        complete = True
        if kind == "task":
            rows = await self.client.tasks(c, home)
        else:
            result = await self.client.fetch_work_items(c, home)
            rows = result["items"]
            if result["progress"] and result["progress"]["total"] > len(rows):
                complete = False
                self.job["errors"].append(
                    f"{c['name']} · 已读取 {result.get('pages', 1)} 页，"
                    f"获取 {len(rows)}/{result['progress']['total']} 份作业。"
                    "未返回的旧记录已保留，请稍后重试"
                )
        ids = set()
        for i, item in enumerate(rows):
            ids.add(item["work_id"])
            self.job["message"] = f"{c['name']} · {i + 1}/{len(rows)} {item['title']}"
            try:
                await self.archive(c, home, item, kind)
            except Exception as e:
                self.warn(c["name"] + " · " + item["title"], e)
        if complete:
            for a in self.db.items.values():
                if (
                    a["course"] == c["course_key"]
                    and a["kind"] == kind
                    and a["work_id"] not in ids
                ):
                    a["active"] = False
            self.db.flush()

    async def archive(self, c, home, item, kind):
        if kind == "work":
            raw = await self.client.fetch_detail_html(item["detail_url"])
            if "没有此页面访问权限" in raw or not re.search(
                "作业|题量|作答时间|截止时间|fanyaMarking", raw
            ):
                raise ChaoxingError("未获得作业详情，保留上次记录")
            anchor = now()
            if c.get("end_date") and c["end_date"] < anchor.date().isoformat():
                anchor = anchor.fromisoformat(c["end_date"]).replace(
                    tzinfo=anchor.tzinfo
                )
            info = parse_work_detail(raw, item["title"], anchor)
            item.update(
                kind=kind,
                category="作业",
                due_at=info["due_at"],
                due_text=info["due_text"],
                full_score=info["full_score"],
                question_count=info["question_count"],
            )
            item["status"] = item["status"] or info["status"]
            item["done"] = is_completed_status(item["status"])
        else:
            raw = ""
            notice = item["detail_url"].startswith("https://notice.chaoxing.com/")
            if item["active_type"] == "35" or notice:
                await self.client._sleep()
                try:
                    raw = (
                        await self.client.notice_detail(item)
                        if notice
                        else await self.client.group_detail(c, item, home)
                    )
                except Exception as e:
                    if (
                        fingerprint(c["course_key"], kind, item["work_id"])
                        in self.db.items
                    ):
                        raise
                    self.warn(item["title"], e)
                    item["warning"] = "详情暂不可用"
            if not raw:
                raw = (
                    "<p>"
                    + html.escape(item.get("brief") or item["title"])
                    + "</p><p>活动类型："
                    + item["category"]
                    + "。请在学习通「任务」中查看原活动。</p>"
                )
        check_url(item["detail_url"])
        base = self.db.item_folder(c, item)
        req = extract_requirement(raw, item["detail_url"])
        links = extract_links(raw, item["detail_url"])
        previous = self.db.items.get(item["id"], {}).get("downloads", {})
        downloads = {}
        for entry in links["attachments"] + links["images"]:
            key = fingerprint(entry["url"], entry["name"])
            name = previous.get(key)
            if not name or not (base / "attachments" / name).is_file():
                try:
                    name = (
                        await self.client.download(
                            entry["url"],
                            base / "attachments",
                            item["detail_url"],
                            suggested_name=entry["name"],
                        )
                    )["name"]
                except Exception as e:
                    self.warn(item["title"] + " · " + entry["name"], e)
                    item["warning"] = "部分附件未下载，请查看同步记录"
                    continue
            downloads[key] = name
            for k in ("markdown", "html"):
                req[k] = req[k].replace(entry["url"], "attachments/" + name)
        item["downloads"] = downloads
        save(
            base / "requirement.html",
            build_requirement_html(item["title"], req["html"], "./"),
        )
        self.db.commit_item(c, item, req)
