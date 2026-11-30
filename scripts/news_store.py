"""MongoDB persistence for YouTube news metadata, transcripts, and run logs."""
from __future__ import annotations

import hashlib
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

MONGODB_URI_FILE = Path.home() / ".config/youtube-news-monitor/mongodb-uri"
DATABASE_NAME = "Noticias"


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def load_mongodb_uri(uri_file: Path = MONGODB_URI_FILE) -> str:
    """Read the Atlas URI from env or a private file; never log its contents."""
    uri = os.environ.get("YOUTUBE_NEWS_MONGODB_URI", "").strip()
    if not uri and uri_file.is_file():
        uri = uri_file.read_text(encoding="utf-8").strip()
    if not uri:
        raise RuntimeError("YOUTUBE_NEWS_MONGODB_URI is unset and the private URI file is missing")
    if not uri.startswith(("mongodb://", "mongodb+srv://")):
        raise RuntimeError("MongoDB URI must use mongodb:// or mongodb+srv://")
    return uri


class NewsStore:
    """Small repository boundary for the news-monitoring domain."""

    def __init__(self, client: Any | None = None, uri: str | None = None):
        if client is None:
            from pymongo import MongoClient

            client = MongoClient(
                uri or load_mongodb_uri(),
                serverSelectionTimeoutMS=15000,
                connectTimeoutMS=10000,
                appname="youtube-news-monitor",
            )
            client.admin.command("ping")
        self.client = client
        self.db = client[DATABASE_NAME]
        self.db["news"].create_index(
            [("metadata.channel_id", 1), ("metadata.video_id", 1)], unique=True
        )
        self.db["channel_state"].create_index("channel_id", unique=True)
        self.db["run_logs"].create_index("run_id", unique=True)
        self.db["run_logs"].create_index("started_at")

    def load_state(self) -> dict[str, dict[str, str]]:
        return {
            doc["channel_id"]: {
                "last_video_id": doc.get("last_video_id", ""),
                "last_title": doc.get("last_title", ""),
            }
            for doc in self.db["channel_state"].find({}, {"_id": 0})
        }

    def save_state(self, state: dict[str, dict[str, str]]) -> None:
        for channel_id, data in state.items():
            self.db["channel_state"].update_one(
                {"channel_id": channel_id},
                {"$set": {"channel_id": channel_id, **data, "updated_at": utcnow()}},
                upsert=True,
            )

    def save_transcript(
        self,
        channel_id: str,
        channel: dict[str, str],
        video_id: str,
        title: str,
        video_url: str,
        transcript: str,
        run_id: str,
    ) -> dict[str, Any]:
        now = utcnow()
        metadata = {
            "channel_id": channel_id,
            "channel_label": channel["label"],
            "channel_url": channel["url"],
            "video_id": video_id,
            "title": title,
            "url": video_url,
            "retrieved_at": now,
        }
        transcript_doc = {
            "text": transcript,
            "character_count": len(transcript),
            "sha256": hashlib.sha256(transcript.encode("utf-8")).hexdigest(),
            "retrieved_at": now,
        }
        key = {"metadata.channel_id": channel_id, "metadata.video_id": video_id}
        self.db["news"].update_one(
            key,
            {
                "$set": {
                    "metadata": metadata,
                    "transcript": transcript_doc,
                    "summary": None,
                    "summary_status": "pending",
                    "summary_model": None,
                    "delivery_status": "pending",
                    "run_id": run_id,
                    "updated_at": now,
                },
                "$setOnInsert": {"created_at": now},
            },
            upsert=True,
        )
        doc = self.get_news(channel_id, video_id)
        if not doc or doc.get("transcript", {}).get("text") != transcript:
            raise RuntimeError("MongoDB did not return the transcript that was just stored")
        return doc

    def get_news(self, channel_id: str, video_id: str) -> dict[str, Any] | None:
        return self.db["news"].find_one(
            {"metadata.channel_id": channel_id, "metadata.video_id": video_id},
            {"_id": 0},
        )

    def save_source_validation(
        self,
        channel_id: str,
        video_id: str,
        sources: list[dict[str, Any]],
        notes: str,
    ) -> None:
        result = self.db["news"].update_one(
            {"metadata.channel_id": channel_id, "metadata.video_id": video_id},
            {
                "$set": {
                    "source_validation": {
                        "status": "pending",
                        "checked_at": utcnow(),
                        "sources": sources,
                        "source_count": len(sources),
                        "notes": notes,
                    }
                }
            },
        )
        if result.matched_count != 1:
            raise RuntimeError("Cannot save source validation: news document is missing")

    def save_source_validation_summary(
        self, channel_id: str, video_id: str, summary: str, run_id: str
    ) -> None:
        result = self.db["news"].update_one(
            {"metadata.channel_id": channel_id, "metadata.video_id": video_id},
            {
                "$set": {
                    "source_validation.summary": summary,
                    "source_validation.summary_status": "complete",
                    "source_validation.summary_provider": "openai",
                    "source_validation.summary_model": "gpt-6-luna",
                    "source_validation.summarized_at": utcnow(),
                    "source_validation.run_id": run_id,
                }
            },
        )
        if result.matched_count != 1:
            raise RuntimeError("Cannot save source validation summary: news document is missing")

    def save_summary(self, channel_id: str, video_id: str, summary: str, run_id: str) -> None:
        result = self.db["news"].update_one(
            {"metadata.channel_id": channel_id, "metadata.video_id": video_id},
            {
                "$set": {
                    "summary": summary,
                    "summary_status": "complete",
                    "summary_provider": "openai",
                    "summary_model": "gpt-6-luna",
                    "summarized_at": utcnow(),
                    "delivery_status": "pending",
                    "run_id": run_id,
                }
            },
        )
        if result.matched_count != 1:
            raise RuntimeError("Cannot save summary: source news document is missing")

    def mark_delivered(self, channel_id: str, video_id: str) -> None:
        result = self.db["news"].update_one(
            {"metadata.channel_id": channel_id, "metadata.video_id": video_id},
            {"$set": {"delivery_status": "sent", "sent_at": utcnow()}},
        )
        if result.matched_count != 1:
            raise RuntimeError("Cannot mark delivery: source news document is missing")

    def save_run_log(self, run: dict[str, Any]) -> None:
        self.db["run_logs"].update_one(
            {"run_id": run["run_id"]}, {"$set": run}, upsert=True
        )
