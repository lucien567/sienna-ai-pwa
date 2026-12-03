import json
from pathlib import Path
import tempfile
import unittest

from server.memory_transfer import MemoryTransfer
from server.storage import ChatStorage


class MemoryTransferTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.storage = ChatStorage(Path(temp.name) / "test.db")
        self.transfer = MemoryTransfer(self.storage)

    def test_preview_roundtrip_and_scoped_rollback(self):
        self.storage.bind_conversation("main", "codex", "codex")
        self.storage.save_context_state("main", {"summary": "原摘要"})
        self.storage.save_message("main", "sienna", "codex", "user", "原对话", [])
        native = self.storage.create_memory("原记忆")
        long = {"content": " 开始\n" + "日记" * 1800 + "\n\n", "occurred_at": "2021-04-08",
                "sources": [{"speaker": "Sienna", "text": "原话"}], "metadata": {"tags": ["日记"]}}
        other = {**long, "occurred_at": "2021-04-09"}
        job = self.transfer.preview(json.dumps([long, long, other, {}]).encode())
        self.assertEqual((job["total"], job["valid"], job["duplicates"], job["invalid"]), (4, 2, 1, 1))
        self.assertEqual(len(self.transfer.export()["memories"]), 1)
        done = self.transfer.advance(job["id"])
        self.assertEqual(done["inserted"], 2)
        exported = self.transfer.export()
        migrated = [record for record in exported["memories"] if record["content"] == long["content"]]
        self.assertEqual(len(migrated), 2)
        self.assertEqual(migrated[0]["sources"], long["sources"])
        self.assertEqual(migrated[0]["metadata"], long["metadata"])
        self.assertEqual(self.transfer.preview(json.dumps(exported).encode())["duplicates"], 3)
        backup = self.transfer.backup(job["id"])
        self.assertEqual([row["content"] for row in backup["memories"]], ["原记忆"])
        self.assertEqual(self.transfer.rollback(job["id"])["rolled_back"], 2)
        self.assertIsNotNone(self.storage.read_memory(native["id"]))
        self.assertEqual(self.storage.history("main", 0, 10)[0]["text"], "原对话")
        self.assertEqual(json.loads(self.storage.get_conversation("main")["context_state"]), {"summary": "原摘要"})

    def test_resume_failed_batch_and_skip_duplicate_inserted_after_preview(self):
        records = [{"content": f"记录 {i}", "occurred_at": "2021-04-08"} for i in range(25)]
        data = json.dumps(records).encode()
        first = self.transfer.preview(data)
        second = self.transfer.preview(data)
        first = self.transfer.advance(first["id"])
        self.assertEqual((first["status"], first["processed"]), ("in_progress", 20))
        with self.storage._database() as db:
            db.execute("""CREATE TRIGGER fail_fixture BEFORE INSERT ON long_term_memories
                        WHEN NEW.content='记录 22' BEGIN SELECT RAISE(ABORT,'fixture'); END""")
        failed = self.transfer.advance(first["id"])
        self.assertEqual((failed["status"], failed["processed"], failed["inserted"]), ("failed", 20, 20))
        with self.storage._database() as db:
            db.execute("DROP TRIGGER fail_fixture")
        self.assertEqual(self.transfer.advance(first["id"])["inserted"], 25)
        self.assertEqual(self.transfer.advance(second["id"])["skipped"], 20)
        self.assertEqual(self.transfer.advance(second["id"])["skipped"], 25)
        self.assertEqual(len(self.transfer.export()["memories"]), 25)

    def test_ombre_backup_keeps_original_body_and_source(self):
        import hashlib
        import io
        import zipfile

        quote = "Sienna：原话\r\nLucien：回应\r\n"
        ref = "src_" + hashlib.sha256(quote.encode()).hexdigest()
        body = "  原段落\r\n" + "日记" * 1500 + "\n\n"
        header = f"created: '2021-04-08'\nsource_refs:\n- ref: {ref}\n  ranges: [[1, 1]]"
        files = {
            "buckets/dynamic/example.md": ("---\n" + header + "\n---\n" + body).encode(),
            f"sources/{ref}.source": quote.encode(),
            "buckets/letter/locked.md": b"---\ntype: letter\nlock_type: password\n---\nprivate body",
        }
        manifest = {"kind": "ombre-brain-backup", "schema_version": 1, "files": [
            {"path": name, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
            for name, data in files.items()
        ]}
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w") as archive:
            archive.writestr("backup_manifest.json", json.dumps(manifest))
            for name, data in files.items():
                archive.writestr(name, data)
        job = self.transfer.preview(output.getvalue())
        self.assertEqual((job["format"], job["valid"], job["invalid"]), ("ombre-brain", 1, 1))
        self.transfer.advance(job["id"])
        record, = self.transfer.export()["memories"]
        self.assertEqual(record["content"], body)
        self.assertEqual(record["created_at"], "2021-04-08")
        self.assertEqual(record["metadata"]["frontmatter_yaml"], header)
        self.assertEqual(record["sources"], [{"ref": ref, "text": quote}])

    def test_serein_snapshot_keeps_long_diary_and_excludes_hidden_content(self):
        import sqlite3
        from contextlib import closing

        path = self.storage.path.with_name("serein-backup.db")
        body = " 原始日记\n" + "长文" * 1600
        with closing(sqlite3.connect(path)) as db, db:
            db.executescript("""
                PRAGMA application_id=1397902897;
                PRAGMA user_version=5;
                CREATE TABLE documents (id, lifecycle, revision, created_at, updated_at);
                CREATE TABLE revisions (document_id, number, body_md);
                CREATE TABLE deletions (document_id);
                CREATE TABLE sources (id, content, metadata_json);
                CREATE TABLE evidence_bindings (id, document_id, source_id, active);
                CREATE TABLE evidence_actions (binding_id, occurred_at, id);
                CREATE TABLE diary_entries (id, kind, revision, author, day, title, body_md, visibility,
                    unlock_at, deleted_at, created_at, updated_at, source_id, metadata_json);
                CREATE TABLE diary_comments (id, entry_id, body_md);
                CREATE TABLE diary_history (id, entry_id, revision, body_md, metadata_json);
                INSERT INTO sources VALUES ('quote', '原话', '{"speaker":"Sienna"}');
                INSERT INTO diary_history VALUES (1, 1, 1, '旧版', '{}');
                INSERT INTO diary_comments VALUES (1, 1, '原评论');
            """)
            for key, visibility in [(1, "active"), (2, "private")]:
                db.execute("INSERT INTO diary_entries VALUES (?, 'diary', 2, 'Sienna', '2021-04-08',"
                           " '日记', ?, ?, '', '', '2021-04-08', '2021-04-09', 'quote', '{}')",
                           (key, body, visibility))
        job = self.transfer.preview(path.read_bytes())
        self.assertEqual((job["format"], job["valid"], job["invalid"]), ("serein", 1, 1))
        self.transfer.advance(job["id"])
        record, = self.transfer.export()["memories"]
        self.assertEqual(record["content"], body)
        self.assertEqual(record["sources"][0]["content"], "原话")
        self.assertEqual(record["revisions"][0]["body_md"], "旧版")
        self.assertEqual(record["metadata"]["comments"][0]["body_md"], "原评论")


class ImportedMemoryIndexTest(unittest.IsolatedAsyncioTestCase):
    async def test_index_refresh_uses_imported_memory_without_rewriting_it(self):
        from server.memory_recall import MemoryRecall

        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        storage = ChatStorage(Path(temp.name) / "index.db")
        transfer = MemoryTransfer(storage)
        body = "最初\n" + "日记" * 4000 + "\n最后"
        job = transfer.preview(json.dumps([{"content": body}]).encode())
        transfer.advance(job["id"])
        storage.set_memory_recall_settings({
            "embedding": {"provider": "openai_compatible", "profile_id": "test", "model": "embed"}
        })

        async def embed(_route, operation, payload, _timeout):
            self.assertEqual(operation, "embeddings")
            text, = payload["input"]
            self.assertTrue(text.startswith("最初\n"))
            self.assertTrue(text.endswith("\n最后"))
            self.assertLess(len(text), len(body))
            return {"data": [{"index": 0, "embedding": [1, 0]}]}

        recall = MemoryRecall(storage, model=embed, index_key=lambda _: "test")
        self.assertEqual(await recall.refresh_index(), 1)
        self.assertEqual(await recall.refresh_index(), 0)
        self.assertEqual(transfer.export()["memories"][0]["content"], body)
