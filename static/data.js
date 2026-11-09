/**
 * 数据层：会话列表、会话历史、模型清单、后端状态。
 * 依赖 api 取数、ui 渲染，不直接操作事件。
 */
import { API, apiDelete, apiGet, apiPost, readApiErrorMessage, safeStorage } from "./api.js";
import { deriveTitle, splitModelRef } from "./utils.js";
import {
  appendMessage, scrollToBottom, showEmptyHint, showMessagesLoading,
  showMessagesError, showThreadsLoading, showThreadsError, closeSidebar, autoGrow,
} from "./ui.js";

const titleEl = document.getElementById("thread-title");
const messagesEl = document.getElementById("messages");
const inputEl = document.getElementById("chat-input");
const gatewaySelect = document.getElementById("gateway-select");
const modelSelect = document.getElementById("model-select");
const healthDot = document.getElementById("health-dot");
const healthText = document.getElementById("health-text");

let modelGroups = new Map(); // gateway -> [modelId]

const MODEL_KEY = "model";
/** 当前会话 ID 的持久化键。读写必须用同一个常量 —— 曾因读写键名不一致，
 *  刷新后总会新建会话，历史列表堆出一串同名条目。 */
const THREAD_KEY = "threadId";
const HEALTH_TEXT = {
  ok: "系统就绪",
  degraded: "部分降级",
  down: "后端离线",
};

/** 删除按钮图标（随 currentColor 变色，不引入图标库）。 */
const TRASH_ICON =
  '<svg viewBox="0 0 16 16" width="14" height="14" aria-hidden="true" fill="none" ' +
  'stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round">' +
  '<path d="M2.5 4h11M6 4V2.8h4V4M4.5 4l.6 8.2h5.8L11.5 4M6.6 6.8v3.2M9.4 6.8v3.2"/></svg>';

/** 「确认删除」的自动收回时间：够看清，又不至于一直悬着。 */
const DISARM_DELAY = 4000;

/** 跨模块共享的可变状态（threadId 与两个请求控制器）。 */
export const state = {
  threadId: safeStorage.get(THREAD_KEY) || "",
  historyController: null,
  threadsController: null,
  sending: false,
  healthTimer: null,
};

/** 会话标题：首问截断，最长 24 字。 */
function setThreadTitle(text) {
  const title = text || "新对话";
  titleEl.textContent = title;
  titleEl.title = title;
}

/** 生成会话 ID。非安全上下文（如内网 http）没有 crypto.randomUUID，需兜底。 */
function newId() {
  if (window.crypto && typeof window.crypto.randomUUID === "function") {
    return window.crypto.randomUUID();
  }
  return "t-" + Date.now().toString(36) + "-" + Math.random().toString(36).slice(2, 10);
}

async function loadUser() {
  let res;
  try {
    res = await apiGet(API.me);
  } catch {
    return { ok: false, error: "无法连接到服务，请确认后端已启动" };
  }

  if (res.status === 401) {
    safeStorage.remove("user");
    location.href = "/login.html";
    return { ok: false, redirect: true };
  }

  if (!res.ok) {
    return { ok: false, error: await readApiErrorMessage(res) };
  }

  let u;
  try {
    u = await res.json();
  } catch {
    return { ok: false, error: "用户信息解析失败" };
  }

  safeStorage.set("user", JSON.stringify(u)); // 仅用于首屏展示，不含凭证
  const name = u.display_name || u.username || "";
  document.getElementById("user-name").textContent = name;
  document.getElementById("user-avatar").textContent = name ? name.trim().charAt(0) : "·";
  return { ok: true };
}

/** 把 "gateway:model-id" 拆两段；模型 id 里若还有冒号，保留在第二段。 */
/** 当前选择拼回 "gateway:model-id"，请求体与持久化都用它。 */
function currentModelRef() {
  const gateway = gatewaySelect.value;
  const model = modelSelect.value;
  return gateway && model ? `${gateway}:${model}` : "";
}

/** 按厂商重建模型下拉；preferred 命中时才切换选中项。 */
function fillModelOptions(gateway, preferred) {
  const list = modelGroups.get(gateway) || [];
  modelSelect.innerHTML = "";
  for (const m of list) {
    const opt = document.createElement("option");
    opt.value = m;
    opt.textContent = m;
    opt.title = `${gateway}:${m}`;
    modelSelect.appendChild(opt);
  }
  if (preferred && list.includes(preferred)) modelSelect.value = preferred;
  syncModelTitle();
}

function persistModel() {
  const ref = currentModelRef();
  if (ref) safeStorage.set(MODEL_KEY, ref);
  else safeStorage.remove(MODEL_KEY);
  syncModelTitle();
}

/** 模型清单来自 /api/info（需登录）：按网关分组，先选厂商再选模型。 */
async function loadModelInfo() {
  let res;
  try {
    res = await apiGet(API.info);
  } catch (err) {
    console.debug("[model] 模型清单请求失败", err);
    return;
  }
  if (!res.ok) return;

  let data;
  try {
    data = await res.json();
  } catch (err) {
    console.debug("[model] 模型清单解析失败", err);
    return;
  }

  const models = Array.isArray(data.models) ? data.models : [];
  modelGroups = new Map();
  for (const ref of models) {
    const { gateway, model } = splitModelRef(ref);
    if (!gateway || !model) continue;
    if (!modelGroups.has(gateway)) modelGroups.set(gateway, []);
    modelGroups.get(gateway).push(model);
  }
  if (!modelGroups.size) return;

  gatewaySelect.innerHTML = "";
  for (const gateway of modelGroups.keys()) {
    const opt = document.createElement("option");
    opt.value = gateway;
    opt.textContent = gateway;
    gatewaySelect.appendChild(opt);
  }

  const saved = splitModelRef(safeStorage.get(MODEL_KEY) || "");
  const fallback = splitModelRef(data.default_model || "");
  const gateway = modelGroups.has(saved.gateway)
    ? saved.gateway
    : modelGroups.has(fallback.gateway)
      ? fallback.gateway
      : modelGroups.keys().next().value;

  gatewaySelect.value = gateway;
  fillModelOptions(gateway, saved.gateway === gateway ? saved.model : fallback.model);
}

/** 下拉宽度有限，用 title 让悬停能看到完整模型标识。 */
function syncModelTitle() {
  modelSelect.title = currentModelRef();
}

async function checkHealth() {
  let state = "down";
  try {
    const res = await apiGet(API.health);
    if (res.ok) {
      const data = await res.json().catch(() => ({}));
      state = data.status === "ok" ? "ok" : data.status === "degraded" ? "degraded" : "down";
    }
  } catch {
    state = "down";
  }
  healthDot.dataset.state = state;
  healthText.textContent = HEALTH_TEXT[state] || "未知";
}

function watchHealth(intervalMs = 30000) {
  checkHealth();
  if (state.healthTimer) clearInterval(state.healthTimer);
  state.healthTimer = setInterval(checkHealth, intervalMs);
}

// 页面隐藏/卸载时停掉轮询，避免后台空转；重复调用 watchHealth 也不会叠加定时器
window.addEventListener("pagehide", () => {
  if (state.healthTimer) {
    clearInterval(state.healthTimer);
    state.healthTimer = null;
  }
});

function groupLabel(iso) {
  if (!iso) return "更早";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "更早";
  const now = new Date();
  const startOfToday = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
  const day = 86400000;
  const t = d.getTime();
  if (t >= startOfToday) return "今天";
  if (t >= startOfToday - day) return "昨天";
  if (t >= startOfToday - 7 * day) return "7 天内";
  return "更早";
}

function markActiveThread() {
  document.querySelectorAll(".thread-item").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.threadId === state.threadId);
  });
}

function renderThreads(list) {
  const el = document.getElementById("thread-list");
  el.innerHTML = "";
  el.setAttribute("aria-busy", "false");
  if (!list.length) {
    const empty = document.createElement("li");
    empty.className = "thread-empty";
    empty.textContent = "暂无历史会话";
    el.appendChild(empty);
    return;
  }
  let lastGroup = null;
  for (const t of list) {
    const group = groupLabel(t.updated_at);
    if (group !== lastGroup) {
      const head = document.createElement("li");
      head.className = "thread-group";
      head.textContent = group;
      el.appendChild(head);
      lastGroup = group;
    }
    const title = t.title || "（新会话）";
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "thread-item";
    btn.dataset.threadId = t.thread_id;
    btn.textContent = title;
    btn.title = title;
    btn.addEventListener("click", () => switchThread(t.thread_id));

    // 删除按钮绝对定位在行右侧，默认透明、hover/聚焦才显形，避免列表视觉噪音
    const del = document.createElement("button");
    del.type = "button";
    del.className = "thread-del";
    del.dataset.threadId = t.thread_id;
    del.dataset.armed = "0";
    del.title = "删除会话";
    del.setAttribute("aria-label", `删除会话：${title}`);
    del.innerHTML = TRASH_ICON;

    const row = document.createElement("li");
    row.className = "thread-row";
    row.append(btn, del);
    el.appendChild(row);
  }
  markActiveThread();
  const active = list.find((t) => t.thread_id === state.threadId);
  if (active && !state.sending) setThreadTitle(active.title ? deriveTitle(active.title) : "新对话");
}

// ── 删除会话 ─────────────────────────────────────────────
// 两段式确认：第一次点击把垃圾桶变成「确认删除」，第二次才真的删。
// 不用原生 confirm()：它会阻塞主线程且样式与页面完全脱节。

let armedDel = null;
let armedTimer = 0;

function disarmDel(btn) {
  if (!btn) return;
  btn.dataset.armed = "0";
  btn.classList.remove("thread-del--armed");
  btn.innerHTML = TRASH_ICON;
  btn.title = "删除会话";
  btn.closest(".thread-row")?.classList.remove("thread-row--armed");
}

function disarmAllDel() {
  clearTimeout(armedTimer);
  disarmDel(armedDel);
  armedDel = null;
}

function armDel(btn) {
  disarmAllDel();
  btn.dataset.armed = "1";
  btn.classList.add("thread-del--armed");
  btn.textContent = "确认删除";
  btn.title = "再次点击确认删除";
  btn.closest(".thread-row")?.classList.add("thread-row--armed");
  armedDel = btn;
  armedTimer = setTimeout(disarmAllDel, DISARM_DELAY);
}

/** 删除后切到空白会话（不碰输入框，避免把正在输入的内容一起清掉）。 */
function resetToBlankThread() {
  state.threadId = newId();
  safeStorage.set(THREAD_KEY, state.threadId);
  setThreadTitle("新对话");
  showEmptyHint();
  markActiveThread();
}

async function deleteThread(id, btn) {
  btn.disabled = true;
  btn.textContent = "删除中…";
  try {
    const res = await apiDelete(API.thread(id));
    if (res.status === 401) {
      location.href = "/login.html";
      return;
    }
    // 404 视为已删除：DELETE 幂等，连点两次不该报错
    if (!res.ok && res.status !== 404) throw new Error(await readApiErrorMessage(res));
  } catch (e) {
    console.warn("删除会话失败", e);
    btn.disabled = false;
    btn.textContent = "删除失败";
    setTimeout(() => disarmDel(btn), 1600);
    return;
  }
  if (id === state.threadId) resetToBlankThread();
  await loadThreads({ silent: true });
}

/**
 * 删除按钮统一走 document 级委托：
 * - 按钮是动态渲染的，逐行绑定会重复挂监听；
 * - 「点空白处收回确认态」需要覆盖列表**之外**的点击，列表内的委托收不到。
 */
document.addEventListener("click", (e) => {
  const del = e.target.closest(".thread-del");
  if (!del) {
    disarmAllDel();
    return;
  }
  e.preventDefault();
  if (del.disabled) return;
  // 正在生成的会话不能删：流还在往这个 thread 写，删完会立刻被写回来
  if (state.sending && del.dataset.threadId === state.threadId) {
    disarmAllDel();
    return;
  }
  if (del.dataset.armed !== "1") {
    armDel(del);
    return;
  }
  const id = del.dataset.threadId;
  disarmAllDel();
  deleteThread(id, del);
});

async function loadThreads({ silent = false } = {}) {
  if (!silent) showThreadsLoading();

  state.threadsController?.abort();
  const controller = new AbortController();
  state.threadsController = controller;

  try {
    const res = await apiGet(`${API.threads}?limit=30`, { signal: controller.signal });
    if (!res.ok) throw new Error(await readApiErrorMessage(res));
    const data = await res.json();
    renderThreads(data.threads || []);
  } catch (e) {
    if (e.name === "AbortError") return;
    if (silent) {
      console.warn("会话列表刷新失败", e);
      return;
    }
    showThreadsError(`会话列表加载失败：${e.message || "网络错误"}`, () => loadThreads());
  } finally {
    if (state.threadsController === controller) {
      state.threadsController = null;
      document.getElementById("thread-list").setAttribute("aria-busy", "false");
    }
  }
}

async function loadHistory() {
  if (state.sending) return;
  showMessagesLoading();

  state.historyController?.abort();
  const controller = new AbortController();
  state.historyController = controller;

  let list = [];
  try {
    const res = await apiPost(
      API.history,
      { thread_id: state.threadId },
      { signal: controller.signal }
    );
    if (res.status === 401) {
      location.href = "/login.html";
      return;
    }
    if (!res.ok) throw new Error(await readApiErrorMessage(res));
    list = (await res.json()).messages || [];
  } catch (e) {
    if (e.name === "AbortError" || state.sending) return;
    showMessagesError(`历史记录加载失败：${e.message || "网络错误"}`, loadHistory);
    return;
  } finally {
    if (state.historyController === controller) {
      state.historyController = null;
      // 历史请求结束时如果聊天已开始，busy 归聊天流管理
      if (!state.sending) messagesEl.setAttribute("aria-busy", "false");
    }
  }

  // 请求期间用户可能已开始发送 —— 放弃渲染，避免把新消息冲掉
  if (state.sending) return;

  const visible = list.filter(
    (m) => m && (m.type === "human" || m.type === "ai" || m.type === "tool")
  );
  if (!visible.length) {
    setThreadTitle("新对话");
    showEmptyHint();
    return;
  }
  messagesEl.innerHTML = "";
  messagesEl.dataset.state = "list";
  messagesEl.setAttribute("aria-busy", "false");
  const firstHuman = visible.find((m) => m.type === "human");
  setThreadTitle(firstHuman ? deriveTitle(firstHuman.content) : "新对话");
  for (const m of visible) {
    if (m.type === "human") appendMessage("user", m.content);
    else if (m.type === "ai") appendMessage("ai", m.content, { markdown: true, actions: true });
    else appendMessage("tool", m.content);
  }
  scrollToBottom();
}

async function switchThread(id) {
  if (!id || state.sending) return;
  if (id === state.threadId) {
    closeSidebar();
    return;
  }
  state.threadId = id;
  safeStorage.set(THREAD_KEY, state.threadId);
  markActiveThread();
  closeSidebar();
  await loadHistory();
}

function newThread() {
  if (state.sending) return;
  resetToBlankThread();
  closeSidebar();
  inputEl.value = "";
  autoGrow();
  inputEl.focus();
}

state.threadId = state.threadId || newId();
safeStorage.set(THREAD_KEY, state.threadId);

gatewaySelect.addEventListener("change", () => {
  fillModelOptions(gatewaySelect.value, "");
  persistModel();
});
modelSelect.addEventListener("change", persistModel);

export {
  loadUser, loadModelInfo, watchHealth, loadThreads, loadHistory,
  switchThread, newThread, renderThreads, setThreadTitle, deriveTitle, currentModelRef,
};
