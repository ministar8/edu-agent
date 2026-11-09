/**
 * ESLint 配置（flat config，ESLint 9+）。
 *
 * 目标：静态前端没有构建链，但需要一道「跨文件变量是否定义」的自动检查。
 * 重点规则是 no-undef —— 拆分模块时最容易漏的就是跨文件引用。
 */
import js from "@eslint/js";
import globals from "globals";

export default [
  { ignores: ["node_modules/**"] },

  js.configs.recommended,

  {
    files: ["static/**/*.js"],
    languageOptions: {
      ecmaVersion: 2022,
      sourceType: "module",
      globals: { ...globals.browser },
    },
    rules: {
      // 未定义变量是硬错误：拆分/重命名时最容易踩
      "no-undef": "error",
      // 未使用变量只提示，且不追究 catch 参数（多数是刻意忽略）
      "no-unused-vars": ["warn", { args: "after-used", caughtErrors: "none" }],
      "no-console": "off",
    },
  },

  {
    // theme.js 在 <head> 里同步加载，是普通脚本而非模块
    files: ["static/theme.js"],
    languageOptions: { sourceType: "script" },
  },
];
