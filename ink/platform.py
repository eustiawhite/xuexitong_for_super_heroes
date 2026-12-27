"""Chaoxing/Xuexitong page parsing and read-only HTTP helpers.

Design choice: login and every write happen in a real Edge page driven by
Playwright.  Read-only discovery is done through the same browser context's
request API so cookies and anti-bot signals stay consistent.  The parsers are
kept pure so they can be tested from saved HTML fixtures without an account.
"""

from __future__ import annotations

import asyncio
import html as html_lib
import mimetypes
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urljoin, urlparse

from bs4 import BeautifulSoup
from markdownify import markdownify as to_markdown
from playwright.async_api import BrowserContext

CN_TZ = timezone(timedelta(hours=8))
URL_BASE = "https://i.chaoxing.com/base"
URL_COURSELIST = "https://mooc2-ans.chaoxing.com/mooc2-ans/visit/courselistdata"
URL_STUMIDDLE = "https://mooc1.chaoxing.com/visit/stucoursemiddle"
URL_WORKLIST = "https://mooc1.chaoxing.com/mooc2/work/list"

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/158.0.0.0 Safari/537.36 Edg/158.0.0.0"
)

ATTACHMENT_EXTS = {
    ".pdf",
    ".doc",
    ".docx",
    ".xls",
    ".xlsx",
    ".ppt",
    ".pptx",
    ".txt",
    ".md",
    ".csv",
    ".zip",
    ".rar",
    ".7z",
    ".tar",
    ".gz",
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".bmp",
    ".webp",
    ".svg",
    ".mp3",
    ".mp4",
    ".wav",
    ".avi",
    ".mov",
    ".py",
    ".java",
    ".c",
    ".cpp",
    ".h",
    ".ipynb",
    ".sql",
    ".json",
    ".xml",
}

COMPLETED_MARKERS = ("已完成", "已提交", "待批阅", "已批阅", "已批改")


class ChaoxingError(RuntimeError):
    """Base error for Chaoxing access problems."""


class NotAuthenticated(ChaoxingError):
    """The browser session no longer has a valid Chaoxing login."""


class CourseWorkUnavailable(ChaoxingError):
    """This course does not expose the homework entry (workEnc missing)."""


class AntiSpiderError(ChaoxingError):
    """Chaoxing served its operation-anomaly / captcha challenge."""


# ----------------------------------------------------------------------
# Small text helpers
# ----------------------------------------------------------------------
def strip_tags(value: str) -> str:
    value = re.sub(r"<script[\s\S]*?</script>|<style[\s\S]*?</style>", " ", value or "")
    value = re.sub(r"<[^>]+>", " ", value)
    return html_lib.unescape(" ".join(value.split()))


def normalize_space(value: str) -> str:
    # 学习通 UEditor 插入附件后会在正文自动注入零宽空格(U+200B)及 BOM(U+FEFF)，需一并去除
    return " ".join(
        (value or "")
        .replace("\u200b", "")
        .replace("\ufeff", "")
        .replace("\xa0", " ")
        .split()
    )


def slugify(value: str, limit: int = 60) -> str:
    value = normalize_space(value)
    value = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", value)
    value = re.sub(r"_+", "_", value).strip(" ._")
    if not value:
        value = "untitled"
    if value.split(".")[0].upper() in {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }:
        value = "_" + value
    return value[:limit].rstrip(" ._") or "untitled"


def course_key_for(course: dict[str, Any]) -> str:
    return f"{course['course_id']}:{course['class_id']}:{course['cpi']}"


def is_completed_status(status: str) -> bool:
    if re.search("打回|退回|待修改|未完成|未提交", status or ""):
        return False
    return any(marker in (status or "") for marker in COMPLETED_MARKERS)


def hidden_value(page_html: str, input_id: str) -> str:
    patterns = (
        rf'id="{re.escape(input_id)}"[^>]*value="([^"]*)"',
        rf"id='{re.escape(input_id)}'[^>]*value='([^']*)'",
        rf'value="([^"]*)"[^>]*id="{re.escape(input_id)}"',
        rf"value='([^']*)'[^>]*id='{re.escape(input_id)}'",
    )
    for pattern in patterns:
        match = re.search(pattern, page_html or "", re.I)
        if match:
            return html_lib.unescape(match.group(1))
    return ""


# ----------------------------------------------------------------------
# Course list
# ----------------------------------------------------------------------
COURSE_START_RE = re.compile(
    r"开课时间\s*[：:]\s*(\d{4})\s*[-/.年]\s*(\d{1,2})\s*[-/.月]\s*(\d{1,2})"
)


def extract_course_start_date(text: str) -> str:
    """Return the course start date as YYYY-MM-DD, or an empty string."""
    match = COURSE_START_RE.search(text or "")
    if not match:
        return ""
    year, month, day = match.groups()
    try:
        return f"{int(year):04d}-{int(month):02d}-{int(day):02d}"
    except ValueError:
        return ""


def parse_courses(page_html: str) -> list[dict[str, Any]]:
    """Parse the course-list HTML into stable course records."""
    soup = BeautifulSoup(page_html or "", "html.parser")
    records = {}
    for a in soup.select('a[href*="stucoursemiddle"]'):
        query = {
            k.lower(): v[0] for k, v in parse_qs(urlparse(a["href"]).query).items()
        }
        ids = [
            query.get("courseid"),
            query.get("clazzid") or query.get("classid"),
            query.get("cpi"),
        ]
        if not all(x and x.isdigit() for x in ids):
            continue
        key = ":".join(ids)
        card = a.find_parent(class_="course") or a.find_parent("li") or a.parent
        name = card.select_one(".course-name") or a
        teacher = card.select_one(".line2.color3, .teacher")
        label = normalize_space(name.get("title") or name.get_text(" ", strip=True))
        text = normalize_space(card.get_text(" ", strip=True))
        dates = re.search(r"[～~至—]\s*(\d{4})[-./年](\d{1,2})[-./月](\d{1,2})", text)
        end = ""
        if dates:
            try:
                end = datetime(*map(int, dates.groups())).date().isoformat()
            except ValueError:
                pass
        if label or key not in records:
            records[key] = dict(
                course_key=key,
                course_id=ids[0],
                class_id=ids[1],
                cpi=ids[2],
                name=label or f"课程 {ids[0]}",
                teacher=(teacher.get("title") or teacher.text).strip()
                if teacher
                else "",
                start_date=extract_course_start_date(text),
                end_date=end,
                ended=bool(re.search("课程已结束|已结课|已结束|已归档", text)),
            )
    return list(records.values())


# ----------------------------------------------------------------------
# Work list
# ----------------------------------------------------------------------
def parse_work_items(page_html: str) -> dict[str, Any]:
    """Parse a course work-list page.

    Known markup::
        <li onclick="goTask(this);" data="/mooc2/work/task?...">
          <p class="overHidden2 fl">title</p>
          <p class="status fl">未提交</p>
        </li>
    """
    page_html = page_html or ""
    items: list[dict[str, Any]] = []
    seen: set[str] = set()

    soup = BeautifulSoup(page_html, "html.parser")
    for node in soup.select("li"):
        onclick = node.get("onclick") or ""
        data = unquote(html_lib.unescape(node.get("data") or ""))
        if "goTask" not in onclick and not data:
            continue
        if not data:
            continue
        title_node = node.select_one("p.overHidden2, .overHidden2")
        status_node = node.select_one("p.status, .status")
        title = (
            normalize_space(title_node.get_text(" ", strip=True)) if title_node else ""
        )
        status = (
            normalize_space(status_node.get_text(" ", strip=True))
            if status_node
            else ""
        )
        url = _absolute_work_url(data)
        work_id = _work_id_from_url(url)
        if not work_id:
            # Some pages keep workId in a data attribute instead of the URL.
            work_id = node.get("workid") or node.get("data-workid") or ""
        if not title or not work_id or work_id in seen:
            continue
        seen.add(work_id)
        items.append(
            {
                "work_id": str(work_id),
                "title": title,
                "status": status,
                "detail_url": url,
                "index": len(items) + 1,
            }
        )

    if not items:
        # Regex fallback for the exact legacy list shape.
        pattern = re.compile(
            r'<li[^>]+onclick="goTask\(this\);"[^>]+data="([^"]+)"[\s\S]*?'
            r'<p class="overHidden2 fl">([^<]+)</p>[\s\S]*?'
            r'<p class="status fl">([^<]*)</p>',
            re.I,
        )
        for raw_url, title, status in pattern.findall(page_html):
            url = _absolute_work_url(html_lib.unescape(raw_url))
            work_id = _work_id_from_url(url)
            if not work_id or work_id in seen:
                continue
            seen.add(work_id)
            items.append(
                {
                    "work_id": work_id,
                    "title": normalize_space(html_lib.unescape(title)),
                    "status": normalize_space(html_lib.unescape(status)),
                    "detail_url": url,
                    "index": len(items) + 1,
                }
            )

    counter = soup.select_one(".work-progress-box")
    progress_match = (
        re.search(r"(\d+)\s*/\s*(\d+)", counter.get_text(" ", strip=True))
        if counter
        else re.search(r"<span>(\d+)\s*/\s*(\d+)</span>", page_html)
    )
    progress = (
        {"done": int(progress_match.group(1)), "total": int(progress_match.group(2))}
        if progress_match
        else None
    )
    # xlPaging uses pageNum for the page count, but its URL parameter
    # of the same name selects a single page.
    pager = re.search(r"\.paging\s*\(\s*\{([^}]*)", page_html)
    config = pager.group(1) if pager else ""
    current = re.search(r"""["']?\bnowPage["']?\s*:\s*["']?(\d+)""", config)
    pages = re.search(r"""["']?\bpageNum["']?\s*:\s*["']?(\d+)""", config)
    return {
        "progress": progress,
        "items": items,
        "page": int(current.group(1)) if current else None,
        "pages": max(1, int(pages.group(1))) if pages else 1,
    }


def _absolute_work_url(raw: str) -> str:
    raw = (raw or "").strip()
    if not raw:
        return ""
    if raw.startswith("//"):
        return "https:" + raw
    if raw.startswith("http"):
        return raw
    return urljoin("https://mooc1.chaoxing.com/", raw)


def _work_id_from_url(url: str) -> str:
    query = parse_qs(urlparse(url).query)
    for key in ("workId", "workid", "work_id"):
        if query.get(key):
            return str(query[key][0])
    match = re.search(r"(?:workId|workid)=(\d+)", url or "", re.I)
    return match.group(1) if match else ""


# ----------------------------------------------------------------------
# Work detail
# ----------------------------------------------------------------------
def parse_datetime_flexible(raw: str, now: datetime | None = None) -> datetime | None:
    """Parse a Chaoxing date, inferring the year when it is omitted.

    Detail pages often show only ``06-21 18:51``.  Pick the year (previous,
    current, next) that is closest to today so a December assignment due in
    January still sorts correctly.
    """
    raw = normalize_space(raw)
    if not raw:
        return None
    now = now or datetime.now(CN_TZ)
    cleaned = raw.replace("年", "-").replace("月", "-").replace("日", " ")
    cleaned = re.sub(r"\s+", " ", cleaned).strip()

    full_formats = (
        "%Y-%m-%d",
        "%Y-%m-%d %H:%M",
        "%Y/%m/%d %H:%M",
        "%Y.%m.%d %H:%M",
        "%Y-%m-%d %H:%M:%S",
        "%Y/%m/%d %H:%M:%S",
    )
    for fmt in full_formats:
        try:
            return datetime.strptime(cleaned, fmt).replace(tzinfo=CN_TZ)
        except ValueError:
            pass

    short_match = re.match(
        r"^(\d{1,2})[-/.](\d{1,2})(?:\s+(\d{1,2}):(\d{2}))?$", cleaned
    )
    if short_match:
        month, day = int(short_match.group(1)), int(short_match.group(2))
        hour = int(short_match.group(3) or 0)
        minute = int(short_match.group(4) or 0)
        best: datetime | None = None
        for year in (now.year - 1, now.year, now.year + 1):
            try:
                candidate = datetime(year, month, day, hour, minute, tzinfo=CN_TZ)
            except ValueError:
                continue
            if best is None or abs((candidate.date() - now.date()).days) < abs(
                (best.date() - now.date()).days
            ):
                best = candidate
        return best
    return None


def parse_work_detail(
    page_html: str,
    fallback_title: str = "",
    now: datetime | None = None,
) -> dict[str, Any]:
    text = strip_tags(page_html)
    now = now or datetime.now(CN_TZ)

    title = ""
    title_match = re.search(r"<title[^>]*>([\s\S]*?)</title>", page_html or "", re.I)
    if title_match:
        candidate = normalize_space(html_lib.unescape(title_match.group(1)))
        candidate = re.sub(r"\s*[-_|].*$", "", candidate).strip()
        if candidate and candidate not in ("作业详情", "学习通"):
            title = candidate

    soup = BeautifulSoup(page_html or "", "html.parser")
    for selector in (".work-title", ".task-title", "h1", "h2", ".title"):
        node = soup.select_one(selector)
        if node:
            candidate = normalize_space(node.get_text(" ", strip=True))
            if candidate and candidate not in ("作业详情", "学习通"):
                title = candidate
                break

    question_match = re.search(r"题量[:：]\s*(\d+)", text)
    if not title:
        before = text[: question_match.start()] if question_match else text
        marker = before.rfind("作业详情")
        if marker >= 0:
            title = normalize_space(before[marker + 4 :])
    if not title:
        title = normalize_space(fallback_title) or "未命名作业"

    full_score_match = re.search(r"满分[:：]\s*([\d.]+)", text)
    range_match = re.search(
        r"作答时间[:：]\s*"
        r"(\d{4}[-/.]\d{1,2}[-/.]\d{1,2}\s+\d{1,2}:\d{2}"
        r"|\d{1,2}[-/.]\d{1,2}\s+\d{1,2}:\d{2})"
        r"\s*至\s*"
        r"(\d{4}[-/.]\d{1,2}[-/.]\d{1,2}\s+\d{1,2}:\d{2}"
        r"|\d{1,2}[-/.]\d{1,2}\s+\d{1,2}:\d{2})",
        text,
    )
    deadline_match = re.search(
        r"(?:截止时间|结束时间)[:：]\s*"
        r"(\d{4}[-/.]\d{1,2}[-/.]\d{1,2}\s+\d{1,2}:\d{2}"
        r"|\d{1,2}[-/.]\d{1,2}\s+\d{1,2}:\d{2})",
        text,
    )

    start_raw = range_match.group(1) if range_match else ""
    due_raw = ""
    if range_match:
        due_raw = range_match.group(2)
    elif deadline_match:
        due_raw = deadline_match.group(1)

    start_dt = parse_datetime_flexible(start_raw, now)
    if not due_raw:
        extra = re.search(
            r"(?:截止时间|结束时间|截止日期|截止至)\s*[:：]?\s*(\d{4}[-/.年]\d{1,2}[-/.月]\d{1,2}日?(?:\s+\d{1,2}:\d{2})?)",
            text,
        )
        if extra:
            due_raw = extra.group(1)
    due_dt = parse_datetime_flexible(due_raw, now)
    if start_dt and due_dt and due_dt < start_dt and not re.search(r"\d{4}", due_raw):
        try:
            due_dt = due_dt.replace(year=due_dt.year + 1)
        except ValueError:
            pass

    status = ""
    for marker in (
        "未提交",
        "待提交",
        "已提交",
        "待批阅",
        "已批阅",
        "已完成",
        "已截止",
    ):
        if marker in text:
            status = marker
            break

    return {
        "title": title,
        "question_count": question_match.group(1) if question_match else "",
        "full_score": full_score_match.group(1) if full_score_match else "",
        "start_text": start_raw,
        "due_text": due_raw,
        "start_at": start_dt.isoformat(timespec="minutes") if start_dt else None,
        "due_at": due_dt.isoformat(timespec="minutes") if due_dt else None,
        "status": status,
        "score_text": _extract_score(text),
        "text": text[:12000],
    }


def _extract_score(text: str) -> str:
    match = re.search(r"(?:智能分析|得分|成绩|总评)[:：]?\s*(\d+(?:\.\d+)?)\s*分", text)
    return match.group(1) if match else ""


# ----------------------------------------------------------------------
# Requirement / attachment extraction
# ----------------------------------------------------------------------
def _clean_fragment(fragment: BeautifulSoup) -> None:
    for tag in fragment.select(
        "script, noscript, iframe, object, embed, base, link, meta"
    ):
        tag.decompose()
    # Form controls carry no readable requirement; remove them but keep the
    # surrounding form text.  Removing the whole <form> would also remove the
    # question body on Chaoxing's fanyaMarking pages.
    for tag in fragment.select("input, button, select, textarea"):
        tag.decompose()
    for tag in fragment.find_all(True):
        for attr in list(tag.attrs):
            if attr.lower().startswith("on"):
                del tag.attrs[attr]
        for attr in ("href", "src"):
            value = (tag.get(attr) or "").strip()
            if value.lower().startswith("javascript:"):
                del tag.attrs[attr]


def extract_requirement(page_html: str, base_url: str) -> dict[str, str]:
    """Extract the readable requirement body from a work detail page."""
    soup = BeautifulSoup(page_html or "", "html.parser")
    for tag in soup.select(
        "script, style, noscript, header, footer, nav, .header, .footer, "
        ".nav, .navbar, .sidebar, .menu, .toolbar, .topbar, .reportBox"
    ):
        tag.decompose()

    # Prefer the specific Chaoxing homework container over a broad body that
    # also contains navigation, dialogs, and editor chrome.
    main = None
    for selector in (
        ".fanyaMarking_left",
        ".fanyaMarking",
        ".work-content",
        ".task-content",
        ".detail-content",
        ".questionLi",
        ".ans-cc",
        ".richText",
        ".article",
        ".markdown-body",
        "#content",
        ".content",
    ):
        nodes = []
        for node in soup.select(selector):
            text = normalize_space(node.get_text(" ", strip=True))
            if len(text) >= 20:
                nodes.append((len(text), node))
        if nodes:
            nodes.sort(key=lambda row: row[0], reverse=True)
            main = nodes[0][1]
            break
    if main is None:
        main = soup.body or soup

    _clean_fragment(main)
    html_fragment = str(main)
    text = normalize_space(main.get_text("\n", strip=True))
    try:
        markdown = to_markdown(html_fragment, heading_style="ATX")
    except Exception:
        markdown = text
    markdown = re.sub(r"\n{3,}", "\n\n", markdown).strip()
    return {
        "html": html_fragment,
        "text": text[:200000],
        "markdown": markdown[:200000],
    }


def extract_links(page_html: str, base_url: str) -> dict[str, list[dict[str, str]]]:
    """Find likely assignment attachments and inline images."""
    soup = BeautifulSoup(page_html or "", "html.parser")
    attachments: list[dict[str, str]] = []
    images: list[dict[str, str]] = []
    seen_attachments: set[str] = set()
    seen_images: set[str] = set()

    for anchor in soup.find_all("a", href=True):
        href = html_lib.unescape(anchor.get("href") or "").strip()
        if not href or href.startswith(("#", "javascript:", "mailto:")):
            continue
        url = urljoin(base_url, href)
        lowered = url.lower()
        text = normalize_space(anchor.get_text(" ", strip=True))
        title = normalize_space(anchor.get("title") or "")
        if not _looks_like_attachment(url, text + " " + title, anchor):
            continue
        name = (
            html_lib.unescape(anchor.get("download") or "")
            or _filename_from_url(url)
            or text
            or "attachment"
        )
        if url in seen_attachments:
            continue
        seen_attachments.add(url)
        attachments.append(
            {
                "url": url,
                "name": slugify(name, 120),
                "text": text[:120],
                "kind": "link",
            }
        )

    # Chaoxing embeds teacher attachments in an iframe instead of an <a>:
    # <iframe class="attach-iframe" objectid="..." filename="材料.zip"
    #         filetype="zip" src="/ananas/common-modules/attachment/insertCloud.html">
    for iframe in soup.find_all("iframe"):
        object_id = normalize_space(
            iframe.get("objectid") or iframe.get("data-objectid") or ""
        )
        filename = normalize_space(iframe.get("filename") or "")
        if not object_id or not filename:
            continue
        url = urljoin(base_url, f"/ananas/status/{object_id}")
        if url in seen_attachments:
            continue
        seen_attachments.add(url)
        attachments.append(
            {
                "url": url,
                "name": slugify(filename, 140),
                "text": filename[:120],
                "kind": "ananas",
                "objectid": object_id,
            }
        )

    for image in soup.find_all("img", src=True):
        src = html_lib.unescape(image.get("src") or "").strip()
        if not src or src.startswith("data:"):
            continue
        url = urljoin(base_url, src)
        if url in seen_images:
            continue
        lowered = url.lower()
        filename = (_filename_from_url(url) or "").lower()
        chrome_tokens = (
            "logo",
            "icon",
            "avatar",
            "qrcode",
            "1x1",
            "popclose",
            "pop_close",
            "close",
            "spacer",
            "blank",
            "loading",
            "placeholder",
            "default",
            "arrow",
        )
        if any(token in lowered or token in filename for token in chrome_tokens):
            continue
        width = image.get("width")
        height = image.get("height")
        try:
            if (width and int(str(width).replace("px", "")) <= 4) or (
                height and int(str(height).replace("px", "")) <= 4
            ):
                continue
        except ValueError:
            pass
        seen_images.add(url)
        images.append(
            {
                "url": url,
                "name": slugify(
                    _filename_from_url(url) or f"image_{len(images) + 1}", 120
                ),
                "kind": "image",
            }
        )

    return {"attachments": attachments, "images": images}


def _looks_like_attachment(url: str, label: str, anchor: Any) -> bool:
    lowered = url.lower()
    label_lower = (label or "").lower()
    path = urlparse(lowered).path
    suffix = Path(path).suffix.lower()
    if suffix in ATTACHMENT_EXTS:
        return True
    if anchor.get("download") is not None:
        return True
    if any(
        token in lowered
        for token in (
            "download",
            "attach",
            "fujian",
            "objectid",
            "fileid",
            "resource",
            "pan-yz",
            "cldisk",
            "ananas",
        )
    ):
        return True
    return any(
        token in label_lower for token in ("附件", "下载", "点击下载", "文件", "资料")
    )


def _filename_from_url(url: str) -> str:
    query = parse_qs(urlparse(url).query)
    for key in ("filename", "fileName", "name", "attname"):
        if query.get(key):
            return unquote(query[key][0])
    path = unquote(urlparse(url).path)
    return Path(path).name


def filename_from_disposition(value: str) -> str:
    if not value:
        return ""
    match = re.search(r"filename\*=(?:UTF-8|utf-8)''([^;]+)", value)
    if not match:
        match = re.search(r'filename="?([^";]+)"?', value, re.I)
    if not match:
        return ""
    raw = unquote(match.group(1).strip().strip('"'))
    try:
        # Some CDNs send raw UTF-8 bytes decoded as latin-1.
        if any(ord(ch) > 127 for ch in raw):
            raw = raw.encode("latin-1").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        pass
    return slugify(raw, 140)


def build_requirement_html(title: str, body_html: str, base_url: str) -> str:
    safe_title = html_lib.escape(title or "作业要求")
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src 'self' data:; style-src 'unsafe-inline'; form-action 'none'">
<base href="{html_lib.escape(base_url, quote=True)}">
<title>{safe_title}</title>
<style>
  :root {{ color-scheme: light; }}
  body {{ margin: 0; padding: 28px 32px 60px; background: #f6f7f9;
         color: #202124; font: 15px/1.75 "Segoe UI", "Microsoft YaHei", sans-serif; }}
  article {{ max-width: 920px; margin: 0 auto; background: #fff;
            border: 1px solid #e6e8eb; border-radius: 14px; padding: 30px 36px;
            box-shadow: 0 8px 30px rgba(24, 39, 75, .06); }}
  img, video {{ max-width: 100%; height: auto; border-radius: 8px; }}
  table {{ border-collapse: collapse; max-width: 100%; }}
  td, th {{ border: 1px solid #dfe3e8; padding: 6px 10px; }}
  pre {{ white-space: pre-wrap; background: #f6f8fa; padding: 12px; border-radius: 8px; }}
  a {{ color: #1668dc; }}
  h1 {{ font-size: 24px; margin-top: 0; }}
</style>
</head>
<body><article>{body_html}</article></body>
</html>"""


def format_due_prefix(due_at: str | None) -> str:
    if not due_at:
        return "无截止"
    try:
        due = datetime.fromisoformat(due_at)
        return due.strftime("%Y-%m-%d_%H%M")
    except ValueError:
        return "无截止"


# ----------------------------------------------------------------------
# Browser-context HTTP client
# ----------------------------------------------------------------------
class ChaoxingClient:
    def __init__(self, context: BrowserContext, interval_ms: int = 2500):
        self.context = context
        self.interval_ms = max(0, interval_ms)
        self._fid: str | None = None
        self.last_courses_html = ""
        self.last_worklist_html = ""

    async def _sleep(self) -> None:
        if self.interval_ms:
            await asyncio.sleep(self.interval_ms / 1000)

    async def _get(
        self,
        url: str,
        params: dict[str, Any] | None = None,
        referer: str = URL_BASE,
        timeout: int = 60000,
    ):
        headers = {
            "User-Agent": USER_AGENT,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.7",
            "Referer": referer,
        }
        check_url(url)
        response = await self.context.request.get(
            url,
            params=params or {},
            headers=headers,
            timeout=timeout,
        )
        text = await response.text()
        final_url = response.url or url
        if "passport" in final_url or "login" in final_url.lower():
            raise NotAuthenticated("登录已失效，请重新登录学习通")
        if (
            "antispider" in final_url.lower()
            or "antispiderShowVerify" in text
            or "请输入图片中的验证码" in text
        ):
            raise AntiSpiderError(
                "学习通触发了操作异常/验证码风控，已停止继续请求。"
                "请在弹出的 Edge 窗口里打开学习通完成验证，缩小同步范围或稍后重试。"
            )
        await response.dispose()
        return response, text

    async def get_fid(self) -> str:
        if self._fid:
            return self._fid
        try:
            _, text = await self._get(URL_BASE, referer=URL_BASE, timeout=30000)
            match = re.search(r'"fid"\s*:\s*"?(\d+)"?', text) or re.search(
                r"var\s+fid\s*=\s*['\"]?(\d+)", text
            )
            self._fid = match.group(1) if match else "427"
        except (AntiSpiderError, NotAuthenticated):
            raise
        except Exception:
            self._fid = "427"
        return self._fid

    async def fetch_courses(self) -> list[dict[str, Any]]:
        fid = await self.get_fid()
        last_error = ""
        for course_type in (1, 0):
            response, text = await self._get(
                URL_COURSELIST,
                params={
                    "courseType": course_type,
                    "courseFid": fid,
                    "courseTeacherid": 0,
                    "courseOrderBy": 0,
                },
                referer=URL_BASE,
            )
            self.last_courses_html = text
            if response.status >= 400:
                last_error = f"课程列表 HTTP {response.status}"
                continue
            if "登录" in text and "passport" in text.lower():
                raise NotAuthenticated("登录已失效，请重新登录学习通")
            courses = parse_courses(text)
            if courses:
                return courses
        if last_error:
            raise ChaoxingError(last_error)
        return []

    async def fetch_course_page(self, course: dict[str, Any]) -> str:
        response, text = await self._get(
            URL_STUMIDDLE,
            params={
                "courseid": course["course_id"],
                "clazzid": course["class_id"],
                "cpi": course["cpi"],
                "ismooc2": 1,
                "v": 2,
            },
            referer=URL_BASE,
        )
        if response.status >= 400:
            raise ChaoxingError(f"课程页 HTTP {response.status}")
        if "没有此页面访问权限" in text:
            raise ChaoxingError("课程页无访问权限，可能登录失效或课程已关闭")
        return text

    async def fetch_work_items(
        self, course: dict[str, Any], course_html: str | None = None
    ) -> dict[str, Any]:
        course_html = course_html or await self.fetch_course_page(course)
        work_enc = hidden_value(course_html, "workEnc")
        openc = hidden_value(course_html, "openc")
        page_enc = hidden_value(course_html, "enc")
        if not work_enc:
            raise CourseWorkUnavailable(
                "课程页未生成作业入口（workEnc），该课程可能未开放作业或页面结构已变化"
            )

        response, text = await self._get(
            URL_WORKLIST,
            params={
                "courseId": course["course_id"],
                "classId": course["class_id"],
                "cpi": course["cpi"],
                "ut": "s",
                "openc": openc,
                "enc": work_enc,
                "t": int(datetime.now().timestamp() * 1000),
                "stuenc": page_enc,
                "isdisplaytable": 2,
            },
            referer=(
                "https://mooc1.chaoxing.com/visit/stucoursemiddle"
                f"?courseid={course['course_id']}&clazzid={course['class_id']}"
                f"&cpi={course['cpi']}"
            ),
        )
        self.last_worklist_html = text
        if response.status >= 400:
            raise ChaoxingError(f"作业列表 HTTP {response.status}")
        if "没有此页面访问权限" in text:
            raise ChaoxingError("作业列表签名校验失败（动态 enc），请稍后重试")
        parsed = parse_work_items(text)
        if not parsed["items"] and "作业" not in text:
            raise ChaoxingError("作业列表页面结构无法识别")
        if parsed["pages"] == 1:
            return parsed

        # Follow the student work list's own paging callback, including
        # the list-specific signature and filters returned on page one.
        params = {
            "courseId": course["course_id"],
            "classId": course["class_id"],
            "cpi": course["cpi"],
            "enc": hidden_value(text, "enc") or work_enc,
            "status": hidden_value(text, "status"),
            "topicId": hidden_value(text, "topicId"),
        }
        ref = response.url
        list_url = urljoin(URL_WORKLIST, "/mooc-ans/mooc2/work/list")
        seen = {item["work_id"] for item in parsed["items"]}
        for page in range(2, parsed["pages"] + 1):
            await self._sleep()
            response, body = await self._get(
                list_url, params=dict(params, pageNum=page), referer=ref
            )
            if response.status >= 400 or "没有此页面访问权限" in body:
                raise ChaoxingError(f"第 {page} 页无法访问，已保留旧归档")
            part = parse_work_items(body)
            if part["page"] not in (None, page) or not part["items"]:
                raise ChaoxingError(f"第 {page} 页未正确返回，已保留旧归档")
            previous = len(seen)
            for item in part["items"]:
                if item["work_id"] not in seen:
                    seen.add(item["work_id"])
                    item["index"] = len(seen)
                    parsed["items"].append(item)
            if len(seen) == previous:
                raise ChaoxingError(f"第 {page} 页内容重复，已保留旧归档")
            ref = response.url
            params["enc"] = hidden_value(body, "enc") or params["enc"]
        return parsed

    async def fetch_detail_html(self, detail_url: str) -> str:
        if not detail_url:
            raise ChaoxingError("该作业没有详情链接")
        response, text = await self._get(
            detail_url,
            referer="https://mooc1.chaoxing.com/mooc2/work/list",
        )
        if response.status >= 400:
            raise ChaoxingError(f"作业详情 HTTP {response.status}")
        await self._sleep()
        return text

    async def _resolve_download_url(self, url: str, referer: str) -> str:
        """Resolve Chaoxing's /ananas/status/<objectid> JSON to a file URL."""
        if "/ananas/status/" not in url:
            return url
        try:
            response = await self.context.request.get(
                url,
                headers={
                    "User-Agent": USER_AGENT,
                    "Referer": referer,
                    "Accept": "application/json,text/plain,*/*",
                },
                timeout=30000,
            )
            if response.status >= 400:
                return url
            data = await response.json()
            await response.dispose()
        except Exception:
            return url
        if not isinstance(data, dict):
            return url
        candidate = data.get("download") or data.get("url") or ""
        if not isinstance(candidate, str) or not candidate:
            return url
        if candidate.startswith("//"):
            return "https:" + candidate
        return urljoin("https://mooc1.chaoxing.com/", candidate)

    async def download(
        self,
        url: str,
        destination: Path,
        referer: str = URL_BASE,
        max_bytes: int = 200 * 1024 * 1024,
        suggested_name: str = "",
    ) -> dict[str, Any]:
        check_url(url)
        url = await self._resolve_download_url(url, referer)
        check_url(url)
        if "/ananas/status/" in url:
            raise ChaoxingError("没有可用下载链接")
        response = await self.context.request.get(
            url,
            headers={
                "User-Agent": USER_AGENT,
                "Referer": referer,
                "Accept": "*/*",
            },
            timeout=180000,
        )
        if response.status >= 400:
            raise ChaoxingError(f"附件下载 HTTP {response.status}")
        body = await response.body()
        await response.dispose()
        if (
            not body
            or "text/html" in response.headers.get("content-type", "")
            or "application/json" in response.headers.get("content-type", "")
        ):
            raise ChaoxingError("下载返回空内容或网页，请在平台核对权限")
        if len(body) > max_bytes:
            raise ChaoxingError(f"附件超过大小上限（{len(body) // 1024 // 1024} MB）")
        headers = response.headers or {}
        disposition = (
            headers.get("content-disposition")
            or headers.get("Content-Disposition")
            or ""
        )
        content_type = headers.get("content-type") or headers.get("Content-Type") or ""
        if "text/html" in content_type.lower() and len(body) < 200_000:
            # A login/permission page is not a real attachment.
            sample = body.decode("utf-8", errors="ignore")
            if "登录" in sample or "没有权限" in sample:
                raise ChaoxingError("附件需要登录或无权限")
        name = filename_from_disposition(disposition) or slugify(
            suggested_name or "attachment", 100
        )
        if len(name) > 90:
            name = Path(name).stem[:75] + Path(name).suffix[:14]
        if not Path(name).suffix:
            guessed = mimetypes.guess_extension(
                content_type.split(";")[0].strip() if content_type else ""
            )
            if guessed:
                name += guessed
        destination = destination / name
        suffix = 2
        while destination.exists():
            destination = destination.with_name(
                f"{Path(name).stem}_{suffix}{Path(name).suffix}"
            )
            suffix += 1
        destination.write_bytes(body)
        return {
            "name": destination.name,
            "path": str(destination),
            "size": len(body),
            "content_type": content_type,
            "url": url,
        }


def check_url(url):
    parsed = urlparse(url)
    host = parsed.hostname or ""
    if parsed.scheme not in ("http", "https") or not any(
        host == d or host.endswith("." + d)
        for d in (
            "chaoxing.com",
            "cldisk.com",
            "chaoxing.cn",
            "ananas.chaoxing.com",
            "chaoxing.com.cn",
            "chaoxingcdn.com",
            "chaoxing.cc",
        )
    ):
        raise ChaoxingError("非学习通来源，请在原网页手动查看")
