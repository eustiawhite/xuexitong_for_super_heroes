import asyncio
from datetime import datetime

import pytest

from ink.platform import (
    CN_TZ,
    AntiSpiderError,
    ChaoxingClient,
    extract_links,
    extract_requirement,
    parse_courses,
    parse_datetime_flexible,
    parse_work_detail,
    parse_work_items,
    slugify,
)
from ink.submit import _success_marker

COURSE_HTML = """
<html><body>
<div class="course">
  <a href="https://mooc1.chaoxing.com/visit/stucoursemiddle?courseid=123&clazzid=456&cpi=789&ismooc2=1">
    <span class="course-name" title="高等数学">高等数学</span>
  </a>
  <p class="line2 color3" title="张老师">张老师</p>
  <p>开课时间：2026-09-14～2026-12-25</p>
</div>
<div class="course">
  <a href="https://mooc1.chaoxing.com/visit/stucoursemiddle?courseid=222&clazzid=333&cpi=444&ismooc2=1">
    <span class="course-name" title="大学物理">大学物理</span>
  </a>
  <p class="line2 color3" title="李老师">李老师</p>
  <p>开课时间：2025-02-24～2027-02-24</p>
</div>
</body></html>
"""

WORK_LIST_HTML = """
<html><body>
<div><span>1/2</span></div></div>
<ul>
  <li onclick="goTask(this);" data="/mooc2/work/task?courseId=123&amp;classId=456&amp;cpi=789&amp;workId=9001&amp;enc=abc">
    <p class="overHidden2 fl">第一次作业</p>
    <p class="status fl">未提交</p>
  </li>
  <li onclick="goTask(this);" data="/mooc2/work/task?courseId=123&amp;classId=456&amp;cpi=789&amp;workId=9002&amp;enc=def">
    <p class="overHidden2 fl">第二次作业</p>
    <p class="status fl">待批阅</p>
  </li>
</ul>
</body></html>
"""

DETAIL_HTML = """
<html><head><title>作业详情</title></head><body>
<div class="work-title">第一次作业</div>
<div class="work-content">
  <p>请完成下列题目，并上传 PDF。</p>
  <p>题量: 2 满分: 100</p>
  <p>作答时间: 06-21 18:51 至 07-01 18:51</p>
  <p>附件：<a href="/attachment/download?objectId=42">作业模板.docx</a></p>
  <img src="/ananas/static/template.png" alt="示意图">
</div>
</body></html>
"""

FANYA_HTML = """
<html><head><title>作业详情</title></head><body>
<div class="fanyaMarking TiMu" id="fanyaMarking">
  <div class="fanyaMarking_left whiteBg">
    <div class="reportBox"><p>举报</p></div>
    <div class="detailsHead">
      <h2 class="mark_title">补交作业</h2>
      <div class="infoHead">题量: 1 满分: 100 作答时间: 11-23 15:48 至 12-31 23:30 未提交</div>
    </div>
    <div class="mark_table ans-cc">
      <form action="/mooc-ans/work/addStudentWorkNewWeb">
        <input type="hidden" name="workId" value="9003">
        <div class="whiteDiv">
          <h2 class="type_tit">一. 其它（共1题，100分）</h2>
          <div class="questionLi">
            <h3>1. (其它) 把本学期作业整理为学号和姓名命名的单个 PDF 文件。不要提交压缩包。</h3>
            <textarea id="answer1"></textarea>
          </div>
        </div>
      </form>
    </div>
  </div>
</div>
</body></html>
"""


def test_parse_courses():
    courses = parse_courses(COURSE_HTML)
    assert len(courses) == 2
    assert courses[0]["course_key"] == "123:456:789"
    assert courses[0]["name"] == "高等数学"
    assert courses[0]["teacher"] == "张老师"
    assert courses[0]["start_date"] == "2026-09-14"
    assert courses[1]["start_date"] == "2025-02-24"


def test_parse_work_items():
    parsed = parse_work_items(WORK_LIST_HTML)
    assert parsed["progress"] == {"done": 1, "total": 2}
    assert len(parsed["items"]) == 2
    assert parsed["items"][0]["work_id"] == "9001"
    assert parsed["items"][0]["title"] == "第一次作业"
    assert parsed["items"][0]["status"] == "未提交"
    assert parsed["items"][0]["detail_url"].endswith("workId=9001&enc=abc")


def test_parse_work_detail():
    detail = parse_work_detail(
        DETAIL_HTML,
        fallback_title="fallback",
        now=datetime(2026, 12, 6, tzinfo=CN_TZ),
    )
    assert detail["title"] == "第一次作业"
    assert detail["question_count"] == "2"
    assert detail["full_score"] == "100"
    assert detail["due_text"] == "07-01 18:51"
    assert detail["due_at"].startswith("2026-07-01T18:51")
    assert "请完成下列题目" in detail["text"]


def test_parse_datetime_infers_year():
    now = datetime(2026, 12, 6, tzinfo=CN_TZ)
    assert parse_datetime_flexible("01-05 09:00", now).year == 2027
    assert parse_datetime_flexible("2027-01-05 09:00", now).year == 2027
    assert parse_datetime_flexible("not a date", now) is None


def test_extract_requirement_and_links():
    requirement = extract_requirement(
        DETAIL_HTML, "https://mooc1.chaoxing.com/work/task"
    )
    assert "请完成下列题目" in requirement["text"]
    assert "作业模板.docx" in requirement["text"]

    links = extract_links(DETAIL_HTML, "https://mooc1.chaoxing.com/work/task")
    assert len(links["attachments"]) == 1
    assert links["attachments"][0]["url"].startswith(
        "https://mooc1.chaoxing.com/attachment/"
    )
    assert len(links["images"]) == 1
    assert links["images"][0]["url"].endswith("/ananas/static/template.png")


def test_extract_requirement_keeps_question_text():
    requirement = extract_requirement(
        FANYA_HTML, "https://mooc1.chaoxing.com/work/task"
    )
    assert "把本学期作业整理为学号" in requirement["text"]
    assert "不要提交压缩包" in requirement["text"]
    assert "举报" not in requirement["text"]
    assert "暂时保存" not in requirement["text"]


def test_extract_links_ignores_editor_chrome_images():
    links = extract_links(
        """
        <div>
          <img src="/mooc-ans/mooc2/images/popClose.png">
          <img src="/ananas/static/template.png">
        </div>
        """,
        "https://mooc1.chaoxing.com/work/task",
    )
    assert len(links["images"]) == 1
    assert links["images"][0]["name"].endswith("template.png")


def test_extract_links_finds_embedded_attachment_iframe():
    links = extract_links(
        """
        <div class="fanyaMarking_left">
          <iframe class="attach-iframe"
                  src="/ananas/common-modules/attachment/insertCloud.html"
                  objectid="0123456789abcdef0123456789abcdef"
                  filename="示例课程 实验 数据 补充.zip"
                  filetype="zip"></iframe>
        </div>
        """,
        "https://mooc1.chaoxing.com/mooc-ans/mooc2/work/task",
    )
    assert len(links["attachments"]) == 1
    attachment = links["attachments"][0]
    assert attachment["name"] == "示例课程 实验 数据 补充.zip"
    assert attachment["objectid"] == "0123456789abcdef0123456789abcdef"
    assert attachment["url"].endswith("/ananas/status/0123456789abcdef0123456789abcdef")


class _FakeResponse:
    def __init__(self, url: str, text: str, status: int = 200):
        self.url = url
        self._text = text
        self.status = status

    async def text(self) -> str:
        return self._text


class _FakeRequest:
    def __init__(self, response: _FakeResponse):
        self._response = response

    async def get(self, *args, **kwargs):
        return self._response


class _FakeContext:
    def __init__(self, response: _FakeResponse):
        self.request = _FakeRequest(response)


def test_antispider_page_is_not_treated_as_empty_workenc():
    response = _FakeResponse(
        "https://mooc1.chaoxing.com/antispiderShowVerify.ac",
        "<html>【9010】操作异常，请输入图片中的验证码</html>",
        status=202,
    )
    client = ChaoxingClient(_FakeContext(response), interval_ms=0)

    async def run():
        return await client._get("https://mooc1.chaoxing.com/visit/stucoursemiddle")

    with pytest.raises(AntiSpiderError):
        asyncio.run(run())


def test_success_marker_accepts_final_status_without_toast():
    assert _success_marker("作业已提交")
    assert _success_marker("提交成功，老师将尽快批阅")
    assert not _success_marker("未提交")
    assert not _success_marker("提交失败，请重试")


def test_slugify_windows_safety():
    assert slugify('a<b>c:d/e\\f?g*"h|i') == "a_b_c_d_e_f_g_h_i"
    assert slugify("   ") == "untitled"
    assert len(slugify("长" * 100)) == 60
