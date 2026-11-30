import json
import os
import subprocess
import tempfile
import io
import unittest
from types import SimpleNamespace
from pathlib import Path
from contextlib import redirect_stdout
from unittest.mock import patch

from scripts import monitor_channel as monitor


class FakeStore:
    def __init__(self, transcript):
        self.doc = {
            "metadata": {"title": "Título vindo do MongoDB"},
            "transcript": {"text": transcript},
        }
        self.saved_summary = None

    def save_transcript(self, channel_id, channel, video_id, title, video_url, transcript, run_id):
        self.doc["metadata"].update({"channel_id": channel_id, "video_id": video_id, "title": title, "url": video_url})
        self.doc["transcript"]["text"] = transcript
        return self.doc

    def get_news(self, channel_id, video_id):
        return self.doc

    def save_summary(self, channel_id, video_id, summary, run_id):
        self.saved_summary = summary

    def save_source_validation_summary(self, channel_id, video_id, summary, run_id):
        self.doc.setdefault("source_validation", {})["summary"] = summary


class MonitorTests(unittest.TestCase):
    def test_summary_reads_persisted_title_and_transcript(self):
        source = "transcrição que estava salva no MongoDB"
        store = FakeStore(source)
        with patch.object(monitor, "summarize", return_value="Resumo dos fatos.") as summarize:
            result = monitor.summarize_from_mongodb(store, "auvpcapital", "video-3")
        self.assertEqual(result, "Resumo dos fatos.")
        summarize.assert_called_once_with("Título vindo do MongoDB", source, "auvpcapital", "video-3")
        self.assertEqual(store.saved_summary, "Resumo dos fatos.")

    def test_luna_cli_uses_bundled_openclaw_node_and_checks_effective_model(self):
        payload = {"status": "ok", "result": {"payloads": [{"text": "Resumo fiel."}], "meta": {"agentMeta": {"model": "gpt-6-luna"}}}}
        captured = {}
        def fake_run(args, **kwargs):
            captured["args"] = args
            message_file = args[args.index("--message-file") + 1]
            captured["prompt"] = Path(message_file).read_text(encoding="utf-8")
            captured["mode"] = Path(message_file).stat().st_mode & 0o777
            return SimpleNamespace(stdout=json.dumps(payload), returncode=0, stderr="")
        long_transcript = "transcrição integral " * 1000
        with patch.object(monitor.subprocess, "run", side_effect=fake_run):
            result = monitor.summarize("Título", long_transcript, "test", "video-4")
        self.assertEqual(result, "Resumo fiel.")
        args = captured["args"]
        self.assertEqual(args[0], os.path.expanduser("~/.local/share/openclaw-runtime/bin/node"))
        self.assertEqual(args[1], os.path.expanduser("~/.local/share/openclaw-app/node_modules/openclaw/dist/index.js"))
        self.assertIn("openai/gpt-6-luna", args)
        self.assertEqual(args[args.index("--thinking") + 1], "low")
        self.assertEqual(captured["mode"], 0o600)
        self.assertIn(long_transcript, captured["prompt"])

    def test_summarization_failure_does_not_create_transcript_snippet_as_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            transcript_file = os.path.join(tmp, "transcript.vtt")
            with open(transcript_file, "w", encoding="utf-8") as f:
                f.write("WEBVTT\n\n00:00:00.000 --> 00:00:01.000\nTexto da transcrição de teste.\n")
            store = FakeStore("Texto da transcrição de teste.")
            monitor.RUN_CONTEXT.clear()
            with patch.object(monitor.sys, "argv", ["monitor_channel.py", "auvpcapital"]), \
                 patch.object(monitor, "get_latest_video", return_value=("video-5", "Título", "https://youtu.be/video-5")), \
                 patch.object(monitor, "load_state", return_value={}), \
                 patch.object(monitor, "get_subtitles", return_value=transcript_file), \
                 patch.object(monitor, "get_store", return_value=store), \
                 patch.object(monitor, "summarize_from_mongodb", side_effect=RuntimeError("Luna indisponível")), \
                 patch.object(monitor, "send_telegram") as send, \
                 patch.object(monitor, "save_state") as save_state:
                with self.assertRaisesRegex(RuntimeError, "vídeo mantido pendente"):
                    monitor.main()
        send.assert_not_called()
        save_state.assert_not_called()


    def test_run_logs_capture_all_script_output(self):
        saved = {}
        with patch.object(monitor, "main", side_effect=lambda: print("log-line-one\nlog-line-two")), \
             patch.object(monitor, "persist_run_log", side_effect=lambda record: saved.update(record)):
            output = io.StringIO()
            with redirect_stdout(output):
                code = monitor.run_logged()
        self.assertEqual(code, 0)
        self.assertIn("log-line-one\nlog-line-two", saved["full_log"])
        self.assertEqual(saved["status"], "ok")
        self.assertEqual(output.getvalue(), saved["full_log"])

    def test_redaction_removes_tokens_from_persisted_logs(self):
        token = "123456789:telegram-secret-value"
        mongo_uri = "mongodb+srv://db-user:db-secret@cluster.example"
        with patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN_YASMIN": token}), \
             patch.object(monitor, "load_mongodb_uri", return_value=mongo_uri):
            result = monitor.redact_sensitive(f"{token} {mongo_uri} https://api.telegram.org/bot{token}/sendMessage")
        self.assertNotIn(token, result)
        self.assertNotIn(mongo_uri, result)
        self.assertIn("[REDACTED]", result)


    def test_source_validation_summary_uses_notes_from_mongodb(self):
        store = FakeStore("video transcript ignored for this check")
        store.doc["metadata"]["title"] = "Título sob checagem"
        store.doc["source_validation"] = {"notes": "Notas verificadas de duas fontes externas."}
        with patch.object(monitor, "summarize", return_value="Há suporte parcial para a manchete.") as summarize:
            result = monitor.summarize_source_validation_from_mongodb(store, "ancap_su", "video-1")
        self.assertEqual(result, "Há suporte parcial para a manchete.")
        summarize.assert_called_once_with("Checagem independente: Título sob checagem", "Notas verificadas de duas fontes externas.", "ancap_su", "video-1-crosscheck")


if __name__ == "__main__":
    unittest.main()
