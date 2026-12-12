"""Pull exact values (dates, amounts, percentages, durations, contacts) out of
documents and line them up, so "Notice period: 30 days -> 60 days" is shown as
a fact rather than buried in prose."""
from __future__ import annotations

from dataclasses import dataclass
import re

from app.ai.retrieval.relevance import STOPWORDS, _stem
from app.services.comparison.blocks import Block

MAX_FACTS_PER_DOCUMENT = 200
MAX_ROWS = 300
LABEL_WORDS = 4
LABEL_MATCH = 0.5

_MONTHS = {
    name: number
    for number, names in enumerate((
        ("january", "jan"), ("february", "feb"), ("march", "mar"), ("april", "apr"), ("may",), ("june", "jun"),
        ("july", "jul"), ("august", "aug"), ("september", "sep", "sept"), ("october", "oct"),
        ("november", "nov"), ("december", "dec"),
    ), start=1)
    for name in names
}
_MONTH = r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
_NUMBER_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
    "eleven": 11, "twelve": 12, "fifteen": 15, "twenty": 20, "thirty": 30, "forty": 40, "forty-five": 45,
    "sixty": 60, "ninety": 90,
}
_NUMBER_WORD = "|".join(sorted((re.escape(word) for word in _NUMBER_WORDS), key=len, reverse=True))
_SCALE = r"(?:\s?(?:k|m|bn|thousand|million|billion|lakh|crore)\b)?"

# Order matters: earlier patterns claim their text first.
PATTERNS: list[tuple[str, re.Pattern]] = [
    ("email", re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b")),
    ("url", re.compile(r"\bhttps?://[^\s<>()\"']+[^\s<>()\"'.,;:]", re.IGNORECASE)),
    ("date", re.compile(
        rf"\b(?:\d{{4}}-\d{{1,2}}-\d{{1,2}}"
        rf"|\d{{1,2}}[/.]\d{{1,2}}[/.]\d{{2,4}}"
        rf"|\d{{1,2}}(?:st|nd|rd|th)?(?:\s+of)?\s+{_MONTH}\.?,?\s+\d{{4}}"
        rf"|{_MONTH}\.?\s+\d{{1,2}}(?:st|nd|rd|th)?,?\s+\d{{4}}"
        rf"|{_MONTH}\.?\s+\d{{4}})\b",
        re.IGNORECASE,
    )),
    ("money", re.compile(
        rf"(?:[$€£₹¥]\s?|\b(?:USD|EUR|GBP|INR|AUD|CAD|JPY|Rs\.?)\s?)\d[\d,]*(?:\.\d+)?{_SCALE}"
        rf"|\b\d[\d,]*(?:\.\d+)?{_SCALE}\s?(?:USD|EUR|GBP|INR|AUD|CAD|JPY|dollars|euros|pounds|rupees)\b",
        re.IGNORECASE,
    )),
    ("percent", re.compile(r"\b\d+(?:\.\d+)?\s?(?:%|percent\b|per\s?cent\b)", re.IGNORECASE)),
    ("duration", re.compile(
        rf"\b(?:\d+(?:\.\d+)?|{_NUMBER_WORD})(?:\s*\(\d+\))?[\s-](?:business\s+|working\s+|calendar\s+)?"
        r"(?:days?|weeks?|months?|years?|hours?|minutes?)\b",
        re.IGNORECASE,
    )),
]
_CURRENCIES = [
    (r"\$|\busd\b|\bdollars?\b", "usd"), (r"€|\beur\b|\beuros?\b", "eur"), (r"£|\bgbp\b|\bpounds?\b", "gbp"),
    (r"₹|\binr\b|\brs\b\.?|\brupees?\b", "inr"), (r"¥|\bjpy\b", "jpy"), (r"\baud\b", "aud"), (r"\bcad\b", "cad"),
]
_LABEL_TOKEN = re.compile(r"[A-Za-z][A-Za-z'-]*")
_SENTENCE = re.compile(r"(?<=[.!?;])\s+(?=[A-Z0-9\"'(])")

KIND_LABELS = {
    "date": "Date", "money": "Amount", "percent": "Percentage", "duration": "Duration", "email": "Email", "url": "Link",
}


@dataclass
class Fact:
    kind: str
    value: str
    normalized: str
    label: str
    label_terms: frozenset
    context: str
    location: str | None


def _normalize(kind: str, value: str) -> str:
    text = " ".join(value.lower().split())
    if kind == "date":
        return _normalize_date(text)
    if kind == "duration":
        match = re.match(rf"({_NUMBER_WORD}|\d+(?:\.\d+)?)", text)
        number = match.group(1) if match else ""
        number = str(_NUMBER_WORDS.get(number, number))
        unit = re.search(r"(day|week|month|year|hour|minute)", text)
        qualifier = re.search(r"(business|working|calendar)", text)
        return f"{number} {qualifier.group(1) + ' ' if qualifier else ''}{unit.group(1) if unit else ''}".strip()
    if kind in ("money", "percent"):
        number_match = re.search(r"\d[\d,]*(?:\.\d+)?", text)
        number = number_match.group(0).replace(",", "") if number_match else ""
        if "." in number:
            number = number.rstrip("0").rstrip(".")
        if kind == "percent":
            return f"{number}%"
        scale = re.search(r"\b(k|m|bn|thousand|million|billion|lakh|crore)\b", text)
        currency = next((code for pattern, code in _CURRENCIES if re.search(pattern, text)), "")
        return f"{currency} {number}{' ' + scale.group(1) if scale else ''}".strip()
    return text.rstrip("/")


def _normalize_date(text: str) -> str:
    match = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", text)
    if match:
        return f"{int(match.group(1)):04d}-{int(match.group(2)):02d}-{int(match.group(3)):02d}"
    words = re.findall(r"[a-z]+|\d+", text)
    month = next((_MONTHS[word] for word in words if word in _MONTHS), None)
    numbers = [int(word) for word in words if word.isdigit()]
    if month is not None:
        year = next((number for number in numbers if number >= 1000), None)
        day = next((number for number in numbers if number < 32), None)
        if year is not None:
            return f"{year:04d}-{month:02d}" + (f"-{day:02d}" if day else "")
    return text


def _label(before: str, after: str) -> str:
    def meaningful(tokens: list[str]) -> list[str]:
        return [token for token in tokens if token.lower() not in STOPWORDS and len(token) > 1]

    words = meaningful(_LABEL_TOKEN.findall(before))[-LABEL_WORDS:]
    if not words:
        words = meaningful(_LABEL_TOKEN.findall(after))[:LABEL_WORDS]
    return " ".join(words)


def extract_facts(blocks: list[Block]) -> list[Fact]:
    facts: list[Fact] = []
    seen: set[tuple[str, str, str]] = set()
    for block in blocks:
        for sentence in _SENTENCE.split(block.key):
            taken: list[tuple[int, int]] = []
            for kind, pattern in PATTERNS:
                for match in pattern.finditer(sentence):
                    start, end = match.span()
                    if any(start < other_end and end > other_start for other_start, other_end in taken):
                        continue
                    taken.append((start, end))
                    value = match.group(0).strip()
                    label = _label(sentence[:start], sentence[end:])
                    terms = frozenset(_stem(word.lower()) for word in label.split())
                    normalized = _normalize(kind, value)
                    key = (kind, normalized, " ".join(sorted(terms)))
                    if key in seen:
                        continue
                    seen.add(key)
                    facts.append(Fact(kind, value, normalized, label, terms, sentence[:300], block.location))
                    if len(facts) >= MAX_FACTS_PER_DOCUMENT:
                        return facts
    return facts


def _label_similarity(a: frozenset, b: frozenset) -> float:
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _cell(fact: Fact) -> dict:
    return {"value": fact.value, "context": fact.context, "location": fact.location}


def compare_facts(per_document: list[list[Fact]]) -> list[dict]:
    """One row per fact found in any document, with each document's value (or None).

    Facts are matched across documents by kind and by the words that label
    them ("notice period", "annual leave"), not by their value, so a changed
    value lines up with the old one.
    """
    rows: list[dict] = []
    row_facts: list[list[Fact | None]] = []
    count = len(per_document)
    for position, facts in enumerate(per_document):
        for fact in facts:
            best, best_score = None, LABEL_MATCH
            for index, members in enumerate(row_facts):
                if members[position] is not None or rows[index]["kind"] != fact.kind:
                    continue
                reference = next(member for member in members if member is not None)
                score = _label_similarity(fact.label_terms, reference.label_terms)
                if reference.normalized == fact.normalized:
                    score += 0.3
                if score > best_score or (score == best_score and best is None and score > LABEL_MATCH):
                    best, best_score = index, score
            if best is None:
                members = [None] * count
                members[position] = fact
                row_facts.append(members)
                rows.append({"kind": fact.kind, "label": fact.label})
            else:
                row_facts[best][position] = fact
    result = []
    for row, members in zip(rows, row_facts):
        present = [member for member in members if member is not None]
        if len(present) < count:
            status = "partial"
        elif len({member.normalized for member in present}) == 1:
            status = "same"
        else:
            status = "changed"
        if count > 1 and len(present) == 1 and not row["label"]:
            # An unlabelled value found in only one document says little.
            continue
        result.append({
            "kind": row["kind"],
            "kind_label": KIND_LABELS[row["kind"]],
            "label": row["label"] or KIND_LABELS[row["kind"]],
            "status": status,
            "values": [_cell(member) if member is not None else None for member in members],
        })
    order = {"changed": 0, "partial": 1, "same": 2}
    result.sort(key=lambda row: order[row["status"]])
    return result[:MAX_ROWS]
