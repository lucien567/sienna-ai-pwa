"""Collection byte persistence, archive and model capability tests with local fixtures."""
import io
import json
import sqlite3
from contextlib import closing
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from server.attachments import AttachmentStore
from server.capabilities import EXECUTE, call_chat_tool
from server.collections import export_zip, image_bytes, import_zip, manage
from server.events import EventHub
from server.reading import ReadingLibrary
from server.space_context import SpaceContinuity
from server.storage import ChatStorage
from server.visual_works import VisualService


class CollectionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.storage=ChatStorage(self.root/"relay.db")
        self.storage.bind_conversation("main","codex","openai_compatible")
        self.visual=VisualService(self.storage,AttachmentStore(self.root/"uploads"),EventHub())
        self.continuity=SpaceContinuity(self.storage,ReadingLibrary(self.storage.path))
        self.continuity.visual_service=self.visual
        output=io.BytesIO()
        Image.new("RGB",(12,10),"blue").save(output,"PNG")
        self.data=output.getvalue()
        self.image=self.visual.attachments.upload("blue.png","image/png",self.data)
        self.source=self.storage.save_message("main","sienna","codex","user","",[self.image])

    async def tool(self,operation,**args):
        response=await call_chat_tool(self.continuity,EXECUTE,
           {"capability":"collection."+operation,"arguments":args},self.source["id"])
        return json.loads(response)["result"]

    async def test_storage_album_and_archive(self):
        album=await self.tool("create_album",name="蓝色")
        item=await self.tool("add",reference=f"{self.source['id']}:1",album_id=album["id"],tags=["蓝"],thought="喜欢")
        self.assertTrue(item["source_available"])
        self.assertEqual(image_bytes(self.storage,item["id"])[0],self.data)
        self.assertEqual((await self.tool("list",query="喜欢"))["items"][0]["id"],item["id"])
        self.assertEqual((await self.tool("update",id=item["id"],album_id=1,thought="新的感想"))["tags"],["蓝"])
        read=await call_chat_tool(self.continuity,EXECUTE,{"capability":"collection.read","arguments":{"id":item["id"]}},self.source["id"])
        self.assertTrue(read.prepared_source["data"])
        self.visual.attachments.delete_urls([self.image["url"]])
        with self.storage._database() as db:
            db.execute("DELETE FROM messages WHERE id=?",(self.source["id"],))
        self.assertFalse(manage(self.storage,"detail",{"id":item["id"]})["source_available"])
        self.assertEqual(image_bytes(self.storage,item["id"])[0],self.data)
        backup=ChatStorage(self.root/"backup.db")
        with closing(sqlite3.connect(self.storage.path)) as db, closing(sqlite3.connect(backup.path)) as dest:
            db.backup(dest)
        self.assertEqual(image_bytes(backup,item["id"])[0],self.data)
        archive=io.BytesIO()
        export_zip(self.storage,archive)
        restored=ChatStorage(self.root/"restored.db")
        self.assertEqual(import_zip(restored,archive.getvalue())["added"],1)
        self.assertEqual(import_zip(restored,archive.getvalue())["added"],0)
        restored_item=manage(restored,"list",{})["items"][0]
        self.assertEqual(restored_item["thought"],"新的感想")
        self.assertEqual(restored_item["source"],item["source"])
        self.assertEqual(image_bytes(restored,restored_item["id"])[0],self.data)
        manage(self.storage,"remove",{"id":item["id"]})
        self.assertEqual(manage(self.storage,"list",{})["items"],[])

    async def test_html_thumbnail_cache_is_validated_and_keeps_original_package(self):
        from server.collections import save_work_thumbnail, work_thumbnail_path
        message = self.storage.save_message("main", "sienna", "codex", "user",
            "```html-work\n<button>原始作品</button>\n```", [])
        self.source = message
        item = await self.tool("add", work_reference=f"{message['id']}:1")
        with self.storage._database() as db:
            original = db.execute("SELECT data FROM collection_images WHERE id=?", (item["id"],)).fetchone()[0]
        picture = io.BytesIO()
        Image.new("RGB", (480, 360), "orange").save(picture, "PNG")
        path = work_thumbnail_path(self.storage, item["id"], item["sha256"])
        self.assertEqual(path.parent.name, "collection-thumbnails-v2")
        self.assertFalse(path.exists())  # Historical work is filled on demand.
        saved = save_work_thumbnail(self.storage, item["id"], item["sha256"], picture.getvalue())
        self.assertIn(item["sha256"], saved["url"])
        with Image.open(path) as preview:
            self.assertEqual(preview.size, (480, 360))
        with self.storage._database() as db:
            self.assertEqual(db.execute("SELECT data FROM collection_images WHERE id=?", (item["id"],)).fetchone()[0], original)
        portrait = io.BytesIO()
        Image.new("RGBA", (320, 800), (50, 80, 100, 0)).save(portrait, "PNG")
        save_work_thumbnail(self.storage, item["id"], item["sha256"], portrait.getvalue())
        with Image.open(path) as preview:
            self.assertEqual(preview.size, (320, 800))
            self.assertEqual(preview.mode, "RGBA")
        self.assertIn("preview=3", saved["url"])
        for key, content in [("stale", picture.getvalue()), (item["sha256"], b"<script>bad</script>"),
                             (item["sha256"], b"x" * (512 * 1024 + 1))]:
            with self.assertRaises(ValueError):
                save_work_thumbnail(self.storage, item["id"], key, content)
        self.assertTrue(path.exists())  # Failed save cannot replace a valid preview.

    async def test_work_package_survives_chat_and_archive(self):
        import base64
        from server.collections import status
        html = '<title>Letter</title><img src="' + self.image["url"] + '"><button onclick="this.textContent=42">Open</button>\n'
        svg = '<svg xmlns="http://www.w3.org/2000/svg"><title>Sketch</title></svg>\n'
        message = self.storage.save_message("main","sienna","codex","user",
            "```html-work\n"+html+"```\n\n```svg\n"+svg+"```",[self.image])
        self.source = message
        first = await self.tool("add",work_reference=f"{message['id']}:1",thought="珍藏")
        second = await self.tool("add",work_reference=f"{message['id']}:2")
        self.assertEqual(first["kind"],"html-work")
        self.assertEqual(second["kind"],"svg")
        self.assertEqual(len(status(self.storage,message["id"])),2)
        cover = "data:image/png;base64,"+base64.b64encode(self.data).decode()
        await self.tool("update",id=first["id"],name="保存的信",cover=cover)
        self.assertEqual((await self.tool("add",work_reference=f"{message['id']}:1"))["id"],first["id"])
        self.visual.attachments.delete_urls([self.image["url"]])
        with self.storage._database() as db:
            db.execute("DELETE FROM messages WHERE id=?",(message["id"],))
        detail = manage(self.storage,"detail",{"id":first["id"]})
        self.assertFalse(detail["source_available"])
        self.assertEqual(detail["work"]["source"],html)
        self.assertEqual(detail["work"]["resources"][self.image["url"]],cover)
        self.assertEqual(detail["work"]["cover"],cover)
        self.assertEqual(detail["name"],"保存的信")
        self.assertEqual(manage(self.storage,"list",{"kind":"image"})["items"],[])
        with self.assertRaises(ValueError):
            image_bytes(self.storage,first["id"])
        archive=io.BytesIO()
        export_zip(self.storage,archive)
        restored=ChatStorage(self.root/"works.db")
        self.assertEqual(import_zip(restored,archive.getvalue())["added"],2)
        self.assertEqual(import_zip(restored,archive.getvalue())["added"],0)
        for item in manage(restored,"list",{"kind":"work"})["items"]:
            restored_detail=manage(restored,"detail",{"id":item["id"]})
            expected=html if item["kind"]=="html-work" else svg
            self.assertEqual(restored_detail["work"]["source"],expected)

    async def test_chat_share_survives_source_and_collection_deletion(self):
        from server.replies import ReplyCoordinator
        from server.test_replies import FakeExecutor
        from server.inner_actions import reply_receipts
        from unittest.mock import AsyncMock
        item=await self.tool("add",reference=f"{self.source['id']}:1")
        self.assertEqual(self.continuity._message_source(self.source,allow_image=True)["text"],"[图片消息]")
        marker=f"[[collection:{item['id']}]]"
        self.visual.attachments.delete_urls([self.image["url"]])
        with self.storage._database() as db:
            db.execute("DELETE FROM messages WHERE id=?",(self.source["id"],))
        executor=FakeExecutor()
        executor.space_continuity=self.continuity
        deferred={"type":"capability","capability":"collection.update","arguments":{"id":item["id"],"thought":"同一轮整理"}}
        generate=AsyncMock(return_value={"text":"之前\n"+marker+"\n之后\n"+marker+"\n[[collection:99999]]\n<home-actions>"+json.dumps([deferred])+"</home-actions>"})
        coordinator=ReplyCoordinator(self.storage,self.visual.attachments,EventHub(),executor,generate,
                                     present_reply=self.continuity.present_reply)
        await coordinator.submit("main","sienna","codex","codex","看看收藏",[])
        await coordinator.wait_idle("main")
        generate.assert_awaited_once()
        with self.storage._database() as db:
            row=dict(db.execute("SELECT * FROM messages WHERE role='assistant' ORDER BY id DESC LIMIT 1").fetchone())
        images=json.loads(row["attachments"])
        self.assertEqual(len(images),1)
        self.assertNotEqual(images[0]["url"],self.image["url"])
        self.assertFalse(images[0]["collection_source_available"])
        self.assertIn("暂不可用",row["text"])
        receipt=json.loads(row["presentation"])["collection_shares"]
        self.assertEqual([r["status"] for r in receipt],["succeeded","failed"])
        self.assertTrue(any(r["action"]=="collection.share" for r in reply_receipts(self.storage,row["id"])))
        self.assertEqual(manage(self.storage,"detail",{"id":item["id"]})["thought"],"同一轮整理")
        self.assertTrue(any(r["action"]=="collection.manage" for r in reply_receipts(self.storage,row["id"])))
        manage(self.storage,"remove",{"id":item["id"]})
        self.assertEqual(Path(self.visual.attachments.resolve(images)[0]["path"]).read_bytes(),self.data)
