from pathlib import Path

from app.document_processing.extractors.base import BaseExtractor

MAX_LINES = 200_000


def _local(tag) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else "node"


class XmlExtractor(BaseExtractor):
    """Element text with its tag path and attributes. Parsed with defusedxml (no XXE, no entity bombs)."""

    def extract(self, path: Path) -> str:
        try:
            from defusedxml import ElementTree
        except ImportError as exc:
            raise RuntimeError("defusedxml is required for XML extraction") from exc
        root = ElementTree.parse(str(path)).getroot()
        lines: list[str] = []

        def walk(element, trail: str) -> None:
            if len(lines) >= MAX_LINES:
                return
            name = f"{trail}/{_local(element.tag)}" if trail else _local(element.tag)
            attributes = ", ".join(f"{_local(key)}={value}" for key, value in element.attrib.items())
            text = (element.text or "").strip()
            if text or attributes:
                label = f"{name} [{attributes}]" if attributes else name
                lines.append(f"{label}: {text}" if text else label)
            for child in element:
                walk(child, name)
                tail = (child.tail or "").strip()
                if tail:
                    lines.append(f"{name}: {tail}")

        walk(root, "")
        return "\n".join(lines)
