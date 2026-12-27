import asyncio
from types import SimpleNamespace

import pytest

from ink.platform import ChaoxingClient, ChaoxingError
from ink.sync import Sync


COURSE = dict(course_key="1:2:3", course_id="1", class_id="2", cpi="3", name="测试课")
HOME = '<input id="workEnc" value="home">'


def page(number, ids, total=13, pages=2):
    rows = "".join(
        f'<li onclick="goTask(this)" data="/mooc2/work/task?workId={i}">'
        f'<p class="overHidden2">练习 {i}</p><p class="status">未交</p></li>'
        for i in ids
    )
    return f"""
        <title>作业列表</title><span>1/1</span>
        <div class="work-progress-box">
          <span class="progressing"></span><span>0/{total}</span>
        </div>
        <input id="enc" value="list{number}"><input id="status" value="0">
        <input id="topicId" value="7"><ul>{rows}</ul>
        <script>$("#page").paging({{nowPage : {number}, pageNum : {pages}}});</script>
    """


class Pages(ChaoxingClient):
    def __init__(self, *html):
        super().__init__(None, interval_ms=0)
        self.requests = []
        self.html = html

    async def _get(self, url, params, referer):
        self.requests.append(params)
        return SimpleNamespace(url=url, status=200), self.html[len(self.requests) - 1]


def test_12_plus_1():
    client = Pages(page(1, range(1, 13)), page(2, [13]))
    result = asyncio.run(client.fetch_work_items(COURSE, HOME))
    assert result["progress"] == {"done": 0, "total": 13}
    assert [x["index"] for x in result["items"]] == list(range(1, 14))
    assert client.requests[1] == {
        "courseId": "1", "classId": "2", "cpi": "3",
        "enc": "list1", "status": "0", "topicId": "7", "pageNum": 2,
    }


def test_overlap_and_three_pages():
    client = Pages(
        page(1, [1, 2], 4, 3), page(2, [2, 3], 4, 3), page(3, [4], 4, 3)
    )
    result = asyncio.run(client.fetch_work_items(COURSE, HOME))
    assert [x["work_id"] for x in result["items"]] == ["1", "2", "3", "4"]
    assert client.requests[2]["enc"] == "list2"
    assert client.requests[2]["pageNum"] == 3


@pytest.mark.parametrize("bad_page", [page(1, [1]), page(2, [1]), page(2, [])])
def test_bad_page_is_not_treated_as_complete(bad_page):
    client = Pages(page(1, [1]), bad_page)
    with pytest.raises(ChaoxingError, match="第 2 页"):
        asyncio.run(client.fetch_work_items(COURSE, HOME))


def test_incomplete_list_preserves_existing_records():
    old = dict(active=True, course=COURSE["course_key"], kind="work", work_id="13")
    db = SimpleNamespace(items={"old": old}, flush=lambda: None)
    job = {"errors": []}
    sync = Sync(db, Pages(page(1, range(1, 12)), page(2, [12])), job)
    visited = []

    async def collect(c, home, item, kind):
        visited.append(item["work_id"])

    sync.archive = collect
    asyncio.run(sync.section(COURSE, HOME, "work"))
    assert len(visited) == 12
    assert "12/13" in job["errors"][0]
    assert old["active"]
