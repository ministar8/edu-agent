/**
 * 入口：发送消息、事件绑定、启动。
 * 渲染在 ui.js，会话与模型数据在 data.js。
 */
import { API, apiPost, safeStorage } from "./api.js";
import { Markdown } from "./markdown.js";
import { Stream } from "./stream.js";
import {
  appendMessage, createRow, buildActions, buildCitations, scrollToBottom, setGenerating, autoGrow,
  openSidebar, closeSidebar, bindStarters, showMessagesError, showMessagesLoading,
  showThreadsError, showThreadsLoading,
} from "./ui.js";
import {
  state, loadUser, loadThreads, loadHistory, loadModelInfo, watchHealth,
  newThread, currentModelRef, deriveTitle, setThreadTitle,
} from "./data.js";

const messagesEl = document.getElementById("messages");
const inputEl = document.getElementById("chat-input");
const stopBtn = document.getElementById("stop-btn");
const scrimEl = document.getElementById("scrim");
const menuBtn = document.getElementById("menu-btn");

let streamController = null;

function abortActiveRequests() {
  streamController?.abort();
  state.historyController?.abort();
  state.threadsController?.abort();
}

menuBtn.addEventListener("click", openSidebar);
scrimEl.addEventListener("click", closeSidebar);

// 抽屉只在窄屏成立；拉宽后把展开态收回，避免 aria-expanded 长期为 true。
const desktopQuery = window.matchMedia("(min-width: 861px)");
desktopQuery.addEventListener?.("change", () => {
  if (desktopQuery.matches) {
    menuBtn.setAttribute("aria-expanded", "false");
    menuBtn.setAttribute("aria-label", "打开会话列表");
  }
});

window.addEventListener("beforeunload", abortActiveRequests);
window.addEventListener("pagehide", abortActiveRequests);

document.getElementById("logout").addEventListener("click", async () => {
  abortActiveRequests();
  await apiPost(API.logout).catch(() => {});
  safeStorage.remove("user");
  location.href = "/login.html";
});

stopBtn.addEventListener("click", () => {
  streamController?.abort();
});

async function sendMessage(message) {
  if (state.sending) return;
  state.sending = true;
  streamController?.abort();
  const controller = new AbortController();
  streamController = controller;

  setGenerating(true);

  const isFirst = !!messagesEl.querySelector(".empty-hint");
  appendMessage("user", message);
  if (isFirst) setThreadTitle(deriveTitle(message));

  const { row: aiRow, bubble, body } = createRow("ai", "");
  messagesEl.appendChild(aiRow);
  messagesEl.setAttribute("aria-busy", "true");
  scrollToBottom();

  // 检索阶段进度：后端在检索链每个阶段前通过 custom 事件下发 stage id
  // （发端见 rag/retriever.py 的 _emit_stage，注入见 agents/tools.py 的 _stage_sink）。
  // 拿不到信号时（旧后端 / 直接调用）退化成「正在检索知识库… Ns」，不会显示错阶段。
  const STAGE_LABELS = {
    classify: "分析问题类型",
    plan: "规划检索策略",
    decompose: "拆解子问题",
    recall: "召回候选文档",
    dedup: "去重与过滤",
    rerank: "重排精排",
    hyde: "生成假设文档",
    expand: "扩展上下文",
  };
  let stageLabel = "";
  // 引用溯源：后端在 custom 事件里下发本次检索到的来源文档
  // （发端见 src/agents/tools.py 的 _docs_sink）。回答渲染完成后折叠展示。
  const retrievalDocs = [];
  const seenDocKeys = new Set();
  const t0 = Date.now();
  const renderThinking = () => {
    const s = ((Date.now() - t0) / 1000).toFixed(1);
    const text = stageLabel ? `${stageLabel}… ${s}s` : `正在检索知识库… ${s}s`;
    bubble.innerHTML = `<span class="thinking"><i></i>${text}</span>`;
  };
  renderThinking();
  const timer = setInterval(renderThinking, 100);

  let streamStarted = false;
  let failed = false;
  let aborted = false;
  const stopThinking = () => {
    if (streamStarted) return;
    streamStarted = true;
    clearInterval(timer);
  };

  // expertRaw：专家整条回答（message 事件）；tokenRaw：supervisor 回复（token 流）。
  // 有专家回答时优先展示专家，supervisor 的收尾转述不再叠加，避免重复。
  let expertRaw = "";
  let tokenRaw = "";

  try {
    const payload = { message, thread_id: state.threadId };
    const chosenModel = currentModelRef();
    if (chosenModel) payload.model = chosenModel;

    const res = await apiPost(
      API.stream,
      payload,
      { signal: controller.signal }
    );
    if (!res.ok || !res.body) {
      stopThinking();
      failed = true;
      bubble.textContent = res.status === 401 ? "登录已失效，请重新登录" : `请求失败 (${res.status})`;
      return;
    }
    await Stream.consume(res, {
      onEvent(evt) {
        if (evt.type === "token") {
          tokenRaw += evt.content;
          stopThinking();
          bubble.textContent = expertRaw || tokenRaw;
        } else if (evt.type === "message" && evt.content) {
          const m = evt.content;
          if (m.type === "custom" && m.custom_data) {
            const cd = m.custom_data;
            if (cd.kind === "retrieval_docs") {
              // 引用来源：先收集，等回答渲染完再展示（避免打断流式输出）
              // 按 chunk_id 去重 —— 同一 chunk 可能被多路召回同时命中
              for (const d of cd.docs || []) {
                const key = d.chunk_id || d.evidence_id;
                if (key && seenDocKeys.has(key)) continue;
                if (key) seenDocKeys.add(key);
                retrievalDocs.push(d);
              }
            } else {
              // 阶段进度：只更新提示文字，**不 stopThinking**（还没到答案）
              const label = STAGE_LABELS[cd.stage];
              if (label) {
                stageLabel = label;
                renderThinking();
              }
            }
          } else if (m.type === "ai" && m.content) {
            expertRaw = m.content;
            stopThinking();
            bubble.textContent = expertRaw || tokenRaw;
          }
        } else if (evt.type === "error") {
          tokenRaw += `\n[错误] ${evt.content}`;
          stopThinking();
          bubble.textContent = expertRaw || tokenRaw;
        }
        scrollToBottom();
      },
      onParseError(err, raw) {
        console.warn("SSE 事件解析失败", err, raw);
      },
    });
  } catch (e) {
    stopThinking();
    if (e.name === "AbortError") {
      aborted = true;
      return;
    }
    failed = true;
    bubble.textContent = `网络错误：${e.message}`;
  } finally {
    if (streamController === controller) streamController = null;
    messagesEl.setAttribute("aria-busy", "false");
    clearInterval(timer);
    const finalText = expertRaw || tokenRaw;
    if (finalText) {
      bubble.innerHTML = Markdown.render(finalText);
      // 引用来源排在回答下方、操作行之上（先看到出处，再看到操作）
      if (retrievalDocs.length) body.appendChild(buildCitations(retrievalDocs));
      if (aborted) {
        const note = document.createElement("div");
        note.className = "msg-stopped";
        note.textContent = "已停止生成";
        body.appendChild(note);
      }
      body.appendChild(buildActions(finalText, message));
    } else if (aborted) {
      bubble.textContent = "已停止生成";
    } else if (!failed) {
      bubble.textContent = "（没有收到回复，请重试）";
    }
    state.sending = false;
    setGenerating(false);
    loadThreads({ silent: true }); // 会话标题 / 排序可能变化
    scrollToBottom();
  }
}

inputEl.addEventListener("input", autoGrow);

// IME：composition 期间不发送；部分浏览器在 compositionend 后仍给
// keydown Enter 带 keyCode 229，一并兜底。
let composing = false;
inputEl.addEventListener("compositionstart", () => {
  composing = true;
});
inputEl.addEventListener("compositionend", () => {
  composing = false;
});
inputEl.addEventListener("keydown", (e) => {
  if (e.key !== "Enter" || e.shiftKey || e.isComposing || composing || e.keyCode === 229) {
    return;
  }
  e.preventDefault();
  document.getElementById("chat-form").requestSubmit();
});

document.getElementById("chat-form").addEventListener("submit", (e) => {
  e.preventDefault();
  // 响应进行中按 Enter / 点发送不清空输入，避免把用户正在输入的内容丢掉
  if (state.sending) return;
  const v = inputEl.value.trim();
  if (!v) return;
  inputEl.value = "";
  autoGrow();
  sendMessage(v);
});

document.getElementById("new-thread").addEventListener("click", newThread);
bindStarters(sendMessage);

// ── 启动：先确认用户，再拉会话列表与当前会话历史 ──────────────
async function boot() {
  showMessagesLoading();
  showThreadsLoading();

  const user = await loadUser();
  if (!user.ok) {
    if (user.redirect) return;
    showMessagesError(user.error || "加载失败", boot);
    showThreadsError(user.error || "会话列表加载失败", boot);
    return;
  }

  await Promise.allSettled([loadThreads(), loadHistory(), loadModelInfo()]);
  watchHealth();
}

// 初始化输入框高度：rows="1" 的默认高度小于实际行高，不校正会多出一条滚动条
autoGrow();

boot();
