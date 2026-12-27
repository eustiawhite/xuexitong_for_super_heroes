"""学习通学生端的任务、课程资料与教师课件。枚举阶段只请求清单。"""

import json
import html
import re
from collections import deque
from datetime import datetime
from urllib.parse import urlencode, urljoin
from bs4 import BeautifulSoup
from .platform import (
    CN_TZ,
    ChaoxingError,
    ChaoxingClient,
    hidden_value,
    is_completed_status,
    URL_STUMIDDLE,
)

MOBILE = "https://mobilelearn.chaoxing.com"
DATA = "https://mooc2-ans.chaoxing.com/mooc2-ans/coursedata/stu-datalist"
WARE = MOBILE + "/page/ppt/studentCourseware/studentCoursewareList"
ACTIVE = MOBILE + "/page/active/stuActiveList"


TASK_TYPES = {
    "19": "作业",
    "35": "分组任务",
    "2": "签到",
    "42": "随堂练习",
    "68": "测验",
    "5": "主题讨论",
    "50": "讨论",
    "45": "通知",
    "44": "资源",
    "14": "问卷",
    "43": "投票",
    "82": "分组讨论",
}
HOMEWORK_TYPES = ("19", "35")


def course_url(c):
    return (
        URL_STUMIDDLE
        + "?"
        + urlencode(
            dict(
                courseid=c["course_id"],
                clazzid=c["class_id"],
                cpi=c["cpi"],
                ismooc2=1,
                v=2,
            )
        )
    )


def nav(c, home):
    return dict(
        courseid=c["course_id"],
        clazzid=c["class_id"],
        cpi=c["cpi"],
        ut="s",
        t=hidden_value(home, "t"),
        userId=hidden_value(home, "userId"),
        enc2=hidden_value(home, "enc2"),
        stuenc=hidden_value(home, "enc"),
    )


def task_item(a, landing):
    kind = str(a.get("activeType") or a.get("type") or "")
    label = TASK_TYPES.get(kind, "课堂活动")
    state = str(a.get("nameTwo") or "")
    done = is_completed_status(state) or (
        not re.search("未|打回|退回|待修改", state)
        and kind != "35"
        and str(a.get("userStatus")) == "1"
    )
    due = int(a.get("endTime") or 0) if str(a.get("endTime")).isdigit() else 0
    dt = (
        datetime.fromtimestamp(due / (1000 if due > 10**11 else 1), CN_TZ)
        if due > 0
        else None
    )
    title = a.get("nameOne") or a.get("title") or label
    brief = "\n".join(
        dict.fromkeys(
            str(a[k])
            for k in ("content", "description", "nameThree", "remark")
            if a.get(k)
        )
    )
    if kind == "45" and a.get("content"):
        try:
            meta = (
                json.loads(a["content"])
                if isinstance(a["content"], str)
                else a["content"]
            )
            if isinstance(meta, dict) and re.fullmatch(
                r"[a-zA-Z0-9_-]+", str(meta.get("idCode", ""))
            ):
                landing = (
                    "https://notice.chaoxing.com/pc/course/notice/"
                    + meta["idCode"]
                    + "/detail"
                )
                brief = ""
        except ValueError:
            pass
    return dict(
        work_id=str(a["id"]),
        title=title,
        kind="task",
        category=label,
        active_type=kind,
        status=state or ("已完成" if done else "未完成"),
        detail_url=landing,
        done=done,
        due_at=dt.isoformat() if dt else None,
        due_text=dt.strftime("%Y-%m-%d %H:%M") if dt else "",
        brief=brief,
        active_status=a.get("status"),
    )


def material_page(text):
    soup = BeautifulSoup(text, "html.parser")
    rows = soup.select(".dataBody_td")
    if (
        not rows
        and not soup.select_one("#courseDataContent,#totalPage,.dataBody,.fanyaData")
        and "暂无资料" not in text
    ):
        raise ChaoxingError("无法识别资料页，请检查课程权限")
    files, folders = [], []
    for node in rows:
        key = node.get("id")
        if not key:
            continue
        title = node.select_one(".rename_title")
        name = node.get("dataname") or (title.get_text(strip=True) if title else key)
        if node.get("type") in ("afolder", "folder") or node.select_one(
            "#folderTypeId"
        ):
            folders.append((key, name))
            continue
        link = node.select_one('.operate_down a[href], a[href*="downloadData"]')
        size = node.select_one(".dataBody_size_stu,.dataBody_size")
        href = link["href"] if link and node.get("isdown") != "0" else ""
        files.append(
            dict(
                source="data",
                rid=key,
                name=name,
                size=size.get_text(strip=True) if size else "",
                url=urljoin(DATA, href)
                if href and not href.startswith("javascript:")
                else "",
            )
        )
    pages = int(
        hidden_value(text, "totalPage") or hidden_value(text, "totalPages") or 1
    )
    return files, folders, pages


class Client(ChaoxingClient):
    async def payload(self, path, args, ref):
        response, body = await self._get(MOBILE + path, args, ref)
        if response.status != 200 or not body.strip().startswith("{"):
            raise ChaoxingError(f"平台接口不可用（{response.status}）")
        result = json.loads(body)
        if str(result.get("result")) not in ("1", "True"):
            raise ChaoxingError(str(result.get("errorMsg") or "平台未返回列表")[:100])
        return result.get("data") or {}

    async def tasks(self, c, home):
        fid = hidden_value(home, "fid") or await self.get_fid()
        ref = ACTIVE + "?" + urlencode(dict(nav(c, home), fid=fid))
        data = await self.payload(
            "/v2/apis/active/student/activelist",
            dict(
                fid=fid,
                courseId=c["course_id"],
                classId=c["class_id"],
                showNotStartedActive=0,
            ),
            ref,
        )
        if "activeList" not in data:
            raise ChaoxingError("未识别任务列表")
        rows = {str(a["id"]): task_item(a, ref) for a in (data["activeList"] or [])}
        extra = await self.payload(
            "/v2/apis/active/getData",
            dict(DB_STRATEGY="DEFAULT", courseId=c["course_id"], classId=c["class_id"]),
            ref,
        )
        for a in extra:
            rows.setdefault(
                str(a["id"]), task_item(dict(a, nameOne=a.get("name")), ref)
            )
        return list(rows.values())

    async def notice_detail(self, item):
        url = item["detail_url"]
        _, text = await self._get(
            url.removesuffix("/detail") + "/getNoticeDetail", dict(sendTag=0), url
        )
        answer = json.loads(text)
        if not answer.get("status"):
            raise ChaoxingError("无法读取通知正文")
        info = answer["msg"]
        raw = info.get("rtf_content") or html.escape(info.get("content", "")).replace(
            "\n", "<br>"
        )
        for img in info.get("imgs") or []:
            src = img if isinstance(img, str) else img.get("url", "")
            if src.startswith("https://"):
                raw += '<img src="' + html.escape(src) + '">'
        return raw

    async def group_detail(self, c, item, home):
        item["detail_url"] = await self.group_link(c, item)
        ref = item["detail_url"]
        args = dict(activeId=item["work_id"])
        data = await self.payload("/v2/apis/task/getTaskActiveInfo", args, ref)
        if str(data.get("isnorm")) == "1":
            me = await self.payload(
                "/v2/apis/taskStu/getMyGroupInfo",
                dict(args, puid=hidden_value(home, "userId")),
                ref,
            )
            status = (me.get("taskGroupInfo") or {}).get("submitStatus")
            if status is not None:
                item["done"] = str(status) == "1"
                item["status"] = "已提交" if item["done"] else "未提交"
        else:
            item["done"] = "AndAnsDetail" in ref
            item["status"] = "已提交" if item["done"] else "未提交"
        return data.get("content") or data.get("iphoneContent") or ""

    async def group_link(self, c, item):
        fid = await self.get_fid()
        args = dict(fid=fid, courseId=c["course_id"], activeId=item["work_id"])
        data = await self.payload(
            "/v2/apis/taskStu/getActiveInfoForMe", args, item["detail_url"]
        )
        if str(data.get("notInClass")) in ("1", "2"):
            raise ChaoxingError("发布任务时未加入班级")
        group = str(data.get("isNorm")) == "1"
        note = str(data.get("useNoteEditor")) == "1"
        page = (
            "taskDetailStuForAnswer"
            if str(data.get("toAnswerPage")) == "1"
            else "taskDetailStuAndAnsDetail"
        )
        path = (
            "/page/renwu"
            + ("New" if note else "")
            + ("/stu/" if group else "/notGroup/")
        )
        path += page + ("" if group else "NotGroup") + ("_new" if note else "")
        return (
            MOBILE
            + path
            + "?"
            + urlencode(dict(args, classId=c["class_id"], timetable=""))
        )

    async def resources(self, c, home):
        base = nav(c, home)
        todo = deque([("0", "", [], base)])
        seen, result, teacher = set(), [], False
        while todo:
            key, name, parents, args = todo.popleft()
            if key in seen:
                continue
            seen.add(key)
            path = parents + ([name] if name else [])
            page, last = 1, 1
            previous = set()
            while page <= last:
                if page > 1 or key != "0":
                    await self._sleep()
                _, body = await self._get(DATA, args, course_url(c))
                rows, children, last = material_page(body)
                signature = tuple(x["rid"] for x in rows) + tuple(
                    k for k, _ in children
                )
                if signature in previous:
                    raise ChaoxingError("资料分页重复，请重试")
                previous.add(signature)
                if key != "0" and hidden_value(body, "dataId") not in ("", key):
                    raise ChaoxingError("资料子目录打开失败")
                teacher |= (
                    hidden_value(body, "isShowCourseware") == "true"
                    or 'type="tch-courseware"' in body
                )
                for x in rows:
                    result.append(
                        dict(x, path="/".join(path), ref=DATA + "?" + urlencode(args))
                    )
                common = dict(
                    courseid=c["course_id"],
                    clazzid=c["class_id"],
                    ut="s",
                    cpi=c["cpi"],
                    type=1,
                    enc=hidden_value(body, "enc"),
                    t=hidden_value(body, "t"),
                    microTopicId=hidden_value(body, "microTopicId"),
                )
                for child, title in children:
                    sub = dict(
                        common,
                        dataId=child,
                        dataName=title,
                        parent=hidden_value(body, "parent"),
                    )
                    todo.append((child, title, path, sub))
                page += 1
                args = dict(
                    common,
                    pages=page,
                    order=hidden_value(body, "order"),
                    dataId=key,
                    dataName=name,
                )
        return result, teacher

    async def courseware(self, c):
        ids = dict(courseId=c["course_id"], classId=c["class_id"])
        ref = WARE + "?" + urlencode(ids)
        todo = deque([("0", ["教师课件"])])
        seen, result = set(), []
        while todo:
            folder, path = todo.popleft()
            if folder in seen:
                continue
            seen.add(folder)
            page, count, total = 1, 0, 1
            previous = set()
            while count < total:
                await self._sleep()
                data = await self.payload(
                    "/v2/apis/activePlan/getStudentCourseWareList",
                    dict(
                        ids,
                        page=page,
                        pageSize=20,
                        parentFolderId=folder,
                        keyWord="",
                        search=0,
                        createUid=-1,
                        orderByCreateTime=-1,
                        DB_STRATEGY="COURSEID",
                        STRATEGY_PARA="courseId",
                    ),
                    ref,
                )
                rows = data.get("list") or []
                total = int(data.get("allCount") or len(rows))
                sig = tuple(str(x["aid"]) for x in rows)
                if sig in previous or (not rows and count < total):
                    raise ChaoxingError("课件分页不完整")
                previous.add(sig)
                for row in rows:
                    key, title = str(row["aid"]), row.get("title") or "课件"
                    if str(row.get("type")) == "4":
                        todo.append((key, path + [title]))
                        continue
                    obj = row.get("pptObjectId") or (row.get("extraInfo") or {}).get(
                        "objectId"
                    )
                    url = ""
                    suffix = row.get("suffix") or ""
                    if suffix and not title.lower().endswith(
                        "." + suffix.lower().lstrip(".")
                    ):
                        title += "." + suffix.lstrip(".")
                    if obj and str(row.get("allowDownload")) != "0":
                        url = (
                            MOBILE
                            + "/widget/yunpan/proxyDownload?"
                            + urlencode(
                                dict(DB_STRATEGY="RANDOM", objectid=obj, name=title)
                            )
                        )
                    result.append(
                        dict(
                            source="ware",
                            rid=key,
                            path="/".join(path),
                            name=title,
                            size=str(row.get("size") or ""),
                            url=url,
                            ref=ref,
                        )
                    )
                count += len(rows)
                page += 1
        return result
