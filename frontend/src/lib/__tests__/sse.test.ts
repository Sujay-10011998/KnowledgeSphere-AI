import { describe, expect, it } from "vitest";
import { createSseParser } from "@/lib/sse";

describe("createSseParser", () => {
  it("parses complete events with names and JSON data", () => {
    const parse = createSseParser();
    const events = parse('event: meta\ndata: {"session_id": 4}\n\nevent: token\ndata: {"text": "Hi"}\n\n');
    expect(events).toEqual([
      { event: "meta", data: '{"session_id": 4}' },
      { event: "token", data: '{"text": "Hi"}' },
    ]);
  });

  it("buffers events split across network chunks", () => {
    const parse = createSseParser();
    expect(parse("event: tok")).toEqual([]);
    expect(parse('en\ndata: {"text": "a')).toEqual([]);
    expect(parse('b"}\n')).toEqual([]);
    expect(parse("\n")).toEqual([{ event: "token", data: '{"text": "ab"}' }]);
  });

  it("handles CRLF endings, comments, multi-line data and the default event name", () => {
    const parse = createSseParser();
    const events = parse(": keep-alive\r\n\r\ndata: line one\r\ndata: line two\r\n\r\n");
    expect(events).toEqual([{ event: "message", data: "line one\nline two" }]);
  });

  it("returns a trailing event without a blank line when flushed", () => {
    const parse = createSseParser();
    expect(parse('event: done\ndata: {"ok": true}')).toEqual([]);
    expect(parse("", true)).toEqual([{ event: "done", data: '{"ok": true}' }]);
  });
});
