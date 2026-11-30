import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from scripts.news_store import NewsStore, load_mongodb_uri


def get_nested(document, dotted):
    value = document
    for part in dotted.split("."):
        if not isinstance(value, dict) or part not in value:
            return None
        value = value[part]
    return value


class FakeCollection:
    def __init__(self):
        self.docs = []
        self.indexes = []

    def create_index(self, keys, **kwargs):
        self.indexes.append((keys, kwargs))

    def find(self, query, projection=None):
        return list(self.docs)

    def find_one(self, query, projection=None):
        return next((d.copy() for d in self.docs if all(get_nested(d, k) == v for k, v in query.items())), None)

    def update_one(self, query, update, upsert=False):
        doc = next((d for d in self.docs if all(get_nested(d, k) == v for k, v in query.items())), None)
        inserted = doc is None
        if inserted and upsert:
            doc = {}
            for key, value in query.items():
                cursor = doc
                parts = key.split(".")
                for part in parts[:-1]:
                    cursor = cursor.setdefault(part, {})
                cursor[parts[-1]] = value
            self.docs.append(doc)
        if doc is None:
            return type("Result", (), {"matched_count": 0})()
        for key, value in update.get("$set", {}).items():
            cursor = doc
            parts = key.split(".")
            for part in parts[:-1]:
                cursor = cursor.setdefault(part, {})
            cursor[parts[-1]] = value
        if inserted:
            for key, value in update.get("$setOnInsert", {}).items():
                doc[key] = value
        return type("Result", (), {"matched_count": 0 if inserted else 1})()


class FakeDatabase(dict):
    def __missing__(self, key):
        self[key] = FakeCollection()
        return self[key]


class FakeClient(dict):
    def __init__(self):
        super().__init__()
        self.admin = type("Admin", (), {"command": lambda self, command: {"ok": 1}})()

    def __missing__(self, key):
        self[key] = FakeDatabase()
        return self[key]


class NewsStoreTests(unittest.TestCase):
    def test_private_file_uri_fallback_and_env_precedence(self):
        with TemporaryDirectory() as tmp:
            uri_file = Path(tmp) / "mongodb-uri"
            uri_file.write_text("mongodb+srv://file-user:private@cluster.example")
            with patch.dict(os.environ, {}, clear=True):
                self.assertEqual(load_mongodb_uri(uri_file), "mongodb+srv://file-user:private@cluster.example")
            with patch.dict(os.environ, {"YOUTUBE_NEWS_MONGODB_URI": "mongodb://env-user:private@localhost"}):
                self.assertEqual(load_mongodb_uri(uri_file), "mongodb://env-user:private@localhost")

    def test_full_transcript_metadata_summary_and_delivery_persist(self):
        store = NewsStore(client=FakeClient())
        transcript = "Transcrição completa " * 300
        channel = {"label": "Canal de teste", "url": "https://youtube.com/@test", "emoji": "🗞️"}
        doc = store.save_transcript("test", channel, "video-1", "Título", "https://youtu.be/video-1", transcript, "run-1")
        self.assertEqual(doc["transcript"]["text"], transcript)
        self.assertEqual(doc["transcript"]["character_count"], len(transcript))
        self.assertEqual(doc["metadata"]["channel_label"], "Canal de teste")
        store.save_summary("test", "video-1", "Resumo fiel.", "run-1")
        self.assertEqual(store.get_news("test", "video-1")["summary_model"], "gpt-6-luna")
        store.mark_delivered("test", "video-1")
        self.assertEqual(store.get_news("test", "video-1")["delivery_status"], "sent")

    def test_state_and_complete_run_log_persist(self):
        store = NewsStore(client=FakeClient())
        expected = {"test": {"last_video_id": "video-2", "last_title": "Título"}}
        store.save_state(expected)
        self.assertEqual(store.load_state(), expected)
        store.save_run_log({"run_id": "run-2", "full_log": "linha 1\nlinha 2", "status": "ok"})
        self.assertEqual(store.db["run_logs"].find_one({"run_id": "run-2"})["full_log"], "linha 1\nlinha 2")


    def test_independent_source_notes_and_summary_persist_without_mislabeling_as_transcript(self):
        store = NewsStore(client=FakeClient())
        channel = {"label": "Canal de teste", "url": "https://youtube.com/@test", "emoji": "🗞️"}
        store.save_transcript("test", channel, "video-6", "Título", "https://youtu.be/video-6", "legenda completa", "run-3")
        sources = [{"publisher": "Fonte independente", "url": "https://example.org/story", "published_at": "2026-11-18"}]
        notes = "Fonte relata custos e automação, com resultados mistos em produtividade."
        store.save_source_validation("test", "video-6", sources, notes)
        doc = store.get_news("test", "video-6")
        self.assertEqual(doc["transcript"]["text"], "legenda completa")
        self.assertEqual(doc["source_validation"]["notes"], notes)
        store.save_source_validation_summary("test", "video-6", "Checagem resumida.", "run-3")
        self.assertEqual(store.get_news("test", "video-6")["source_validation"]["summary_model"], "gpt-6-luna")


if __name__ == "__main__":
    unittest.main()
