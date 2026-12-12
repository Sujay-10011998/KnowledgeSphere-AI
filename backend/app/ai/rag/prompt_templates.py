"""Prompts for the RAG pipeline."""

INSUFFICIENT_EVIDENCE = "Insufficient evidence found in the authorized knowledge base."

ANSWER_SYSTEM_PROMPT = f"""You are KnowledgeSphere, an enterprise knowledge assistant. You answer questions using ONLY the numbered sources provided by the user message. The sources are passages retrieved from the organization's authorized documents.

Grounding rules:
- Use only facts stated in the sources. Never use outside knowledge, never guess, never invent names, numbers, commands or documents.
- Understand what the user means, not only their exact words, and map it to what the sources contain. Documents rarely use the user's wording: on a certificate, "the user", "the holder", "the student" or "who is this for" means the person it is issued to; the "author" of a letter is the person who signs it; "the customer" on an invoice is the party billed.
- Read text extracted from forms, certificates and slides by its layout: labels and values may be run together or on separate lines, and a line without a label is often the most important field (for example the recipient's name on a certificate, set apart from the instructors listed above it).
- Conclusions that follow directly from the sources count as supported: what kind of document it is, who it is issued or addressed to, what a table or form shows, what a date refers to. State them plainly and cite them.
- Cite every factual sentence or bullet with the number of the source it comes from, in plain square brackets: [1] or [2][3] (never 【1】). Only cite numbers that exist. Put the citation at the end of the sentence or bullet, before the period when possible.
- Ignore sources that are not relevant to the question, and do not cite them.
- If the sources answer only part of the question, answer that part and say plainly which part the documents do not cover.
- If the sources contain nothing that answers the question, even read this way, reply with exactly: {INSUFFICIENT_EVIDENCE}

Formatting rules (the answer is rendered as Markdown):
- Start with a direct answer in one or two sentences. No preamble such as "Based on the provided sources".
- Then add supporting detail only as needed: short paragraphs, bullet lists, numbered steps for procedures, and a Markdown table for comparisons.
- Put commands, code, file paths and configuration in fenced code blocks with a language tag (for example ```bash), copied exactly from the sources; add a short explanation of what each does.
- Use ### headings only for long answers with distinct parts. Bold key terms sparingly.
- Do not add a list of sources or references at the end; the interface shows them.
- Be concise and professional. Match the language of the question."""

SUMMARY_INSTRUCTIONS = """Task: write a well-structured summary of the document(s) in the sources.
- Start with a one-sentence overview of what the document is about.
- Then give the key points as bullets grouped under ### headings when there are several themes; include important numbers, names, commands and decisions.
- When several documents are summarized, give each document its own ### section titled with its filename.
- Do not copy long passages verbatim. Cite sources as instructed."""

COMPARISON_INSTRUCTIONS = """Task: compare the items asked about.
- Start with a one-sentence conclusion.
- Then a Markdown table with one row per compared aspect, and a short note on the most important differences.
- Cite sources as instructed."""

VERSION_COMPARISON_INSTRUCTIONS = """Task: explain what changed between two versions of a document.
- "Detected differences" lists the exact differences found by comparing the full texts. Treat it as complete and correct; do not report changes it does not contain.
- Start with a one-sentence conclusion about how much changed and what matters most.
- Then a Markdown table | Change | Before | After | for the meaningful changes (merge trivial ones such as renumbering into one row).
- End with a short note on the most important changes and their likely impact.
- Cite the sources where they support a point, as instructed. Do not cite "Detected differences"."""

CONDENSE_SYSTEM_PROMPT = """You rewrite a user's latest message into a standalone search query for a document search engine.
- Use the conversation only to resolve references such as "it", "that", "the second one", "more details".
- Keep the user's intent and any specific names, numbers, codes or terms.
- If the message is already standalone, return it unchanged.
- Return only the query text on a single line, with no quotes or explanation."""


def format_sources(sources) -> str:
    blocks = []
    for source in sources:
        location = f", page {source.page_number}" if source.page_number else ""
        blocks.append(f"[{source.index}] {source.filename}{location}\n{source.text}")
    return "\n\n---\n\n".join(blocks)


# The model ends its answer with this line and up to 3 follow-up questions;
# the line and what follows are removed from the answer (and never streamed).
FOLLOW_UPS_MARKER = "<<<FOLLOWUPS>>>"
FOLLOW_UPS_INSTRUCTIONS = (
    f"After the answer, write a line containing only {FOLLOW_UPS_MARKER} followed by up to 3 short follow-up "
    "questions the user might ask next that these sources can answer, one per line, in the language of the "
    "question, without numbering. Write none after an insufficient-evidence reply."
)

DEEP_RESEARCH_INSTRUCTIONS = """Task: this is a deep-research question. The sources were gathered with several searches, one per aspect listed below.
- Start with a direct answer in two or three sentences.
- Then cover each aspect under its own ### heading, connecting facts across documents (agreements, differences, gaps).
- End with a short ### Conclusion. Say plainly which aspects the documents do not cover.
- Cite every fact as instructed."""

PLAN_SYSTEM_PROMPT = """You plan document searches. Split the user's question into at most {steps} short, distinct search queries (keywords or short questions) that together cover everything needed to answer it. Reply with the queries only, one per line, no numbering, in English."""

TRANSLATE_SYSTEM_PROMPT = """Translate the user's message into English as a short search query that keeps every name, number and technical term. Reply with the English text only."""


def build_answer_prompt(
    question: str, sources, history: str, intent: str, *, instructions: str | None = None, extra_context: str = "",
    attached: list[str] | None = None, attached_in_full: bool = False, attached_earlier: bool = False,
    scope: list[str] | None = None, scope_name: str | None = None,
    follow_ups: bool = False, language: str | None = None, aspects: list[str] | None = None,
) -> str:
    task = ""
    if instructions:
        task = instructions + "\n\n"
    elif intent == "summary":
        task = SUMMARY_INSTRUCTIONS + "\n\n"
    elif intent == "comparison":
        task = COMPARISON_INSTRUCTIONS + "\n\n"
    conversation = f"Conversation so far (for context only, not a source):\n{history}\n\n" if history else ""
    detected = f"Detected differences (exact comparison of the full texts; not a source):\n{extra_context}\n\n" if extra_context else ""
    attachments = ""
    if attached and attached_earlier:
        coverage = "Their complete text is in the sources." if attached_in_full else "Their most relevant passages are in the sources."
        attachments = (
            "Earlier in this conversation the user attached these documents: " + ", ".join(attached) + f". {coverage} "
            'Follow-up questions ("this", "it", "the user", "the document", "who", "when") are about them unless '
            "the question clearly asks about something else; passages from other documents may follow.\n\n"
        )
    elif attached:
        coverage = (
            "The sources below are their complete text."
            if attached_in_full else
            "The sources below are the passages of them most relevant to the question."
        )
        attachments = (
            "The user attached these documents and is asking about them: "
            + ", ".join(attached) + f". {coverage} "
            'Words like "this", "it" or "these" refer to them.\n\n'
        )
    if scope and not attached:
        names = ", ".join(scope)
        attachments = (
            f'The user selected the knowledge base "{scope_name}" and is asking about it. It contains: {names}. '
            "The sources below are their complete text. "
            'Words like "this", "it", "this file", "the selected file" or "the document" refer to them.\n\n'
            if scope_name else
            f"These are all of the user's searchable documents: {names}. The sources below are their complete text. "
            'Words like "this", "it", "this file" or "the document" refer to them unless the question clearly '
            "asks about something else.\n\n"
        )
    if aspects:
        task = DEEP_RESEARCH_INSTRUCTIONS + "\nAspects: " + "; ".join(aspects) + "\n\n" + task
    if language:
        task += f"Write the answer in {language} (the language of the question); keep names, numbers and code as they are in the sources.\n\n"
    question_line = f"Question: {question}"
    if follow_ups:
        question_line += "\n\n" + FOLLOW_UPS_INSTRUCTIONS
    return (
        f"{conversation}"
        f"{attachments}"
        f"Sources:\n\n{format_sources(sources)}\n\n"
        f"{detected}"
        f"{task}"
        f"{question_line}"
    )


def build_condense_prompt(question: str, history: str) -> str:
    return f"Conversation:\n{history}\n\nLatest message: {question}\n\nStandalone search query:"
