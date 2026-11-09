/**
 * SSE 读取与解析（无外部依赖）。
 *
 * 兼容：
 * - LF / CRLF / 单独 CR 换行；
 * - 单事件多行 data:；
 * - 注释行（: ping）与 event:/id:/retry: 字段；
 * - 流结束时没有尾随空行的最后一个事件；
 * - [DONE] 终止。
 *
 * 用法：
 *   await Stream.consume(response, {
 *     onEvent(evt) {},
 *     onParseError(err, raw) {},
 *   });
 */
/** 解析一个 SSE 事件块，返回 { event, data } 或 null。 */
function parseEvent(block) {
  const lines = block.split("\n");
  const data = [];
  let event = "";

  for (const line of lines) {
    if (!line || line.startsWith(":")) continue;
    const idx = line.indexOf(":");
    const field = idx === -1 ? line : line.slice(0, idx);
    let value = idx === -1 ? "" : line.slice(idx + 1);
    if (value.startsWith(" ")) value = value.slice(1);

    if (field === "data") data.push(value);
    else if (field === "event") event = value;
    // id / retry 字段当前不需要，忽略
  }

  if (!data.length) return null;
  return { event, data: data.join("\n") };
}

/**
 * 消费一个 SSE 响应。
 * @param {Response} response
 * @param {{ onEvent?: (evt: any) => void, onParseError?: (err: Error, raw: string) => void }} handlers
 */
async function consume(response, handlers = {}) {
  if (!response || !response.body) {
    throw new Error("响应没有可读的流");
  }
  const contentType = (response.headers.get("content-type") || "").toLowerCase();
  if (!contentType.includes("text/event-stream")) {
    throw new Error(`响应格式不是 SSE（${contentType || "无 Content-Type"}）`);
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let done = false;

  const handleBlock = (block) => {
    const evt = parseEvent(block);
    if (!evt) return false;
    if (evt.data === "[DONE]") return true;

    let payload;
    try {
      payload = JSON.parse(evt.data);
    } catch (err) {
      if (evt.event === "error") {
        payload = { type: "error", content: evt.data };
      } else {
        handlers.onParseError?.(err, evt.data);
        return false;
      }
    }
    handlers.onEvent?.(payload);
    return false;
  };

  try {
    while (!done) {
      const { done: streamDone, value } = await reader.read();
      if (streamDone) break;

      buffer += decoder.decode(value, { stream: true });
      buffer = buffer.replace(/\r\n/g, "\n").replace(/\r/g, "\n");

      let idx;
      while ((idx = buffer.indexOf("\n\n")) !== -1) {
        const block = buffer.slice(0, idx);
        buffer = buffer.slice(idx + 2);
        if (handleBlock(block)) {
          done = true;
          break;
        }
      }
    }

    if (!done) {
      buffer += decoder.decode();
      buffer = buffer.replace(/\r\n/g, "\n").replace(/\r/g, "\n");
      if (buffer.trim()) handleBlock(buffer);
    }
  } finally {
    if (done) {
      await reader.cancel().catch(() => {});
    }
    reader.releaseLock?.();
  }
}

export const Stream = { consume, parseEvent };
