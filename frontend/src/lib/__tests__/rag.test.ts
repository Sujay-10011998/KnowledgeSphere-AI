import { describe, expect, it } from "vitest";
import { answerWithSources, groupSourcesByDocument, highlightParts, linkCitations, sentenceParts, sourceHref, sourcesFromCitations, type RagSource } from "@/lib/rag";

const source = (index: number, extra: Partial<RagSource> = {}): RagSource => ({
  index,
  document_id: 10 + index,
  filename: `doc-${index}.pdf`,
  page_number: index,
  chunk_index: index - 1,
  excerpt: "text",
  relevance: "high",
  cited: true,
  ...extra,
});

describe("linkCitations", () => {
  it("links known citation numbers and splits grouped citations", () => {
    const linked = linkCitations("Leave is 24 days [1, 2]. Unknown [7].", [source(1), source(2)]);
    expect(linked).toBe("Leave is 24 days [1](#cite-1)[2](#cite-2). Unknown [7].");
  });

  it("leaves code untouched and maps legacy document_id citations", () => {
    const linked = linkCitations("Run `arr[1]` see [document_id=12]", [source(2)]);
    expect(linked).toBe("Run `arr[1]` see [2](#cite-2)");
  });
});

describe("sourceHref", () => {
  it("opens the viewer at the page and passage", () => {
    expect(sourceHref(source(3))).toBe("/documents/13?page=3&chunk=2");
  });

  it("omits what is unknown, keeping chunk 0", () => {
    expect(sourceHref({ document_id: 5, page_number: null, chunk_index: 0 })).toBe("/documents/5?chunk=0");
    expect(sourceHref({ document_id: 5, page_number: null, chunk_index: null })).toBe("/documents/5");
  });
});

describe("answer helpers", () => {
  it("appends only cited sources to a copied answer", () => {
    const text = answerWithSources("Answer", [source(1), source(2, { cited: false, page_number: null })]);
    expect(text).toBe("Answer\n\nSources:\n[1] doc-1.pdf, page 1");
  });

  it("builds sources from legacy citations", () => {
    expect(sourcesFromCitations([{ document_id: 4, filename: "a.txt" }])[0]).toMatchObject({ index: 1, document_id: 4, page_number: null, cited: true });
  });

  it("highlights stemmed terms including inflections", () => {
    const parts = highlightParts("Run the commands now", ["command"]);
    expect(parts.filter((part) => part.match).map((part) => part.text)).toEqual(["commands"]);
  });
});

describe("groupSourcesByDocument", () => {
  const source = (index: number, document_id: number, filename: string, page: number): RagSource => ({
    index, document_id, filename, page_number: page, chunk_index: page - 1, excerpt: `p${page}`, relevance: "high", cited: true,
  });

  it("lists a document once, with its passages in citation order", () => {
    const groups = groupSourcesByDocument([source(1, 7, "policy.pdf", 1), source(2, 8, "other.pdf", 3), source(3, 7, "policy.pdf", 2)]);
    expect(groups.map((group) => [group.filename, group.sources.map((item) => item.index)])).toEqual([
      ["policy.pdf", [1, 3]],
      ["other.pdf", [2]],
    ]);
  });

  it("keeps different files without an id apart", () => {
    expect(groupSourcesByDocument([source(1, 0, "a.txt", 1), source(2, 0, "b.txt", 1)])).toHaveLength(2);
  });
});

describe("sentenceParts", () => {
  it("marks the sentence ignoring whitespace differences and case", () => {
    const parts = sentenceParts("Intro text. The fee is $5\nper month. Outro.", "the fee is $5 per month.");
    expect(parts).toEqual([
      { text: "Intro text. ", match: false },
      { text: "The fee is $5\nper month.", match: true },
      { text: " Outro.", match: false },
    ]);
  });
  it("returns the whole text when the sentence is missing", () => {
    expect(sentenceParts("abc", "zzz")).toEqual([{ text: "abc", match: false }]);
    expect(sentenceParts("abc", null)).toEqual([{ text: "abc", match: false }]);
  });
});

describe("sourceHref with a highlight", () => {
  it("passes the cited sentence as hl", () => {
    expect(sourceHref({ document_id: 5, page_number: 2, chunk_index: 1, highlight: "A b." })).toBe("/documents/5?page=2&chunk=1&hl=A+b.");
  });
});
