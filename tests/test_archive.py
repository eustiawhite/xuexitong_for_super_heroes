from datetime import datetime
import asyncio
import json
import pytest
from ink import server
from ink.archive import Archive, course_order, file_list, manifest, state
from ink.sections import Client, task_item
from ink.platform import parse_courses, CN_TZ
from ink.sync import Sync
from ink.submit import SubmissionService


def course(i=1):
    return dict(
        course_key=str(i),
        course_id=str(i),
        class_id=str(i + 1),
        cpi="9",
        name="课程" + str(i),
    )


def test_ended_always_last():
    html = "".join(
        f'<div class="course"><a href="/visit/stucoursemiddle?courseid={i}&clazzid=2&cpi=3">{i}</a>{s}</div>'
        for i, s in enumerate(
            [
                "",
                "开课时间：2025-03-01",
                "开课时间：2026-09-20 课程已结束",
                "开课时间：2026-09-01",
                "开课时间：2019-09-01～2019-12-31",
            ]
        )
    )
    cs = parse_courses(html)
    assert [c["name"] for c in course_order(cs)] == ["3", "1", "0", "2", "4"]
    assert [c["name"] for c in course_order(cs, True)] == ["1", "3", "0", "4", "2"]


def test_states_and_files(tmp_path):
    a = {"due_at": "2026-12-01T00:00:00+08:00", "status": "打回待修改"}
    before = datetime(2026, 11, 2, tzinfo=CN_TZ)
    later = datetime(2026, 12, 2, tzinfo=CN_TZ)
    (tmp_path / "README.txt").write_text("说明")
    assert state(a, file_list(tmp_path), before) == ("未提交", False)
    assert state(a, [], later) == ("已截止", True)
    (tmp_path / "answer.txt").write_text("提交内容", encoding="utf8")
    assert state(a, file_list(tmp_path), later) == ("待拍板", True)
    assert state(dict(a, status="待批阅"), file_list(tmp_path), later) == (
        "已提交",
        True,
    )
    assert state(dict(a, due_at=None), [], later) == ("未提交", False)
    assert state(dict(a, submit_status="submitted"), [], later)[0] == "已提交"


class FakeClient(Client):
    def __init__(self):
        super().__init__(None, 0)
        self.visits = []
        self.due = "2026-04-05 21:00"

    async def _get(self, url, args, ref):
        key = args.get("dataId", "0"), args.get("pages", 1)
        self.visits.append(key)
        fixtures = {
            (
                "0",
                1,
            ): '<input id="totalPage" value="2"><ul class="dataBody_td" type="afolder" id="9" dataname="资料夹"></ul>',
            (
                "0",
                2,
            ): '<ul class="dataBody_td" id="42" dataname="练习"><a href="/downloadData"></a></ul>',
            (
                "9",
                1,
            ): '<ul class="dataBody_td" id="43" dataname="练习" isdown="0"></ul>',
        }
        return None, fixtures[key]

    async def fetch_detail_html(self, url):
        return '<div class="work-content">作业 截止时间：' + self.due + "</div>"

    async def payload(self, path, args, ref):
        if "getStudentCourseWareList" in path:
            if args["parentFolderId"] == "0":
                return dict(list=[dict(aid=3, type=4, title="讲义")], allCount=1)
            return dict(
                list=[
                    dict(
                        aid=4, type=1, title="课件", pptObjectId="123", allowDownload=1
                    )
                ],
                allCount=1,
            )
        return {}

    async def download(self, *args):
        raise AssertionError("indexing must never download a file")


def test_resource_paging_and_nested_courseware(tmp_path):
    cli = FakeClient()
    rows, teacher = asyncio.run(cli.resources(course(), ""))
    assert cli.visits == [("0", 1), ("0", 2), ("9", 1)]
    assert rows[0]["url"] and not rows[1]["url"] and rows[1]["path"] == "资料夹"
    ware = asyncio.run(cli.courseware(course()))
    assert ware[0]["path"] == "教师课件/讲义" and "proxyDownload" in ware[0]["url"]
    db = Archive(tmp_path)
    db.merge_courses([course()])
    c = db.selected()[0]
    db.update_resources(c, rows, "data")
    db.update_resources(c, ware, "ware")
    idx = json.loads(
        (db.path(c["folder"]) / "resources.json").read_text(encoding="utf8")
    )
    assert len(idx) == 3 and "fetch.bat" in idx[0]["command"]
    assert not (db.path(c["folder"]) / "downloads").exists()


def test_tasks_are_separate_and_group_status_is_not_assumed():
    a = task_item(
        dict(id=7, activeType=35, nameOne="论文讲读", userStatus=1, endTime=0),
        "https://mobilelearn.chaoxing.com/",
    )
    assert a["kind"] == "task" and not a["done"] and not a["due_at"]
    b = task_item(
        dict(
            id=7, activeType=35, nameOne="其他", nameTwo="已完成", endTime=1770088888000
        ),
        "",
    )
    assert b["done"] and b["due_at"].endswith("+08:00")


def test_sync_changes_deadline_preserves_folder_and_selection(tmp_path):
    db = Archive(tmp_path)
    db.merge_courses([course()])
    c = db.selected()[0]
    cli = FakeClient()
    svc = Sync(db, cli, {"errors": []})
    a = dict(
        work_id="88",
        status="未交",
        title="实验",
        detail_url="https://mooc1.chaoxing.com/work/task?workId=88",
    )
    asyncio.run(svc.archive(c, "", dict(a), "work"))
    row = next(iter(db.items.values()))
    folder = db.path(row["folder"])
    answer = folder / "submission/answer.txt"
    answer.write_text("abc")
    cli.due = "2027-04-06 22:00"
    asyncio.run(svc.archive(c, "", dict(a, title="新标题"), "work"))
    assert len(db.items) == 1 and db.snapshot()["items"][0]["due_text"] == cli.due
    cli.due = ""
    asyncio.run(svc.archive(c, "", dict(a), "work"))
    assert db.snapshot()["items"][0]["due_at"] is None
    c["selected"] = False
    db.merge_courses([course(), course(2)])
    assert db.snapshot()["items"] == [] and answer.read_text() == "abc"
    assert [x["course_key"] for x in Archive(tmp_path).selected()] == ["2"]


def test_confirmation_bound_to_item_and_bytes(tmp_path, monkeypatch):
    db = Archive(tmp_path)
    monkeypatch.setattr(server, "db", db)
    db.merge_courses([course()])
    a = dict(kind="work", work_id="90", status="未交", title="作业", category="作业")
    db.commit_item(db.selected()[0], a, dict(markdown="abc", text="abc"))
    v = {"id": a["id"]}
    with pytest.raises(ValueError):
        server.dispatch("review", v)
    folder = db.path(a["folder"]) / "submission"
    answer = folder / "answer.txt"
    answer.write_text("abc")
    expected = manifest(file_list(folder))
    token = server.dispatch("review", v)["token"]
    with pytest.raises(ValueError):
        server.dispatch("submit", dict(v, token=token, confirmed=False))
    with pytest.raises(ValueError):
        server.dispatch("submit", dict(v, token=token, confirmed=True))
    answer.write_text("xyz")
    with pytest.raises(ValueError, match="文件已变动"):
        asyncio.run(SubmissionService().send(None, db, a, expected))
    with pytest.raises(ValueError):
        db.path("../secret")


def test_bin_survives_resync_without_touching_files_or_approvals(tmp_path, monkeypatch):
    db = Archive(tmp_path)
    monkeypatch.setattr(server, "db", db)
    monkeypatch.setattr(server, "approval", {})
    db.merge_courses([course()])
    c = db.selected()[0]
    req = dict(markdown="说明", text="说明")
    work = dict(kind="work", work_id="77", category="作业", title="练习", status="未交")
    db.commit_item(c, work, req)
    db.commit_item(
        c,
        dict(kind="task", work_id="77", category="通知", title="通知", status="未交"),
        req,
    )
    uid = work["id"]
    file = db.path(work["folder"]) / "submission/answer.txt"
    file.write_text("keep")
    request = {"id": uid}
    ticket = server.dispatch("review", request)["token"]
    server.dispatch("trash", request)
    assert ticket not in server.approval
    with pytest.raises(ValueError, match="回收站"):
        server.dispatch("review", request)
    with pytest.raises(ValueError, match="回收站"):
        server.dispatch("submit", dict(request, token=ticket, confirmed=True))
    db.commit_item(c, dict(work, title="更新后的标题"), req)
    snap = Archive(tmp_path).snapshot()
    assert [row["kind"] for row in snap["items"]] == ["task"]
    assert [row["title"] for row in snap["trash"]] == ["更新后的标题"]
    c["selected"] = False
    assert not db.snapshot()["trash"][0]["selected"]
    server.dispatch("restore", request)
    assert not db.snapshot()["trash"] and not db.snapshot()["items"]
    c["selected"] = True
    db.flush()
    restored = Archive(tmp_path).snapshot()
    assert len(restored["items"]) == 2 and not restored["trash"]
    assert file.read_text() == "keep" and db.public_item(work)["state"] == "待拍板"
    with pytest.raises(ValueError, match="过期"):
        server.dispatch("submit", dict(request, token=ticket, confirmed=True))


def test_unknown_task_and_official_login_only():
    unknown = task_item(dict(id=13, activeType=999, nameOne="测试活动"), "")
    assert unknown["category"] == "课堂活动" and unknown["active_type"] == "999"
    with pytest.raises(ValueError, match="官方页面"):
        server.dispatch("login", dict(username="example", password="example"))
