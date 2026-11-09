/**
 * 渲染层：消息行、引用、状态面板、输入框高度。
 * 只把数据变成 DOM，不发起请求、不改业务状态。
 */
import { Markdown } from "./markdown.js";

const messagesEl = document.getElementById("messages");
const EMPTY_HINT_HTML = messagesEl.innerHTML;

/** 空态卡片预置提问；批改走预填模板，不直接发送。 */
const STARTER_PROMPTS = {
  ask: "操作系统中进程与线程的区别是什么？",
  quiz: "请出一道计算机组成原理的选择题，给出选项、答案和解析。",
};
const inputEl = document.getElementById("chat-input");
const sendBtn = document.getElementById("send-btn");
const stopBtn = document.getElementById("stop-btn");
const sidebarEl = document.getElementById("sidebar");
const scrimEl = document.getElementById("scrim");
const menuBtn = document.getElementById("menu-btn");

// ── 移动端侧栏抽屉 ──
function closeSidebar() {
  sidebarEl.classList.remove("open");
  scrimEl.classList.remove("show");
  menuBtn.setAttribute("aria-expanded", "false");
  menuBtn.setAttribute("aria-label", "打开会话列表");
}

function openSidebar() {
  sidebarEl.classList.add("open");
  scrimEl.classList.add("show");
  menuBtn.setAttribute("aria-expanded", "true");
  menuBtn.setAttribute("aria-label", "关闭会话列表");
}

// 发送中把发送按钮切换成停止按钮
function setGenerating(active) {
  sendBtn.hidden = active;
  sendBtn.disabled = active;
  stopBtn.hidden = !active;
  stopBtn.disabled = !active;
}

function scrollToBottom() {
  messagesEl.scrollTop = messagesEl.scrollHeight;
}

/** 复制文本。优先用 Clipboard API，非安全上下文回退到临时 textarea。 */
async function copyText(text) {
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {
    /* 落到下面的兜底方案 */
  }
  try {
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.setAttribute("readonly", "");
    ta.style.position = "absolute";
    ta.style.left = "-9999px";
    document.body.appendChild(ta);
    ta.select();
    const ok = document.execCommand("copy");
    document.body.removeChild(ta);
    return ok;
  } catch {
    return false;
  }
}

/**
 * 操作行。
 * question 有值时才提供「重新生成」—— 历史记录里的回答没有关联的提问。
 */
function buildActions(rawText, question, onRegenerate) {
  const bar = document.createElement("div");
  bar.className = "msg-actions";

  const copy = document.createElement("button");
  copy.type = "button";
  copy.textContent = "复制";
  copy.addEventListener("click", async () => {
    const ok = await copyText(rawText);
    copy.textContent = ok ? "已复制" : "复制失败";
    setTimeout(() => { copy.textContent = "复制"; }, 1500);
  });
  bar.appendChild(copy);

  if (question) {
    const regen = document.createElement("button");
    regen.type = "button";
    regen.textContent = "重新生成";
    regen.addEventListener("click", () => onRegenerate?.(question));
    bar.appendChild(regen);
  }
  return bar;
}

/**
 * 引用溯源块：可折叠的来源列表（文件名 + 章节路径 + 分数 + 摘录）。
 *
 * 数据来自后端 `custom` 事件的 `kind === "retrieval_docs"`
 * （发端见 src/agents/tools.py 的 `_docs_sink`）。
 * 用原生 <details> 做折叠 —— 不写 JS 就有可访问的展开/收起。
 */
function buildCitations(docs) {
  const wrap = document.createElement("details");
  wrap.className = "citations";

  const summary = document.createElement("summary");
  summary.textContent = `引用来源（${docs.length}）`;
  wrap.appendChild(summary);

  const list = document.createElement("ol");
  list.className = "citation-list";

  for (const d of docs) {
    const li = document.createElement("li");

    // 主标题：学科 · 章节（后端已给中文；缺失时回退到文件名）
    const section = String(d.section_path || "").replace(/^\[|\]$/g, "");
    const label = [d.subject_label, section].filter(Boolean).join(" · ");

    const source = document.createElement("div");
    source.className = "citation-source";
    source.textContent = label || d.source || "未知来源";
    li.appendChild(source);

    // 原始文件路径降为次要信息，保留可追溯
    if (label && d.source) {
      const raw = document.createElement("div");
      raw.className = "citation-path";
      raw.textContent = d.source;
      li.appendChild(raw);
    }

    const meta = [];
    if (typeof d.score === "number") meta.push(`得分 ${d.score.toFixed(4)}`);
    if (typeof d.rerank_score === "number" && d.rerank_score > 0) {
      meta.push(`重排 ${d.rerank_score.toFixed(4)}`);
    }
    if (meta.length) {
      const m = document.createElement("div");
      m.className = "citation-meta";
      m.textContent = meta.join(" · ");
      li.appendChild(m);
    }

    if (d.excerpt) {
      const ex = document.createElement("div");
      ex.className = "citation-excerpt";
      ex.textContent = d.excerpt;
      li.appendChild(ex);
    }

    list.appendChild(li);
  }

  wrap.appendChild(list);
  return wrap;
}

/**
 * 创建一条消息行，返回 { row, bubble, body }。
 * opts.markdown 为真按 Markdown 渲染；opts.actions 为真在气泡下方挂操作行。
 * 工具消息不占头像位。
 */
function createRow(type, text, opts = {}) {
  const row = document.createElement("div");
  row.className = `msg-row ${type}`;

  const body = document.createElement("div");
  body.className = "msg-body";

  const bubble = document.createElement("div");
  bubble.className = `msg ${type}`;
  if (opts.markdown) bubble.innerHTML = Markdown.render(text);
  else bubble.textContent = text;
  body.appendChild(bubble);

  if (opts.actions && text) body.appendChild(buildActions(text, opts.question, opts.onRegenerate));

  if (type === "ai") {
    const avatar = document.createElement("div");
    avatar.className = "avatar ai";
    avatar.textContent = "AI";
    row.append(avatar, body);
  } else {
    row.appendChild(body);
  }

  return { row, bubble, body };
}

function appendMessage(type, text, opts = {}) {
  messagesEl.querySelectorAll(".empty-hint, .state-panel").forEach((el) => el.remove());
  messagesEl.dataset.state = "list";
  messagesEl.setAttribute("aria-busy", "false");
  const { row } = createRow(type, text, opts);
  messagesEl.appendChild(row);
  scrollToBottom();
  return row;
}

function showEmptyHint() {
  messagesEl.innerHTML = EMPTY_HINT_HTML;
  messagesEl.dataset.state = "empty";
  messagesEl.setAttribute("aria-busy", "false");
  bindStarters();
}

function showMessagesLoading() {
  messagesEl.innerHTML = "";
  messagesEl.dataset.state = "loading";
  messagesEl.setAttribute("aria-busy", "true");
  const panel = document.createElement("div");
  panel.className = "state-panel state-panel--loading";
  panel.setAttribute("aria-label", "正在加载对话");
  const line1 = document.createElement("span");
  line1.className = "skeleton skeleton--line";
  const line2 = document.createElement("span");
  line2.className = "skeleton skeleton--line skeleton--short";
  panel.append(line1, line2);
  messagesEl.appendChild(panel);
}

function showMessagesError(message, retry) {
  messagesEl.innerHTML = "";
  messagesEl.dataset.state = "error";
  messagesEl.setAttribute("aria-busy", "false");
  const panel = document.createElement("div");
  panel.className = "state-panel state-panel--error";
  const text = document.createElement("p");
  text.className = "state-panel__text";
  text.textContent = message;
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = "state-btn";
  btn.textContent = "重试";
  btn.addEventListener("click", retry);
  panel.append(text, btn);
  messagesEl.appendChild(panel);
}

function showThreadsLoading() {
  const el = document.getElementById("thread-list");
  el.innerHTML = "";
  el.setAttribute("aria-busy", "true");
  const li = document.createElement("li");
  li.className = "thread-loading";
  li.textContent = "加载中…";
  el.appendChild(li);
}

function showThreadsError(message, retry) {
  const el = document.getElementById("thread-list");
  el.innerHTML = "";
  el.setAttribute("aria-busy", "false");
  const li = document.createElement("li");
  li.className = "thread-error";
  const text = document.createElement("span");
  text.textContent = message;
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = "state-btn";
  btn.textContent = "重试";
  btn.addEventListener("click", retry);
  li.append(text, btn);
  el.appendChild(li);
}

/** 输入框随内容增高（高度上限见 CSS max-height）。 */
function autoGrow() {
  inputEl.style.height = "auto";
  inputEl.style.height = `${Math.min(inputEl.scrollHeight, 200)}px`;
}

let onStarterSend = null;
let startersBound = false;

/** 空态卡片点击：讲解/出题发起对话，批改预填模板。事件委托，只绑一次。 */
function bindStarters(onSend) {
  if (typeof onSend === "function") onStarterSend = onSend;
  if (startersBound) return;
  startersBound = true;
  messagesEl.addEventListener("click", (e) => {
    const card = e.target.closest(".starter");
    if (!card) return;
    const action = card.dataset.action;
    if (action === "grade") {
      inputEl.value = "请帮我批改下面这道题：\n\n题目：\n\n我的答案：\n";
      inputEl.focus();
      inputEl.setSelectionRange(inputEl.value.length, inputEl.value.length);
      autoGrow();
      return;
    }
    const prompt = STARTER_PROMPTS[action];
    if (prompt) onStarterSend?.(prompt);
  });
}

export {
  closeSidebar, openSidebar, setGenerating, scrollToBottom, copyText, buildActions,
  buildCitations, createRow, appendMessage, showEmptyHint, showMessagesLoading,
  showMessagesError, showThreadsLoading, showThreadsError, autoGrow, bindStarters,
};
