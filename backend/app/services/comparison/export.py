"""Render a saved comparison as a PDF, Word or Markdown report."""
from __future__ import annotations

from html import escape
import re

from app.services.conversion.documents import html_to_docx, html_to_pdf, markdown_to_html

MAX_EXPORT_DIFF_ROWS = 400
STATUS_LABELS = {
    "same": "Same", "changed": "Changed", "partial": "Missing in some", "only_left": "Only in first",
    "only_right": "Only in second",
}


def _percent(value: float | None) -> str:
    return "—" if value is None else f"{round(value * 100)}%"


def _names(body: dict) -> list[str]:
    return [item["filename"] for item in body.get("documents", [])]


def _clean_answer(answer: str) -> str:
    # Citation links only make sense in the app; keep the [n] markers as text.
    return re.sub(r"\]\(#[^)]*\)", "]", answer or "")


def to_html(body: dict) -> str:
    names = _names(body)
    analysis = body.get("analysis") or {}
    parts = [f"<h1>{escape(body.get('title') or 'Document comparison')}</h1>"]
    created = (body.get("created_at") or "")[:16].replace("T", " ")
    parts.append(f"<p><small>Compared {escape(created)} UTC · Mode: {'Versions of one document' if body.get('mode') == 'versions' else 'Different documents'}"
                 + (f" · Focus: {escape(body['focus'])}" if body.get("focus") else "") + "</small></p>")
    parts.append("<ol>" + "".join(f"<li>{escape(name)}</li>" for name in names) + "</ol>")

    scores = analysis.get("scores")
    if scores:
        parts.append("<h2>Similarity</h2><table><tr><th>Text match</th><th>Meaning similarity</th><th>Shared vocabulary</th></tr>"
                     f"<tr><td>{_percent(scores.get('text_match'))}</td><td>{_percent(scores.get('meaning'))}</td>"
                     f"<td>{_percent(scores.get('vocabulary'))}</td></tr></table>")
    pairs = analysis.get("pairs")
    if pairs:
        parts.append("<h2>Similarity between each pair</h2><table><tr><th>Documents</th><th>Text match</th><th>Meaning</th><th>Vocabulary</th></tr>")
        for pair in pairs:
            parts.append(f"<tr><td>{escape(names[pair['a']])} ↔ {escape(names[pair['b']])}</td>"
                         f"<td>{_percent(pair['scores']['text_match'])}</td><td>{_percent(pair['scores']['meaning'])}</td>"
                         f"<td>{_percent(pair['scores']['vocabulary'])}</td></tr>")
        parts.append("</table>")

    if body.get("answer"):
        parts.append("<h2>AI comparison</h2>" + markdown_to_html(_clean_answer(body["answer"])))
        sources = body.get("sources") or []
        if sources:
            parts.append("<h3>Sources</h3><ol>")
            for source in sources:
                page = f", page {source['page_number']}" if source.get("page_number") else ""
                excerpt = (source.get("excerpt") or "")[:400]
                parts.append(f"<li><b>{escape(source.get('filename') or '')}{page}</b>: {escape(excerpt)}</li>")
            parts.append("</ol>")

    facts = analysis.get("facts") or []
    if facts:
        parts.append("<h2>Key values</h2><table><tr><th>What</th>" + "".join(f"<th>{escape(name)}</th>" for name in names) + "<th>Status</th></tr>")
        for row in facts:
            cells = "".join(f"<td>{escape(cell['value']) if cell else '—'}</td>" for cell in row["values"])
            parts.append(f"<tr><td>{escape(row['label'])} <small>({escape(row['kind_label'].lower())})</small></td>{cells}"
                         f"<td>{STATUS_LABELS.get(row['status'], row['status'])}</td></tr>")
        parts.append("</table>")

    sections = (analysis.get("sections") or {}).get("items") or []
    if sections:
        parts.append(f"<h2>Sections</h2><table><tr><th>{escape(names[0])}</th><th>{escape(names[1])}</th><th>Status</th><th>Text match</th></tr>")
        for item in sections:
            status = STATUS_LABELS.get(item["status"], item["status"]) + (" (moved)" if item.get("moved") else "")
            left = escape(item["left"]["title"]) if item.get("left") else "—"
            right = escape(item["right"]["title"]) if item.get("right") else "—"
            parts.append(f"<tr><td>{left}</td><td>{right}</td><td>{status}</td><td>{_percent(item.get('text_match'))}</td></tr>")
        parts.append("</table>")

    diff = analysis.get("diff")
    if diff:
        stats = diff["stats"]
        parts.append(f"<h2>Exact changes</h2><p>{stats['changed']} changed, {stats['added']} added, {stats['removed']} removed, "
                     f"{stats['unchanged']} unchanged paragraphs.</p>")
        shown = 0
        for row in diff["rows"]:
            if row["kind"] in ("same", "skip"):
                continue
            shown += 1
            if shown > MAX_EXPORT_DIFF_ROWS:
                parts.append("<p><i>More changes are not included in this export.</i></p>")
                break
            if row["kind"] == "changed":
                inner = "".join(
                    escape(text) if op == "=" else f"<del>{escape(text)}</del>" if op == "-" else f"<ins>{escape(text)}</ins>"
                    for op, text in row["segments"]
                )
                parts.append(f"<p><b>Changed:</b> {inner}</p>")
            elif row["kind"] == "added":
                parts.append(f"<p><b>Added:</b> <ins>{escape(row['right']['text'])}</ins></p>")
            else:
                parts.append(f"<p><b>Removed:</b> <del>{escape(row['left']['text'])}</del></p>")
    return "".join(parts)


def to_markdown(body: dict) -> str:
    names = _names(body)
    analysis = body.get("analysis") or {}

    def cell(text: str) -> str:
        return " ".join(str(text).split()).replace("|", "\\|")

    lines = [f"# {body.get('title') or 'Document comparison'}", ""]
    lines += [f"{index}. {name}" for index, name in enumerate(names, start=1)] + [""]
    scores = analysis.get("scores")
    if scores:
        lines += ["## Similarity", "", "| Text match | Meaning similarity | Shared vocabulary |", "|---|---|---|",
                  f"| {_percent(scores.get('text_match'))} | {_percent(scores.get('meaning'))} | {_percent(scores.get('vocabulary'))} |", ""]
    if body.get("answer"):
        lines += ["## AI comparison", "", _clean_answer(body["answer"]).strip(), ""]
    facts = analysis.get("facts") or []
    if facts:
        lines += ["## Key values", "", "| What | " + " | ".join(cell(name) for name in names) + " | Status |",
                  "|---|" + "---|" * len(names) + "---|"]
        for row in facts:
            values = " | ".join(cell(item["value"]) if item else "—" for item in row["values"])
            lines.append(f"| {cell(row['label'])} | {values} | {STATUS_LABELS.get(row['status'], row['status'])} |")
        lines.append("")
    diff = analysis.get("diff")
    if diff:
        lines += ["## Exact changes", ""]
        for row in diff["rows"][:MAX_EXPORT_DIFF_ROWS]:
            if row["kind"] == "changed":
                text = "".join(t if op == "=" else f"~~{t}~~" if op == "-" else f"**{t}**" for op, t in row["segments"])
                lines.append(f"- Changed: {cell(text)}")
            elif row["kind"] == "added":
                lines.append(f"- Added: {cell(row['right']['text'])}")
            elif row["kind"] == "removed":
                lines.append(f"- Removed: ~~{cell(row['left']['text'])}~~")
    return "\n".join(lines).strip() + "\n"


EXPORT_CSS = "del{color:#b42318;text-decoration:line-through}ins{color:#067647;text-decoration:underline}table{font-size:9pt}"


def export(body: dict, fmt: str) -> tuple[bytes, str, str]:
    """(content, media type, file extension)."""
    if fmt == "md":
        return to_markdown(body).encode("utf-8"), "text/markdown; charset=utf-8", "md"
    markup = to_html(body)
    if fmt == "docx":
        return html_to_docx(markup), "application/vnd.openxmlformats-officedocument.wordprocessingml.document", "docx"
    return html_to_pdf(markup, extra_css=EXPORT_CSS), "application/pdf", "pdf"
