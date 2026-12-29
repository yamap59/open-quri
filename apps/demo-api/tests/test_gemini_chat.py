"""LLM_PROVIDER=gemini でのチャットの通しテスト

create_app が組み立てる本物のチャットエンジン（pydantic-ai の GoogleModel・検索ツール・
GeminiEmbedder）を使い、Gemini API の HTTP だけを差し替える。質問の埋め込みと検索を経て
回答が返ること、無料枠のレート制限（429）に達したときに画面へ届くエラーを確かめる。
"""

import json
import sqlite3
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
from google import genai
from google.genai import types
from httpx import ASGITransport, AsyncClient

from src.config import AgentSettings
from src.infrastructure.embeddings import GEMINI_EMBEDDING_MODEL
from src.infrastructure.index_builder import build_index
from src.infrastructure.index_db import connect_index
from src.infrastructure.llm_provider import GeminiLlmProvider
from src.main import create_app
from tests.conftest import NN_TEXT, FakeEmbedder, parse_sse_events

_MODEL_NAME = "gemini-test-model"
_REQUEST_TOKEN = "550e8400-e29b-41d4-a716-446655440000"
_GENERATE_PATH = f"/v1beta/models/{_MODEL_NAME}:streamGenerateContent"
_EMBED_PATH = f"/v1beta/models/{GEMINI_EMBEDDING_MODEL.name}:batchEmbedContents"


def _stream(*chunks: dict) -> httpx.Response:
    """Gemini の streamGenerateContent（alt=sse）の応答"""
    body = "".join(f"data: {json.dumps(c, ensure_ascii=False)}\r\n\r\n" for c in chunks)
    return httpx.Response(200, text=body, headers={"content-type": "text/event-stream"})


def _model_turn(*parts: dict) -> dict:
    return {
        "candidates": [
            {"content": {"role": "model", "parts": list(parts)}, "finishReason": "STOP"}
        ],
        "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 5},
    }


_RATE_LIMITED = httpx.Response(
    429,
    json={
        "error": {
            "code": 429,
            "message": "You exceeded your current quota.",
            "status": "RESOURCE_EXHAUSTED",
        }
    },
)


class FakeGeminiApi(httpx.AsyncBaseTransport):
    """Gemini API の代わり。生成は用意した応答を順に返し、埋め込みはフェイク埋め込みで返す"""

    def __init__(self, generate_responses: list[httpx.Response], *, embed_rate_limited=False):
        self._generate_responses = generate_responses
        self._embed_rate_limited = embed_rate_limited
        self._embedder = FakeEmbedder(GEMINI_EMBEDDING_MODEL)
        self.generate_requests: list[dict] = []
        self.embed_requests: list[dict] = []

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if request.url.path == _GENERATE_PATH:
            self.generate_requests.append(body)
            return self._generate_responses.pop(0)
        if request.url.path == _EMBED_PATH:
            self.embed_requests.extend(body["requests"])
            if self._embed_rate_limited:
                return _RATE_LIMITED
            texts = [r["content"]["parts"][0]["text"] for r in body["requests"]]
            vectors = await self._embedder.embed_batch(texts)
            return httpx.Response(200, json={"embeddings": [{"values": v} for v in vectors]})
        return httpx.Response(404, json={"error": {"code": 404, "message": "not found"}})


@pytest.fixture
async def gemini_index_conn(
    materials_dir: Path, tmp_path: Path
) -> AsyncIterator[sqlite3.Connection]:
    path = tmp_path / "gemini-index.sqlite"
    await build_index(materials_dir, path, FakeEmbedder(GEMINI_EMBEDDING_MODEL))
    conn = connect_index(path)
    yield conn
    conn.close()


async def _post_chat(
    api: FakeGeminiApi,
    index_conn: sqlite3.Connection,
    tmp_path: Path,
    message: str,
    *,
    trace: bool = False,
    thread_id: str | None = None,
) -> list[dict]:
    settings = AgentSettings(
        llm_provider="gemini",
        openai_api_key="",
        gemini_api_key="gemini-fake-key",
        answer_agent_model_name=_MODEL_NAME,
        chat_db_path=str(tmp_path / "chat.sqlite"),
        materials_dir=str(tmp_path / "materials"),
        quri_trace=trace,
        quri_trace_file=str(tmp_path / "traces.jsonl"),
    )
    client = genai.Client(
        api_key=settings.gemini_api_key,
        http_options=types.HttpOptions(httpx_async_client=httpx.AsyncClient(transport=api)),
    )
    app = create_app(settings, index_conn=index_conn, llm_provider=GeminiLlmProvider(client))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost") as c:
        response = await c.post(
            "/v1/chat",
            json={"message": message, "request_token": _REQUEST_TOKEN, "thread_id": thread_id},
        )
    assert response.status_code == 200
    return parse_sse_events(response.text)


class TestGeminiChat:
    @pytest.mark.parametrize(
        ("name", "keyword", "vector"),
        [("keyword_search", "1", "0"), ("vector_search", "0", "1")],
        ids=["キーワードのみ", "ベクトルのみ"],
    )
    async def test_有効な検索ツールだけで検索して回答できる(
        self,
        gemini_index_conn: sqlite3.Connection,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        name: str,
        keyword: str,
        vector: str,
    ) -> None:
        monkeypatch.setenv("KEYWORD_SEARCH_ENABLED", keyword)
        monkeypatch.setenv("VECTOR_SEARCH_ENABLED", vector)
        api = FakeGeminiApi(
            [
                _stream(
                    _model_turn(
                        {"functionCall": {"name": name, "args": {"query": "パーセプトロン"}}}
                    )
                ),
                _stream(_model_turn({"text": "回答"})),
            ]
        )

        events = await _post_chat(api, gemini_index_conn, tmp_path, "質問")

        assert events[-1] == {"type": "finish", "reason": "stop"}
        responses = [
            part["functionResponse"]
            for content in api.generate_requests[1]["contents"]
            for part in content["parts"]
            if "functionResponse" in part
        ]
        assert [response["name"] for response in responses] == [name]
        assert NN_TEXT in json.dumps(responses[0]["response"], ensure_ascii=False)
        assert bool(api.embed_requests) is (vector == "1")

    @pytest.mark.parametrize(
        ("keyword", "vector", "expected"),
        [
            ("1", "1", {"keyword_search", "vector_search"}),
            ("1", "0", {"keyword_search"}),
            ("0", "1", {"vector_search"}),
            ("0", "0", set()),
        ],
        ids=["両方有効", "キーワードのみ", "ベクトルのみ", "両方無効"],
    )
    async def test_環境変数で有効な検索ツールだけをモデルに公開する(
        self,
        gemini_index_conn: sqlite3.Connection,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        keyword: str,
        vector: str,
        expected: set[str],
    ) -> None:
        monkeypatch.setenv("KEYWORD_SEARCH_ENABLED", keyword)
        monkeypatch.setenv("VECTOR_SEARCH_ENABLED", vector)
        api = FakeGeminiApi([_stream(_model_turn({"text": "回答"}))])

        events = await _post_chat(api, gemini_index_conn, tmp_path, "質問")

        assert events[-1] == {"type": "finish", "reason": "stop"}
        declarations = [
            declaration["name"]
            for tool in api.generate_requests[0]["tools"]
            for declaration in tool["functionDeclarations"]
        ]
        assert set(declarations) == expected | {"record_answer_basis"}
        if not expected:
            assert "Course material search is disabled" in json.dumps(api.generate_requests[0])

    async def test_上限の適用順を環境変数で切り替えて検索結果をモデルに渡す(
        self, gemini_index_conn: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("RETRIEVAL_DEDUPLICATE_ACROSS_CALLS", "0")
        results = []
        for deduplicate, limit_first in (("0", "0"), ("1", "0"), ("1", "1")):
            monkeypatch.setenv("VECTOR_SEARCH_DEDUPLICATE_BLOCKS", deduplicate)
            monkeypatch.setenv("VECTOR_SEARCH_LIMIT_CHUNKS_BEFORE_DEDUPLICATION", limit_first)
            api = FakeGeminiApi(
                [
                    _stream(
                        _model_turn(
                            {
                                "functionCall": {
                                    "name": "vector_search",
                                    "args": {"query": "パーセプトロン"},
                                }
                            }
                        )
                    ),
                    _stream(_model_turn({"text": "回答"})),
                ]
            )
            events = await _post_chat(api, gemini_index_conn, tmp_path, "質問", trace=True)
            assert events[-1] == {"type": "finish", "reason": "stop"}
            responses = [
                part["functionResponse"]
                for content in api.generate_requests[1]["contents"]
                for part in content["parts"]
                if "functionResponse" in part
            ]
            assert [response["name"] for response in responses] == ["vector_search"]
            trace = json.loads(
                (tmp_path / "traces.jsonl").read_text(encoding="utf-8").splitlines()[-1]
            )
            ids = [row["block_id"] for row in trace["tool_calls"][0]["results"]]
            assert json.dumps(responses[0]["response"], ensure_ascii=False).count(
                "[quri:source:"
            ) == len(ids)
            results.append(ids)

        legacy, dedup_first, limit_first = results
        assert len(legacy) == 5
        assert limit_first == list(dict.fromkeys(legacy))
        assert len(limit_first) < len(dedup_first)
        assert len(dedup_first) == len(set(dedup_first))

    async def test_同じチャットの次の質問では再び本文をモデルに渡す(
        self, gemini_index_conn: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("RETRIEVAL_DEDUPLICATE_ACROSS_CALLS", "1")

        def api_for_question() -> FakeGeminiApi:
            return FakeGeminiApi(
                [
                    _stream(
                        _model_turn(
                            {
                                "functionCall": {
                                    "name": "keyword_search",
                                    "args": {"query": "パーセプトロン"},
                                }
                            }
                        )
                    ),
                    _stream(_model_turn({"text": "回答"})),
                ]
            )

        first = api_for_question()
        await _post_chat(first, gemini_index_conn, tmp_path, "最初の質問")
        with sqlite3.connect(tmp_path / "chat.sqlite") as conn:
            thread_id = conn.execute("SELECT external_id FROM threads").fetchone()[0]

        second = api_for_question()
        events = await _post_chat(
            second, gemini_index_conn, tmp_path, "次の質問", thread_id=thread_id
        )

        assert events[-1] == {"type": "finish", "reason": "stop"}
        responses = [
            part["functionResponse"]
            for content in second.generate_requests[1]["contents"]
            for part in content["parts"]
            if "functionResponse" in part
        ]
        assert len(responses) == 1
        assert NN_TEXT in json.dumps(responses[0]["response"], ensure_ascii=False)
        assert "Matched again" not in json.dumps(responses[0]["response"])

    @pytest.mark.parametrize("enabled", [False, True], ids=["従来", "重複省略"])
    async def test_検索呼び出し間の重複省略を環境変数で切り替える(
        self,
        gemini_index_conn: sqlite3.Connection,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        enabled: bool,
    ) -> None:
        monkeypatch.setenv("RETRIEVAL_DEDUPLICATE_ACROSS_CALLS", "1" if enabled else "0")
        monkeypatch.setenv("VECTOR_SEARCH_DEDUPLICATE_BLOCKS", "1")
        api = FakeGeminiApi(
            [
                _stream(
                    _model_turn(
                        {
                            "functionCall": {
                                "name": "keyword_search",
                                "args": {"query": "パーセプトロン"},
                            }
                        }
                    )
                ),
                _stream(
                    _model_turn(
                        {
                            "functionCall": {
                                "name": "vector_search",
                                "args": {"query": "パーセプトロン"},
                            }
                        }
                    )
                ),
                _stream(
                    _model_turn(
                        {
                            "functionCall": {
                                "name": "record_answer_basis",
                                "args": {"answer_type": "grounded", "used_source_refs": ["S1"]},
                            }
                        }
                    )
                ),
                _stream(_model_turn({"text": "回答"})),
            ]
        )

        events = await _post_chat(api, gemini_index_conn, tmp_path, "質問", trace=True)

        assert events[-1] == {"type": "finish", "reason": "stop"}
        responses = [
            part["functionResponse"]
            for content in api.generate_requests[2]["contents"]
            for part in content["parts"]
            if "functionResponse" in part
        ]
        assert [response["name"] for response in responses] == ["keyword_search", "vector_search"]
        first, second = [json.dumps(r["response"], ensure_ascii=False) for r in responses]
        assert NN_TEXT in first
        assert (NN_TEXT not in second) is enabled
        assert ("[quri:source:S1] Matched again" in second) is enabled
        trace = json.loads((tmp_path / "traces.jsonl").read_text(encoding="utf-8"))
        assert [call["name"] for call in trace["tool_calls"]] == [
            "keyword_search",
            "vector_search",
        ]
        assert trace["tool_calls"][0]["results"][0]["block_id"] in {
            result["block_id"] for result in trace["tool_calls"][1]["results"]
        }
        assert trace["citations"][0]["block_id"] == trace["tool_calls"][0]["results"][0]["block_id"]

    async def test_環境変数でベクトル検索の重複を切り替えてモデルに渡す(
        self, gemini_index_conn: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        counts = []
        for enabled in ("0", "1"):
            monkeypatch.setenv("VECTOR_SEARCH_DEDUPLICATE_BLOCKS", enabled)
            api = FakeGeminiApi(
                [
                    _stream(
                        _model_turn(
                            {
                                "functionCall": {
                                    "name": "vector_search",
                                    "args": {"query": "パーセプトロン"},
                                }
                            }
                        )
                    ),
                    _stream(_model_turn({"text": "回答"})),
                ]
            )
            await _post_chat(api, gemini_index_conn, tmp_path, "質問")
            responses = [
                part["functionResponse"]
                for content in api.generate_requests[1]["contents"]
                for part in content["parts"]
                if "functionResponse" in part
            ]
            assert [response["name"] for response in responses] == ["vector_search"]
            counts.append(json.dumps(responses[0]["response"], ensure_ascii=False).count(NN_TEXT))

        assert counts[0] > 1
        assert counts[1] == 1

    @pytest.mark.parametrize("trace", [False, True], ids=["トレース無効", "トレース有効"])
    async def test_質問をGeminiで埋め込んで教材を検索し回答が返る(
        self, gemini_index_conn: sqlite3.Connection, tmp_path: Path, trace: bool
    ) -> None:
        api = FakeGeminiApi(
            [
                _stream(
                    _model_turn(
                        {
                            "functionCall": {
                                "name": "vector_search",
                                "args": {"query": "パーセプトロン"},
                            }
                        }
                    )
                ),
                _stream(
                    _model_turn({"text": "パーセプトロンは最も単純なニューラルネットワークです。"})
                ),
            ]
        )

        events = await _post_chat(
            api, gemini_index_conn, tmp_path, "パーセプトロンとは？", trace=trace
        )

        text = "".join(e["delta"] for e in events if e.get("type") == "text-delta")
        assert text == "パーセプトロンは最も単純なニューラルネットワークです。"
        assert events[-1] == {"type": "finish", "reason": "stop"}
        # 質問は検索クエリ用として Gemini で埋め込まれる
        assert [(r["content"]["parts"][0]["text"], r["taskType"]) for r in api.embed_requests] == [
            ("パーセプトロン", "RETRIEVAL_QUERY")
        ]
        # 検索で見つかった教材の本文が、2 回目の生成のときに Gemini へ渡る
        function_responses = [
            part["functionResponse"]
            for content in api.generate_requests[1]["contents"]
            for part in content["parts"]
            if "functionResponse" in part
        ]
        assert [r["name"] for r in function_responses] == ["vector_search"]
        assert "パーセプトロンは最も単純なニューラルネットワークである" in json.dumps(
            function_responses[0]["response"], ensure_ascii=False
        )
        trace_file = tmp_path / "traces.jsonl"
        if trace:
            record = json.loads(trace_file.read_text(encoding="utf-8"))
            assert record["question"] == "パーセプトロンとは？"
            assert record["versions"]["model"] == _MODEL_NAME
            assert record["answer"] == text
            assert record["tool_calls"][0]["name"] == "vector_search"
            assert record["tool_calls"][0]["results"]
            with sqlite3.connect(tmp_path / "chat.sqlite") as conn:
                assert conn.execute(
                    "SELECT 1 FROM sequences s JOIN threads t ON s.thread_id = t.id "
                    "WHERE s.external_id = ? AND t.external_id = ?",
                    (record["sequence_id"], record["thread_id"]),
                ).fetchone() == (1,)
        else:
            assert not trace_file.exists()

    async def test_無料枠のレート制限に達すると応答を生成できなかったエラーになる(
        self, gemini_index_conn: sqlite3.Connection, tmp_path: Path
    ) -> None:
        api = FakeGeminiApi([_RATE_LIMITED])

        events = await _post_chat(api, gemini_index_conn, tmp_path, "パーセプトロンとは？")

        # learning-app はこのコードで「AIの応答を生成できませんでした」と表示する
        error = next(e for e in events if e.get("type") == "error")
        assert error["errorCode"] == "generation_failed"
        assert events[-1] == {"type": "finish", "reason": "error"}

    async def test_質問の埋め込みがレート制限に達しても検索失敗をモデルに伝えて回答は返る(
        self, gemini_index_conn: sqlite3.Connection, tmp_path: Path
    ) -> None:
        api = FakeGeminiApi(
            [
                _stream(
                    _model_turn(
                        {
                            "functionCall": {
                                "name": "vector_search",
                                "args": {"query": "パーセプトロン"},
                            }
                        }
                    )
                ),
                _stream(_model_turn({"text": "教材を検索できませんでした。"})),
            ],
            embed_rate_limited=True,
        )

        events = await _post_chat(api, gemini_index_conn, tmp_path, "パーセプトロンとは？")

        assert events[-1] == {"type": "finish", "reason": "stop"}
        assert "（教材検索でエラーが発生しました）" in json.dumps(
            api.generate_requests[1]["contents"], ensure_ascii=False
        )
