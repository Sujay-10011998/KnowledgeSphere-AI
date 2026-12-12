"""Exact spreadsheet calculations: parsing, the query DSL, execution and the API."""
import json
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401  (registers all tables)
from app.core.database import Base, get_db
from app.main import app as fastapi_app
from app.models.document import Document
from app.models.llm_usage import LLMUsage
from app.models.user import User
from app.services import tabular_service
from app.services.tabular_service import (
    answer_table_question, build_table, looks_like_table_question, parse_date, parse_number, run_spec, validate_spec,
)

engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
Base.metadata.create_all(bind=engine)
TestSession = sessionmaker(bind=engine, autoflush=False, autocommit=False)


@pytest.fixture
def client():
    def override_db():
        db = TestSession()
        try:
            yield db
        finally:
            db.close()

    previous = fastapi_app.dependency_overrides.get(get_db)
    fastapi_app.dependency_overrides[get_db] = override_db
    yield TestClient(fastapi_app)
    if previous is None:
        fastapi_app.dependency_overrides.pop(get_db, None)
    else:
        fastapi_app.dependency_overrides[get_db] = previous


class ScriptedLLM:
    """Replies with the given texts in order (the last one repeats)."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.calls = []
        self.last_usage = None

    def generate(self, system_prompt, user_prompt):
        self.calls.append((system_prompt, user_prompt))
        self.last_usage = {"provider": "fake", "model": "fake-model", "input_tokens": 100, "output_tokens": 20}
        reply = self.replies[min(len(self.calls) - 1, len(self.replies) - 1)]
        return reply if isinstance(reply, str) else json.dumps(reply)


SALES_CSV = (
    "Quarterly sales export,,,\n"
    "Region,Order date,Amount,Rep\n"
    'North,2024-01-05,"$1,200.50",Ana\n'
    "South,2024-02-10,$300.00,Ben\n"
    "North,2024-04-01,($100.00),Ana\n"
    "East,2023-12-01,$50.00,Cy\n"
    "North,2024-07-15,$400.00,Dee\n"
)


def _write_xlsx(path):
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Inventory"
    sheet.append(["Product", "Units", "Price"])
    sheet.append(["Widget", 10, 2.5])
    sheet.append(["Gadget", 3, 10])
    sheet.append(["Widget", 5, 2.5])
    other = workbook.create_sheet("Notes")
    other.append(["just a note"])
    workbook.save(path)


def _setup(client, email, tmp_path):
    client.post("/api/v1/auth/register", json={"email": email, "full_name": "Table Tester", "password": "Secure123"})
    login = client.post("/api/v1/auth/login", json={"email": email, "password": "Secure123"})
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    user_id = client.get("/api/v1/auth/me", headers=headers).json()["id"]
    csv_path = tmp_path / "sales.csv"
    csv_path.write_text(SALES_CSV, encoding="utf-8")
    xlsx_path = tmp_path / "inventory.xlsx"
    _write_xlsx(xlsx_path)
    db = TestSession()
    try:
        ids = {}
        for filename, path in (("sales.csv", csv_path), ("inventory.xlsx", xlsx_path), ("policy.pdf", tmp_path / "x.pdf")):
            document = Document(owner_id=user_id, filename=filename, storage_path=str(path), extracted_text="", status="completed")
            db.add(document)
            db.flush()
            ids[filename] = document.id
        db.commit()
    finally:
        db.close()
    return headers, ids, user_id


def _table(document_id=1):
    rows = [line.split(",") for line in SALES_CSV.replace('"$1,200.50"', "$1200.50").strip().splitlines()]
    return build_table(rows, document_id, "sales.csv", None)


# ------------------------------------------------------------------ parsing

def test_numbers_currency_and_dates_are_parsed():
    assert parse_number("$1,200.50") == 1200.5
    assert parse_number("(300)") == -300
    assert parse_number("-€5") == -5
    assert parse_number("12%") == 12
    assert parse_number("12 apples") is None
    assert parse_number("1,2,3") is None
    assert parse_date("2024-03-01").isoformat() == "2024-03-01"
    assert parse_date("Mar 5, 2024").isoformat() == "2024-03-05"
    assert parse_date("hello") is None


def test_header_row_is_detected_after_a_title_and_types_inferred():
    table = _table()

    assert [(column.name, column.type) for column in table.columns] == [
        ("Region", "text"), ("Order date", "date"), ("Amount", "number"), ("Rep", "text"),
    ]
    assert table.columns[2].currency == "$"
    assert len(table.rows) == 5
    assert table.rows[2][2] == -100


# ------------------------------------------------------------------ DSL

def test_grouped_sum_sorted_with_chart_and_exact_answer():
    table = _table()
    spec = validate_spec({
        "source": {"document_id": 1},
        "group_by": ["region"],
        "aggregations": [{"fn": "sum", "column": "Amount", "as": "Total"}],
        "sort": [{"by": "Total", "dir": "desc"}],
        "chart": {"type": "bar"},
    }, [table])

    result = run_spec(spec)

    assert result["table"] == {"columns": ["Region", "Total"], "rows": [["North", 1500.5], ["South", 300], ["East", 50]]}
    assert result["chart"] == {"type": "bar", "x": "Region", "y": "Total"}
    assert "**North**" in result["answer"] and "$1,500.50" in result["answer"]
    assert result["sources"] == [{"document_id": 1, "filename": "sales.csv", "sheet": None, "rows_scanned": 5}]
    assert result["operation"]["steps"][0].startswith("Read 5 rows")


def test_date_part_filters_and_grouping():
    table = _table()
    total_2024 = run_spec(validate_spec({
        "source": {"document_id": 1},
        "filters": [{"column": "Order date", "part": "year", "op": "=", "value": 2024}],
        "aggregations": [{"fn": "sum", "column": "Amount"}, {"fn": "count"}],
    }, [table]))
    assert total_2024["table"]["rows"] == [[1800.5, 4]]
    assert "**$1,800.50**" in total_2024["answer"]
    assert total_2024["chart"] is None

    by_quarter = run_spec(validate_spec({
        "source": {"document_id": 1},
        "group_by": [{"column": "Order date", "part": "quarter"}],
        "aggregations": [{"fn": "count"}],
    }, [table]))
    assert by_quarter["table"]["rows"] == [["2023-Q4", 1], ["2024-Q1", 2], ["2024-Q2", 1], ["2024-Q3", 1]]
    assert by_quarter["chart"]["type"] == "line"


def test_filters_in_between_contains_and_lookup():
    table = _table()
    rows = run_spec(validate_spec({
        "source": {"document_id": 1},
        "filters": [
            {"column": "Region", "op": "in", "value": ["north", "East"]},
            {"column": "Amount", "op": "between", "value": [0, "$500"]},
            {"column": "Rep", "op": "contains", "value": "e"},
        ],
        "columns": ["Rep", "Amount"],
    }, [table]))
    assert rows["table"] == {"columns": ["Rep", "Amount"], "rows": [["Dee", 400]]}
    assert "Found **1** matching row" in rows["answer"] and "$400" in rows["answer"]

    distinct = run_spec(validate_spec({
        "source": {"document_id": 1},
        "aggregations": [{"fn": "count_distinct", "column": "Rep", "as": "Reps"}, {"fn": "max", "column": "Order date"}],
    }, [table]))
    assert distinct["table"]["rows"] == [[4, "2024-07-15"]]


@pytest.mark.parametrize("bad", [
    {"source": {"document_id": 1}, "aggregations": [{"fn": "sum", "column": "Region"}]},
    {"source": {"document_id": 1}, "aggregations": [{"fn": "sum", "column": "Nope"}]},
    {"source": {"document_id": 1}, "aggregations": [{"fn": "eval", "column": "Amount"}]},
    {"source": {"document_id": 1}, "filters": [{"column": "Amount", "op": "~", "value": 1}]},
    {"source": {"document_id": 1}, "filters": [{"column": "Amount", "op": "=", "value": "lots"}]},
    {"source": {"document_id": 1}, "filters": [{"column": "Region", "part": "year", "op": "=", "value": 1}]},
    {"source": {"document_id": 1}, "filters": [{"column": "Amount", "op": "between", "value": [1]}]},
    {"source": {"document_id": 1}, "aggregations": [{"fn": "count"}], "sort": [{"by": "__import__('os')"}]},
    {"source": {"document_id": 99}},
])
def test_invalid_specs_are_rejected(bad):
    with pytest.raises(ValueError):
        validate_spec(bad, [_table()])


def test_heuristic():
    assert looks_like_table_question("What is the total amount by region?")
    assert looks_like_table_question("which region has the highest sales", ["Region"])
    assert not looks_like_table_question("Summarize the leave policy")


# ------------------------------------------------------------------ entry points

def test_answer_table_question_returns_none_without_spreadsheets_or_calculation(client, tmp_path):
    _, ids, user_id = _setup(client, "tab.none@knowledgesphere.com", tmp_path)
    db = TestSession()
    try:
        documents = {document.filename: document for document in db.scalars(select(Document).where(Document.owner_id == user_id))}
        llm = ScriptedLLM("{}")
        assert answer_table_question(db, None, "total amount?", [documents["policy.pdf"]], lambda: llm) is None
        assert answer_table_question(db, None, "Who wrote this?", [documents["sales.csv"]], lambda: llm) is None
        assert llm.calls == []
    finally:
        db.close()


def test_answer_table_question_for_chat_retries_invalid_json(client, tmp_path):
    _, ids, user_id = _setup(client, "tab.chat@knowledgesphere.com", tmp_path)
    db = TestSession()
    try:
        user = db.get(User, user_id)
        documents = list(db.scalars(select(Document).where(Document.owner_id == user_id)))
        llm = ScriptedLLM("not json", "```json\n" + json.dumps({
            "source": {"document_id": ids["inventory.xlsx"], "sheet": "Inventory"},
            "aggregations": [{"fn": "sum", "column": "Units", "as": "Units"}],
        }) + "\n```")
        result = answer_table_question(db, user, "How many units in total?", documents, lambda: llm)
        db.commit()
        assert result["table"]["rows"] == [[18]]
        assert result["sources"][0]["sheet"] == "Inventory"
        assert "**18**" in result["answer"]
        # Only the schema and three sample rows reach the model.
        assert "Inventory" in llm.calls[0][1] and "Notes" not in llm.calls[0][1]
        assert db.scalar(select(LLMUsage).where(LLMUsage.user_id == user_id, LLMUsage.operation == "tabular")) is not None
    finally:
        db.close()


def test_ask_and_schema_endpoints(client, tmp_path):
    headers, ids, _ = _setup(client, "tab.api@knowledgesphere.com", tmp_path)
    llm = ScriptedLLM({
        "source": {"document_id": ids["sales.csv"]},
        "group_by": [{"column": "Order date", "part": "year"}],
        "aggregations": [{"fn": "sum", "column": "Amount", "as": "Revenue"}],
    })
    with patch("app.api.v1.endpoints.tabular.get_llm_provider", return_value=llm):
        response = client.post("/api/v1/tabular/ask", json={"question": "Revenue per year", "document_ids": [ids["sales.csv"]]}, headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["table"]["rows"] == [["2023", 50], ["2024", 1800.5]]
    assert body["chart"]["type"] == "line"
    assert set(body) == {"answer", "table", "chart", "operation", "sources"}

    unanswerable = ScriptedLLM({"unanswerable": "No profit column."})
    with patch("app.api.v1.endpoints.tabular.get_llm_provider", return_value=unanswerable):
        refused = client.post("/api/v1/tabular/ask", json={"question": "Total profit?", "document_ids": [ids["sales.csv"]]}, headers=headers)
    assert refused.status_code == 422
    assert "profit" in refused.json()["detail"]

    schema = client.get(f"/api/v1/tabular/schema/{ids['inventory.xlsx']}", headers=headers).json()
    assert [table["sheet"] for table in schema["tables"]] == ["Inventory"]  # the one-cell "Notes" sheet has no rows
    inventory = schema["tables"][0]
    assert [(column["name"], column["type"]) for column in inventory["columns"]] == [("Product", "text"), ("Units", "number"), ("Price", "number")]
    assert len(inventory["sample_rows"]) == 3

    assert client.get(f"/api/v1/tabular/schema/{ids['policy.pdf']}", headers=headers).status_code == 422

    other = tmp_path / "other"
    other.mkdir()
    other_headers, _, _ = _setup(client, "tab.other@knowledgesphere.com", other)
    assert client.get(f"/api/v1/tabular/schema/{ids['sales.csv']}", headers=other_headers).status_code == 404
    with patch("app.api.v1.endpoints.tabular.get_llm_provider", return_value=llm):
        denied = client.post("/api/v1/tabular/ask", json={"question": "total", "document_ids": [ids["sales.csv"]]}, headers=other_headers)
    assert denied.status_code == 404


def test_row_limit_is_applied(tmp_path, monkeypatch):
    path = tmp_path / "big.csv"
    path.write_text("n\n" + "\n".join(str(index) for index in range(1, 101)), encoding="utf-8")
    monkeypatch.setattr(tabular_service.settings, "tabular_max_rows", 10)
    document = Document(id=999, owner_id=1, filename="big.csv", storage_path=str(path))
    tables = tabular_service.load_tables(document)
    assert tables[0].rows_scanned == 10 and tables[0].truncated
    result = run_spec(validate_spec({"source": {"document_id": 999}, "aggregations": [{"fn": "sum", "column": "n"}]}, tables))
    assert result["table"]["rows"] == [[55]]
    assert "first 10 rows" in result["answer"]
