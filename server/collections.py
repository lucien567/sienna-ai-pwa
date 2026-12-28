"""Lucien's collection. Original images and work packages live in SQLite."""
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import re
import zipfile
from datetime import datetime, timezone
from uuid import uuid4

from PIL import Image

MAX_ARCHIVE = 256 * 1024 * 1024
MAX_IMAGE = 50 * 1024 * 1024
MIMES = {"PNG": "image/png", "JPEG": "image/jpeg", "GIF": "image/gif", "WEBP": "image/webp"}
WORK_MIMES = {"svg": "application/x-home-svg", "html-work": "application/x-home-html"}
FIELDS = "id,uuid,album_id,name,mime,created_at,tags,thought,source,sha256"


def schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS collection_albums (
        id INTEGER PRIMARY KEY AUTOINCREMENT, uuid TEXT NOT NULL UNIQUE, name TEXT NOT NULL UNIQUE)""")
    db.execute("""CREATE TABLE IF NOT EXISTS collection_images (
        id INTEGER PRIMARY KEY AUTOINCREMENT, uuid TEXT NOT NULL UNIQUE,
        album_id INTEGER NOT NULL REFERENCES collection_albums(id),
        name TEXT NOT NULL, mime TEXT NOT NULL, created_at TEXT NOT NULL,
        tags TEXT NOT NULL, thought TEXT NOT NULL, source TEXT NOT NULL,
        sha256 TEXT NOT NULL, data BLOB NOT NULL)""")
    db.execute("CREATE INDEX IF NOT EXISTS collection_album_images ON collection_images(album_id,id)")
    if not db.execute("SELECT 1 FROM collection_albums WHERE id=1").fetchone():
        db.execute("INSERT INTO collection_albums(id,uuid,name) VALUES(1,'default','未归类')")


def timestamp():
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def valid_text(value, limit, *, required=False):
    if not isinstance(value, str) or len(value) > limit or (required and not value.strip()):
        raise ValueError("收藏信息无效")
    return value.strip()


def metadata(tags, thought):
    if not isinstance(tags, list) or len(tags) > 50:
        raise ValueError("标签最多 50 个")
    return json.dumps(list(dict.fromkeys(valid_text(tag, 100, required=True) for tag in tags)), ensure_ascii=False), valid_text(thought, 10000)


def inspect_image(data):
    if not data or len(data) > MAX_IMAGE:
        raise ValueError("图片大小无效")
    try:
        with Image.open(io.BytesIO(data)) as picture:
            mime = MIMES.get(picture.format)
            picture.verify()
    except (OSError, SyntaxError, Image.DecompressionBombError) as error:
        raise ValueError("无法读取图片") from error
    if not mime:
        raise ValueError("不支持的收藏图片格式")
    return mime


def source_available(db, source):
    if type(source.get("message_id")) is int and 0 < source["message_id"] <= 2**63-1:
        row = db.execute("SELECT conversation_id,created_at,attachments,text FROM messages WHERE id=?", (source["message_id"],)).fetchone()
        if row and row["conversation_id"] == source.get("conversation_id") and row["created_at"] == source.get("message_created_at"):
            index = source.get("index", 0)
            if "work_kind" in source:
                from server.visual_works import works
                entries = works(row["text"])
                return type(index) is int and 1 <= index <= len(entries) and entries[index-1][0] == source["work_kind"] and hashlib.sha256(entries[index-1][1].encode()).hexdigest() == source.get("work_hash")
            attachments = json.loads(row["attachments"])
            return type(index) is int and 1 <= index <= len(attachments) and attachments[index-1].get("url") == source.get("url")
    return False


def view(db, row):
    result = dict(row)
    result["tags"] = json.loads(result["tags"])
    result["source"] = json.loads(result["source"])
    origin = result["source"]
    if not origin.get("message_id") and isinstance(origin.get("job_id"),str):
        job = db.execute("SELECT source,delivery_message_id,conversation FROM visual_jobs WHERE id=?", (origin["job_id"],)).fetchone()
        if job and job["conversation"] == origin.get("conversation_id"):
            for message in db.execute("""SELECT id,created_at,attachments FROM messages WHERE conversation_id=?
                AND (id=? OR reply_to_message_id=?) AND role='assistant' AND reply_status='succeeded'""",
                (job["conversation"],job["delivery_message_id"],job["source"])):
                for index, item in enumerate(json.loads(message["attachments"]),1):
                    if item.get("url")==origin.get("url"):
                        origin.update(message_id=message["id"],message_created_at=message["created_at"],index=index)
                        break
    result["source_available"] = source_available(db, origin)
    result["kind"] = next((kind for kind,mime in WORK_MIMES.items() if mime == result["mime"]), "image")
    result["url"] = f"/relay/app/collections/image/{row['id']}"
    return result


def image_row(db, ident, *, include_data=False):
    row = db.execute("SELECT " + FIELDS + (",data" if include_data else "") + " FROM collection_images WHERE id=?", (ident,)).fetchone()
    if row is None:
        raise ValueError("收藏图片不存在")
    return row


def read_reference(storage, visual, source, values):
    if visual is None:
        raise ValueError("本轮图片能力不可用")
    reference, job_id = values.get("reference"), values.get("job_id")
    if bool(reference) == bool(job_id):
        raise ValueError("请选择 message_id:index 或生图任务 ID")
    if reference:
        try:
            mid, index = map(int, reference.split(":"))
        except (ValueError, AttributeError):
            raise ValueError("图片引用须为 message_id:index") from None
        item = visual.reference(source, mid, index)
        message = storage.message_by_id(mid)
        origin = {"message_id": mid, "index": index, "message_created_at": message["created_at"],
                  "conversation_id": message["conversation_id"], "url": item["url"]}
    else:
        index = values.get("index", 1)
        job = visual.job(job_id)
        if not job or job["status"] != "succeeded" or job["conversation"] != source["conversation_id"] or job["purpose"] not in ("chat", "hook", "appointment"):
            raise ValueError("生成图片不可用")
        from server.visual_works import stored_attachments
        item = next((a for a in stored_attachments(job["result"]) if a.get("visual_index", 1) == index), None)
        if not item:
            raise ValueError("生成图片不存在")
        item = visual.attachments.resolve([item])[0]
        origin = {"job_id": job_id, "result_index": index, "conversation_id": job["conversation"], "url": item["url"]}
        # If the generated image is already in a real message, keep that exact link.
        with storage._database() as db:
            rows = db.execute("SELECT id,created_at,attachments FROM messages WHERE conversation_id=? AND role='assistant' AND reply_status='succeeded' ORDER BY id DESC",
                              (job["conversation"],))
            for row in rows:
                for position, attachment in enumerate(json.loads(row["attachments"]), 1):
                    if attachment.get("url") == item["url"]:
                        origin.update(message_id=row["id"], message_created_at=row["created_at"], index=position)
                        break
                if "message_id" in origin:
                    break
    from pathlib import Path
    data = Path(item["path"]).read_bytes()
    return item["name"], inspect_image(data), data, origin


def work_package(data, mime):
    if not data or len(data) > MAX_IMAGE:
        raise ValueError("作品大小无效")
    package = json.loads(data)
    if not isinstance(package, dict) or package.get("kind") not in WORK_MIMES or WORK_MIMES[package["kind"]] != mime:
        raise ValueError("作品格式无效")
    code = package.get("source")
    if not isinstance(code, str) or not code.strip() or len(code) > 200000:
        raise ValueError("作品源码大小无效")
    resources = package.get("resources", {})
    if not isinstance(resources, dict):
        raise ValueError("作品资源无效")
    for url, resource in resources.items():
        if not re.fullmatch(r"/relay/uploads/[a-f0-9-]+\.(?:png|jpe?g|gif|webp)", url, re.I) or url not in code:
            raise ValueError("作品资源路径无效")
        if not isinstance(resource, str) or not resource.startswith("data:image/"):
            raise ValueError("作品资源无效")
        header, encoded = resource.split(",", 1)
        actual = inspect_image(base64.b64decode(encoded, validate=True))
        if header != f"data:{actual};base64":
            raise ValueError("作品资源格式无效")
    if package.get("cover"):
        inspect_cover(package["cover"])
    return package


def inspect_cover(cover):
    if not isinstance(cover,str) or len(cover)>MAX_IMAGE:
        raise ValueError("封面大小无效")
    header, encoded = cover.split(",",1)
    data = base64.b64decode(encoded,validate=True)
    mime = inspect_image(data)
    if header != f"data:{mime};base64":
        raise ValueError("封面格式无效")
    return data,mime


def read_work_reference(storage, visual, source, reference):
    from server.visual_works import works
    mid, index = map(int, reference.split(":"))
    message = storage.message_by_id(mid)
    if (not message or not source or message["conversation_id"] != source["conversation_id"]
            or mid > source.get("max_message_id", source.get("id", 0))
            or (source.get("hook_decision_id") and message["role"]=="assistant" and message["reply_status"]!="succeeded")):
        raise ValueError("作品引用不可用")
    entries = works(message["text"])
    if not 1 <= index <= len(entries):
        raise ValueError("作品不存在")
    kind, code = entries[index-1]
    resources = {}
    if kind == "html-work" and visual:
        from pathlib import Path
        for item in json.loads(message["attachments"]):
            url = item.get("url", "")
            if item.get("kind") == "image" and url and url in code:
                resolved = visual.attachments.resolve([item])[0]
                raw = Path(resolved["path"]).read_bytes()
                resources[url] = f"data:{inspect_image(raw)};base64," + base64.b64encode(raw).decode()
    mime = WORK_MIMES[kind]
    data = json.dumps({"kind":kind,"source":code,"resources":resources},ensure_ascii=False).encode()
    work_package(data, mime)
    title = re.search(r"<title[^>]*>([^<>]{1,120})</title>", code, re.I)
    origin = {"message_id":mid,"index":index,"message_created_at":message["created_at"],
              "conversation_id":message["conversation_id"],"work_kind":kind,
              "work_hash":hashlib.sha256(code.encode()).hexdigest()}
    return title[1].strip() if title and title[1].strip() else ("SVG 作品" if kind=="svg" else "互动作品"), mime, data, origin


def status(storage, message_id):
    storage.initialize()
    with storage._database() as db:
        rows = db.execute("SELECT "+FIELDS+" FROM collection_images WHERE json_extract(source,'$.message_id')=? OR (json_extract(source,'$.job_id') IS NOT NULL AND json_extract(source,'$.message_id') IS NULL)", (message_id,))
        result = []
        for row in rows:
            item = view(db,row)
            origin = item["source"]
            if item["source_available"] and origin.get("message_id")==message_id:
                result.append({"id":row["id"],"index":origin["index"],"kind":"work" if origin.get("work_kind") else "image"})
        return result


def manage(storage, operation, values, source=None, visual=None):
    storage.initialize()
    prepared = None
    if operation == "add":
        if sum(bool(values.get(key)) for key in ("reference","work_reference","job_id")) != 1:
            raise ValueError("请选择一个收藏来源")
        prepared = read_work_reference(storage, visual, source, values["work_reference"]) if values.get("work_reference") else read_reference(storage, visual, source, values)
    with storage._database() as db:
        if operation == "albums":
            return [dict(row) for row in db.execute("""SELECT a.*, count(CASE WHEN i.mime LIKE 'image/%' THEN 1 END) AS count, max(CASE WHEN i.mime LIKE 'image/%' THEN i.id END) AS cover_id, count(CASE WHEN i.mime LIKE 'application/x-home-%' THEN 1 END) AS work_count
                FROM collection_albums a LEFT JOIN collection_images i ON i.album_id=a.id GROUP BY a.id ORDER BY a.id""")]
        if operation == "list":
            query = valid_text(values.get("query", ""), 200)
            limit=values.get("limit",50)
            rows = db.execute("SELECT "+FIELDS+""" FROM collection_images WHERE (? IS NULL OR album_id=?)
                AND (? IS NULL OR (?='image' AND mime LIKE 'image/%') OR (?='work' AND mime LIKE 'application/x-home-%'))
                AND id<? AND (?='' OR instr(lower(tags || ' ' || thought || ' ' || name || ' ' || source),lower(?))>0)
                ORDER BY id DESC LIMIT ?""",
                (values.get("album_id"), values.get("album_id"), values.get("kind"), values.get("kind"), values.get("kind"), values.get("before_id") or 2**63-1, query, query,limit+1)).fetchall()
            return {"items": [view(db,row) for row in rows[:limit]], "next_before_id": rows[limit-1]["id"] if len(rows)>limit else None}
        if operation in {"detail", "read"}:
            row = image_row(db, values["id"], include_data=operation=="read")
            if row["mime"] in WORK_MIMES.values() and operation!="read":
                row = image_row(db,values["id"],include_data=True)
            result = view(db, {key:row[key] for key in row.keys() if key!="data"})
            if row["mime"] in WORK_MIMES.values():
                result["work"] = work_package(row["data"], row["mime"])
                return result
            if operation == "read":
                from server.image_input import prepare_image_bytes
                from server.visual_works import VisualRead
                data,mime = prepare_image_bytes(row["data"], row["mime"])
                return VisualRead(result, f"收藏图片 #{row['id']} · {row['name']}",
                                  {"type":"base64","media_type":mime,"data":base64.b64encode(data).decode("ascii")})
            return result
        db.execute("BEGIN IMMEDIATE")
        if operation == "create_album":
            name = valid_text(values["name"], 100, required=True)
            db.execute("INSERT OR IGNORE INTO collection_albums(uuid,name) VALUES(?,?)",(uuid4().hex,name))
            return dict(db.execute("SELECT * FROM collection_albums WHERE name=?",(name,)).fetchone())
        if operation == "rename_album":
            name = valid_text(values["name"],100,required=True)
            if not db.execute("UPDATE collection_albums SET name=? WHERE id=?",(name,values["id"])).rowcount:
                raise ValueError("相册不存在")
            return {"id":values["id"],"name":name}
        if operation == "remove":
            if not db.execute("DELETE FROM collection_images WHERE id=?",(values["id"],)).rowcount:
                raise ValueError("收藏图片不存在")
            return {"id":values["id"],"removed":True}
        if operation not in {"add","update"}:
            raise ValueError("未知收藏操作")
        row = image_row(db,values["id"]) if operation=="update" else None
        album = values.get("album_id") if values.get("album_id") is not None else row["album_id"] if row else 1
        if not db.execute("SELECT 1 FROM collection_albums WHERE id=?",(album,)).fetchone():
            raise ValueError("相册不存在")
        tags,thought = metadata(values.get("tags") if values.get("tags") is not None else json.loads(row["tags"]) if row else [],
                                values.get("thought") if values.get("thought") is not None else row["thought"] if row else "")
        if row:
            ident = row["id"]
            db.execute("UPDATE collection_images SET album_id=?,tags=?,thought=?,name=? WHERE id=?",(album,tags,thought,valid_text(values.get("name") or row["name"],120,required=True),ident))
            if values.get("cover") is not None:
                if row["mime"] not in WORK_MIMES.values():
                    raise ValueError("仅作品支持独立封面")
                package = work_package(image_row(db,ident,include_data=True)["data"],row["mime"])
                if values["cover"]:
                    inspect_cover(values["cover"])
                    package["cover"] = values["cover"]
                else:
                    package.pop("cover",None)
                data = json.dumps(package,ensure_ascii=False).encode()
                work_package(data,row["mime"])
                db.execute("UPDATE collection_images SET data=?,sha256=? WHERE id=?",(data,hashlib.sha256(data).hexdigest(),ident))
        else:
            name,mime,data,origin = prepared
            name = valid_text(values.get("name") or name,120,required=True)
            digest = hashlib.sha256(data).hexdigest()
            origin_json = json.dumps(origin,ensure_ascii=False,sort_keys=True)
            existing = db.execute("SELECT id FROM collection_images WHERE source=? AND (sha256=? OR mime LIKE 'application/x-home-%')",(origin_json,digest)).fetchone()
            if existing:
                return view(db,image_row(db,existing["id"]))
            ident = db.execute("""INSERT INTO collection_images(uuid,album_id,name,mime,created_at,tags,thought,source,sha256,data)
                VALUES(?,?,?,?,?,?,?,?,?,?)""",(uuid4().hex,album,name,mime,timestamp(),tags,thought,origin_json,digest,data)).lastrowid
        return view(db,image_row(db,ident))


THUMBNAIL_LIMIT = 512 * 1024


def work_thumbnail_path(storage, ident, key):
    """Disposable preview cache, separate from original work packages and SQLite."""
    storage.initialize()
    with storage._database() as db:
        row = image_row(db, ident)
    if row["mime"] != WORK_MIMES["html-work"] or key != row["sha256"]:
        raise ValueError("作品预览版本已失效")
    return Path(storage.path).parent / "collection-thumbnails-v2" / f"{row['id']}-{key}.png"


def save_work_thumbnail(storage, ident, key, data):
    path = work_thumbnail_path(storage, ident, key)
    if not data or len(data) > THUMBNAIL_LIMIT:
        raise ValueError("作品预览图片过大")
    try:
        with Image.open(io.BytesIO(data)) as image:
            if image.format != "PNG" or not (16 <= image.width <= 1024 and 16 <= image.height <= 1024):
                raise ValueError("作品预览须为小尺寸 PNG 图片")
            image.verify()
        with Image.open(io.BytesIO(data)) as image:
            image = image.convert("RGBA")
            image.thumbnail((480, 960))
            output = io.BytesIO()
            image.save(output, "PNG")
    except (OSError, SyntaxError, Image.DecompressionBombError) as error:
        raise ValueError("无法读取作品预览") from error
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, suffix=".tmp", delete=False) as file:
            temporary = file.name
            file.write(output.getvalue())
        os.replace(temporary, path)
    finally:
        if temporary and os.path.exists(temporary):
            os.unlink(temporary)
    return {"url": f"/relay/app/collections/thumbnail/{ident}?key={key}&preview=3"}


def image_bytes(storage, ident, thumbnail=False):
    storage.initialize()
    with storage._database() as db:
        row = image_row(db,ident,include_data=True)
        data,mime = row["data"],row["mime"]
    if mime in WORK_MIMES.values():
        raise ValueError("此收藏为作品")
    if thumbnail:
        from PIL import ImageOps
        with Image.open(io.BytesIO(data)) as original:
            picture = ImageOps.exif_transpose(original)
            picture.thumbnail((480,480))
            output=io.BytesIO()
            picture.convert("RGB").save(output,"JPEG",quality=85)
            return output.getvalue(),"image/jpeg"
    return data,mime


def export_zip(storage, output):
    storage.initialize()
    with storage._database() as db, zipfile.ZipFile(output,"w",zipfile.ZIP_STORED) as archive:
        db.execute("BEGIN")
        albums=[dict(row) for row in db.execute("SELECT * FROM collection_albums ORDER BY id")]
        items=[]
        for row in db.execute("SELECT "+FIELDS+",data FROM collection_images ORDER BY id"):
            item={key:row[key] for key in row.keys() if key!="data"}
            archive.writestr(f"images/{row['uuid']}",row["data"])
            items.append(item)
        archive.writestr("manifest.json",json.dumps({"version":2 if any(item["mime"] in WORK_MIMES.values() for item in items) else 1,"albums":albums,"images":items},ensure_ascii=False))


def import_zip(storage, content):
    storage.initialize()
    with zipfile.ZipFile(io.BytesIO(content) if isinstance(content,(bytes,bytearray)) else content) as archive:
        if sum(item.file_size for item in archive.infolist()) > MAX_ARCHIVE or len(archive.infolist())>10001:
            raise ValueError("收藏档案过大")
        manifest=json.loads(archive.read("manifest.json"))
        if manifest["version"] not in (1,2):
            raise ValueError("收藏档案版本不支持")
        with storage._database() as db:
            db.execute("BEGIN IMMEDIATE")
            mapping={}
            for album in manifest["albums"]:
                name=valid_text(album["name"],100,required=True)
                key=valid_text(album["uuid"],64,required=True)
                db.execute("INSERT OR IGNORE INTO collection_albums(uuid,name) VALUES(?,?)",(key,name))
                row=db.execute("SELECT id FROM collection_albums WHERE uuid=? OR name=? ORDER BY uuid=? DESC LIMIT 1",(key,name,key)).fetchone()
                mapping[album["id"]]=row["id"]
            added=0
            for item in manifest["images"]:
                key=valid_text(item["uuid"],64,required=True)
                if db.execute("SELECT 1 FROM collection_images WHERE uuid=?",(key,)).fetchone():
                    continue
                data=archive.read(f"images/{key}")
                mime=item["mime"]
                if mime in WORK_MIMES.values() and manifest["version"] == 2:
                    work_package(data,mime)
                else:
                    mime=inspect_image(data)
                digest=hashlib.sha256(data).hexdigest()
                if digest!=item["sha256"] or mime!=item["mime"]:
                    raise ValueError("收藏图片校验失败")
                tags,thought=metadata(json.loads(item["tags"]),item["thought"])
                origin=json.loads(item["source"])
                if not isinstance(origin,dict) or any(not isinstance(value,(str,int,type(None))) for value in origin.values()):
                    raise ValueError("收藏来源无效")
                # Imported source IDs are useful only when their actual identity matches.
                created=datetime.fromisoformat(item["created_at"])
                if created.tzinfo is None:
                    raise ValueError("收藏时间缺少时区")
                db.execute("""INSERT INTO collection_images(uuid,album_id,name,mime,created_at,tags,thought,source,sha256,data)
                    VALUES(?,?,?,?,?,?,?,?,?,?)""",(key,mapping[item["album_id"]],valid_text(item["name"],120,required=True),
                    mime,item["created_at"],tags,thought,json.dumps(origin,ensure_ascii=False,sort_keys=True),digest,data))
                added+=1
            return {"added":added}


def share_lines(text):
    """Match collection markers outside Markdown fenced code, on their own line."""
    import re
    fence = None
    for index,line in enumerate(text.splitlines(keepends=True)):
        match = re.match(r"^ {0,3}(`{3,}|~{3,})(.*)$",line)
        if match:
            token, suffix = match.groups()
            if fence is None:
                fence = token
            elif token[0]==fence[0] and len(token)>=len(fence) and not suffix.strip():
                fence=None
            continue
        if fence is None:
            marker=re.fullmatch(r" {0,3}\[\[collection:([1-9][0-9]{0,18})\]\]\s*",line)
            if marker:
                yield index,int(marker[1])


def prepare_shares(db, text, attachment_store, *, strict=False, capacity=16):
    """Copy original BLOBs to independent chat attachments once per collection ID."""
    markers=list(share_lines(text))
    if not markers:
        return text, [], []
    ids=list(dict.fromkeys(ident for _,ident in markers))
    if strict and len(ids)>capacity:
        raise ValueError("分享图片数量超过消息容量")
    images={}
    results=[]
    try:
        for ident in ids:
            try:
                if len(images)>=capacity or ident>2**63-1:
                    raise ValueError("收藏图片不可用或超过消息容量")
                row=image_row(db,ident,include_data=True)
                if row["mime"] in WORK_MIMES.values():
                    raise ValueError("此收藏为作品")
                item=view(db,{key:row[key] for key in row.keys() if key!="data"})
                if attachment_store is None:
                    raise ValueError("图片交付能力不可用")
                attachment=attachment_store.upload(row["name"],row["mime"],row["data"])
                attachment.update(source="collection",collection_id=ident,collection_source=item["source"],
                                  collection_source_available=item["source_available"])
                images[ident]=attachment
                results.append({"id":ident,"status":"succeeded"})
            except (ValueError,OSError) as error:
                if strict:
                    raise ValueError(f"收藏图片 #{ident} 无法交付") from error
                results.append({"id":ident,"status":"failed","reason":"收藏图片不可用或超过消息容量"})
            except Exception as error:
                from fastapi import HTTPException
                if not isinstance(error,HTTPException):
                    raise
                if strict:
                    raise ValueError(f"收藏图片 #{ident} 无法交付") from error
                results.append({"id":ident,"status":"failed","reason":"图片保存失败"})
        return replace_failed_markers(text,results), list(images.values()), results
    except BaseException:
        if images:
            attachment_store.delete_urls([item["url"] for item in images.values()])
        raise


def replace_failed_markers(text, results):
    failed={item["id"] for item in results if item["status"]=="failed"}
    lines=text.splitlines(keepends=True)
    for index,ident in share_lines(text):
        if ident in failed:
            lines[index]=f"（收藏图片 #{ident} 暂不可用）"+("\n" if lines[index].endswith("\n") else "")
    return "".join(lines)


def refresh_share_sources(db, attachments):
    for item in attachments:
        if item.get("source")=="collection":
            item["collection_source_available"]=source_available(db,item.get("collection_source") or {})
    return attachments
