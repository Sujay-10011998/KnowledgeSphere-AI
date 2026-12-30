import { describe, expect, it } from "vitest";
import {
  activeMentionQuery, createSequenceTracker, insertMention, isTypingTarget, mentionedIds, mentionToken,
  onboardingProgress, onboardingSteps, parseCommentBody, parseRecents, plainCommentText, pushRecent, rankPalette,
} from "@/lib/collaboration";

describe("mentions", () => {
  it("round-trips tokens through the parser", () => {
    const body = `Hi ${mentionToken({ id: 7, name: "Ada Lovelace" })}, see ${mentionToken({ id: 9, name: "Bob" })}!`;
    expect(parseCommentBody(body)).toEqual([
      { type: "text", text: "Hi " },
      { type: "mention", id: 7, name: "Ada Lovelace" },
      { type: "text", text: ", see " },
      { type: "mention", id: 9, name: "Bob" },
      { type: "text", text: "!" },
    ]);
    expect(mentionedIds(body + mentionToken({ id: 7, name: "Ada" }))).toEqual([7, 9]);
    expect(plainCommentText(body)).toBe("Hi @Ada Lovelace, see @Bob!");
    expect(mentionToken({ id: 3, name: "We[ir]d" })).toBe("@[We ir d](user:3)");
  });

  it("finds the @query being typed and replaces it", () => {
    expect(activeMentionQuery("hello @ad", 9)).toEqual({ query: "ad", start: 6 });
    expect(activeMentionQuery("@", 1)).toEqual({ query: "", start: 0 });
    expect(activeMentionQuery("mail me@ex", 10)).toBeNull();
    expect(activeMentionQuery("hello @ada lovelace", 19)).toBeNull();
    const inserted = insertMention("hello @ad and more", 6, 9, { id: 4, name: "Ada" });
    expect(inserted.text).toBe("hello @[Ada](user:4)  and more");
    expect(inserted.caret).toBe(21);
  });
});

describe("command palette", () => {
  const entries = [
    { id: "documents", label: "Documents", keywords: "files library" },
    { id: "upload", label: "Upload", keywords: "add files" },
    { id: "analytics", label: "Analytics", keywords: "organization usage" },
    { id: "chat", label: "AI Chat", keywords: "ask question" },
  ];

  it("ranks prefixes before word starts, substrings and subsequences", () => {
    expect(rankPalette(entries, "").map((item) => item.id)).toEqual(["documents", "upload", "analytics", "chat"]);
    expect(rankPalette(entries, "chat").map((item) => item.id)).toEqual(["chat"]);
    expect(rankPalette(entries, "files").map((item) => item.id)).toEqual(["documents", "upload"]);
    expect(rankPalette(entries, "org")[0].id).toBe("analytics");
    expect(rankPalette(entries, "dcs").map((item) => item.id)).toEqual(["documents"]);
    expect(rankPalette(entries, "zzz")).toEqual([]);
  });

  it("keeps recent items unique and safe", () => {
    const a = { id: "doc:1", label: "A.pdf", href: "/documents/1", kind: "document" as const };
    const b = { id: "chat:2", label: "Chat", href: "/chat?session=2", kind: "chat" as const };
    expect(pushRecent(pushRecent([a], b), a).map((item) => item.id)).toEqual(["doc:1", "chat:2"]);
    expect(parseRecents(JSON.stringify([a, { ...b, href: "//evil.example" }, 4, null]))).toEqual([a]);
    expect(parseRecents("not json")).toEqual([]);
  });
});

describe("shortcuts", () => {
  it("tracks g-sequences with a timeout", () => {
    const track = createSequenceTracker(1000);
    expect(track("g", 0)).toBeNull();
    expect(track("c", 500)).toBe("/chat");
    expect(track("c", 600)).toBeNull();
    expect(track("g", 1000)).toBeNull();
    expect(track("u", 2500)).toBeNull(); // expired
    expect(track("g", 3000)).toBeNull();
    expect(track("x", 3100)).toBeNull();
    expect(track("d", 3200)).toBeNull();
  });

  it("ignores keys typed into fields", () => {
    expect(isTypingTarget({ tagName: "INPUT", type: "text" })).toBe(true);
    expect(isTypingTarget({ tagName: "INPUT", type: "checkbox" })).toBe(false);
    expect(isTypingTarget({ tagName: "TEXTAREA" })).toBe(true);
    expect(isTypingTarget({ tagName: "DIV", isContentEditable: true })).toBe(true);
    expect(isTypingTarget({ tagName: "BUTTON" })).toBe(false);
    expect(isTypingTarget(null)).toBe(false);
  });
});

describe("onboarding", () => {
  it("derives steps from real counts", () => {
    const steps = onboardingSteps({ documents: 2, chats: 0, knowledgeBases: null, members: 1 }, true);
    expect(steps.map((step) => [step.id, step.done])).toEqual([["upload", true], ["ask", false], ["kb", null], ["invite", false]]);
    expect(onboardingProgress(steps)).toEqual({ done: 1, total: 4, complete: false });
    const member = onboardingSteps({ documents: 1, chats: 1, knowledgeBases: 1 }, false);
    expect(member).toHaveLength(3);
    expect(onboardingProgress(member).complete).toBe(true);
  });
});
