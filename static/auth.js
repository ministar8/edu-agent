import { API, apiGet, apiPost, readApiErrorMessage, safeStorage } from "./api.js";

let mode = "login";

// 凭证在 httpOnly cookie 中，JS 读不到，只能问服务端是否已登录
apiGet(API.me)
  .then((res) => {
    if (res.ok) location.href = "/index.html";
  })
  .catch(() => {
    // 后端未启动时保持在登录页，不打断输入
  });

const MODE_TEXT = {
  login: {
    title: "欢迎回来",
    sub: "登录后继续你的学习",
    btn: "登录",
    loading: "登录中…",
    passwordAutocomplete: "current-password",
  },
  register: {
    title: "创建账号",
    sub: "注册后即可开始学习",
    btn: "注册",
    loading: "注册中…",
    passwordAutocomplete: "new-password",
  },
};

const els = {
  form: document.getElementById("auth-form"),
  title: document.getElementById("auth-title"),
  sub: document.getElementById("auth-sub"),
  tabs: Array.from(document.querySelectorAll(".auth-tab")),
  submitBtn: document.getElementById("submit-btn"),
  submitLabel: document.getElementById("submit-label"),
  displayName: document.getElementById("display-name"),
  username: document.getElementById("username"),
  usernameError: document.getElementById("username-error"),
  password: document.getElementById("password"),
  passwordError: document.getElementById("password-error"),
  togglePw: document.getElementById("toggle-pw"),
  error: document.getElementById("error"),
};

/** 把字段级错误写到对应位置，并同步 aria-invalid 供读屏与样式使用。 */
function setFieldError(input, errorEl, message) {
  errorEl.textContent = message;
  if (message) input.setAttribute("aria-invalid", "true");
  else input.removeAttribute("aria-invalid");
  return !message;
}

function validateUsername(reportEmpty) {
  const value = els.username.value.trim();
  let message = "";
  if (!value) {
    if (reportEmpty) message = "请输入用户名";
  } else if (value.length < 3) {
    message = "用户名至少 3 位";
  } else if (value.length > 50) {
    message = "用户名最多 50 位";
  }
  return setFieldError(els.username, els.usernameError, message);
}

function validatePassword(reportEmpty) {
  const value = els.password.value;
  let message = "";
  if (!value) {
    if (reportEmpty) message = "请输入密码";
  } else if (value.length < 6) {
    message = "密码至少 6 位";
  }
  return setFieldError(els.password, els.passwordError, message);
}

function clearErrors() {
  els.error.textContent = "";
  setFieldError(els.username, els.usernameError, "");
  setFieldError(els.password, els.passwordError, "");
}

/** 密码显隐按钮的文案、aria-pressed、aria-label 与当前状态同步。 */
function syncPasswordToggle() {
  const visible = els.password.type === "text";
  els.togglePw.textContent = visible ? "隐藏" : "显示";
  els.togglePw.setAttribute("aria-pressed", String(visible));
  els.togglePw.setAttribute("aria-label", visible ? "隐藏密码" : "显示密码");
}

/** 切换登录/注册：文案、Tab 状态、昵称字段、autocomplete；保留用户名。 */
function applyMode(next) {
  mode = MODE_TEXT[next] ? next : "login";
  const text = MODE_TEXT[mode];
  els.title.textContent = text.title;
  els.sub.textContent = text.sub;
  els.submitLabel.textContent = text.btn;
  els.password.setAttribute("autocomplete", text.passwordAutocomplete);
  els.tabs.forEach((tab) => {
    const active = tab.dataset.mode === mode;
    tab.setAttribute("aria-selected", String(active));
    tab.tabIndex = active ? 0 : -1;
  });
  els.password.value = "";
  els.displayName.value = "";
  clearErrors();
  syncPasswordToggle();
}

els.tabs.forEach((tab, index) => {
  tab.addEventListener("click", () => applyMode(tab.dataset.mode));
  tab.addEventListener("keydown", (e) => {
    if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
    e.preventDefault();
    const step = e.key === "ArrowRight" ? 1 : els.tabs.length - 1;
    const target = els.tabs[(index + step) % els.tabs.length];
    applyMode(target.dataset.mode);
    target.focus();
  });
});

// 失焦即时校验：只碰过的字段才对空值报错，避免刚进页面 Tab 一圈就满屏红
els.username.addEventListener("input", () => {
  els.username.dataset.touched = "true";
  if (els.username.hasAttribute("aria-invalid")) validateUsername(false);
  els.error.textContent = "";
});
els.username.addEventListener("blur", () => {
  validateUsername(els.username.dataset.touched === "true");
});

els.password.addEventListener("input", () => {
  els.password.dataset.touched = "true";
  if (els.password.hasAttribute("aria-invalid")) validatePassword(false);
  els.error.textContent = "";
});
els.password.addEventListener("blur", () => {
  validatePassword(els.password.dataset.touched === "true");
});

els.togglePw.addEventListener("click", () => {
  els.password.type = els.password.type === "password" ? "text" : "password";
  syncPasswordToggle();
});

els.form.addEventListener("submit", async (e) => {
  e.preventDefault();
  const submitMode = mode;
  els.error.textContent = "";

  const userOk = validateUsername(true);
  const passwordOk = validatePassword(true);
  if (!userOk || !passwordOk) {
    (userOk ? els.password : els.username).focus();
    return;
  }

  els.submitBtn.disabled = true;
  els.submitBtn.classList.add("loading");
  els.submitLabel.textContent = MODE_TEXT[submitMode].loading;

  const body = {
    username: els.username.value.trim(),
    password: els.password.value,
  };
  if (submitMode === "register") {
    body.display_name = els.displayName.value.trim();
  }

  try {
    const path = submitMode === "register" ? API.register : API.login;
    const res = await apiPost(path, body);
    if (!res.ok) {
      // 失败时保留已输入内容，只提示错误
      els.error.textContent = await readApiErrorMessage(res);
      return;
    }
    const data = await res.json();
    // 凭证由服务端写入 httpOnly cookie；localStorage 只存展示用信息
    safeStorage.set("user", JSON.stringify(data.user));
    location.href = "/index.html";
  } catch {
    els.error.textContent = "网络错误，请检查后端服务是否启动";
  } finally {
    els.submitBtn.disabled = false;
    els.submitBtn.classList.remove("loading");
    els.submitLabel.textContent = MODE_TEXT[mode].btn;
  }
});

applyMode("login");

// 桌面端首屏聚焦用户名；触屏设备不主动拉起键盘
if (window.matchMedia("(pointer: fine)").matches) {
  els.username.focus({ preventScroll: true });
}
