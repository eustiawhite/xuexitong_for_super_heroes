"use strict";
const $ = (id) => document.getElementById(id);
const esc = (v) =>
  String(v ?? "").replace(
    /[&<>"']/g,
    (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[
        c
      ],
  );
const picked = new Set();
let visibleRows = [];
const eligible = (a) => a.kind === "work" && a.state === "待拍板";
const chosen = () => visibleRows.filter((a) => picked.has(a.id));
const states = ["未提交", "待拍板", "已提交", "已截止"];
const tabs = {
  courses: "课程管理",
  items: "作业清单",
  resources: "课程资料",
  bin: "回收站",
};
const btn = (act, text, id = "", cls = "", disabled = false) =>
  '<button type="button" data-act="' +
  act +
  '" data-id="' +
  esc(id) +
  '" class="' +
  cls +
  '" ' +
  (disabled ? "disabled" : "") +
  ">" +
  esc(text) +
  "</button>";
const option = (id, text) =>
  '<option value="' + esc(id) + '">' + esc(text) + "</option>";
let data,
  tab = "courses",
  filter = "",
  statusSet = new Set(),
  desc = false,
  loginId,
  current,
  serial = 0,
  pending,
  toastTimer,
  seenJob = "",
  pollTimer;
let preview = new Map(),
  taskMode = "all";
const selected = () => data.courses.filter((c) => c.selected);
const course = (key) => data.courses.find((c) => c.course_key === key);
const date = (s) => (s ? s.slice(0, 16).replace("T", " ") : "无截止时间");
const pill = (a) =>
  '<span class="state s' + states.indexOf(a.state) + '">' + a.state + "</span>";
function toast(msg) {
  const node = $("toast");
  const active = ["answerEditor", "promptEditor", "confirm", "drawer"]
    .map($).find((d) => d.open);
  (active || document.body).append(node);
  node.textContent = msg;
  node.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => {
    node.hidden = true;
  }, 4800);
}
async function api(path, v) {
  const res = await fetch(
    "/api/" + path,
    v === undefined
      ? {}
      : {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            "X-Homework-Desk": "1",
          },
          body: JSON.stringify(v),
        },
  );
  const result = await res.json();
  if (!res.ok) throw Error(result.error || "操作失败");
  return result;
}
function welcomeActions() {
  const saved = data.saved;
  const login = $("oath"),
    enter = $("skip");
  document.querySelector(".login-hint").textContent = saved
    ? "已保存学习通会话，可以直接进入工作台。"
    : "在弹出的学习通官网完成登录，回来勾选课程即可同步。";
  login.textContent = saved ? "重新登录学习通" : "前往学习通登录　→";
  enter.textContent = saved ? "进入工作台　→" : "先进入工作台，稍后登录";
  login.className = saved ? "text alternate" : "primary";
  enter.className = saved ? "primary" : "text alternate";
  enter.type = saved ? "submit" : "button";
  if (saved) login.before(enter);
  else login.after(enter);
  $("logout").hidden = !saved;
}
function setup() {
  picked.clear();
  $("toast").hidden = true;
  $("desk").hidden = true;
  $("setup").hidden = false;
  welcomeActions();
  $("loginMsg").textContent = "";
  window.scrollTo(0, 0);
}
function desk() {
  $("setup").hidden = true;
  $("desk").hidden = false;
  render();
  window.scrollTo(0, 0);
}
async function load() {
  const ticket = ++serial;
  const fresh = await api("state");
  if (ticket !== serial) return;
  const previous = data;
  data = fresh;
  data.trash ??= [];
  $("legacy").hidden = Boolean(data.default_prompt);
  const j = data.job;
  if (!previous) setup();
  else if (!$("setup").hidden && previous.saved !== data.saved)
    welcomeActions();
  if (loginId && loginId === j.id && !j.busy) {
    $("loginMsg").textContent = j.message;
    loginId = null;
    if (j.success) {
      tab = "courses";
      desk();
    }
  }
  if (loginId || j.busy || j.success === false)
    $("loginMsg").textContent = j.message;
  $("oath").disabled = j.busy;
  if (!j.busy && j.id && j.id !== seenJob) {
    seenJob = j.id;
    preview.clear();
    if ($("desk").hidden === false) toast(j.message);
  }
  if (!$("desk").hidden) render();
  if (
    $("drawer").open &&
    current &&
    !data.items.some((a) => a.id === current)
  ) {
    $("confirm").close();
    $("drawer").close();
  }
  if ($("drawer").open && current && data.items.some((a) => a.id === current)) {
    const item = data.items.find((a) => a.id === current);
    if ($("detailState")) $("detailState").innerHTML = pill(item);
    if ($("detailFiles")) submissions(item);
  }
  clearTimeout(pollTimer);
  pollTimer = setTimeout(() => load().catch(retry), j.busy ? 1250 : 12000);
}
function retry() {
  toast("无法连接本机服务，请检查启动窗口");
  pollTimer = setTimeout(() => load().catch(retry), 5000);
}
function navigate(next, key = "") {
  $("toast").hidden = true;
  picked.clear();
  tab = next;
  filter = key;
  $("search").value = "";
  statusSet.clear();
  if (next === "items") statusSet.add("未提交");
  $("drawer").close();
  render();
  window.scrollTo(0, 0);
}
function isHomeworkTask(a) {
  if (!a.active_type || !data.homework_types)
    return ["分组任务", "作业"].includes(a.category);
  return data.homework_types.includes(String(a.active_type));
}
function renderTypes() {
  if (!data.task_types) {
    $("typeGroups").textContent = "请重启本程序以载入任务类型说明。";
    return;
  }
  const types = Object.entries(data.task_types);
  const group = (primary) =>
    types
      .filter(([code]) => data.homework_types.includes(code) === primary)
      .map(([code, name]) => esc(name) + "（" + esc(code) + "）")
      .join("、");
  $("typeGroups").innerHTML =
    "<b>仅作业类任务</b><p>" +
    group(true) +
    "</p><b>全部任务类型还包括</b><p>" +
    group(false) +
    "</p>";
}
let openTip;
function hideTip() {
  if (!openTip) return;
  openTip.hidden = true;
  openTip.previousElementSibling.setAttribute("aria-expanded", "false");
  openTip = null;
}
function showTip(trigger) {
  hideTip();
  const tip = $(trigger.getAttribute("aria-describedby"));
  openTip = tip;
  tip.hidden = false;
  trigger.setAttribute("aria-expanded", "true");
  const center = trigger.getBoundingClientRect().left + trigger.offsetWidth / 2;
  const margin = tip.offsetWidth / 2 + 10;
  const x = Math.max(margin, Math.min(center, document.documentElement.clientWidth - margin));
  tip.style.setProperty("--shift", x - center + "px");
  tip.classList.toggle("below", trigger.getBoundingClientRect().top < tip.offsetHeight + 16);
}
for (const box of document.querySelectorAll(".action-help")) {
  const trigger = box.querySelector("button");
  box.addEventListener("pointerenter", (event) => {
    if (event.pointerType === "mouse") showTip(trigger);
  });
  box.addEventListener("pointerleave", (event) => {
    if (event.pointerType === "mouse" && box.contains(openTip)) hideTip();
  });
  trigger.addEventListener("focus", () => {
    if (trigger.matches(":focus-visible")) showTip(trigger);
  });
  trigger.addEventListener("blur", () => {
    if (box.contains(openTip)) hideTip();
  });
  trigger.addEventListener("click", (event) => {
    if (event.pointerType === "touch" && box.contains(openTip)) hideTip();
    else showTip(trigger);
  });
}
window.addEventListener("resize", hideTip);
function showHelp(open) {
  $("taskInfo").hidden = !open;
  $("taskHint").setAttribute("aria-expanded", String(open));
}
$("taskHelp").addEventListener("pointerenter", (e) => {
  if (e.pointerType === "mouse") showHelp(true);
});
$("taskHelp").addEventListener("pointerleave", (e) => {
  if (e.pointerType === "mouse") showHelp(false);
});
$("taskHint").addEventListener("click", (e) =>
  showHelp(
    e.detail && matchMedia("(hover: hover)").matches
      ? true
      : $("taskInfo").hidden,
  ),
);
document.addEventListener("click", (e) => {
  if (!$("taskHelp").contains(e.target)) showHelp(false);
  if (!e.target.closest(".action-help")) hideTip();
});
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") {
    showHelp(false);
    hideTip();
  }
});
$("taskHint").addEventListener("blur", () => showHelp(false));
function render() {
  const j = data.job,
    n = selected().length,
    total = data.courses.length;
  const inBin = tab === "bin";
  const inFolder = tab === "resources" && filter;
  const choices = inBin
    ? [
        ...new Map(
          data.trash.map((x) => [
            x.course,
            { course_key: x.course, name: x.course_name },
          ]),
        ).values(),
      ]
    : selected();
  if (filter && !choices.some((c) => c.course_key === filter)) filter = "";
  $("binCount").textContent = data.trash.length ? " " + data.trash.length : "";
  $("courseHelp").hidden = tab !== "courses";
  $("batch").hidden = tab !== "items";
  $("binHelp").hidden = !inBin;
  $("taskHelp").hidden = tab !== "items";
  if (tab !== "items") showHelp(false);
  if (tab === "items") renderTypes();
  document
    .querySelectorAll("nav button")
    .forEach((b) => b.classList.toggle("on", b.dataset.act === tab));
  $("title").textContent = inFolder && filter ? course(filter).name : tabs[tab];
  $("caption").textContent =
    tab === "courses"
      ? "已选 " + n + " / " + total + " 门 · 取消勾选只隐藏记录，保留本地文件"
      : tab === "items"
        ? "来自 " + n + " 门课程 · 截止时间为北京时间"
        : inBin
          ? "共 " + data.trash.length + " 项 · 按移入时间从新到旧排列"
          : filter
            ? "课程资料 · 共 " +
              data.resources.filter((r) => r.course === filter).length +
              " 份 · 点击下载后才保存文件"
            : "已选 " + n + " 门课程 · 点击课程查看文件，资料按需下载";
  $("operations").innerHTML =
    (tab === "courses"
      ? btn(
          data.saved ? "refresh" : "config",
          data.saved ? "刷新课程" : "登录学习通",
          "",
          "",
          j.busy,
        )
      : btn("courses", "选择课程")) +
    btn("sync", "同步所选课程 · " + n, "", "primary", !n || j.busy);
  if (inBin) $("operations").innerHTML = btn("items", "返回作业清单");
  if (tab === "resources" && filter)
    $("operations").innerHTML =
      btn("resources", "← 返回课程资料") + btn("classwork", "本课作业", filter);
  $("notice").innerHTML = !j.message
    ? ""
    : (j.current ? j.current + "/" + j.total + "　" : "") +
      esc(j.message) +
      (j.busy && j.sync ? btn("stop", "停止同步") : "") +
      (j.results?.length
        ? "<details" +
          (j.busy ? "" : " open") +
          "><summary>查看逐份提交结果</summary>" +
          j.results.map(esc).join("<br>") +
          "</details>"
        : "") +
      (j.errors.length
        ? "<details><summary>" +
          j.errors.length +
          " 条同步提醒</summary>" +
          j.errors.map(esc).join("<br>") +
          "</details>"
        : "") +
      (j.success === false && !j.partial
        ? btn("config", "重新登录") + btn("verify", "打开验证页")
        : "");
  $("search").placeholder =
    tab === "courses"
      ? "搜索课程或教师"
      : tab === "items" || inBin
        ? "搜索作业或任务"
        : filter
          ? "搜索本课文件或目录"
          : "搜索课程、文件或目录";
  $("course").hidden = tab === "courses" || tab === "resources";
  $("course").innerHTML =
    option("", inBin ? "全部课程" : "全部已选课程") +
    choices.map((c) => option(c.course_key, c.name)).join("");
  $("course").value = filter;
  $("sort").hidden = tab === "resources" || inBin;
  $("sort").innerHTML =
    tab === "courses"
      ? option("0", "开课 · 新 → 旧") + option("1", "开课 · 旧 → 新")
      : option("0", "截止 · 近 → 远") + option("1", "截止 · 远 → 近");
  $("sort").value = Number(tab === "courses" ? data.prefs.old_first : desc);
  $("extras").innerHTML =
    tab === "courses"
      ? btn("all", "全选", "", "text", j.busy) +
        btn("none", "取消全选", "", "text", j.busy) +
        btn("items", "查看作业 →", "", "outline")
      : tab === "items"
        ? '<select id="taskMode" aria-label="任务范围" ' +
          (!data.prefs.show_tasks ? "disabled" : "") +
          '><option value="all">全部任务类型</option><option value="homework" ' +
          (taskMode === "homework" ? "selected" : "") +
          '>仅作业类任务</option></select><label class="option"><input type="checkbox" id="tasks" ' +
          (data.prefs.show_tasks ? "checked" : "") +
          ">显示任务</label>"
        : "";
  list();
}
function empty(title, info, action = "") {
  return (
    '<div class="empty"><h3>' +
    esc(title) +
    "</h3><p>" +
    esc(info) +
    "</p>" +
    action +
    "</div>"
  );
}
function list() {
  const q = $("search").value.trim().toLowerCase();
  const match = (...s) => s.join(" ").toLowerCase().includes(q);
  const container = $("list");
  $("filters").innerHTML = "";
  $("filters").hidden = true;
  if (tab === "bin") {
    const rows = data.trash.filter(
      (a) =>
        (!filter || filter === a.course) &&
        match(a.title, a.category, a.course_name),
    );
    container.innerHTML =
      rows
        .map(
          (a) =>
            '<div class="row discarded"><div><span class="tag ' +
            esc(a.kind) +
            '">' +
            esc(a.kind === "task" ? "任务 · " + a.category : "作业") +
            "</span><strong>" +
            esc(a.title) +
            "</strong>" +
            (!a.active
              ? '<div class="muted">平台列表中已无此项</div>'
              : !a.selected
                ? '<div class="muted">课程未勾选</div>'
                : "") +
            "</div><div>" +
            esc(a.course_name) +
            '</div><div class="muted">' +
            date(a.removed_at) +
            " 移入</div>" +
            btn("restore", "恢复", a.id, "outline") +
            "</div>",
        )
        .join("") ||
      (data.trash.length
        ? empty("没有匹配项", "可以更改搜索词或课程。")
        : empty(
            "回收站是空的",
            "在作业清单中点击「移入回收站」，即可收起不需要做的项目。",
          ));
    return;
  }
  if (!data.courses.length) {
    container.innerHTML = empty(
      "还没有课程",
      "登录后会自动读取课程列表。",
      btn("config", "登录学习通", "", "text"),
    );
    return;
  }
  if (tab === "courses") {
    const courses = data.courses.filter((c) => match(c.name, c.teacher));
    container.innerHTML =
      [false, true]
        .map((ended) => {
          const rows = courses.filter((c) => c.ended === ended);
          if (!rows.length) return "";
          return (
            '<h3 class="group">' +
            (ended ? "已结束" : "未结束") +
            "　" +
            rows.length +
            '</h3><div class="courses">' +
            rows
              .map(
                (c) =>
                  '<label class="card"><div class="line"><input type="checkbox" data-key="' +
                  esc(c.course_key) +
                  '" ' +
                  (c.selected ? "checked " : "") +
                  (data.job.busy ? "disabled" : "") +
                  "><strong>" +
                  esc(c.name) +
                  '</strong></div><div class="muted">' +
                  esc(c.teacher || "教师未标注") +
                  '</div><div class="footrow"><span>' +
                  esc(
                    c.start_date ? c.start_date + " 开课" : "未标注开课时间",
                  ) +
                  "</span>" +
                  btn(
                    c.selected ? "classwork" : "course",
                    c.selected ? "作业 ↗" : "原课 ↗",
                    c.course_key,
                    "text",
                  ) +
                  "</div></label>",
              )
              .join("") +
            "</div>"
          );
        })
        .join("") || empty("未找到课程", "换一个关键词试试。");
    return;
  }
  if (tab === "resources" && !filter) {
    const folders = new Map(selected().map((c) => [c.course_key, []]));
    for (const file of data.resources) folders.get(file.course)?.push(file);
    const cards = selected()
      .map((c) => {
        const files = folders.get(c.course_key);
        const hits = files.filter((f) => match(f.name, f.path)).length;
        if (!match(c.name, c.teacher) && !hits) return "";
        const count =
          c.synced || files.length ? files.length + " 份资料" : "待同步";
        const info = q && hits ? "匹配 " + hits + " 份资料" : count;
        return (
          '<button type="button" class="course-folder" data-act="browse" data-id="' +
          esc(c.course_key) +
          '">' +
          '<span class="folder-icon" aria-hidden="true"></span><span><strong>' +
          esc(c.name) +
          "</strong>" +
          '<span class="muted">' +
          esc(info) +
          (c.teacher ? " · " + esc(c.teacher) : "") +
          '</span></span><span aria-hidden="true">›</span></button>'
        );
      })
      .join("");
    container.innerHTML = cards
      ? '<div class="courses folders">' + cards + "</div>"
      : empty(
          q ? "未找到匹配的课程或资料" : "还没有选课",
          "请检查搜索词或勾选课程。",
          btn("courses", "课程管理", "", "text"),
        );
    return;
  }
  const relevant = (a) =>
    (!filter || a.course === filter) &&
    match(
      a.name,
      a.path,
      a.title,
      a.category,
      tab === "resources" ? "" : course(a.course)?.name,
    );
  let rows;
  if (tab === "items") {
    rows = data.items.filter(
      (a) =>
        relevant(a) &&
        (a.kind !== "task" ||
          (data.prefs.show_tasks && (taskMode === "all" || isHomeworkTask(a)))),
    );
    $("filters").hidden = false;
    $("filters").innerHTML =
      states
        .map(
          (s) =>
            '<label><input type="checkbox" data-state="' +
            s +
            '" ' +
            (statusSet.has(s) ? "checked" : "") +
            ">" +
            s +
            " <b>" +
            rows.filter((a) => a.state === s).length +
            "</b></label>",
        )
        .join("") +
      (statusSet.size ? btn("clear", "清空筛选", "", "text") : "");
    const beforeStatus = rows.length;
    rows = rows.filter((a) => !statusSet.size || statusSet.has(a.state));
    rows.sort((a, b) => {
      const priority = Number(b.state === "未提交") - Number(a.state === "未提交");
      if (priority) return priority;
      if (!a.due_at || !b.due_at) return Number(!a.due_at) - Number(!b.due_at);
      return (Date.parse(a.due_at) - Date.parse(b.due_at)) * (desc ? -1 : 1);
    });
    visibleRows = rows;
    const visibleIds = new Set(rows.map((a) => a.id));
    for (const id of picked) if (!visibleIds.has(id)) picked.delete(id);
    updateBatch();
    if (!rows.length && beforeStatus) {
      container.innerHTML = empty(
        statusSet.size === 1 && statusSet.has("未提交")
          ? "当前列表没有未提交的作业或任务"
          : "没有符合所选状态的作业或任务",
        "清空状态筛选即可查看其他项目。",
        btn("clear", "显示全部状态", "", "text"),
      );
      return;
    }
    container.innerHTML = rows
      .map(
        (a) =>
          '<div class="row work" data-act="detail" data-id="' +
          a.id +
          '" tabindex="0" role="group"><div><label class="pick"><input type="checkbox" data-pick="' +
          a.id +
          '" aria-label="勾选 ' +
          esc(a.title) +
          '" ' +
          (picked.has(a.id) ? "checked" : "") +
          '></label><span class="tag ' +
          a.kind +
          '">' +
          esc(a.kind === "task" ? "任务 · " + a.category : "作业") +
          "</span><strong>" +
          esc(a.title) +
          "</strong>" +
          (a.warning ? '<div class="over">' + esc(a.warning) + "</div>" : "") +
          '</div><div class="muted">' +
          esc(course(a.course).name) +
          "</div><div>" +
          date(a.due_at) +
          (a.late && a.state === "待拍板"
            ? '<div class="over">已超过截止</div>'
            : "") +
          "</div>" +
          pill(a) +
          '<div class="row-actions">' +
          btn("folder", "文件夹", a.id, "text") +
          btn("trash", "移入回收站", a.id, "discard", !data.task_types) +
          "</div>" +
          "</div>",
      )
      .join("");
  } else {
    rows = data.resources
      .filter(relevant)
      .sort(
        (a, b) =>
          a.path.localeCompare(b.path, "zh-CN", { numeric: true }) ||
          a.name.localeCompare(b.name, "zh-CN", { numeric: true }),
      );
    if (!rows.length) {
      container.innerHTML = empty(
        q ? "未匹配到文件" : "本课暂无资料",
        q ? "换个关键词试试。" : "同步课程后，这里会列出可见的资料。",
        btn("resources", "全部课程", "", "text"),
      );
      return;
    }
    container.innerHTML = rows
      .map(
        (r) =>
          '<div class="row material"><div><strong>' +
          esc(r.name) +
          '</strong><div class="muted">' +
          esc(r.path || "根目录") +
          "</div>" +
          '</div><div class="muted">' +
          esc(r.size) +
          "</div><div>" +
          btn(
            r.local ? "locate" : r.downloadable ? "download" : "resource",
            r.local ? "已下载 ↗" : r.downloadable ? "下载 ↓" : "平台查看 ↗",
            r.id,
            "outline",
            !r.local && data.job.busy,
          ) +
          "</div></div>",
      )
      .join("");
  }
  if (!rows.length)
    container.innerHTML = empty(
      "这里暂时是空的",
      "请检查筛选条件，或回到课程管理同步课程。",
      btn("courses", "查看课程", "", "text"),
    );
}
const onlyAttachments = (a) =>
  a.submission.length > 0 &&
  !a.submission.some((n) => n.toLowerCase() === "answer.txt");
const clearNotice =
  "仅交附件。若本程序上次保存的草稿还有正文，确认后将清除旧正文，保留已核实的附件。";
const editor = $("answerEditor");
const answerText = $("answerText");
const saveAnswer = editor.querySelector('[data-act="saveAnswer"]');
let editing;
const dirtyAnswer = () => editing && answerText.value !== editing.original;
function updateAnswer() {
  const text = answerText.value.replace(/[\u200b\ufeff]/g, "").trim();
  $("answerStatus").textContent = text
    ? Array.from(text).length + " 字符 · 将填入学习通作答框"
    : "无正文 · 只交附件时无需填写";
  saveAnswer.disabled = !dirtyAnswer() || editing.saving;
  editor.querySelector('[data-act="clearAnswer"]').disabled =
    !answerText.value || editing.saving;
}
async function editAnswer(id) {
  const result = await api("answer", { id });
  if (current !== id || !$("drawer").open || editor.open) return;
  const a = data.items.find((x) => x.id === id);
  $("answerWork").textContent = a.title;
  answerText.value = result.text;
  editing = { id, version: result.version, original: answerText.value };
  updateAnswer();
  editor.showModal();
  answerText.focus();
  answerText.setSelectionRange(0, 0);
}
function closeAnswer() {
  if (editing.saving) return;
  if (dirtyAnswer() && !window.confirm("放弃未保存的正文修改？")) return;
  editor.close();
}
editor.oncancel = (event) => {
  event.preventDefault();
  closeAnswer();
};
window.addEventListener("beforeunload", (event) => {
  if (!editor.open || !dirtyAnswer()) return;
  event.preventDefault();
  event.returnValue = true;
});
answerText.oninput = updateAnswer;
answerText.onkeydown = (event) => {
  if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "s") {
    event.preventDefault();
    saveAnswer.click();
  }
};
async function storeAnswer() {
  if (!dirtyAnswer() || editing.saving) return;
  const { id, version } = editing;
  editing.saving = answerText.readOnly = true;
  updateAnswer();
  try {
    const item = await api("save-answer", { id, version, text: answerText.value });
    editor.close();
    preview.delete(id);
    if ($("drawer").open && current === id) {
      Object.assign(data.items.find((a) => a.id === id), item);
      $("detailState").innerHTML = pill(item);
      submissions(item);
    }
    toast("已保存到本机，学习通上的作答未更改");
  } finally {
    editing.saving = answerText.readOnly = false;
    updateAnswer();
  }
  await load();
}
function submissions(a) {
  $("detailFiles").innerHTML =
    (a.submission
      .map(
        (n) => a.kind === "work" && n.toLowerCase() === "answer.txt"
          ? btn("editAnswer", n + "（正文）", a.id, "file text")
          : '<button class="file text" data-act="file" data-id="' +
          a.id +
          '" data-name="' +
          esc(n) +
          '">' +
          esc(n) +
          "</button>",
      )
      .join("") ||
      '<div class="muted">还没有文件。将最终版本放进 submission 文件夹。</div>') +
    '<p class="muted">' +
    (onlyAttachments(a) && a.kind === "work"
      ? clearNotice
      : "只交附件时，answer.txt 可以留空或不创建。空白正文会被忽略。") +
    '</p><div class="buttons">' +
    btn("submission", "打开 submission", a.id) +
    (a.kind === "work"
      ? btn("editAnswer", "编辑正文", a.id, "outline") +
        btn(
          "draft",
          "保存学习通草稿",
          a.id,
          "outline",
          !eligible(a) || data.job.busy || !data.default_prompt,
        ) +
        btn(
          "review",
          "核对并提交",
          a.id,
          "primary",
          a.state !== "待拍板" || data.job.busy,
        )
      : btn("original", "去平台处理任务", a.id, "primary")) +
    "</div>";
}
// Render the local archive without duplicating the drawer title or attachment list.
const markdown = window.markdownit({ html: false, breaks: true });
function requirementBody(a) {
  let body = a.requirement.replace(/^\uFEFF/, "").replace(/\r\n?/g, "\n").trim();
  const header = "# " + a.title + "\n\n" + course(a.course).name + " · " +
    a.category + " · 截止 " + (a.due_at || "未注明") + "\n\n";
  if (body.startsWith(header)) body = body.slice(header.length).trimStart();
  const footer = "## 附件\n\n" + a.files.map((n) => "- " + n).join("\n") +
    "\n\n课程资料见 ../../resources.json，下载命令见项目 README。";
  if (body.endsWith(footer)) body = body.slice(0, -footer.length).trimEnd();
  const heading = body.match(/^#{1,6}[ \t]+([^\n]+)(?:\n|$)/);
  if (heading && heading[1].trim() === a.title)
    body = body.slice(heading[0].length).trimStart();
  return body || "暂无文字要求，请查看老师的附件或学习通原页。";
}

function renderRequirement(a) {
  const template = document.createElement("template");
  template.innerHTML = markdown.render(requirementBody(a));
  const fragment = template.content;
  // Resolve only known archive files. Never fetch remote tracking images.
  for (const node of fragment.querySelectorAll("img, a")) {
    const image = node.tagName === "IMG";
    const dest = node.getAttribute(image ? "src" : "href") || "";
    let name;
    if (dest.startsWith("attachments/")) {
      try {
        name = decodeURIComponent(dest.slice("attachments/".length));
      } catch {
        // A malformed URL is shown as plain text.
      }
    }
    if (name && a.files.includes(name) &&
        (!image || /\.(png|jpe?g|gif|webp|bmp)$/i.test(name))) {
      node.setAttribute(image ? "src" : "href",
        "/api/attachment/" + a.id + "/" + encodeURIComponent(name));
      if (!image) node.download = name;
    } else if (!image && /^https?:\/\//i.test(dest)) {
      node.target = "_blank";
      node.rel = "noopener noreferrer";
    } else {
      node.replaceWith(image ? (node.alt || "图片") + "（请在原页查看）" : node.textContent);
    }
  }
  for (const table of fragment.querySelectorAll("table")) {
    const scroll = document.createElement("div");
    scroll.className = "table-scroll";
    table.replaceWith(scroll);
    scroll.append(table);
  }
  $("req").replaceChildren(fragment);
}

async function detail(id) {
  current = id;
  let a = data.items.find((x) => x.id === id);
  const drawer = $("drawer");
  document.body.append($("toast"));
  drawer.innerHTML =
    '<div class="line"><span class="eyebrow">' +
    esc(course(a.course).name) +
    "</span>" +
    btn("close", "关闭 ×") +
    "</div><h2>" +
    esc(a.title) +
    '</h2><div class="line"><span id="detailState">' +
    pill(a) +
    "</span><span>" +
    date(a.due_at) +
    (a.late ? " · 已超过截止" : "") +
    '</span></div><div class="buttons">' +
    btn("folder", "打开作业目录", id) +
    btn("related", "本课资料", a.course) +
    btn("original", "学习通原页 ↗", id) +
    btn("trash", "移入回收站", id, "discard", !data.task_types) +
    '</div><h3>作业要求</h3><article id="req">正在读取本地归档…</article><h3>老师的附件</h3><div>' +
    (a.files.map((n) => '<div class="file">' + esc(n) + "</div>").join("") ||
      "无本地附件") +
    '</div><h3>提交文件</h3><div id="detailFiles"></div><p class="muted" style="margin-top:20px">上次同步 ' +
    date(a.synced) +
    "</p>";
  submissions(a);
  drawer.showModal();
  drawer.scrollTop = 0;
  if (preview.has(id)) renderRequirement(preview.get(id));
  const latest = await api("item/" + id);
  if (current !== id) return;
  preview.set(id, latest);
  renderRequirement(latest);
  $("detailState").innerHTML = pill(latest);
  submissions(latest);
}
function updateBatch() {
  const count = picked.size;
  const ready = chosen().filter(eligible).length;
  $("pickAll").disabled = !visibleRows.length;
  $("pickAll").checked = count > 0 && count === visibleRows.length;
  $("pickAll").indeterminate = count > 0 && count < visibleRows.length;
  $("picked").textContent = "已选 " + count + " 项 · 可提交 " + ready + " 份";
  const disable = (act, value) => {
    document.querySelector('#batch [data-act="' + act + '"]').disabled = value;
  };
  disable("copy", !count);
  disable("editPrompt", !data.default_prompt);
  disable("withPrompt", !count || !data.default_prompt);
  disable("submitPicked", !ready || data.job.busy || !data.default_prompt);
}
function promptValue() {
  return data.prefs.prompt || data.default_prompt;
}
async function copySelection(includePrompt) {
  const rows = chosen();
  if (!rows.length) return;
  const titles = rows.map((a) => a.title).join("\n");
  const text = includePrompt
    ? promptValue() +
      "\n\n## 本次清单\n\n" +
      rows
        .map(
          (a, i) =>
            i +
            1 +
            ". " +
            a.title +
            "（" +
            course(a.course).name +
            " · " +
            (a.kind === "work" ? "普通作业" : "课堂任务") +
            " · " +
            a.state +
            "）" +
            "\n   作业目录 data/" +
            a.folder +
            "/" +
            "\n   成品目录 data/" +
            a.folder +
            "/submission/" +
            (a.kind === "work" && a.state !== "已提交"
              ? "\n   暂存命令 .\\draft.bat " + a.id
              : "\n   跳过上传和暂存"),
        )
        .join("\n\n")
    : titles;
  try {
    await navigator.clipboard.writeText(text);
  } catch {
    const field = document.createElement("textarea");
    field.value = text;
    field.style.position = "fixed";
    field.style.top = "0";
    document.body.append(field);
    field.select();
    try {
      if (!document.execCommand("copy"))
        throw Error("复制失败，请允许浏览器访问剪贴板");
    } finally {
      field.remove();
    }
  }
  toast(
    "已复制 " + rows.length + " 项" + (includePrompt ? "及提示词" : "名称"),
  );
}
async function review(id) {
  const selection = id ? data.items.filter((a) => a.id === id) : chosen();
  const ids = selection.filter(eligible).map((a) => a.id);
  if (!ids.length) return toast("请勾选待拍板的普通作业");
  const skipped = selection.length - ids.length;
  pending = await api("review", { ids });
  if (!pending.entries) throw Error("请重启程序后再提交");
  document.body.append($("toast"));
  $("confirm").innerHTML =
    "<h2>确认提交 " +
    ids.length +
    " 份作业</h2>" +
    (skipped
      ? '<p class="muted">已跳过 ' +
        skipped +
        " 项。仅提交待拍板的普通作业，课堂任务需在学习通处理。</p>"
      : "") +
    pending.entries
      .map(
        (a) =>
          '<section class="review-entry"><h3>' +
          esc(a.title) +
          '</h3><div class="muted">' +
          esc(a.course) +
          " · " +
          date(a.due_at) +
          (a.late
            ? ' <span class="over">已超过上次同步的截止时间</span>'
            : "") +
          "</div>" +
          (a.attachments_only
            ? '<p class="over">' + clearNotice + "</p>"
            : "") +
          a.files
            .map(
              (p) =>
                '<div class="file">' +
                esc(p.name) +
                " · " +
                p.size +
                " 字节" +
                (p.name.toLowerCase() === "answer.txt" ? "（正文）" : "") +
                "</div>",
            )
            .join("") +
          "</section>",
      )
      .join("") +
    '<label class="option"><input type="checkbox" id="agree">我已核对以上文件，确认上传并正式提交列出的全部作业</label><div class="buttons">' +
    btn("cancel", "取消") +
    btn("commit", "确认提交", "", "primary", true) +
    "</div>";
  $("confirm").showModal();
  $("confirm").scrollTop = 0;
}
async function act(el) {
  const { act, id, name } = el.dataset;
  if (tabs[act]) return navigate(act);
  if (act === "config") {
    setup();
    return;
  }
  if (act === "joke") {
    el.textContent = el.textContent.startsWith("我")
      ? "恶作剧完毕 ✓"
      : "我庄严宣誓我不干好事";
    return;
  }
  if (act === "browse") {
    const q = $("search").value.trim();
    const keep =
      q &&
      data.resources.some(
        (r) =>
          r.course === id &&
          (r.name + " " + r.path).toLowerCase().includes(q.toLowerCase()),
      );
    navigate("resources", id);
    if (keep) {
      $("search").value = q;
      list();
    }
    return;
  }
  if (act === "trash" || act === "restore") {
    const entry = (act === "trash" ? data.items : data.trash).find(
      (a) => a.id === id,
    );
    if (!entry) return;
    el.disabled = true;
    try {
      await api(act, { id });
      if ($("drawer").open && current === id) $("drawer").close();
      await load();
      if (act === "trash") {
        toast("已移入回收站，文件已保留。");
        $("toast").insertAdjacentHTML("beforeend", btn("restore", "撤销", id));
      } else {
        toast(
          !entry.active
            ? "已恢复标记，平台列表中已无此项。"
            : !entry.selected
              ? "已恢复。勾选对应课程后可查看。"
              : "已恢复，可在作业清单中查看。",
        );
      }
    } finally {
      el.disabled = false;
    }
    return;
  }
  if (act === "logout") {
    await api("logout", {});
    $("logout").hidden = true;
    await load();
    toast("正在清除本机登录会话");
    return;
  }
  if (act === "enter") {
    await load();
    desk();
    return;
  }
  if (act === "classwork" || act === "related")
    return navigate(act === "classwork" ? "items" : "resources", id);
  if (act === "clear") {
    statusSet.clear();
    return list();
  }
  if (act === "detail") return detail(id);
  if (act === "editAnswer") return editAnswer(id);
  if (act === "closeAnswer") return closeAnswer();
  if (act === "clearAnswer") {
    answerText.value = "";
    updateAnswer();
    answerText.focus();
    return;
  }
  if (act === "saveAnswer") return storeAnswer();
  if (act === "close") return $("drawer").close();
  if (act === "cancel") return $("confirm").close();
  if (act === "copy" || act === "withPrompt")
    return copySelection(act === "withPrompt");
  if (act === "editPrompt") {
    $("promptText").value = promptValue();
    $("promptEditor").showModal();
    return;
  }
  if (act === "resetPrompt")
    return ($("promptText").value = data.default_prompt);
  if (act === "closePrompt") return $("promptEditor").close();
  if (act === "savePrompt") {
    const prompt = $("promptText").value.trim();
    await api("prefs", { prompt });
    data.prefs.prompt = prompt === data.default_prompt ? "" : prompt;
    $("promptEditor").close();
    return toast("提示词已保存到本机");
  }
  if (act === "draft") {
    const a = data.items.find((x) => x.id === id);
    if (
      !eligible(a) ||
      !window.confirm(
        "保存《" +
          a.title +
          "》的学习通草稿？将上传以下内容，暂不正式提交。\n\n" +
          a.submission.join("\n") +
          (onlyAttachments(a) ? "\n\n" + clearNotice : ""),
      )
    )
      return;
    await api("draft", {
      id,
      files: a.submission,
      upload: true,
      clear_text: onlyAttachments(a),
    });
    $("drawer").close();
    return load();
  }
  if (act === "submitPicked") return review();
  if (act === "review") return review(id);
  if (act === "commit") {
    if (!$("agree").checked) return;
    el.disabled = true;
    const ids = pending.entries.map((a) => a.id);
    const clear_ids = pending.entries
      .filter((a) => a.attachments_only)
      .map((a) => a.id);
    await api("submit", {
      ids,
      token: pending.token,
      confirmed: true,
      clear_ids,
    });
    picked.clear();
    $("confirm").close();
    $("drawer").close();
  } else if (act === "all" || act === "none") {
    await api("selection", {
      ids: act === "all" ? data.courses.map((c) => c.course_key) : [],
    });
  } else if (["file", "folder", "root", "submission"].includes(act)) {
    return api("folder", {
      id,
      submission: act === "file" || act === "submission",
      file: name,
    });
  } else {
    await api(act, { id });
    if (act === "sync") navigate("items");
  }
  await load();
}
document.addEventListener("click", (e) => {
  if (e.target.closest(".pick")) return;
  const el = e.target.closest("[data-act]");
  if (!el) return;
  e.preventDefault();
  act(el).catch((e) => toast(e.message));
});
document.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && e.target.matches(".work"))
    act(e.target).catch((e) => toast(e.message));
});
$("search").oninput = list;
document.addEventListener("change", async (e) => {
  const el = e.target;
  try {
    if (el.id === "pickAll") {
      picked.clear();
      if (el.checked) visibleRows.forEach((a) => picked.add(a.id));
      return list();
    }
    if (el.dataset.pick) {
      if (el.checked) picked.add(el.dataset.pick);
      else picked.delete(el.dataset.pick);
      return updateBatch();
    }
    if (el.id === "agree")
      return (document.querySelector('[data-act="commit"]').disabled =
        !el.checked);
    if (el.id === "taskMode") {
      taskMode = el.value;
      return list();
    }
    if (el.id === "course") {
      filter = el.value;
      return list();
    }
    if (el.dataset.state) {
      el.checked
        ? statusSet.add(el.dataset.state)
        : statusSet.delete(el.dataset.state);
      return list();
    }
    if (el.id === "sort") {
      if (tab === "items") {
        desc = el.value === "1";
        return list();
      }
      await api("prefs", { old_first: el.value === "1" });
    } else if (el.id === "tasks")
      await api("prefs", { show_tasks: el.checked });
    else if (el.dataset.key) {
      course(el.dataset.key).selected = el.checked;
      await api("selection", { ids: selected().map((c) => c.course_key) });
    } else return;
    await load();
  } catch (e) {
    toast(e.message);
    await load();
  }
});
$("welcome").onsubmit = async (e) => {
  e.preventDefault();
  try {
    $("oath").disabled = true;
    loginId = (await api("login", {})).job;
    await load();
  } catch (e) {
    $("oath").disabled = false;
    $("loginMsg").textContent = e.message;
  }
};
for (const d of document.querySelectorAll("dialog"))
  d.addEventListener("click", (e) => {
    if (e.target === d && e.clientX < d.getBoundingClientRect().left) {
      if (d === editor) closeAnswer();
      else d.close();
    }
  });
load().catch(retry);
