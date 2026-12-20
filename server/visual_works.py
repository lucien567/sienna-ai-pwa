"""Visual works, stable source references and one-shot image jobs."""
import asyncio
import base64
import hashlib
import io
import http.client
import ssl
import ipaddress
import json
import re
import socket
from pathlib import Path
from threading import Lock
from dataclasses import dataclass
from urllib.parse import urlsplit, urljoin, parse_qsl, quote, quote_plus
from urllib.error import HTTPError
from urllib.request import Request, build_opener, HTTPRedirectHandler
from uuid import uuid4

from PIL import Image
from pydantic import BaseModel, ConfigDict, Field

VISUAL_WORK_SIZE_GUIDE = "SVG 和生成图片默认以约 200 CSS px 宽展示。HTML 按内容设计尺寸、适配聊天可用宽度，日常装饰性作品宜小巧，复杂互动作品可充分利用可用空间。"

WORK = re.compile(r'^ {0,3}(`{3,}|~{3,})([^\n]*)\n(.*?)^ {0,3}\1[ \t]*$', re.M | re.S | re.I)


def works(text):
    return [(m.group(2).strip().lower(), m.group(3)) for m in WORK.finditer(text) if m.group(2).strip().lower() in {"svg", "html-work"}]


def project_works(text, message_id):
    number = 0
    def replace(match):
        nonlocal number
        kind = match.group(2).strip().lower()
        if kind not in {"svg", "html-work"}:
            return match.group(0)
        number += 1
        title = re.search(r"<title[^>]*>([^<>]{1,120})</title>", match.group(3), re.I)
        label = f" · {title.group(1).strip()}" if title else ""
        return f'[作品 {message_id}:{number} · {kind}{label} · 可按引用读取源码]'
    return WORK.sub(replace, text)


class Profile(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str = ''
    label: str = Field(min_length=1, max_length=100)
    base_url: str = ''
    protocol: str = 'images'
    url: str = ''
    models_url: str = ''
    edit_enabled: bool = True
    positive_prompt: str = ''
    negative_prompt: str = ''
    edit_url: str = ''
    key: str = ''
    model: str = Field(min_length=1, max_length=200)
    size: str = '1024x1024'
    quality: str = 'auto'
    aspect_ratio: str = 'auto'
    resolution: str = 'auto'


def normalize_profile(item):
    """Expose legacy endpoint settings without discarding custom paths."""
    item = dict(item)
    if not item.get('base_url'):
        url = item.get('url', '')
        parsed = urlsplit(url)
        suffix = next((s for s in ('/images/generations', '/chat/completions') if parsed.path.endswith(s)), '')
        item['base_url'] = parsed._replace(path=parsed.path.removesuffix(suffix), query='', fragment='').geturl() if suffix else f'{parsed.scheme}://{parsed.netloc}'
        item['protocol'] = 'chat' if '/chat/completions' in url else 'images'
        item['edit_enabled'] = bool(item.get('edit_url'))
        base = item['base_url'].rstrip('/')
        if base.endswith('/v1'):
            if url == base + suffix and suffix:
                item['url'] = ''
            standard_edit = '/chat/completions' if item['protocol'] == 'chat' else '/images/edits'
            if item.get('edit_url') == base + standard_edit:
                item['edit_url'] = ''
    return item


def endpoints(item):
    item = normalize_profile(item)
    base = item['base_url'].rstrip('/')
    validate_endpoint(base)
    if urlsplit(base).query:
        raise ValueError('基础地址不能包含查询参数')
    if item.get('protocol') not in ('images', 'chat'):
        raise ValueError('接口协议无效')
    base = base if base.endswith('/v1') else base + '/v1'
    chat = item['protocol'] == 'chat'
    item['url'] = item.get('url') or base + ('/chat/completions' if chat else '/images/generations')
    item['edit_url'] = (item.get('edit_url') or base + ('/chat/completions' if chat else '/images/edits')) if item.get('edit_enabled', True) else ''
    item['models_url'] = item.get('models_url') or base + '/models'
    for key in ('url', 'edit_url', 'models_url'):
        if item[key]:
            validate_endpoint(item[key])
    return item


class ImageUpstreamError(ValueError):
    def __init__(self, status, detail):
        self.status = status
        super().__init__(detail)


class ImageTestError(ValueError):
    def __init__(self, detail, status=502, upstream_status=None):
        self.status = status
        self.upstream_status = upstream_status
        super().__init__(detail)


def redact_image_error(detail, profile):
    text = str(detail)
    secrets = [profile.get('key', '')]
    try:
        secrets.extend(value for _, value in parse_qsl(urlsplit(profile.get('url', '')).query))
    except ValueError:
        pass
    for secret in sorted(set(secrets) - {''}, key=len, reverse=True):
        for value in {secret, quote(secret, safe=''), quote_plus(secret), json.dumps(secret)[1:-1]}:
            text = text.replace(value, '[redacted]')
    text = re.sub(r"""(?i)((?:authorization|api[_ -]?key|access[_ -]?token|token|cookie|password|secret)["']?\s*[:=]\s*)(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|(?:(?:bearer|basic)\s+)?[^\s,;\]}]+)""", r'\1[redacted]', text)
    text = re.sub(r"""(?i)\bbearer\s+[^\s,;"']+""", 'Bearer [redacted]', text)
    text = re.sub(r'(?i)\bsk-[a-z0-9_-]+', '[redacted]', text)
    text = re.sub(r'https?://[^\s"<>]+', '[地址已隐藏]', text, flags=re.I)
    return text.strip()[:2000]


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def validate_endpoint(url):
    p = urlsplit(url)
    if p.scheme != 'https' or not p.hostname or p.username or p.password or p.fragment:
        raise ValueError('请输入 HTTPS 接口地址')


def download(url, limit):
    for _ in range(4):
        validate_endpoint(url)
        p = urlsplit(url)
        addresses = socket.getaddrinfo(p.hostname, p.port or 443, type=socket.SOCK_STREAM)
        if not addresses or any(not ipaddress.ip_address(item[4][0]).is_global for item in addresses):
            raise ValueError('不安全的图片地址')
        # Pin the validated IP while preserving TLS hostname verification.
        connection = http.client.HTTPSConnection(p.hostname, p.port or 443, timeout=30)
        address = addresses[0][4]
        def connect():
            raw = socket.create_connection((address[0], address[1]), 30)
            connection.sock = ssl.create_default_context().wrap_socket(raw, server_hostname=p.hostname)
        connection.connect = connect
        try:
            connection.request('GET', (p.path or '/') + ('?' + p.query if p.query else ''))
            response = connection.getresponse()
            location = response.getheader('Location')
            if response.status in (301, 302, 303, 307, 308) and location:
                url = urljoin(url, location)
                continue
            if response.status != 200:
                raise ImageUpstreamError(response.status, '图片下载失败：' + response.read(8192).decode('utf-8', errors='replace'))
            return response.read(limit + 1)
        finally:
            connection.close()
    raise ValueError('图片下载重定向过多')


def generate(profile, prompt, reference, limit):
    url = profile['edit_url'] if reference else profile['url']
    validate_endpoint(url)
    headers = {'Authorization': 'Bearer ' + profile['key']} if profile['key'] else {}
    params = {'model': profile['model'], 'prompt': prompt, 'n': 1}
    if profile['size'] != 'auto':
        params['size'] = profile['size']
    if profile['quality'] != 'auto':
        params['quality'] = profile['quality']
    for key in ('aspect_ratio', 'resolution'):
        if profile.get(key, 'auto') != 'auto':
            params[key] = profile[key]
    chat = '/chat/completions' in url or (profile.get('protocol') == 'chat' and '/images/' not in url)
    if chat:
        content = prompt
        if reference:
            data = base64.b64encode(reference['path'].read_bytes()).decode()
            content = [{'type': 'text', 'text': prompt}, {'type': 'image_url', 'image_url': {'url': f"data:{reference['mime']};base64,{data}"}}]
        params = {'model': profile['model'], 'stream': False, 'messages': [{'role': 'user', 'content': content}], **{k:v for k,v in params.items() if k in ('size','quality','aspect_ratio','resolution')}}
    if reference and not chat:
        boundary = uuid4().hex
        chunks = [f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode() for k,v in params.items()]
        chunks.extend([f'--{boundary}\r\nContent-Disposition: form-data; name="image"; filename="image"\r\nContent-Type: {reference["mime"]}\r\n\r\n'.encode(), reference['path'].read_bytes(), f'\r\n--{boundary}--\r\n'.encode()])
        body = b''.join(chunks)
        headers['Content-Type'] = 'multipart/form-data; boundary=' + boundary
    else:
        body = json.dumps(params).encode()
        headers['Content-Type'] = 'application/json'
    with build_opener(NoRedirect()).open(Request(url, data=body, headers=headers), timeout=1200) as response:
        status = response.status
        raw = response.read(limit * 2 + 1)
        try:
            payload = json.loads(raw)
        except (ValueError, UnicodeError):
            raise ImageUpstreamError(status, '上游返回非 JSON 响应：' + raw[:8192].decode('utf-8', errors='replace')) from None
        if isinstance(payload, dict) and payload.get('error'):
            raise ImageUpstreamError(status, json.dumps(payload['error'], ensure_ascii=False))
    try:
        if chat:
            content = payload['choices'][0]['message']['content']
            if isinstance(content, list):
                urls = [part.get('image_url', {}).get('url') for part in content if part.get('type') == 'image_url']
                content = next((url for url in urls if url), ' '.join(str(part.get('text', '')) for part in content))
            match = re.search(r'!\[[^]]*\]\((https://[^\s)]+)\)|(?:https://[^\s)]+)', content)
            value = content if content.startswith('data:image/') else (match.group(1) or match.group(0)) if match else ''
            if not value:
                raise ImageUpstreamError(status, '上游未返回图片：' + content[:8192])
            data = base64.b64decode(value.split(',', 1)[1], validate=True) if value.startswith('data:image/') else download(value, limit)
        else:
            item = payload['data'][0]
            data = base64.b64decode(item['b64_json'], validate=True) if item.get('b64_json') else download(item['url'], limit)
        if not 0 < len(data) <= limit:
            raise ValueError('图片大小超限')
        try:
            with Image.open(io.BytesIO(data)) as image:
                mime = Image.MIME.get(image.format)
                image.verify()
        except (OSError, Image.DecompressionBombError) as error:
            raise ImageUpstreamError(status, '上游图片无法读取：' + str(error)) from None
        if mime not in {'image/png', 'image/jpeg', 'image/webp', 'image/gif'}:
            raise ValueError('不支持的图片格式')
        return data, mime
    except ImageUpstreamError:
        raise
    except (ValueError, KeyError, IndexError, TypeError, AttributeError) as error:
        raise ImageUpstreamError(status, '上游响应或图片格式异常：' + str(error)) from None


class VisualService:
    def __init__(self, storage, attachments, events):
        self.storage, self.attachments, self.events = storage, attachments, events
        self.tasks = set()
        self.test_lock = Lock()

    def initialize(self):
        self.storage.initialize()

    def recover(self):
        self.initialize()
        with self.storage._database() as db:
            pending = db.execute("SELECT DISTINCT source FROM visual_jobs WHERE status IN ('queued','running')").fetchall()
            db.execute("UPDATE visual_jobs SET status='failed', error='服务重启，生成是否受理未知，请勿自动重试' WHERE status IN ('queued','running')")
            for row in pending:
                self.attach_ready(row[0], db)

    def profiles(self, private=False):
        self.storage.initialize()
        with self.storage._database() as db:
            row = db.execute("SELECT value FROM app_preferences WHERE key='visual_profiles'").fetchone()
        value = json.loads(row[0]) if row else {'active': '', 'items': []}
        value['items'] = [normalize_profile(item) for item in value['items']]
        if not private:
            value['items'] = [{**{k:v for k,v in item.items() if k != 'key'}, 'key_configured': bool(item['key'])} for item in value['items']]
        return value

    def configure(self, profile=None, active=None, delete=None):
        self.storage.initialize()
        with self.storage._database() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute("SELECT value FROM app_preferences WHERE key='visual_profiles'").fetchone()
            value = json.loads(row[0]) if row else {'active': '', 'items': []}
            items = value['items']
            if profile:
                item = normalize_profile(profile.model_dump())
                endpoints(item)
                item['id'] = profile.id or uuid4().hex
                old = next((x for x in items if x['id'] == item['id']), None)
                if old and not item['key']:
                    item['key'] = old['key']
                items[:] = [x for x in items if x['id'] != item['id']] + [item]
                value['active'] = item['id']
            if delete:
                items[:] = [x for x in items if x['id'] != delete]
                if value['active'] == delete:
                    value['active'] = ''
            if active is not None:
                if active and not any(x['id'] == active for x in items):
                    raise ValueError('配置不存在')
                value['active'] = active
            db.execute("INSERT INTO app_preferences(key,value) VALUES ('visual_profiles',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (json.dumps(value),))
        return self.profiles()

    def test_generate(self, profile, prompt):
        if not self.test_lock.acquire(blocking=False):
            raise ImageTestError('已有生图测试正在进行', status=409)
        try:
            try:
                item = endpoints(profile.model_dump())
                if profile.id and not profile.key:
                    old = next((p for p in self.profiles(True)['items'] if p['id'] == profile.id), None)
                    if old is None:
                        raise ValueError('已保存的配置不存在')
                    previous = urlsplit(endpoints(old)['url'])
                    current = urlsplit(item['url'])
                    if (previous.hostname, previous.port or 443) != (current.hostname, current.port or 443):
                        raise ValueError('更换服务地址时请重新填写 API Key')
                    item['key'] = old['key']
            except ValueError as error:
                raise ImageTestError('配置无效：' + redact_image_error(error, profile.model_dump()), status=400) from None
            parts = [prompt.strip()]
            if item.get('positive_prompt', '').strip():
                parts.append('正向提示词：' + item['positive_prompt'].strip())
            if item.get('negative_prompt', '').strip():
                parts.append('负向提示词（请避免）：' + item['negative_prompt'].strip())
            try:
                return generate(item, '\n'.join(parts), None, self.attachments.max_bytes)
            except HTTPError as error:
                try:
                    detail = error.read(8192).decode('utf-8', errors='replace') or str(error.reason)
                except (OSError, AttributeError):
                    detail = str(error.reason)
                finally:
                    error.close()
                raise ImageTestError(redact_image_error(detail, item), upstream_status=error.code) from None
            except ImageUpstreamError as error:
                raise ImageTestError(redact_image_error(error, item), upstream_status=error.status) from None
            except OSError as error:
                raise ImageTestError('连接或图片读取失败：' + redact_image_error(error, item)) from None
            except (ValueError, KeyError, IndexError, TypeError, AttributeError) as error:
                raise ImageTestError('上游响应或图片格式异常：' + redact_image_error(error, item)) from None
        finally:
            self.test_lock.release()

    def reference(self, source, message_id, index):
        row = self.storage.message_by_id(message_id)
        if not row or not source or row['conversation_id'] != source['conversation_id'] or message_id > source['id']:
            raise ValueError('图片或作品引用不可用')
        items = json.loads(row['attachments'])
        if not 1 <= index <= len(items):
            raise ValueError('附件不存在')
        item = self.attachments.resolve([items[index-1]])[0]
        if item['kind'] != 'image':
            raise ValueError('不是图片')
        item['path'] = Path(item['path'])
        item['reference'] = f'{message_id}:{index}'
        return item

    def status(self, source, job_id):
        self.initialize()
        with self.storage._database() as db:
            row = db.execute('SELECT id,status,result,error FROM visual_jobs WHERE id=? AND conversation=?', (job_id, source['conversation_id'])).fetchone()
        return dict(row) if row else None

    async def submit(self, source, prompt, message_id=None, index=1):
        config = self.profiles(True)
        profile = next((x for x in config['items'] if x['id'] == config['active']), None)
        if profile:
            profile = endpoints(profile)
        if not profile or (message_id and not profile['edit_url']):
            raise ValueError('请配置生图或修图接口')
        reference = self.reference(source, message_id, index) if message_id else None
        fingerprint = hashlib.sha256(json.dumps([source['id'], prompt, message_id, index], ensure_ascii=False).encode()).hexdigest()
        self.initialize()
        with self.storage._database() as db:
            db.execute('BEGIN IMMEDIATE')
            old = db.execute('SELECT id,status,result,error FROM visual_jobs WHERE fingerprint=?', (fingerprint,)).fetchone()
            if old:
                return dict(old)
            job_id = uuid4().hex
            db.execute('INSERT INTO visual_jobs(id,source,conversation,fingerprint,status) VALUES(?,?,?,?,?)', (job_id,source['id'],source['conversation_id'],fingerprint,'queued'))
        self.events.publish_event(source["conversation_id"], "visual_job", {"id": job_id, "status": "queued"})
        task = asyncio.create_task(self.run(job_id, source, profile, prompt, reference))
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        return {'id':job_id,'status':'queued'}

    def attach_ready(self, source_id, db=None):
        if db is None:
            self.initialize()
            with self.storage._database() as connection:
                connection.execute('BEGIN IMMEDIATE')
                return self.attach_ready(source_id, connection)
        row = db.execute("SELECT * FROM messages WHERE reply_to_message_id=? AND role='assistant' ORDER BY id DESC LIMIT 1", (source_id,)).fetchone()
        if not row:
            return None
        jobs = db.execute("SELECT id,status,result,error FROM visual_jobs WHERE source=? ORDER BY rowid", (source_id,)).fetchall()
        if not jobs:
            return None
        attachments = json.loads(row['attachments'])
        presentation = json.loads(row['presentation'] or '{}')
        presentation['visual_jobs'] = [{"id": job['id'], "status": job['status'], "error": job['error']} for job in jobs]
        for job in jobs:
            if job['status'] == 'succeeded' and job['result']:
                attachment = json.loads(job['result'])['attachment']
                if not any(item.get('visual_job') == job['id'] for item in attachments):
                    attachments.append(attachment)
        db.execute('UPDATE messages SET attachments=?,presentation=? WHERE id=?', (json.dumps(attachments), json.dumps(presentation), row['id']))
        return dict(db.execute('SELECT * FROM messages WHERE id=?', (row['id'],)).fetchone())

    async def run(self, job_id, source, profile, prompt, reference):
        from server.replies import public_message
        with self.storage._database() as db:
            if not db.execute("UPDATE visual_jobs SET status='running' WHERE id=? AND status='queued'", (job_id,)).rowcount:
                return
        conversation = source['conversation_id']
        attachment = None
        status = 'succeeded'
        try:
            data, mime = await asyncio.to_thread(generate, profile, prompt, reference, self.attachments.max_bytes)
            attachment = self.attachments.upload('Lucien artwork', mime, data)
            attachment.update(source='generated', generation_prompt=prompt, visual_job=job_id)
            if reference:
                attachment['reference_image'] = reference['reference']
            with self.storage._database() as db:
                db.execute('BEGIN IMMEDIATE')
                if not db.execute('SELECT 1 FROM messages WHERE id=? AND conversation_id=?', (source['id'], conversation)).fetchone():
                    raise ValueError('来源消息已删除')
                db.execute("UPDATE visual_jobs SET status='succeeded', result=? WHERE id=?", (json.dumps({'attachment':attachment}),job_id))
                row = self.attach_ready(source['id'], db)
        except Exception:
            status = 'failed'
            if attachment:
                self.attachments.delete_urls([attachment['url']])
            with self.storage._database() as db:
                db.execute("UPDATE visual_jobs SET status='failed',error='生成或保存失败，可能已产生费用，请勿自动重试' WHERE id=?", (job_id,))
                row = self.attach_ready(source['id'], db)
        if row:
            self.events.publish_message(conversation, public_message(row))
        self.events.publish_event(conversation, 'visual_job', {'id':job_id, 'status':status})


@dataclass(frozen=True)
class VisualRead:
    attachment: dict
    text: str
