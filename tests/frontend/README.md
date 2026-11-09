# 前端安全边界面自测

覆盖两个无构建依赖的模块：

- `static/markdown.js`：HTML 转义、链接协议白名单；
- `static/stream.js`：CRLF、多行 `data:`、注释、末尾 flush、`[DONE]`、坏 JSON、非 SSE。

## 运行

直接双击 `selftest.html`，或从仓库根目录起一个静态服务器：

```powershell
python -m http.server 8123
```

打开 `http://127.0.0.1:8123/tests/frontend/selftest.html`。

页面全部 PASS 即通过；结果同时写入 `window.SELFTEST_RESULTS`，便于以后接浏览器自动化。
