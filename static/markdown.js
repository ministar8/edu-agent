/**
 * 极简 Markdown 渲染（无外部依赖）。
 *
 * 安全策略：
 * 1. 所有文本先 escapeHtml，再生成受控标签；
 * 2. 链接 URL 做协议白名单，只允许 http / https / mailto；
 * 3. 代码块、表格单元格同样先转义。
 *
 * 不追求完整 CommonMark，只覆盖模型回答常用的标题、列表、表格、
 * 引用、代码块和行内强调。
 */
  function escapeHtml(s) {
    return String(s)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  /**
   * 链接白名单。
   * 先去掉控制字符，防止 `java\nscript:` 之类绕过；有协议时只放行
   * http / https / mailto，其余（javascript、data、vbscript、file 等）
   * 一律拒绝。返回值仍是“已转义文本”，可直接进 href。
   */
  function safeUrl(raw) {
    const s = String(raw || "")
      // eslint-disable-next-line no-control-regex -- 刻意过滤控制字符，防协议绕过
      .replace(/[\u0000-\u001f\u007f]/g, "")
      .trim();
    if (!s) return null;

    const protocol = s.match(/^([a-z][a-z0-9+.-]*):/i);
    if (protocol && !/^(https?|mailto)$/i.test(protocol[1])) return null;
    return s;
  }

  // 行内元素：行内代码 → 加粗 → 链接（顺序重要，代码优先避免内部被继续解析）
  function renderInline(s) {
    return s
      .replace(/`([^`]+)`/g, "<code>$1</code>")
      .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
      .replace(/\[([^\]]+)\]\(([^)]+)\)/g, (match, text, rawUrl) => {
        const url = safeUrl(rawUrl);
        if (!url) return text;
        return `<a href="${url}" target="_blank" rel="noopener noreferrer">${text}</a>`;
      });
  }

  function splitTableRow(line) {
    return line
      .trim()
      .replace(/^\|/, "")
      .replace(/\|$/, "")
      .split("|")
      .map((s) => s.trim());
  }

  // 判断一行是否为块级元素起点（用于段落的行合并终止条件）
  function isBlockStart(line) {
    return (
      /^\s*```/.test(line) ||
      /^\s*#{1,6}\s+/.test(line) ||
      /^\s*>\s?/.test(line) ||
      /^\s*[-*]\s+/.test(line) ||
      /^\s*\d+[.)]\s+/.test(line) ||
      /^\s*\|.*\|\s*$/.test(line)
    );
  }

  function renderMarkdown(text) {
    const lines = String(text || "").split("\n");
    const out = [];
    let i = 0;

    while (i < lines.length) {
      const line = lines[i];

      // 代码块
      if (/^\s*```/.test(line)) {
        const code = [];
        i++;
        while (i < lines.length && !/^\s*```/.test(lines[i])) {
          code.push(lines[i]);
          i++;
        }
        i++; // 跳过结束围栏
        out.push(`<pre><code>${escapeHtml(code.join("\n"))}</code></pre>`);
        continue;
      }

      // 标题
      const heading = line.match(/^\s*(#{1,6})\s+(.*)$/);
      if (heading) {
        const level = heading[1].length;
        out.push(`<h${level}>${renderInline(escapeHtml(heading[2]))}</h${level}>`);
        i++;
        continue;
      }

      // 引用
      if (/^\s*>\s?/.test(line)) {
        const items = [];
        while (i < lines.length && /^\s*>\s?/.test(lines[i])) {
          items.push(lines[i].replace(/^\s*>\s?/, ""));
          i++;
        }
        out.push(`<blockquote>${renderInline(escapeHtml(items.join(" ")))}</blockquote>`);
        continue;
      }

      // 表格（当前行含 | 且下一行是分隔行）
      if (
        /^\s*\|.*\|\s*$/.test(line) &&
        i + 1 < lines.length &&
        /^\s*\|?[\s:|-]+\|?\s*$/.test(lines[i + 1]) &&
        lines[i + 1].includes("-")
      ) {
        const headers = splitTableRow(line);
        i += 2; // 跳过分隔行
        const rows = [];
        while (i < lines.length && lines[i].includes("|")) {
          rows.push(splitTableRow(lines[i]));
          i++;
        }
        const thead = `<tr>${headers.map((c) => `<th>${renderInline(escapeHtml(c))}</th>`).join("")}</tr>`;
        const tbody = rows
          .map((r) => `<tr>${r.map((c) => `<td>${renderInline(escapeHtml(c))}</td>`).join("")}</tr>`)
          .join("");
        out.push(`<table><thead>${thead}</thead><tbody>${tbody}</tbody></table>`);
        continue;
      }

      // 无序列表
      if (/^\s*[-*]\s+/.test(line)) {
        const items = [];
        while (i < lines.length && /^\s*[-*]\s+/.test(lines[i])) {
          items.push(lines[i].replace(/^\s*[-*]\s+/, ""));
          i++;
        }
        out.push(`<ul>${items.map((it) => `<li>${renderInline(escapeHtml(it))}</li>`).join("")}</ul>`);
        continue;
      }

      // 有序列表
      if (/^\s*\d+[.)]\s+/.test(line)) {
        const items = [];
        while (i < lines.length && /^\s*\d+[.)]\s+/.test(lines[i])) {
          items.push(lines[i].replace(/^\s*\d+[.)]\s+/, ""));
          i++;
        }
        out.push(`<ol>${items.map((it) => `<li>${renderInline(escapeHtml(it))}</li>`).join("")}</ol>`);
        continue;
      }

      // 空行
      if (line.trim() === "") {
        i++;
        continue;
      }

      // 普通段落：合并连续非空、非块级起始的行
      const para = [];
      while (i < lines.length && lines[i].trim() !== "" && !isBlockStart(lines[i])) {
        para.push(lines[i].trim());
        i++;
      }
      if (para.length) {
        out.push(`<p>${renderInline(escapeHtml(para.join(" ")))}</p>`);
      }
    }

    return out.join("");
  }

  export const Markdown = {
    render: renderMarkdown,
    escapeHtml,
    safeUrl,
  };
