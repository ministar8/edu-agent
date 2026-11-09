/**
 * 前端 API 基址与错误文案 —— 路径只在这里维护。
 * 与后端 service 路由对齐；改后端路径时先改这里。
 */
export const API = {
  me: "/api/auth/me",
  login: "/api/auth/login",
  register: "/api/auth/register",
  logout: "/api/auth/logout",
  info: "/api/info",
  stream: "/api/stream",
  history: "/api/history",
  threads: "/api/threads",
  /** 单个会话：删除用，需拼 thread_id。 */
  thread: (id) => `/api/threads/${encodeURIComponent(id)}`,
  health: "/health",
};

/** 从 API 错误响应提取可展示文案（兼容 detail 字符串或 {code,message}）。 */
export async function readApiErrorMessage(res) {
  const data = await res.json().catch(() => ({}));
  const detail = data && data.detail;
  if (detail && typeof detail === "object" && detail.message) return detail.message;
  if (typeof detail === "string" && detail) return detail;
  return `请求失败 (${res.status})`;
}

/** JSON POST，凭证走同源 cookie；支持传入 signal 等 fetch 选项。 */
export async function apiPost(path, body, options = {}) {
  return fetch(path, {
    ...options,
    method: "POST",
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    body: JSON.stringify(body ?? {}),
  });
}

/** JSON GET，凭证走同源 cookie；支持传入 signal 等 fetch 选项。 */
export async function apiGet(path, options = {}) {
  return fetch(path, options);
}

/** DELETE，凭证走同源 cookie；204 无响应体，调用方只需看 res.ok。 */
export async function apiDelete(path, options = {}) {
  return fetch(path, { ...options, method: "DELETE" });
}

/**
 * localStorage 兜底：隐私模式、禁用存储或配额满时可能直接抛异常。
 * 读写失败只降级为“本次会话不持久化”，不阻断主流程。
 */
export const safeStorage = {
  get(key) {
    try {
      return localStorage.getItem(key);
    } catch {
      return null;
    }
  },
  set(key, value) {
    try {
      localStorage.setItem(key, value);
      return true;
    } catch {
      return false;
    }
  },
  remove(key) {
    try {
      localStorage.removeItem(key);
      return true;
    } catch {
      return false;
    }
  },
};
