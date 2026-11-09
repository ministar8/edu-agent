/**
 * 前端纯函数单测（零依赖，Node 内置 test runner）。
 *
 * 只覆盖「改坏了不容易发现」的逻辑：HTML 转义、URL 协议白名单、
 * 模型标识解析、标题截断。DOM 渲染类函数不在范围内（手工验证更快）。
 *
 * 运行：npm test  或  node --test tests/frontend/
 */
import test from "node:test";
import assert from "node:assert/strict";

import { deriveTitle, splitModelRef } from "../../static/utils.js";
import { Markdown } from "../../static/markdown.js";

test("escapeHtml：转义 & < >，防止注入", () => {
  assert.equal(Markdown.escapeHtml("<b>&</b>"), "&lt;b&gt;&amp;&lt;/b&gt;");
  assert.equal(Markdown.escapeHtml("plain"), "plain");
  // 转义后的文本再解析不会还原成标签
  assert.ok(!Markdown.escapeHtml("<script>").includes("<"));
});

test("safeUrl：只放行 http / https / mailto", () => {
  assert.equal(Markdown.safeUrl("javascript:alert(1)"), null);
  assert.equal(Markdown.safeUrl("JavaScript:alert(1)"), null);
  assert.equal(Markdown.safeUrl("data:text/html,<script>"), null);
  assert.equal(Markdown.safeUrl("vbscript:msgbox(1)"), null);
  assert.equal(Markdown.safeUrl("https://example.com/a?b=1"), "https://example.com/a?b=1");
  assert.equal(Markdown.safeUrl("mailto:a@b.com"), "mailto:a@b.com");
});

test("splitModelRef：拆出网关与模型，缺冒号时网关为空", () => {
  assert.deepEqual(splitModelRef("dashscope:qwen3.8-max"), {
    gateway: "dashscope",
    model: "qwen3.8-max",
  });
  assert.deepEqual(splitModelRef("fake:fake"), { gateway: "fake", model: "fake" });
  assert.deepEqual(splitModelRef("no-colon"), { gateway: "", model: "no-colon" });
  assert.deepEqual(splitModelRef(""), { gateway: "", model: "" });
  // 模型 id 里再出现冒号时，保留在第二段
  assert.deepEqual(splitModelRef("a:b:c"), { gateway: "a", model: "b:c" });
});

test("deriveTitle：空输入回落、超长截断、空白归一", () => {
  assert.equal(deriveTitle(""), "新对话");
  assert.equal(deriveTitle("   "), "新对话");
  assert.equal(deriveTitle(null), "新对话");
  assert.equal(deriveTitle("短标题"), "短标题");
  assert.equal(deriveTitle("  a   b  "), "a b");

  const exactly24 = "一".repeat(24);
  assert.equal(deriveTitle(exactly24), exactly24);

  const over24 = "一".repeat(30);
  const cut = deriveTitle(over24);
  assert.equal(cut.length, 25); // 24 字 + 省略号
  assert.ok(cut.endsWith("…"));
});
