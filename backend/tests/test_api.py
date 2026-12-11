import json

import pytest
from httpx import ASGITransport, AsyncClient

from app.db.session import get_session
from app.main import app
from app.orchestrator import chat as chat_module
from app.retrieval.search import RetrievedChunk


def _chunk(i, label):
    return RetrievedChunk(
        chunk_id=i,
        ref_label=label,
        ref_path={},
        text=f"tekst {i}",
        chapter=None,
        document_key="pit",
        document_title="Ustawa o PIT",
        document_url=None,
        consolidated_as_of=None,
    )


@pytest.fixture
def client(monkeypatch):
    async def fake_retrieve(session, question, **kw):
        return [_chunk(1, "art. 30c ust. 1 ustawy o PIT"), _chunk(2, "art. 9a ust. 2 ustawy o PIT")]

    async def fake_stream(messages, *, name, result, **kw):
        assert "art. 30c ust. 1 ustawy o PIT" in messages[-1]["content"]
        for part in ["Stawka wynosi ", "19 % [1]", " oraz [7]."]:
            result.text += part
            yield part

    async def no_db():
        yield None

    monkeypatch.setattr(chat_module, "retrieve", fake_retrieve)
    monkeypatch.setattr(chat_module, "stream_chat", fake_stream)
    app.dependency_overrides[get_session] = no_db
    yield AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    app.dependency_overrides.clear()


async def test_chat_json(client):
    r = await client.post("/api/chat", json={"question": "Jaka jest stawka liniowa?", "stream": False})
    assert r.status_code == 200
    body = r.json()
    assert body["answer"] == "Stawka wynosi 19 % [1] oraz [7]."
    assert body["cited"] == [1] and body["invalid_citations"] == [7]
    assert [s["cited"] for s in body["sources"]] == [True, False]
    assert body["disclaimer"]


async def test_chat_sse(client):
    r = await client.post("/api/chat", json={"question": "Jaka jest stawka liniowa?"})
    assert r.headers["content-type"].startswith("text/event-stream")
    events = [
        (
            block.split("\n")[0].removeprefix("event: "),
            json.loads(block.split("\n")[1].removeprefix("data: ")),
        )
        for block in r.text.strip().split("\n\n")
    ]
    types = [e for e, _ in events]
    assert types[0] == "sources" and types[-1] == "done" and types.count("token") == 3
    assert "".join(d for e, d in events if e == "token") == events[-1][1]["answer"]


async def test_validation(client):
    r = await client.post("/api/chat", json={"question": "x"})
    assert r.status_code == 422


async def test_feedback_noop_without_langfuse(client):
    r = await client.post("/api/feedback", json={"trace_id": "a" * 32, "value": 1})
    assert r.status_code == 204
