from html.parser import HTMLParser
from pathlib import Path
import re

from app.document_processing.extractors.base import BaseExtractor

SKIP = {"script", "style", "noscript", "template", "svg", "head"}
BLOCK = {
    "p", "div", "section", "article", "header", "footer", "main", "aside", "nav", "li", "ul", "ol",
    "table", "tr", "br", "hr", "h1", "h2", "h3", "h4", "h5", "h6", "pre", "blockquote", "dt", "dd",
}
CHARSET = re.compile(rb"<meta[^>]+charset=[\"']?([A-Za-z0-9_-]+)", re.IGNORECASE)


class _TextParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.skip_depth = 0
        self.title = ""
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        if tag == "title":
            self._in_title = True
        elif tag in SKIP:
            self.skip_depth += 1
        if tag in BLOCK:
            self.parts.append("\n")
        if tag in {"td", "th"}:
            self.parts.append(" | ")
        if tag in {"h1", "h2", "h3"}:
            self.parts.append("#" * int(tag[1]) + " ")

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False
        elif tag in SKIP and self.skip_depth:
            self.skip_depth -= 1
        if tag in BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        elif not self.skip_depth:
            self.parts.append(data)


class HtmlExtractor(BaseExtractor):
    """Visible text of a web page, with headings, list items and table rows kept apart."""

    def extract(self, path: Path) -> str:
        raw = path.read_bytes()
        match = CHARSET.search(raw[:4096])
        encoding = match.group(1).decode("ascii", "ignore") if match else "utf-8"
        try:
            markup = raw.decode(encoding, errors="replace")
        except LookupError:
            markup = raw.decode("utf-8", errors="replace")
        parser = _TextParser()
        parser.feed(markup)
        parser.close()
        lines = [re.sub(r"[ \t ]+", " ", line).strip(" |") for line in "".join(parser.parts).splitlines()]
        body = "\n".join(line for line in lines if line)
        title = re.sub(r"\s+", " ", parser.title).strip()
        return f"# {title}\n{body}" if title and title not in body[:300] else body
