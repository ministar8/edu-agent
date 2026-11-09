/**
 * 纯函数工具：不依赖 DOM、不发请求，因此可以在 Node 里直接单测。
 * 有 DOM 依赖的渲染逻辑不要放这里。
 */

/** 会话标题：首问截断，最长 24 字；空输入回落为「新对话」。 */
export function deriveTitle(text) {
  const t = String(text || "").replace(/\s+/g, " ").trim();
  return t ? (t.length > 24 ? `${t.slice(0, 24)}…` : t) : "新对话";
}

/** 把 "gateway:model-id" 拆两段；模型 id 里若还有冒号，保留在第二段。 */
export function splitModelRef(ref) {
  const text = String(ref || "");
  const i = text.indexOf(":");
  return i < 0
    ? { gateway: "", model: text }
    : { gateway: text.slice(0, i), model: text.slice(i + 1) };
}
