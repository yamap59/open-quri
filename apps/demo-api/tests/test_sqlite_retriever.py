"""SqliteKeywordRetriever / SqliteVectorRetriever のテスト"""

import sqlite3
from pathlib import Path

import pytest

from src.infrastructure.index_builder import block_uuid, material_uuid
from src.infrastructure.index_db import (
    EmbeddingModel,
    IndexEmbeddingModelMismatchError,
    IndexNotFoundError,
    IndexSchemaMismatchError,
    connect_index,
    create_index_schema,
    ensure_index_embedding_model,
)
from src.infrastructure.retrieval.sqlite_retriever import (
    SqliteKeywordRetriever,
    SqliteVectorRetriever,
    _embedding_to_blob,
)
from tests.conftest import FAKE_EMBEDDING_MODEL, NN_TEXT, FakeEmbedder


class TestSqliteKeywordRetriever:
    async def test_キーワード一致ブロックを完全なフィールドで返す(
        self, index_conn: sqlite3.Connection
    ) -> None:
        retriever = SqliteKeywordRetriever(index_conn)

        results = await retriever.search("パーセプトロン")

        assert len(results) >= 1
        block = results[0]
        expected_material_id = material_uuid("ml-basics", "nn", "nn.txt")
        assert block.material_id == expected_material_id
        assert block.block_id == block_uuid(expected_material_id, 1)
        assert "パーセプトロン" in block.content
        assert block.title == "NN 講義ノート"
        assert block.retrieval_source == "keyword"
        assert block.score == 1.0
        assert block.visible is True
        assert block.source_uri == "nn.txt"
        assert block.course_slug == "ml-basics"
        assert block.lecture_slug == "nn"
        assert block.page_number is None

    async def test_複数トークンは_OR_マッチしヒット数の多いブロックが先になる(
        self, index_conn: sqlite3.Connection
    ) -> None:
        retriever = SqliteKeywordRetriever(index_conn)

        results = await retriever.search("畳み込み 画像認識")

        assert len(results) >= 1
        top = results[0]
        # 両方のトークンを含む CNN ブロックが先頭に来る
        assert "畳み込み" in top.content
        assert "画像認識" in top.content
        assert top.lecture_slug == "cv"

    async def test_ダブルクォートのフレーズは語順を保持して一致する(
        self, index_conn: sqlite3.Connection
    ) -> None:
        retriever = SqliteKeywordRetriever(index_conn)

        match = await retriever.search('"gradient descent"')
        reversed_phrase = await retriever.search('"descent gradient"')

        assert len(match) >= 1
        assert "gradient descent" in match[0].content
        assert reversed_phrase == []

    async def test_コーススコープ外のブロックは返らずフォールバックもしない(
        self, index_conn: sqlite3.Connection
    ) -> None:
        retriever = SqliteKeywordRetriever(index_conn)

        results = await retriever.search("ニューラル", course_slug="stats")

        assert results == []

    async def test_講義スコープで教材が絞り込まれる(self, index_conn: sqlite3.Connection) -> None:
        retriever = SqliteKeywordRetriever(index_conn)

        results = await retriever.search("ニューラル", course_slug="ml-basics", lecture_slug="nn")

        assert len(results) >= 1
        assert all(b.lecture_slug == "nn" for b in results)

    async def test_ヒットゼロ件では空リストを返す(self, index_conn: sqlite3.Connection) -> None:
        retriever = SqliteKeywordRetriever(index_conn)

        assert await retriever.search("存在しないトピック九十九") == []

    async def test_空クエリでは空リストを返す(self, index_conn: sqlite3.Connection) -> None:
        retriever = SqliteKeywordRetriever(index_conn)

        assert await retriever.search("   ") == []

    async def test_非公開教材も検索結果には含まれ_visible_フラグで区別される(
        self, index_conn: sqlite3.Connection
    ) -> None:
        # 検索層では visible フィルタを行わない（出典表示の境界はエンジン側）。
        # matsuolab/quri の infra/CLAUDE.md "Chat RAG: visible Semantics" 参照。
        retriever = SqliteKeywordRetriever(index_conn)

        results = await retriever.search("シークレットキーワード")

        assert len(results) == 1
        assert results[0].visible is False


class TestSqliteVectorRetriever:
    async def test_重複除去後に上限まで異なるブロックを返す(self) -> None:
        conn = sqlite3.connect(":memory:", check_same_thread=False)
        conn.row_factory = sqlite3.Row
        try:
            create_index_schema(conn, embedding_model=FAKE_EMBEDDING_MODEL)
            conn.execute("INSERT INTO courses (slug, title) VALUES ('course', '講座')")
            conn.execute(
                "INSERT INTO lectures (course_slug, slug, title) VALUES ('course', 'lecture', '講義')"
            )
            conn.execute(
                "INSERT INTO materials (id, course_slug, lecture_slug, title, file_name) "
                "VALUES ('00000000-0000-0000-0000-000000000010', "
                "'course', 'lecture', '教材', 'file.txt')"
            )
            block_ids = (
                "00000000-0000-0000-0000-000000000001",
                "00000000-0000-0000-0000-000000000002",
            )
            for number, block_id in enumerate(block_ids):
                conn.execute(
                    "INSERT INTO blocks (id, material_id, block_number, content) "
                    "VALUES (?, '00000000-0000-0000-0000-000000000010', ?, ?)",
                    (block_id, number, f"本文{number}"),
                )
            embedder = FakeEmbedder()
            query_embedding = await embedder.embed("検索語")
            other_axis = query_embedding.index(0.0)
            lower_embedding = query_embedding.copy()
            lower_embedding[other_axis] = 1.0
            for block_id, idx, embedding in (
                (block_ids[0], 1, query_embedding),
                (block_ids[0], 2, lower_embedding),
                (block_ids[1], 1, [0.0] * len(query_embedding)),
            ):
                conn.execute(
                    "INSERT INTO chunks (block_id, chunk_idx, chunk_text, embedding) "
                    "VALUES (?, ?, '本文', ?)",
                    (block_id, idx, _embedding_to_blob(embedding)),
                )
            retriever = SqliteVectorRetriever(conn, embedder, top_k=2, deduplicate_blocks=True)

            results = await retriever.search("検索語")

            assert [str(block.block_id) for block in results] == list(block_ids)
            assert results[0].score == pytest.approx(1.0)
            assert results[1].score == 0.0

            legacy = await SqliteVectorRetriever(conn, embedder, top_k=2).search("検索語")
            assert [str(block.block_id) for block in legacy] == [block_ids[0], block_ids[0]]
            assert legacy[0].score > legacy[1].score > results[1].score

            top_chunks = await SqliteVectorRetriever(
                conn,
                embedder,
                top_k=2,
                deduplicate_blocks=True,
                limit_chunks_before_deduplication=True,
            ).search("検索語")
            assert [str(block.block_id) for block in top_chunks] == [block_ids[0]]
            assert top_chunks[0].score == pytest.approx(1.0)

            top_chunks_all = await SqliteVectorRetriever(
                conn,
                embedder,
                top_k=5,
                deduplicate_blocks=True,
                limit_chunks_before_deduplication=True,
            ).search("検索語")
            assert [str(block.block_id) for block in top_chunks_all] == list(block_ids)
            assert [block.score for block in top_chunks_all] == pytest.approx([1.0, 0.0])

            no_dedup = await SqliteVectorRetriever(
                conn, embedder, top_k=2, limit_chunks_before_deduplication=True
            ).search("検索語")
            assert no_dedup == legacy

            empty_top_chunks = await SqliteVectorRetriever(
                conn,
                embedder,
                top_k=0,
                deduplicate_blocks=True,
                limit_chunks_before_deduplication=True,
            ).search("検索語")
            assert empty_top_chunks == []

            limited = await SqliteVectorRetriever(
                conn, embedder, top_k=5, deduplicate_blocks=True
            ).search("検索語")
            assert [str(block.block_id) for block in limited] == list(block_ids)

            empty = await SqliteVectorRetriever(
                conn, embedder, top_k=0, deduplicate_blocks=True
            ).search("検索語")
            assert empty == []

            scoped_out = await retriever.search("検索語", course_slug="別の講座")
            assert scoped_out == []
        finally:
            conn.close()

    async def test_類似ブロックがスコア降順で返る(self, index_conn: sqlite3.Connection) -> None:
        retriever = SqliteVectorRetriever(index_conn, FakeEmbedder(), top_k=3)

        # フェイク埋め込みはトライグラム重なりベースのため、教材文と十分に
        # 重なるクエリで「最も近いブロックが先頭に来る」ことを検証する
        results = await retriever.search("ベイズの定理は事前確率と尤度から事後確率を計算する")

        assert len(results) >= 1
        top = results[0]
        assert top.retrieval_source == "vector"
        assert "ベイズの定理" in top.content
        assert top.lecture_slug == "prob"
        scores = [b.score for b in results]
        assert scores == sorted(scores, reverse=True)

    async def test_チャンク一致がブロック全文に展開される(
        self, index_conn: sqlite3.Connection
    ) -> None:
        # NN_TEXT は 1 ブロック（512 トークン以内）だが、チャンク（150 トークン）には
        # 複数に分割される。返る content はチャンクではなくブロック全文であること。
        retriever = SqliteVectorRetriever(index_conn, FakeEmbedder(), top_k=5)

        results = await retriever.search("パーセプトロンと誤差逆伝播法")

        nn_material_id = material_uuid("ml-basics", "nn", "nn.txt")
        nn_blocks = [b for b in results if b.material_id == nn_material_id]
        assert len(nn_blocks) >= 1
        assert nn_blocks[0].content == NN_TEXT

        chunk_count = index_conn.execute(
            "SELECT COUNT(*) FROM chunks WHERE block_id = ?",
            (str(nn_blocks[0].block_id),),
        ).fetchone()[0]
        assert chunk_count >= 2, "前提: ブロックは複数チャンクに分割されていること"

    async def test_スコープ外のチャンクは返らずフォールバックもしない(
        self, index_conn: sqlite3.Connection
    ) -> None:
        retriever = SqliteVectorRetriever(index_conn, FakeEmbedder(), top_k=3)

        results = await retriever.search(
            "ニューラルネットワーク", course_slug="stats", lecture_slug="prob"
        )

        assert all(b.course_slug == "stats" for b in results)

    async def test_top_k_で件数が制限される(self, index_conn: sqlite3.Connection) -> None:
        retriever = SqliteVectorRetriever(index_conn, FakeEmbedder(), top_k=2)

        results = await retriever.search("学習")

        assert len(results) <= 2


class TestConnectIndex:
    def test_索引ファイルが存在しない場合は作り方を案内するエラーになる(
        self, tmp_path: Path
    ) -> None:
        missing = tmp_path / "index.sqlite"

        with pytest.raises(IndexNotFoundError) as exc_info:
            connect_index(missing)

        assert str(missing) in str(exc_info.value)
        assert "build_index.py" in str(exc_info.value)

    def test_スキーマバージョン不一致の場合は作り直しを案内するエラーになる(
        self, tmp_path: Path
    ) -> None:
        path = tmp_path / "index.sqlite"
        conn = sqlite3.connect(path)
        conn.execute("CREATE TABLE index_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        conn.execute("INSERT INTO index_meta VALUES ('schema_version', '0')")
        conn.commit()
        conn.close()

        with pytest.raises(IndexSchemaMismatchError) as exc_info:
            connect_index(path)

        assert "作り直して" in str(exc_info.value)

    def test_index_meta_を持たない_sqlite_ファイルも不一致エラーになる(
        self, tmp_path: Path
    ) -> None:
        path = tmp_path / "index.sqlite"
        conn = sqlite3.connect(path)
        conn.execute("CREATE TABLE other (id INTEGER)")
        conn.commit()
        conn.close()

        with pytest.raises(IndexSchemaMismatchError):
            connect_index(path)


class TestEnsureIndexEmbeddingModel:
    def test_索引と同じ埋め込みモデルなら通る(self, index_conn: sqlite3.Connection) -> None:
        ensure_index_embedding_model(index_conn, FAKE_EMBEDDING_MODEL)  # 例外なし

    def test_埋め込みモデルが違う場合は両方のモデル名と直し方を示すエラーになる(
        self, index_conn: sqlite3.Connection
    ) -> None:
        gemini = EmbeddingModel(name="gemini-embedding-001", dimensions=768)

        with pytest.raises(IndexEmbeddingModelMismatchError) as exc_info:
            ensure_index_embedding_model(index_conn, gemini)

        message = str(exc_info.value)
        assert "fake-trigram" in message
        assert "gemini-embedding-001" in message
        assert "LLM_PROVIDER" in message
        assert "build_index.py" in message

    def test_同じモデル名でも次元数が違えばエラーになる(
        self, index_conn: sqlite3.Connection
    ) -> None:
        other_dimensions = EmbeddingModel(
            name=FAKE_EMBEDDING_MODEL.name, dimensions=FAKE_EMBEDDING_MODEL.dimensions * 2
        )

        with pytest.raises(IndexEmbeddingModelMismatchError):
            ensure_index_embedding_model(index_conn, other_dimensions)
