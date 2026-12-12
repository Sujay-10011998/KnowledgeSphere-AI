"""Document comparison: exact diff, sections, key values, scores, modes,
streaming, comparing an unuploaded file, saved comparisons, sharing and export."""
import json
from unittest.mock import patch

import pytest

from app.models.document import Document
from app.models.document_chunk import DocumentChunk
from app.models.organization import Organization
from app.models.user import User
from app.services.comparison.analysis import ComparedText, analyze_pair, changes_digest
from app.services.comparison.blocks import split_blocks
from app.services.comparison.diff import diff_blocks
from app.services.comparison.facts import compare_facts, extract_facts
from app.services.comparison.sections import is_heading, match_sections, split_sections
from app.services.comparison.similarity import _calibrate
from test_chat_features import ChatSession_, StreamingLLM, TopicEmbeddingService, _events, client  # noqa: F401  (fixture)

V1 = """[Page 1]
1. Introduction
This agreement is made on 12 March 2025 between Acme Ltd and Beta Inc. The parties agree
to the following terms.
2. Payment
The fee is $1,200 per month, payable within 30 days of invoice.
Late payments incur 2% interest.
3. Termination
Either party may terminate with 30 days notice.
4. Confidentiality
Both parties keep information confidential for two years."""

V2 = """[Page 1]
1. Introduction
This agreement is made on 1 April 2025 between Acme Ltd and Beta Inc. The parties agree
to the following terms.
2. Confidentiality
Both parties keep information confidential for two years.
3. Payment
The fee is $1,500 per month, payable within 45 days of invoice.
Late payments incur 2% interest.
4. Termination
Either party may terminate with 60 days notice.
5. Governing law
This agreement is governed by the laws of England."""

LEAVE = "Leave Policy\nEmployees get 24 days of annual leave.\nUnused leave expires in March 2026."


# ------------------------------------------------------------------ engine

def test_blocks_rejoin_lines_a_pdf_wrapped_and_keep_their_page():
    blocks, truncated = split_blocks("[Page 2]\nThe parties agree\nto the following terms.\nNext paragraph.")
    assert [block.text for block in blocks] == ["The parties agree to the following terms.", "Next paragraph."]
    assert blocks[0].location == "page 2" and truncated is False


def test_diff_reports_changed_added_and_removed_paragraphs_with_word_changes():
    left, _ = split_blocks("Same opening.\nThe fee is $1,200 per month.\nRemoved clause here.")
    right, _ = split_blocks("Same opening.\nThe fee is $1,500 per month.\nA brand new closing statement.")
    result = diff_blocks(left, right)
    assert (result.changed, result.unchanged) == (1, 1)
    assert result.added + result.removed == 2
    changed = next(row for row in result.rows if row["kind"] == "changed")
    assert ["-", "200"] in changed["segments"] and ["+", "500"] in changed["segments"]
    assert 0 < result.text_match < 1


def test_identical_texts_have_no_changes_and_full_match():
    blocks, _ = split_blocks(V1)
    result = diff_blocks(blocks, list(blocks))
    assert result.identical and result.text_match == 1.0 and result.rows == []


def test_long_unchanged_runs_are_folded_around_changes():
    same = "\n".join(f"Paragraph number {index} stays the same." for index in range(30))
    left, _ = split_blocks(same + "\nOld ending sentence about cats.")
    right, _ = split_blocks(same + "\nNew ending sentence about dogs.")
    rows = diff_blocks(left, right).rows
    assert rows[0] == {"kind": "skip", "count": 29}
    assert [row["kind"] for row in rows[1:]] == ["same", "changed"]


def test_headings_are_recognized_but_list_items_are_not():
    assert is_heading("2. Payment", "The fee is due within thirty days of the invoice date.")
    assert is_heading("TERMINATION", None)
    assert is_heading("Governing Law", "This agreement is governed by the laws of England and Wales.")
    assert not is_heading("1. Employees get 24 days of annual leave every year.", None)
    assert not is_heading("This is an ordinary sentence that ends with a period.", None)


def test_sections_are_paired_even_when_moved_renumbered_or_new():
    left, _ = split_sections(split_blocks(V1)[0])
    right, method = split_sections(split_blocks(V2)[0])
    assert method == "headings"
    items = match_sections(left, right)
    by_title = {(item["left"] or item["right"])["title"]: item for item in items}
    assert by_title["4. Confidentiality"]["status"] == "same" and by_title["4. Confidentiality"]["moved"]
    assert by_title["2. Payment"]["status"] == "changed"
    assert by_title["5. Governing law"]["status"] == "only_right"


def test_key_values_line_up_by_their_label_not_their_value():
    left = extract_facts(split_blocks(V1)[0])
    right = extract_facts(split_blocks(V2)[0])
    rows = {row["label"]: row for row in compare_facts([left, right])}
    assert [cell["value"] for cell in rows["party may terminate"]["values"]] == ["30 days", "60 days"]
    assert rows["party may terminate"]["status"] == "changed"
    assert [cell["value"] for cell in rows["fee"]["values"]] == ["$1,200", "$1,500"]
    assert rows["Late payments incur"]["status"] == "same"


def test_equivalent_values_are_the_same():
    left = extract_facts(split_blocks("Notice period is thirty days. Price is USD 1,000.00. Start 2025-03-01.")[0])
    right = extract_facts(split_blocks("Notice period is 30 days. Price is $1000. Start 1 March 2025.")[0])
    assert {row["status"] for row in compare_facts([left, right])} == {"same"}


def test_versions_are_detected_and_the_digest_lists_real_changes():
    analysis = analyze_pair(ComparedText("a", 1, "v1.pdf", V1), ComparedText("b", 2, "v2.pdf", V2), None)
    assert analysis["mode"] == "versions" and analysis["scores"]["text_match"] > 0.35
    digest = changes_digest(analysis, ["v1.pdf", "v2.pdf"])
    assert "30 days; v2.pdf: 60 days" in digest and "Governing law" in digest
    different = analyze_pair(ComparedText("a", 1, "v1.pdf", V1), ComparedText("b", 2, "leave.docx", LEAVE), None)
    assert different["mode"] == "topics"


def test_meaning_score_is_calibrated_so_unrelated_text_scores_low():
    assert _calibrate(0.45, "BAAI/bge-large-en-v1.5") == pytest.approx(0.15)
    assert _calibrate(0.30, "BAAI/bge-large-en-v1.5") < 0.15
    assert _calibrate(0.95, "BAAI/bge-large-en-v1.5") > 0.85


# --------------------------------------------------------------------- API

def _account(client, email):
    client.post("/api/v1/auth/register", json={"email": email, "full_name": "Compare Tester", "password": "Secure123"})
    token = client.post("/api/v1/auth/login", json={"email": email, "password": "Secure123"}).json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    return headers, client.get("/api/v1/auth/me", headers=headers).json()["id"]


def _documents(user_id, docs, organization_id=None):
    db = ChatSession_()
    ids = {}
    try:
        for filename, text, checksum in docs:
            document = Document(owner_id=user_id, organization_id=organization_id, filename=filename, storage_path=filename,
                                extracted_text=text, status="completed", checksum=checksum)
            db.add(document)
            db.flush()
            for index, part in enumerate(text.split("\n")):
                db.add(DocumentChunk(document_id=document.id, chunk_index=index, chunk_text=part, page_number=1,
                                     stable_chunk_id=f"cmp-{document.id}-{index}"))
            ids[filename] = document.id
        db.commit()
    finally:
        db.close()
    return ids


def _patched(llm):
    return (
        patch("app.api.v1.endpoints.comparisons.EmbeddingService", TopicEmbeddingService),
        patch("app.api.v1.endpoints.comparisons.get_llm_provider", return_value=llm),
    )


def _setup(client, email, organization_id=None):
    headers, user_id = _account(client, email)
    ids = _documents(user_id, [
        ("contract-v1.pdf", V1, f"{email}-a"),
        ("contract-v2.pdf", V2, f"{email}-b"),
        ("leave.docx", LEAVE, f"{email}-c"),
    ], organization_id)
    return headers, user_id, ids


def test_comparing_versions_gives_the_ai_the_exact_changes_and_saves_it(client):
    headers, _, ids = _setup(client, "versions@knowledgesphere.com")
    llm = StreamingLLM("Fees and notice changed. | Change | Before | After |\n|---|---|---|\n| Notice | 30 days [1] | 60 days [2] |")
    embed, provider = _patched(llm)
    with embed, provider:
        response = client.post("/api/v1/comparison/", json={
            "document_ids": [ids["contract-v1.pdf"], ids["contract-v2.pdf"]],
        }, headers=headers)
    body = response.json()
    assert response.status_code == 200, body
    assert body["mode"] == "versions" and body["id"] > 0
    assert body["analysis"]["diff"]["stats"]["changed"] >= 3
    assert any(row["status"] == "changed" for row in body["analysis"]["facts"])
    prompt = llm.prompts[-1]
    assert "Detected differences" in prompt and "60 days" in prompt and "Change | Before | After" in prompt
    saved = client.get(f"/api/v1/comparison/saved/{body['id']}", headers=headers).json()
    assert saved["answer"] == body["answer"] and saved["analysis"]["diff"] == body["analysis"]["diff"]
    listed = client.get("/api/v1/comparison/saved", headers=headers).json()
    assert listed[0]["id"] == body["id"] and listed[0]["mode"] == "versions"


def test_mode_can_be_forced_and_different_documents_skip_the_diff_digest(client):
    headers, _, ids = _setup(client, "topics@knowledgesphere.com")
    llm = StreamingLLM("They cover different subjects [1] [2].")
    embed, provider = _patched(llm)
    with embed, provider:
        response = client.post("/api/v1/comparison/", json={
            "left_document_id": ids["contract-v1.pdf"], "right_document_id": ids["leave.docx"], "focus": "  dates  ",
        }, headers=headers)
        forced = client.post("/api/v1/comparison/", json={
            "document_ids": [ids["contract-v1.pdf"], ids["contract-v2.pdf"]], "mode": "topics",
        }, headers=headers)
    assert response.json()["mode"] == "topics" and response.json()["focus"] == "dates"
    assert "Exact text diff" not in llm.prompts[0] and "Focus on: dates" in llm.prompts[0]
    assert forced.json()["mode"] == "topics" and forced.json()["analysis"]["detected_mode"] == "versions"


def test_same_document_or_identical_content_is_refused_with_a_code(client):
    headers, user_id, ids = _setup(client, "same@knowledgesphere.com")
    copy = _documents(user_id, [("copy-of-v1.pdf", V1, "same@knowledgesphere.com-a")])["copy-of-v1.pdf"]
    retyped = _documents(user_id, [("retyped.pdf", V1.replace("\n", "\n\n"), "different-bytes")])["retyped.pdf"]
    for pair in ([ids["contract-v1.pdf"], ids["contract-v1.pdf"]], [ids["contract-v1.pdf"], copy], [ids["contract-v1.pdf"], retyped]):
        response = client.post("/api/v1/comparison/", json={"document_ids": pair}, headers=headers)
        assert response.status_code == 422
        assert response.json()["code"] == "same_documents"
        assert response.json()["detail"] == "Both files are the same. Choose different files to compare."


def test_three_documents_get_pairwise_scores_and_one_values_table(client):
    headers, _, ids = _setup(client, "three@knowledgesphere.com")
    llm = StreamingLLM("| Topic | A | B | C |\n|---|---|---|---|\n| Subject | Contract [1] | Contract [2] | Leave [3] |")
    embed, provider = _patched(llm)
    with embed, provider:
        response = client.post("/api/v1/comparison/", json={"document_ids": list(ids.values())}, headers=headers)
    body = response.json()
    assert response.status_code == 200, body
    assert len(body["documents"]) == 3 and len(body["analysis"]["pairs"]) == 3
    assert all(len(row["values"]) == 3 for row in body["analysis"]["facts"])
    assert "one column per document" in llm.prompts[-1]
    too_many = client.post("/api/v1/comparison/", json={"document_ids": [1, 2, 3, 4, 5, 6]}, headers=headers)
    assert too_many.status_code == 422


def test_streamed_comparison_sends_analysis_first_then_tokens_then_the_saved_result(client):
    headers, _, ids = _setup(client, "stream.compare@knowledgesphere.com")
    llm = StreamingLLM("Notice went from 30 to 60 days [1].")
    embed, provider = _patched(llm)
    with embed, provider:
        response = client.post("/api/v1/comparison/stream", json={
            "document_ids": [ids["contract-v1.pdf"], ids["contract-v2.pdf"]],
        }, headers=headers)
    events = _events(response)
    names = [name for name, _ in events]
    assert names[:2] == ["analysis", "meta"] and names[-1] == "done" and "token" in names
    assert events[0][1]["analysis"]["mode"] == "versions"
    done = events[-1][1]
    assert done["id"] > 0 and "60 days" in done["answer"]


def test_a_file_can_be_compared_without_uploading_it(client):
    headers, user_id, ids = _setup(client, "file.compare@knowledgesphere.com")
    llm = StreamingLLM("The new draft extends notice [2].")
    embed, provider = _patched(llm)
    db = ChatSession_()
    before = db.query(Document).filter(Document.owner_id == user_id).count()
    db.close()
    with embed, provider:
        response = client.post("/api/v1/comparison/file", data={"document_id": str(ids["contract-v1.pdf"])},
                               files={"file": ("draft.txt", V2.encode(), "text/plain")}, headers=headers)
        same = client.post("/api/v1/comparison/file", data={"document_id": str(ids["contract-v1.pdf"])},
                           files={"file": ("again.txt", V1.encode(), "text/plain")}, headers=headers)
    body = response.json()
    assert response.status_code == 200, body
    assert body["mode"] == "versions" and body["upload_filename"] == "draft.txt"
    assert [item["filename"] for item in body["documents"]] == ["contract-v1.pdf", "draft.txt"]
    assert body["analysis"]["scores"]["meaning"] is None
    assert same.status_code == 422 and same.json()["code"] == "same_documents"
    db = ChatSession_()
    assert db.query(Document).filter(Document.owner_id == user_id).count() == before
    db.close()


def test_saved_comparisons_export_and_delete(client):
    headers, _, ids = _setup(client, "export@knowledgesphere.com")
    embed, provider = _patched(StreamingLLM("## Result\n\n| A | B |\n|---|---|\n| 30 days [1] | 60 days [2] |"))
    with embed, provider:
        comparison_id = client.post("/api/v1/comparison/", json={
            "document_ids": [ids["contract-v1.pdf"], ids["contract-v2.pdf"]],
        }, headers=headers).json()["id"]
    pdf = client.get(f"/api/v1/comparison/saved/{comparison_id}/export?format=pdf", headers=headers)
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    assert "contract-v1.pdf-vs-contract-v2.pdf.pdf" in pdf.headers["content-disposition"]
    docx = client.get(f"/api/v1/comparison/saved/{comparison_id}/export?format=docx", headers=headers)
    assert docx.status_code == 200 and docx.content.startswith(b"PK")
    markdown = client.get(f"/api/v1/comparison/saved/{comparison_id}/export?format=md", headers=headers).text
    assert "## Key values" in markdown and "~~" in markdown
    renamed = client.patch(f"/api/v1/comparison/saved/{comparison_id}", json={"title": "Contract review"}, headers=headers)
    assert renamed.json()["title"] == "Contract review"
    assert client.delete(f"/api/v1/comparison/saved/{comparison_id}", headers=headers).status_code == 204
    assert client.get(f"/api/v1/comparison/saved/{comparison_id}", headers=headers).status_code == 404


def test_shared_comparisons_open_only_for_colleagues_who_can_read_the_documents(client):
    db = ChatSession_()
    organization = Organization(name="Compare Org", slug="compare-org")
    db.add(organization)
    db.commit()
    organization_id = organization.id
    db.close()
    owner, owner_id, ids = _setup(client, "share.owner@knowledgesphere.com", organization_id)
    colleague, colleague_id = _account(client, "share.colleague@knowledgesphere.com")
    outsider, _ = _account(client, "share.outsider@knowledgesphere.com")
    db = ChatSession_()
    for user_id in (owner_id, colleague_id):
        db.get(User, user_id).organization_id = organization_id
    db.commit()
    db.close()

    embed, provider = _patched(StreamingLLM("Changed [1]."))
    with embed, provider:
        comparison_id = client.post("/api/v1/comparison/", json={
            "document_ids": [ids["contract-v1.pdf"], ids["contract-v2.pdf"]],
        }, headers=owner).json()["id"]
    url = f"/api/v1/comparison/saved/{comparison_id}"
    assert client.get(url, headers=colleague).status_code == 404  # not shared yet
    shared = client.patch(url, json={"is_shared": True}, headers=owner)
    assert shared.json()["is_shared"] is True
    opened = client.get(url, headers=colleague)
    assert opened.status_code == 200 and opened.json()["is_owner"] is False
    assert client.get(url, headers=outsider).status_code == 404
    assert client.patch(url, json={"is_shared": False}, headers=colleague).status_code == 404
    assert client.delete(url, headers=colleague).status_code == 404
    assert comparison_id not in [item["id"] for item in client.get("/api/v1/comparison/saved", headers=colleague).json()]


def test_sharing_needs_an_organization(client):
    headers, _, ids = _setup(client, "solo.share@knowledgesphere.com")
    embed, provider = _patched(StreamingLLM("Changed [1]."))
    with embed, provider:
        comparison_id = client.post("/api/v1/comparison/", json={
            "document_ids": [ids["contract-v1.pdf"], ids["contract-v2.pdf"]],
        }, headers=headers).json()["id"]
    response = client.patch(f"/api/v1/comparison/saved/{comparison_id}", json={"is_shared": True}, headers=headers)
    assert response.status_code == 422


def test_other_users_cannot_compare_or_open_someone_elses_documents(client):
    headers, _, ids = _setup(client, "private.compare@knowledgesphere.com")
    stranger, _, stranger_ids = _setup(client, "private.stranger@knowledgesphere.com")
    embed, provider = _patched(StreamingLLM("x [1]"))
    with embed, provider:
        mine = client.post("/api/v1/comparison/", json={"document_ids": [ids["contract-v1.pdf"], ids["contract-v2.pdf"]]}, headers=headers).json()
        foreign = client.post("/api/v1/comparison/", json={"document_ids": [ids["contract-v1.pdf"], stranger_ids["leave.docx"]]}, headers=headers)
        foreign_file = client.post("/api/v1/comparison/file", data={"document_id": str(stranger_ids["leave.docx"])},
                                   files={"file": ("x.txt", b"hello there", "text/plain")}, headers=headers)
    assert foreign.status_code == 404 and foreign_file.status_code == 404
    assert client.get(f"/api/v1/comparison/saved/{mine['id']}", headers=stranger).status_code == 404
    assert client.get(f"/api/v1/comparison/saved/{mine['id']}/export", headers=stranger).status_code == 404
    assert json.loads(json.dumps(mine))["is_owner"] is True
