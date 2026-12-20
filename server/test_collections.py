"""Collection byte persistence, archive and model capability tests with local fixtures."""
import io
import json
import sqlite3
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
        with sqlite3.connect(self.storage.path) as db, sqlite3.connect(backup.path) as dest:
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
