"""Visual works, stable source references and one-shot image jobs."""
import asyncio
import base64
import hashlib
import io
import http.client
import ssl
import ipaddress
import json
import logging
import re
import shutil
import socket
import subprocess
import tempfile
import time
from pathlib import Path
from dataclasses import dataclass
from urllib.parse import urlsplit, urljoin, parse_qsl, quote, quote_plus
from urllib.error import HTTPError
from email.utils import parsedate_to_datetime
from urllib.request import Request, build_opener, HTTPRedirectHandler
from uuid import uuid4

import requests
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
    provider: str = 'auto'
    protocol: str = 'images'
    task_mode: str = 'auto'
    tasks_url: str = ''
    image_capability: dict = Field(default_factory=dict)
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


def huanling_model_protocol(model):
    model = model.lower().rsplit('/', 1)[-1]
    if model.startswith('gemini-'):
        return 'gemini'
    if model.startswith('midjourney') or re.match(r'^mj(?:[-_]|$)', model):
        return 'mj'
    return None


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
    legacy = 'task_mode' not in item
    item.setdefault('provider', 'auto')
    if item['provider'] == 'auto':
        item['provider'] = 'huanling' if urlsplit(item.get('base_url', '')).hostname == 'api.huanling.icu' else 'custom'
    if legacy and item['provider'] == 'huanling':
        previous_protocol = item['protocol']
        item['protocol'] = huanling_model_protocol(item.get('model', '')) or previous_protocol
        base = item['base_url'].rstrip('/')
        if not base.endswith('/v1'):
            base += '/v1'
        if item['protocol'] != 'chat':
            for key, path in (('url', '/images/generations'), ('edit_url', '/images/edits')):
                if item.get(key) in (base + path, base + path + '/async', base + '/chat/completions'):
                    item[key] = ''
            if item['protocol'] == 'gemini' and item.get('models_url') == base + '/images/models':
                item['models_url'] = ''
    item.setdefault('task_mode', 'auto')
    item.setdefault('tasks_url', '')
    item.setdefault('image_capability', {})
    return item


def task_mode(item):
    mode = item.get('task_mode', 'auto')
    if mode == 'auto':
        return 'async' if item['provider'] == 'huanling' and item['protocol'] != 'chat' else 'sync'
    if mode not in ('sync', 'async') or (mode == 'async' and item['protocol'] == 'chat'):
        raise ValueError('该协议不支持所选任务模式')
    return mode


def api_base_url(item):
    base = item['base_url'].rstrip('/')
    validate_endpoint(base)
    if urlsplit(base).query:
        raise ValueError('基础地址不能包含查询参数')
    if item.get('provider') not in ('huanling', 'custom'):
        raise ValueError('服务商无效')
    if item.get('protocol') not in ('images', 'gemini', 'mj', 'chat'):
        raise ValueError('接口协议无效')
    return base if base.endswith('/v1') else base + '/v1'


def model_directory_url(item, base=None):
    base = base or api_base_url(item)
    directory = '/images/models' if item['provider'] == 'huanling' and item['protocol'] in ('images', 'mj') else '/models'
    url = item.get('models_url') or base + directory
    validate_endpoint(url)
    return url


def endpoints(item):
    item = normalize_profile(item)
    base = api_base_url(item)
    item['api_base'] = base
    protocol = item['protocol']
    mode = item['resolved_mode'] = task_mode(item)
    chat = protocol == 'chat'
    suffix = '/async' if mode == 'async' and protocol != 'mj' else ''
    item['url'] = item.get('url') or base + ('/chat/completions' if chat else '/images/generations' + suffix)
    edit_suffix = '' if item['provider'] == 'huanling' and protocol == 'images' else suffix
    item['edit_url'] = (item.get('edit_url') or base + ('/chat/completions' if chat else '/images/edits' + edit_suffix)) if item.get('edit_enabled', True) else ''
    item['models_url'] = model_directory_url(item, base)
    item['tasks_url'] = item.get('tasks_url') or base + '/images/tasks'
    for key in ('url', 'edit_url', 'tasks_url'):
        if item[key]:
            validate_endpoint(item[key])
    # Legacy standard synchronous paths are normalized by normalize_profile.
    # Explicit overrides must agree with the selected protocol/mode on Huanling.
    if item['provider'] == 'huanling':
        for key in ('url', 'edit_url'):
            path = urlsplit(item[key]).path.rstrip('/')
            if not path:
                continue
            if key == 'edit_url' and protocol == 'images':
                if path.endswith('/async') and mode != 'async':
                    raise ValueError('自定义接口路径与当前任务模式不一致')
                continue
            if protocol != 'chat' and ('/images/generations' in path or '/images/edits' in path):
                if path.endswith('/async') != bool(suffix):
                    raise ValueError('自定义接口路径与当前任务模式不一致')
    return item


def huanling_sync_edit(profile):
    if profile.get('provider') != 'huanling' or profile.get('protocol') != 'images':
        return False
    path = urlsplit(profile.get('edit_url') or '').path.rstrip('/')
    return '/images/edits' in path and not path.endswith('/async')


PARAMETER_ALIASES = {
    'size': ('size', 'sizes', 'supported_sizes', 'supported_size', 'size_options', 'supported_image_sizes', 'supports_size'),
    'quality': ('quality', 'qualities', 'supported_qualities', 'supported_quality', 'quality_options', 'supports_quality'),
    'aspect_ratio': ('aspect_ratio', 'aspect_ratios', 'aspectRatio', 'supported_aspect_ratios', 'supported_aspect_ratio', 'aspect_ratio_options', 'supports_aspect_ratio'),
    'resolution': ('resolution', 'resolutions', 'imageSize', 'image_sizes', 'supported_resolutions', 'supported_resolution', 'resolution_options', 'supports_resolution'),
    'n': ('n', 'n_options', 'supported_n', 'image_counts'),
}


def capability_value(capability, names):
    for container in (capability, capability.get('parameters'), capability.get('options'), capability.get('supported_parameters'), capability.get('supported_params')):
        if isinstance(container, dict):
            for name in names:
                if name in container:
                    return container[name]
        elif isinstance(container, list):
            for entry in container:
                if isinstance(entry, str) and entry in names:
                    return True
                if isinstance(entry, dict) and (entry.get('name') or entry.get('key')) in names:
                    return entry
    return None


def parameter_options(capability):
    result = {}
    for field, names in PARAMETER_ALIASES.items():
        value = capability_value(capability, names)
        if isinstance(value, dict):
            if value.get('supported') is False or value.get('enabled') is False:
                continue
            value = next((value[key] for key in ('options', 'values', 'enum', 'allowed_values', 'supported_values')
                          if isinstance(value.get(key), list)), value.get('supported', value.get('enabled')))
        if isinstance(value, list):
            options = []
            for option in value:
                if isinstance(option, dict):
                    option = option.get('value', option.get('id'))
                if isinstance(option, (str, int, float)) and not isinstance(option, bool):
                    options.append(str(option))
            if options:
                result[field] = list(dict.fromkeys(options))
        elif value is True:
            result[field] = []
        elif isinstance(value, str) and value:
            result[field] = [value]
    return result


def reference_limit(profile):
    capability = profile.get('image_capability') or {}
    if capability_value(capability, ('supports_edit', 'supports_image_edit', 'supports_reference_image')) is False:
        return 0
    value = capability_value(capability, ('max_reference_images', 'max_input_images', 'max_reference_image_count',
                                           'max_reference_count', 'max_edit_images', 'reference_image_limit', 'max_input_image_count', 'max_reference_image_num'))
    if value is None:
        reference = capability_value(capability, ('reference_images', 'input_images', 'image', 'image[]'))
        if isinstance(reference, dict):
            value = reference.get('max', reference.get('max_count', reference.get('maximum', reference.get('max_items'))))
    if isinstance(value, dict):
        value = value.get('max', value.get('maximum', value.get('max_count')))
    if isinstance(value, (int, str)) and str(value).isdigit():
        return min(16, int(value))
    if capability_value(capability, ('supports_multiple_images', 'supports_multi_image', 'supports_multiple_reference_images', 'supports_multi_image_edit')) is True:
        return 16
    return 1


def supported_parameters(profile):
    capability = profile.get('image_capability') or {}
    options = parameter_options(capability)
    if not capability:
        if profile['protocol'] == 'gemini':
            return {'aspect_ratio': [], 'resolution': []}
        if profile['provider'] == 'custom':
            return {key: [] for key in PARAMETER_ALIASES}
    if profile['protocol'] == 'gemini':
        return {key: value for key, value in options.items() if key in ('aspect_ratio', 'resolution')}
    return options


def request_parameters(profile):
    options = supported_parameters(profile)
    params = {}
    for key in ('size', 'quality', 'aspect_ratio', 'resolution'):
        value = profile.get(key, 'auto')
        if key in options and value and value != 'auto':
            if options[key] and value not in options[key]:
                raise ValueError(f'当前模型不支持 {key}={value}')
            params[key] = value
    return params


class ImageUpstreamError(ValueError):
    def __init__(self, status, detail, retry_after=None):
        self.status = status
        self.retry_after = retry_after
        super().__init__(detail)


class ImageTestError(ValueError):
    def __init__(self, detail, status=502, upstream_status=None):
        self.status = status
        self.upstream_status = upstream_status
        super().__init__(detail)


def redact_image_error(detail, profile):
    text = str(detail)
    secrets = [profile.get('key', '')]
    for key in ('url', 'edit_url', 'models_url', 'tasks_url', 'poll_url', 'download_url'):
        try:
            secrets.extend(value for _, value in parse_qsl(urlsplit(profile.get(key, '')).query))
        except ValueError:
            pass
    for secret in sorted(set(secrets) - {''}, key=len, reverse=True):
        for value in {secret, quote(secret, safe=''), quote_plus(secret), json.dumps(secret)[1:-1]}:
            text = text.replace(value, '[redacted]')
    text = re.sub(r"""(?i)((?:authorization|api[_ -]?key|access[_ -]?token|token|cookie|password|secret|signature|credential)["']?\s*[:=]\s*)(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|(?:(?:bearer|basic)\s+)?[^\s,;\]}]+)""", r'\1[redacted]', text)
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


def origin(url):
    parsed = urlsplit(url)
    return parsed.scheme, parsed.hostname, parsed.port or 443


def poll_endpoint(profile, submission_url, task_id, path):
    if path:
        if path.startswith('v1/'):
            path = '/' + path
        base = profile['api_base'].rstrip('/') + '/'
        endpoint = urljoin(submission_url if path.startswith('/') or origin(base) != origin(submission_url) else base, path)
    else:
        endpoint = profile['tasks_url'].rstrip('/') + '/' + quote(task_id, safe='')
    validate_endpoint(endpoint)
    if origin(endpoint) != origin(submission_url):
        raise ValueError('任务查询地址与提交服务不同源')
    return endpoint


def retry_delay(value, protocol):
    default = 4 if protocol == 'mj' else 3
    if value is None:
        return default
    try:
        return max(0, float(value))
    except (ValueError, TypeError):
        try:
            return max(0, parsedate_to_datetime(value).timestamp() - time.time())
        except (ValueError, TypeError, OverflowError):
            return default


@dataclass
class UpstreamResponse:
    status: int
    payload: dict
    headers: object


def request_image_json(url, headers, limit, body=None, timeout=30):
    from server.integrations import _PROVIDER_USER_AGENT

    headers = {**headers, 'User-Agent': _PROVIDER_USER_AGENT, 'Accept': 'application/json'}
    validate_endpoint(url)
    try:
        with build_opener(NoRedirect()).open(Request(url, data=body, headers=headers), timeout=timeout) as response:
            status = response.status
            response_headers = getattr(response, 'headers', {}) or {}
            raw = response.read(limit * 2 + 1)
    except HTTPError as error:
        try:
            detail = error.read(8192).decode('utf-8', errors='replace') or str(error.reason)
        except (OSError, AttributeError):
            detail = str(error.reason)
        finally:
            error.close()
        raise ImageUpstreamError(error.code, detail, error.headers.get('Retry-After') if error.headers else None) from None
    return image_response(status, raw, response_headers)


def image_response(status, raw, response_headers):
    try:
        payload = json.loads(raw)
        if not isinstance(payload, dict):
            raise ValueError('上游响应必须为 JSON 对象')
    except (ValueError, UnicodeError):
        raise ImageUpstreamError(status, '上游返回无效 JSON：' + raw[:8192].decode('utf-8', errors='replace')) from None
    return UpstreamResponse(status, payload, response_headers)


def read_limited(response, limit):
    chunks = []
    size = 0
    for chunk in response.iter_content(chunk_size=65536):
        if not chunk:
            continue
        remaining = limit - size
        if len(chunk) >= remaining:
            chunks.append(chunk[:remaining])
            break
        chunks.append(chunk)
        size += len(chunk)
    return b''.join(chunks)


def request_image_multipart(url, headers, limit, fields, files, timeout=60):
    """Upload multipart fields/files with the mature HTTP client's encoder."""
    from server.integrations import _PROVIDER_USER_AGENT

    headers = {**headers, 'User-Agent': _PROVIDER_USER_AGENT, 'Accept': 'application/json'}
    validate_endpoint(url)
    try:
        response = requests.post(url, headers=headers, data=fields, files=files,
                                 timeout=timeout, allow_redirects=False, stream=True)
    except requests.RequestException as error:
        raise OSError(str(error)) from None
    try:
        status = response.status_code
        response_headers = getattr(response, 'headers', {}) or {}
        if not 200 <= status < 300:
            raw = read_limited(response, 8192)
            detail = raw.decode('utf-8', errors='replace') or f'HTTP {status}'
            raise ImageUpstreamError(status, detail, response_headers.get('Retry-After'))
        raw = read_limited(response, limit * 2 + 1)
    finally:
        response.close()
    return image_response(status, raw, response_headers)


def request_image_curl_edit(profile, prompt, references, limit):
    """Send a Huanling sync edit using the verified curl multipart behavior."""
    url = profile['edit_url']
    validate_endpoint(url)
    curl = shutil.which('curl')
    if not curl:
        raise OSError('未找到 curl')
    key = profile.get('key', '')
    if any(char in key for char in '\r\n'):
        raise ValueError('API Key 格式无效')
    config = ''
    if key:
        escaped = key.replace('\\', '\\\\').replace('"', '\\"')
        config = f'header = "Authorization: Bearer {escaped}"\n'
    handle = tempfile.NamedTemporaryFile(prefix='sienna-edit-', suffix='.json', delete=False)
    response_path = Path(handle.name)
    handle.close()
    field = 'image[]' if len(references) > 1 else 'image'
    try:
        command = [
            curl, '--silent', '--show-error', '--max-time', '300', '--connect-timeout', '20',
            '--config', '-', '--request', 'POST', url,
            '--form-string', f"model={profile['model']}",
            '--form-string', f'prompt={prompt}',
        ]
        for reference in references:
            command.extend(['--form', f"{field}=@{reference['path']};type={reference['mime']}"])
        command.extend(['--output', str(response_path), '--write-out', '%{http_code}'])
        try:
            process = subprocess.run(command, input=config.encode('utf-8'), capture_output=True,
                                     timeout=315, check=False)
        except subprocess.TimeoutExpired:
            raise OSError('修图请求超过 300 秒') from None
        if process.returncode != 0:
            detail = process.stderr.decode('utf-8', errors='replace').strip()
            raise OSError(detail or f'curl 请求失败（退出码 {process.returncode}）')
        try:
            status = int(process.stdout.decode('ascii', errors='ignore').strip() or '0')
        except ValueError:
            status = 0
        raw = response_path.read_bytes()[:limit * 2 + 1]
    finally:
        response_path.unlink(missing_ok=True)
    if not 200 <= status < 300:
        detail = raw[:8192].decode('utf-8', errors='replace') or f'HTTP {status}'
        raise ImageUpstreamError(status, detail)
    return image_response(status, raw, {})


def auth_headers(profile):
    return {'Authorization': 'Bearer ' + profile['key']} if profile['key'] else {}


def generate(profile, prompt, references, limit, idempotency_key=''):
    references = references or []
    url = profile['edit_url'] if references else profile['url']
    headers = auth_headers(profile)
    protocol = profile['protocol']
    if references and huanling_sync_edit(profile):
        return request_image_curl_edit(profile, prompt, references, limit)
    options = request_parameters(profile)
    params = {'model': profile['model'], 'prompt': prompt, **options}
    if protocol == 'gemini':
        parts = [{'text': prompt}]
        for reference in references:
            parts.append({'inlineData': {
                'mimeType': reference['mime'],
                'data': base64.b64encode(Path(reference['path']).read_bytes()).decode(),
            }})
        image_config = {}
        for source, target in (('aspect_ratio', 'aspectRatio'), ('resolution', 'imageSize')):
            if source in options:
                image_config[target] = options[source]
        params = {'model': profile['model'], 'contents': [{'role': 'user', 'parts': parts}],
                  'generationConfig': {'responseModalities': ['TEXT', 'IMAGE']}}
        if image_config:
            params['generationConfig']['imageConfig'] = image_config
    elif protocol == 'chat':
        content = prompt
        if references:
            content = [{'type': 'text', 'text': prompt}]
            for reference in references:
                data = base64.b64encode(Path(reference['path']).read_bytes()).decode()
                content.append({'type': 'image_url', 'image_url': {'url': f"data:{reference['mime']};base64,{data}"}})
        params = {'model': profile['model'], 'stream': False,
                  'messages': [{'role': 'user', 'content': content}], **options}
    else:
        if protocol == 'images':
            n_options = supported_parameters(profile).get('n')
            if n_options is not None and (not n_options or '1' in n_options):
                params['n'] = 1
            if profile['provider'] == 'huanling':
                formats = capability_value(profile.get('image_capability') or {},
                                           ('response_format', 'response_formats', 'supported_response_formats'))
                if isinstance(formats, dict):
                    formats = formats.get('options', formats.get('values', formats.get('enum', formats.get('supported'))))
                if formats is None or formats is True or formats == 'url' or isinstance(formats, list) and 'url' in formats:
                    params['response_format'] = 'url'
        if protocol == 'mj' and profile['resolved_mode'] == 'async':
            headers.update({'Prefer': 'respond-async', 'Idempotency-Key': idempotency_key})
    if references and protocol in ('images', 'mj'):
        field = 'image[]' if len(references) > 1 else 'image'
        extensions = {'image/png': 'png', 'image/jpeg': 'jpg', 'image/webp': 'webp', 'image/gif': 'gif'}
        files = [(field, (f"image.{extensions.get(reference['mime'], 'img')}",
                          Path(reference['path']).read_bytes(), reference['mime']))
                 for reference in references]
        return request_image_multipart(url, headers, limit, params, files,
                                       timeout=1200 if profile['resolved_mode'] == 'sync' else 60)
    else:
        body = json.dumps(params).encode()
        headers['Content-Type'] = 'application/json'
    return request_image_json(url, headers, limit, body, timeout=1200 if profile['resolved_mode'] == 'sync' else 60)


def result_items(response, profile, asynchronous=False):
    payload = response.payload
    if payload.get('error'):
        raise ImageUpstreamError(response.status, json.dumps(payload['error'], ensure_ascii=False))
    if asynchronous:
        items = (payload.get('result') or {}).get('data')
    elif profile['protocol'] == 'chat':
        content = payload.get('choices', [{}])[0].get('message', {}).get('content', '')
        items = []
        if isinstance(content, list):
            for part in content:
                if part.get('type') == 'image_url':
                    value = part.get('image_url', {}).get('url')
                    if value:
                        items.append({'url': value})
            content = ' '.join(str(part.get('text', '')) for part in content)
        if isinstance(content, str) and content.startswith('data:image/'):
            items.append({'url': content})
        elif not items and isinstance(content, str):
            items.extend({'url': match.group(1) or match.group(0)}
                         for match in re.finditer(r'!\[[^]]*\]\((https://[^\s)]+)\)|(?:https://[^\s)]+)', content))
        if not items and isinstance(content, str):
            raise ImageUpstreamError(response.status, '上游未返回图片：' + content[:8192])
    else:
        items = payload.get('data')
        if items is None and profile['protocol'] == 'gemini':
            items = [{'b64_json': part['inlineData']['data']}
                     for candidate in payload.get('candidates', [])
                     for part in candidate.get('content', {}).get('parts', []) if part.get('inlineData', {}).get('data')]
    if not isinstance(items, list) or not items:
        raise ImageUpstreamError(response.status, '上游未返回图片数据')
    return items


def decode_picture(item, limit):
    if not isinstance(item, dict):
        raise ValueError('图片数据格式无效')
    if item.get('b64_json'):
        data = base64.b64decode(item['b64_json'], validate=True)
    else:
        url = item.get('url', '')
        if url.startswith('data:image/'):
            data = base64.b64decode(url.split(',', 1)[1], validate=True)
        else:
            data = download(url, limit)
    if not 0 < len(data) <= limit:
        raise ValueError('图片大小超限')
    with Image.open(io.BytesIO(data)) as image:
        mime = Image.MIME.get(image.format)
        image.verify()
    if mime not in {'image/png', 'image/jpeg', 'image/webp', 'image/gif'}:
        raise ValueError('不支持的图片格式')
    return data, mime


ACTIVE_JOBS = ('queued', 'submitting', 'processing', 'delivering')
RECOVERABLE_JOBS = ('processing', 'delivering', 'poll_failed', 'download_failed')
TERMINAL_JOBS = ('succeeded', 'failed', 'interrupted', 'unknown')
TASK_TIMEOUT = 30 * 60
TASK_RETENTION = 24 * 60 * 60


def stored_attachments(result):
    value = json.loads(result or '{}')
    return value.get('attachments', [value['attachment']] if value.get('attachment') else [])


class VisualService:
    def __init__(self, storage, attachments, events):
        self.storage, self.attachments, self.events = storage, attachments, events
        self.tasks = {}

    def initialize(self):
        self.storage.initialize()

    async def recover(self):
        self.initialize()
        with self.storage._database() as db:
            rows = [dict(row) for row in db.execute(
                "SELECT * FROM visual_jobs WHERE status IN ('queued','running','submitting','processing','delivering','poll_failed','download_failed')"
            )]
        for row in rows:
            if row['protocol'] == 'codex_native':
                if row['purpose'] == 'test' and not json.loads(row['request_data']).get('saved_path'):
                    self.finish(row, 'interrupted' if row['status'] == 'queued' else 'unknown',
                                '服务重启，原生测试未完成；不会自动重新生图',
                                submission_state='not_submitted' if row['status'] == 'queued' else 'unknown')
                    continue
                if json.loads(row['request_data']).get('saved_path'):
                    self.update(row['id'], status='download_failed')
                    self.resume(self.job(row['id']))
                else:
                    self.update(row['id'], status='download_failed', error='Codex 原图缺少可恢复的本地路径；不会重新生图')
                continue
            delivery = json.loads(row['request_data'] or '{}').get('delivery_urls') or []
            done = {item.get('visual_index', 1) for item in stored_attachments(row['result'])}
            if row['status'] in ('delivering', 'download_failed') and delivery and all(index in done for index in range(1, len(delivery) + 1)):
                self.finish(row, 'succeeded')
            elif self.can_resume(row):
                self.resume(row)
            elif row['status'] in ('poll_failed', 'download_failed') and row['submitted_at'] and time.time() - row['submitted_at'] > TASK_RETENTION:
                snapshot = json.loads(row['profile_snapshot'] or '{}')
                snapshot.pop('key', None)
                self.update(row['id'], profile_snapshot=json.dumps(snapshot))
            elif row['status'] in ('queued', 'running', 'submitting', 'processing', 'delivering'):
                if row['status'] == 'queued':
                    self.finish(row, 'interrupted', '服务重启，任务尚未提交')
                elif row['upstream_id']:
                    state = 'download_failed' if row['upstream_status'] == 'completed' else 'poll_failed'
                    snapshot = json.loads(row['profile_snapshot'] or '{}')
                    if row['submitted_at'] and time.time() - row['submitted_at'] > TASK_RETENTION:
                        snapshot.pop('key', None)
                    self.update(row['id'], status=state, error='原任务查询路径不可用或已超过保留期限',
                                profile_snapshot=json.dumps(snapshot))
                else:
                    self.finish(row, 'unknown', '服务重启，提交结果未知，请勿自动重试', submission_state='unknown')

    def profiles(self, private=False):
        self.storage.initialize()
        with self.storage._database() as db:
            row = db.execute("SELECT value FROM app_preferences WHERE key='visual_profiles'").fetchone()
        value = json.loads(row[0]) if row else {'active': '', 'items': []}
        value['items'] = [normalize_profile(item) for item in value['items']]
        if not private:
            value['items'] = [{**{k:v for k,v in item.items() if k != 'key'},
                               'key_configured': bool(item['key']),
                               'resolved_mode': task_mode(item),
                               'parameter_options': supported_parameters(item),
                               'reference_limit': reference_limit(item)} for item in value['items']]
        return value

    def retain_key(self, item, old):
        if old and not item['key']:
            previous = endpoints(old)
            current = endpoints(item)
            previous_origins = {origin(previous[key]) for key in ('url', 'edit_url', 'models_url', 'tasks_url') if previous[key]}
            current_origins = {origin(current[key]) for key in ('url', 'edit_url', 'models_url', 'tasks_url') if current[key]}
            if not current_origins <= previous_origins:
                raise ValueError('更换服务地址时请重新填写 API Key')
            item['key'] = old['key']
        return item

    def configure(self, profile=None, active=None, delete=None):
        self.storage.initialize()
        with self.storage._database() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute("SELECT value FROM app_preferences WHERE key='visual_profiles'").fetchone()
            value = json.loads(row[0]) if row else {'active': '', 'items': []}
            items = value['items']
            if profile:
                item = normalize_profile(profile.model_dump())
                self.validate_request(endpoints(item), [])
                item['id'] = profile.id or uuid4().hex
                old = next((x for x in items if x['id'] == item['id']), None)
                self.retain_key(item, old)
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

    def model_catalog(self, profile):
        item = normalize_profile(profile)
        old = next((p for p in self.profiles(True)['items'] if p['id'] == item.get('id')), None)
        item['models_url'] = model_directory_url(item)
        if old and not item['key']:
            if origin(model_directory_url(old)) != origin(item['models_url']):
                raise ValueError('更换模型目录地址时请重新填写 API Key')
            item['key'] = old['key']
        if item['provider'] == 'huanling' and not item['key']:
            raise ValueError('请填写 API Key 或选择已保存密钥的配置')
        headers = auth_headers(item)
        try:
            response = request_image_json(item['models_url'], headers, 4 * 1024 * 1024)
        except (ImageUpstreamError, OSError) as error:
            raise ImageUpstreamError(getattr(error, 'status', None), redact_image_error(error, item)) from None
        if response.payload.get('error'):
            raise ImageUpstreamError(response.status, redact_image_error(response.payload['error'], item))
        rows = response.payload.get('data')
        if rows is None:
            rows = response.payload.get('models')
        if not isinstance(rows, list):
            raise ImageUpstreamError(response.status, '模型目录响应格式无效')
        models = []
        for row in rows:
            if not isinstance(row, dict) or not (row.get('id') or row.get('name')):
                continue
            model = str(row.get('id') or row.get('name'))
            capability = row.get('image_capability')
            info = {**item, 'image_capability': capability if isinstance(capability, dict) else {}}
            models.append({'id': model, 'image_capability': info['image_capability'],
                           'parameter_options': supported_parameters(info), 'reference_limit': reference_limit(info)})
        return {'models': [model['id'] for model in models], 'items': models}

    def reference(self, source, message_id, index):
        row = self.storage.message_by_id(message_id)
        if (not row or not source or row['conversation_id'] != source['conversation_id']
                or message_id > source.get('max_message_id', source.get('id', 0))
                or (source.get('hook_decision_id') and row['role'] == 'assistant' and row['reply_status'] != 'succeeded')):
            raise ValueError('图片或作品引用不可用')
        items = json.loads(row['attachments'])
        if not 1 <= index <= len(items):
            raise ValueError('附件不存在')
        item = self.attachments.resolve([items[index-1]])[0]
        if item['kind'] != 'image':
            raise ValueError('不是图片')
        item['reference'] = f'{message_id}:{index}'
        return item

    def job(self, job_id):
        self.initialize()
        with self.storage._database() as db:
            row = db.execute('SELECT * FROM visual_jobs WHERE id=?', (job_id,)).fetchone()
        return dict(row) if row else None

    def can_resume(self, row):
        if row['protocol'] == 'codex_native':
            return row['status'] == 'download_failed' and bool(json.loads(row['request_data']).get('saved_path'))
        if row['status'] not in RECOVERABLE_JOBS or not row['profile_snapshot'] or not row['submitted_at']:
            return False
        if time.time() - row['submitted_at'] > TASK_RETENTION:
            return False
        if row['upstream_id'] and row['poll_url']:
            return True
        if row['status'] not in ('delivering', 'download_failed'):
            return False
        done = {item.get('visual_index', 1) for item in stored_attachments(row['result'])}
        urls = json.loads(row['request_data'] or '{}').get('delivery_urls') or []
        return any(item and index not in done for index, item in enumerate(urls, 1))

    def public_job(self, row):
        end = time.time() if row['status'] in ACTIVE_JOBS else row['updated_at']
        return {**{key: row[key] for key in ('id', 'status', 'error', 'protocol', 'task_mode',
                                            'upstream_id', 'upstream_status', 'submission_state', 'http_status')},
                'result': {'attachments': stored_attachments(row['result'])},
                'elapsed_ms': max(0, round((end - row['created_at']) * 1000)) if row['created_at'] else 0,
                'can_resume': row['status'] in ('download_failed', 'poll_failed') and self.can_resume(row),
                **({'test_mode': 'native' if row['protocol'] == 'codex_native' else 'external',
                    'model': json.loads(row['profile_snapshot'] or '{}').get('model', '')}
                   if row['purpose'] == 'test' else {})}

    def status(self, source, job_id, resume=False):
        row = self.job(job_id)
        if not row or row['purpose'] not in ('chat', 'hook', 'appointment') or row['conversation'] != source['conversation_id']:
            return None
        if resume and self.can_resume(row):
            self.resume(row)
            row = self.job(job_id)
        return self.public_job(row)

    def latest_test(self):
        self.initialize()
        with self.storage._database() as db:
            row = db.execute("SELECT * FROM visual_jobs WHERE purpose='test' ORDER BY created_at DESC LIMIT 1").fetchone()
        return self.public_job(dict(row)) if row else None

    def test_status(self, job_id, resume=False):
        row = self.job(job_id)
        if not row or row['purpose'] != 'test':
            return None
        if resume and self.can_resume(row):
            self.resume(row)
            row = self.job(job_id)
        return self.public_job(row)

    def validate_request(self, profile, references):
        # Older custom services selected the Images/Chat body by a recognized
        # override path. Resolve that choice once, before persisting the job.
        if profile['provider'] == 'custom' and profile['protocol'] in ('images', 'chat'):
            path = urlsplit(profile['edit_url'] if references else profile['url']).path
            if '/chat/completions' in path:
                profile['protocol'] = 'chat'
            elif '/images/' in path:
                profile['protocol'] = 'images'
            if profile['protocol'] == 'chat' and profile['resolved_mode'] == 'async':
                raise ValueError('Chat Completions 不支持异步任务模式')
        expected = huanling_model_protocol(profile['model']) if profile['provider'] == 'huanling' else None
        if expected and profile['protocol'] != expected:
            name = 'Gemini 原生图片协议' if expected == 'gemini' else 'Midjourney'
            raise ValueError(f'当前模型需要使用 {name}，请在服务配置中选择对应协议')
        if references and not profile['edit_url']:
            raise ValueError('当前配置未启用修图' if not profile.get('edit_enabled', True) else '请配置修图接口')
        limit = reference_limit(profile)
        if len(references) > limit:
            raise ValueError('当前模型不支持修图' if limit == 0 else f'当前模型最多支持 {limit} 张参考图')
        request_parameters(profile)
        if profile['resolved_mode'] == 'async' and not (references and huanling_sync_edit(profile)):
            submission_url = profile['edit_url'] if references else profile['url']
            poll_endpoint(profile, submission_url, 'validation', '')

    async def submit(self, source, prompt, message_id=None, index=1, references=None):
        config = self.profiles(True)
        profile = next((x for x in config['items'] if x['id'] == config['active']), None)
        if not profile:
            raise ValueError('请配置生图服务')
        try:
            profile = endpoints(profile)
        except ValueError as error:
            raise ValueError(redact_image_error(error, profile)) from None
        if message_id and references:
            raise ValueError('请使用单张引用或 references 列表')
        refs = references or ([{'message_id':message_id, 'index':index}] if message_id else [])
        resolved = [self.reference(source, ref['message_id'], ref.get('index', 1)) for ref in refs]
        try:
            self.validate_request(profile, resolved)
        except ValueError as error:
            raise ValueError(redact_image_error(error, profile)) from None
        # Preserve the legacy single-image fingerprint for existing paid jobs.
        if source.get('hook_decision_id') is not None:
            fingerprint_data = ['hook', source['hook_decision_id'], prompt, refs, index]
        elif len(refs) == 1:
            fingerprint_data = [source['id'], prompt, refs[0]['message_id'], refs[0].get('index', 1)]
        elif not refs:
            fingerprint_data = [source['id'], prompt, None, index]
        else:
            fingerprint_data = [source['id'], prompt, refs]
        if source.get("for_appointment"):
            fingerprint_data = ["appointment", *fingerprint_data]
        fingerprint = hashlib.sha256(json.dumps(fingerprint_data, ensure_ascii=False).encode()).hexdigest()
        return self.reserve(profile, prompt, resolved, source, fingerprint)

    async def test_native(self, prompt, model, request_id, references=None):
        return self.reserve({'id': 'codex', 'provider': 'codex', 'protocol': 'codex_native',
                             'resolved_mode': 'native', 'model': model}, prompt, references or [], None,
                            'test:' + request_id)

    async def test_generate(self, profile, prompt, request_id=None, references=None):
        references = references or []
        item = normalize_profile(profile.model_dump())
        old = next((p for p in self.profiles(True)['items'] if p['id'] == item['id']), None)
        if item['id'] and not old and not item['key']:
            raise ImageTestError('已保存的配置不存在', status=400)
        if any(reference.get('kind') != 'image' or not reference.get('path') for reference in references):
            raise ImageTestError('参考文件必须是图片', status=400)
        try:
            self.retain_key(item, old)
            item = endpoints(item)
            self.validate_request(item, references)
        except ValueError as error:
            raise ImageTestError(redact_image_error(error, item), status=400) from None
        parts = [prompt.strip()]
        for name, label in (('positive_prompt','正向提示词'), ('negative_prompt','负向提示词（请避免）')):
            if item.get(name, '').strip():
                parts.append(label + '：' + item[name].strip())
        return self.reserve(item, '\n'.join(parts), references, None, 'test:' + (request_id or uuid4().hex))

    def reserve(self, profile, prompt, references, source, fingerprint):
        job_mode = 'sync' if references and huanling_sync_edit(profile) else profile['resolved_mode']
        self.initialize()
        with self.storage._database() as db:
            db.execute('BEGIN IMMEDIATE')
            old = db.execute('SELECT * FROM visual_jobs WHERE fingerprint=?', (fingerprint,)).fetchone()
            if source is None and not old:
                old = db.execute("SELECT * FROM visual_jobs WHERE purpose='test' AND status IN ('queued','submitting','processing','delivering') ORDER BY created_at DESC LIMIT 1").fetchone()
            if old:
                if source is None and ((old['protocol'] == 'codex_native') != (profile['protocol'] == 'codex_native')):
                    raise ImageTestError('已有其他生图方式的测试任务，请先查看原任务；不会切换渠道', status=409)
                return self.public_job(dict(old))
            job_id = uuid4().hex
            now = time.time()
            db.execute("""
                INSERT INTO visual_jobs(id,source,conversation,hook_decision_id,fingerprint,status,purpose,profile_id,profile_snapshot,
                    request_data,protocol,task_mode,submission_state,idempotency_key,created_at,updated_at)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """, (job_id, source.get('id') if source else None, source['conversation_id'] if source else '',
                  source.get('hook_decision_id') if source else None,
                  fingerprint, 'queued', ('appointment' if source.get('for_appointment') else 'hook' if source.get('hook_decision_id') is not None else 'chat') if source else 'test', profile.get('id', ''), json.dumps(profile),
                  json.dumps({'prompt':prompt, 'references':references}), profile['protocol'], job_mode,
                  'not_submitted', job_id if profile['protocol'] == 'mj' and profile['resolved_mode'] == 'async' else '', now, now))
        self.publish(job_id)
        self.schedule(job_id)
        return self.public_job(self.job(job_id))

    def schedule(self, job_id):
        if job_id not in self.tasks:
            row = self.job(job_id)
            if row and row['protocol'] == 'codex_native' and row['purpose'] == 'test' and row['status'] == 'queued':
                from server.native_image_test import run_native_test
                pending = run_native_test(self, job_id)
            else:
                pending = self._resume_codex_import(job_id) if row and row['protocol'] == 'codex_native' else self.run(job_id)
            task = asyncio.create_task(pending)
            self.tasks[job_id] = task
            task.add_done_callback(lambda finished: self.tasks.pop(job_id, None))

    def resume(self, row):
        if row['id'] not in self.tasks and self.can_resume(row):
            self.update(row['id'], status='delivering' if row['upstream_status'] == 'completed' or row['status'] == 'download_failed' else 'processing')
            self.schedule(row['id'])

    async def import_codex_image(self, source, item, *, codex_home):
        """Register an already generated artifact. Never call the external generator."""
        thread, turn, ident = (str(item.get(key) or '') for key in ('thread_id', 'turn_id', 'id'))
        if not all((thread, turn, ident)):
            raise ValueError('Codex 生图结果缺少事件标识')
        fingerprint = 'codex:' + hashlib.sha256(json.dumps(
            [str(Path(codex_home).resolve()), thread, turn, ident]).encode()).hexdigest()
        self.initialize()
        with self.storage._database() as db:
            db.execute('BEGIN IMMEDIATE')
            old = db.execute('SELECT * FROM visual_jobs WHERE fingerprint=?', (fingerprint,)).fetchone()
            if old:
                return self.public_job(dict(old))
            job_id, at = uuid4().hex, time.time()
            completed = item.get('status') == 'completed' and not item.get('failure')
            request = {'prompt': item.get('revisedPrompt') or '', 'references': [],
                       'codex_home': str(Path(codex_home).resolve()), 'thread_id': thread,
                       'turn_id': turn, 'item_id': ident, 'saved_path': item.get('savedPath') or ''}
            db.execute('''INSERT INTO visual_jobs(id,source,conversation,hook_decision_id,fingerprint,status,
                purpose,request_data,protocol,task_mode,submission_state,upstream_id,upstream_status,
                created_at,submitted_at,updated_at,error) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                (job_id, source.get('id'), source['conversation_id'], source.get('hook_decision_id'), fingerprint,
                 'delivering' if completed else 'failed', 'hook' if source.get('hook_decision_id') is not None else 'chat',
                 json.dumps(request), 'codex_native', 'local', 'accepted', item.get('generationId') or ident,
                 'completed' if completed else 'failed', at, at, at,
                 '' if completed else 'Codex 原生生图未成功；不会改用外接服务'))
        if completed:
            await self._resume_codex_import(job_id, inline_result=item.get('result'))
        else:
            self.publish(job_id)
        return self.public_job(self.job(job_id))

    async def import_codex_test_result(self, job_id, item, *, codex_home):
        row = self.job(job_id)
        if not row or row['purpose'] != 'test' or row['protocol'] != 'codex_native':
            raise ValueError('原生测试任务不存在')
        request = json.loads(row['request_data'])
        request.update(codex_home=str(Path(codex_home).resolve()), thread_id=item['thread_id'],
                       turn_id=item['turn_id'], item_id=item['id'], saved_path=item.get('savedPath') or '')
        self.update(job_id, request_data=json.dumps(request), upstream_id=item.get('generationId') or item['id'],
                    upstream_status=item.get('status') or 'unknown')
        if item.get('status') != 'completed' or item.get('failure'):
            self.finish(self.job(job_id), 'failed', 'Codex 原生生图未成功；不会改用外接服务')
            return
        self.update(job_id, status='delivering', upstream_status='completed')
        await self._resume_codex_import(job_id, inline_result=item.get('result'))

    async def _resume_codex_import(self, job_id, *, inline_result=None):
        task = asyncio.create_task(asyncio.to_thread(self._import_codex_result, job_id, inline_result=inline_result))
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            await task
            self.publish(job_id)
            raise
        self.publish(job_id)

    def _import_codex_result(self, job_id, *, inline_result=None):
        attachment = None
        try:
            # Serialize import and result registration, including duplicate completion events.
            with self.storage._database() as db:
                db.execute('BEGIN IMMEDIATE')
                row = db.execute('SELECT * FROM visual_jobs WHERE id=?', (job_id,)).fetchone()
                if not row or stored_attachments(row['result']):
                    return
                request = json.loads(row['request_data'])
                limit = self.attachments.max_bytes
                saved_path = request.get('saved_path')
                if saved_path:
                    root = (Path(request['codex_home']) / 'generated_images' / request['thread_id']).resolve()
                    if root.parent != (Path(request['codex_home']) / 'generated_images').resolve():
                        raise ValueError('invalid thread path')
                    path = Path(saved_path).resolve()
                    if not path.is_relative_to(root) or not path.is_file() or not 0 < path.stat().st_size <= limit:
                        raise ValueError('invalid image path')
                    data = path.read_bytes()
                    with Image.open(io.BytesIO(data)) as image:
                        mime = Image.MIME.get(image.format)
                        image.verify()
                    if mime not in {'image/png', 'image/jpeg', 'image/webp', 'image/gif'}:
                        raise ValueError('invalid image format')
                elif isinstance(inline_result, str) and 0 < len(inline_result) <= (limit + 2) // 3 * 4 + 100:
                    data, mime = decode_picture({'b64_json': inline_result}, limit)
                else:
                    raise ValueError('missing local artifact')
                attachment = self.attachments.upload('Lucien artwork', mime, data)
                attachment.update(source='generated', generation_prompt=request['prompt'],
                                  visual_job=job_id, visual_index=1)
                db.execute("UPDATE visual_jobs SET result=?,status='succeeded',error='',updated_at=? WHERE id=?",
                           (json.dumps({'attachments': [attachment]}), time.time(), job_id))
        except Exception:
            if attachment:
                self.attachments.delete_urls([attachment['url']])
            with self.storage._database() as db:
                db.execute("UPDATE visual_jobs SET status='download_failed',error=?,updated_at=? WHERE id=?",
                           ('Codex 原图导入失败；仅可恢复本地导入，不会重新生图或切换服务', time.time(), job_id))

    def update(self, job_id, **changes):
        with self.storage._database() as db:
            db.execute('BEGIN IMMEDIATE')
            old = db.execute('SELECT * FROM visual_jobs WHERE id=?', (job_id,)).fetchone()
            if old is None:
                return
            changes = {key: value for key, value in changes.items() if old[key] != value}
            if not changes:
                return
            changes['updated_at'] = time.time()
            db.execute('UPDATE visual_jobs SET ' + ','.join(key + '=?' for key in changes) + ' WHERE id=?',
                       (*changes.values(), job_id))
        if changes.keys() & {'status', 'error', 'http_status', 'upstream_status', 'result'}:
            self.publish(job_id)

    def finish(self, row, status, error='', **changes):
        profile = json.loads(row['profile_snapshot'] or '{}')
        # Terminal tasks retain the original route but no longer need the credential.
        if status in TERMINAL_JOBS:
            profile.pop('key', None)
            changes['profile_snapshot'] = json.dumps(profile)
            changes['next_poll_at'] = None
            request = json.loads(row['request_data'] or '{}')
            if 'delivery_urls' in request:
                request.pop('delivery_urls')
                changes['request_data'] = json.dumps(request)
        self.update(row['id'], status=status, error=error, **changes)

    def publish(self, job_id):
        try:
            row = self.job(job_id)
            if not row or row['purpose'] not in ('chat', 'hook'):
                return
            from server.replies import public_message
            if row['purpose'] == 'hook':
                if not row['delivery_message_id']:
                    return
                with self.storage._database() as db:
                    db.execute('BEGIN IMMEDIATE')
                    reply = self.attach_hook_ready(row['delivery_message_id'], db)
            else:
                reply = self.attach_ready(row['source'])
            if reply:
                self.events.publish_message(row['conversation'], public_message(reply))
            self.events.publish_event(row['conversation'], 'visual_job', {key: row[key] for key in ('id', 'status', 'error', 'http_status', 'upstream_status')})
        except Exception:
            # The durable job is authoritative; a transient chat update must not stop it.
            logging.getLogger(__name__).warning("visual job presentation update failed: %s", job_id)

    def attach_ready(self, source_id, db=None):
        if db is None:
            self.initialize()
            with self.storage._database() as connection:
                connection.execute('BEGIN IMMEDIATE')
                return self.attach_ready(source_id, connection)
        row = db.execute("SELECT * FROM messages WHERE reply_to_message_id=? AND role='assistant' ORDER BY id DESC LIMIT 1", (source_id,)).fetchone()
        if not row:
            return None
        jobs = db.execute("SELECT * FROM visual_jobs WHERE source=? AND purpose='chat' ORDER BY rowid", (source_id,)).fetchall()
        return self._attach_jobs(row, jobs, db)

    def attach_hook_ready(self, message_id, db):
        row = db.execute("SELECT * FROM messages WHERE id=?", (message_id,)).fetchone()
        if not row:
            return None
        jobs = db.execute("SELECT * FROM visual_jobs WHERE delivery_message_id=? AND purpose='hook' ORDER BY rowid",
                          (message_id,)).fetchall()
        return self._attach_jobs(row, jobs, db)

    def bind_hook_delivery(self, message, decision_id, db):
        db.execute("""UPDATE visual_jobs SET delivery_message_id=? WHERE protocol='codex_native'
            AND purpose='hook' AND conversation=? AND hook_decision_id=? AND delivery_message_id IS NULL""",
                   (message['id'], message['conversation_id'], decision_id))
        ids = set(re.findall(r"^\s*\[\[image:([a-f0-9]{32})\]\]\s*$", WORK.sub("", message["text"]), re.M))
        for job_id in ids:
            if not db.execute("""UPDATE visual_jobs SET delivery_message_id=? WHERE id=? AND purpose='hook'
                AND conversation=? AND hook_decision_id<=? AND delivery_message_id IS NULL""",
                (message["id"], job_id, message["conversation_id"], decision_id)).rowcount:
                raise ValueError("生成图片引用不可用")
        return self.attach_hook_ready(message["id"], db) or message

    @staticmethod
    def _attach_jobs(row, jobs, db):
        if not jobs:
            return None
        attachments = json.loads(row['attachments'])
        presentation = json.loads(row['presentation'] or '{}')
        presentation['visual_jobs'] = [{key: job[key] for key in ('id', 'status', 'error', 'upstream_status', 'http_status')} for job in jobs]
        existing = {(item.get('visual_job'), item.get('visual_index', 1)) for item in attachments}
        for job in jobs:
            for attachment in stored_attachments(job['result']):
                identity = (job['id'], attachment.get('visual_index', 1))
                if identity not in existing:
                    attachments.append(attachment)
                    existing.add(identity)
        db.execute('UPDATE messages SET attachments=?,presentation=? WHERE id=?', (json.dumps(attachments), json.dumps(presentation), row['id']))
        return dict(db.execute('SELECT * FROM messages WHERE id=?', (row['id'],)).fetchone())

    async def deliver(self, row, profile, response=None, *, asynchronous=False):
        request = json.loads(row['request_data'])
        if response is not None:
            try:
                items = result_items(response, profile, asynchronous)
            except (ValueError, TypeError, KeyError, IndexError, AttributeError) as error:
                self.finish(row, 'download_failed' if asynchronous else 'failed',
                            redact_image_error(error, profile), http_status=response.status)
                return False
            if not asynchronous:
                # Keep only downloadable URLs; raw base64 is written directly to the private store.
                request['delivery_urls'] = [{'url': item['url']} if isinstance(item, dict) and
                                            str(item.get('url', '')).startswith('https://') else None for item in items]
                self.update(row['id'], request_data=json.dumps(request))
        else:
            items = request.get('delivery_urls') or []
        self.update(row['id'], status='delivering', error='')
        attachments = stored_attachments(self.job(row['id'])['result'])
        done = {item.get('visual_index', 1) for item in attachments}
        errors = []
        http_status = response.status if response else row['http_status']
        for index, item in enumerate(items, 1):
            if index in done:
                continue
            attachment = None
            try:
                data, mime = await asyncio.to_thread(decode_picture, item, self.attachments.max_bytes)
                attachment = self.attachments.upload('Lucien artwork', mime, data)
                attachment.update(source='generated', generation_prompt=request['prompt'], visual_job=row['id'], visual_index=index)
                refs = request['references']
                if refs:
                    labels = [ref.get('reference') or ref.get('name') or '' for ref in refs]
                    if any(labels):
                        attachment['reference_image'] = ', '.join(label for label in labels if label)
                with self.storage._database() as db:
                    db.execute('BEGIN IMMEDIATE')
                    if not db.execute('SELECT 1 FROM visual_jobs WHERE id=?', (row['id'],)).fetchone():
                        raise ValueError('来源任务已删除')
                    updated = sorted([*attachments, attachment], key=lambda value: value.get('visual_index', 1))
                    db.execute('UPDATE visual_jobs SET result=? WHERE id=?',
                               (json.dumps({'attachments': updated}), row['id']))
                attachments = updated
                self.publish(row['id'])
            except Exception as error:
                if attachment and attachment not in attachments:
                    self.attachments.delete_urls([attachment['url']])
                http_status = getattr(error, 'status', http_status)
                errors.append(f'图片 {index}：' + redact_image_error(error, {**profile, 'download_url':item.get('url', '') if isinstance(item, dict) else ''}))
        if errors or not items:
            self.update(row['id'], status='download_failed', http_status=http_status,
                        error='图片交付失败：' + ('；'.join(errors) or '没有可恢复的图片结果'))
            return False
        self.finish(self.job(row['id']), 'succeeded', http_status=http_status)
        return True

    def receipt(self, row, profile, response):
        payload = response.payload
        task_id = payload.get('task_id') or payload.get('id')
        if not isinstance(task_id, str) or not task_id.strip():
            raise ValueError('上游未返回任务 ID，提交结果未知')
        path = payload.get('poll_url') or payload.get('status_url') or response.headers.get('Location') or ''
        submission_url = profile['edit_url'] if json.loads(row['request_data'])['references'] else profile['url']
        state = str(payload.get('status') or '')
        receipt = {'submission_state':'accepted', 'upstream_id':task_id, 'upstream_status':state,
                   'http_status':response.status,
                   'next_poll_at':time.time() + retry_delay(response.headers.get('Retry-After'), profile['protocol'])
                   if state not in ('completed', 'failed', 'interrupted') else None}
        try:
            endpoint = poll_endpoint(profile, submission_url, task_id, path)
        except (ValueError, TypeError, AttributeError) as error:
            self.update(row['id'], status='poll_failed', error=redact_image_error(error, profile), **receipt)
            return False
        self.update(row['id'], status='processing', poll_url=endpoint, **receipt)
        return True

    async def poll(self, row, profile, first_response=None):
        deadline = row['submitted_at'] + TASK_TIMEOUT
        delivery_attempts = 0
        response = first_response
        profile = {**profile, 'poll_url': row['poll_url']}
        if response is not None and not response.payload.get('status'):
            response = None
        if response is None and row['next_poll_at']:
            remaining = row['next_poll_at'] - time.time()
            if remaining > 0:
                if row['next_poll_at'] >= deadline:
                    self.update(row['id'], status='download_failed' if row['upstream_status'] == 'completed' else 'poll_failed',
                                error='上游要求的等待时间超过本次查询时限，可稍后恢复原任务')
                    return
                await asyncio.sleep(remaining)
        while self.job(row['id']):
            if response is None:
                try:
                    endpoint = poll_endpoint(profile, profile['edit_url'] if json.loads(row['request_data'])['references']
                                             else profile['url'], row['upstream_id'], row['poll_url'])
                    response = await asyncio.to_thread(request_image_json, endpoint, auth_headers(profile),
                                                       self.attachments.max_bytes)
                except (ImageUpstreamError, OSError, ValueError) as error:
                    code = getattr(error, 'status', None)
                    detail = redact_image_error(error, profile)
                    completed = self.job(row['id'])['upstream_status'] == 'completed'
                    self.update(row['id'], status='delivering' if completed else 'processing',
                                error='任务查询异常：' + detail, http_status=code)
                    delay = retry_delay(getattr(error, 'retry_after', None), profile['protocol'])
                    self.update(row['id'], next_poll_at=time.time() + delay)
                    if code in (401, 403) or isinstance(error, ValueError) and not isinstance(error, ImageUpstreamError) or time.time() + delay >= deadline:
                        self.update(row['id'], status='download_failed' if completed else 'poll_failed', error='原任务查询失败：' + detail)
                        return
                    await asyncio.sleep(max(0.1, delay))
                    continue
            payload = response.payload
            state = str(payload.get('status') or '')
            error = payload.get('error')
            detail = redact_image_error(json.dumps(error, ensure_ascii=False), profile) if error else ''
            observed = {'upstream_status':state, 'http_status':response.status}
            if state in ('failed', 'interrupted'):
                self.finish(self.job(row['id']), state, detail or ('上游任务失败' if state == 'failed' else '上游任务已中断'), **observed)
                return
            if state == 'completed':
                self.update(row['id'], status='delivering', error='', **observed)
                if await self.deliver(self.job(row['id']), profile, response, asynchronous=True):
                    return
                delivery_attempts += 1
                if delivery_attempts >= 2 or time.time() >= deadline:
                    return
                self.update(row['id'], status='delivering')
            elif state != ('in_progress' if profile['protocol'] == 'mj' else 'processing'):
                self.update(row['id'], status='poll_failed', error=detail or f'无法识别上游任务状态：{state or "空"}', **observed)
                return
            else:
                self.update(row['id'], status='processing', error=detail, **observed)
            delay = retry_delay(response.headers.get('Retry-After'), profile['protocol'])
            self.update(row['id'], next_poll_at=time.time() + delay)
            if time.time() + delay >= deadline:
                if state == 'completed':
                    self.update(row['id'], status='download_failed')
                else:
                    self.update(row['id'], status='poll_failed', error='已达任务等待时限，可查询原任务')
                return
            await asyncio.sleep(max(0.1, delay))
            response = None

    async def run(self, job_id):
        row = self.job(job_id)
        if not row:
            return
        profile = json.loads(row['profile_snapshot'] or '{}')
        try:
            if row['status'] != 'queued':
                if not self.can_resume(row):
                    return
                if row['upstream_id']:
                    await self.poll(row, profile)
                else:
                    await self.deliver(row, profile)
                return
            with self.storage._database() as db:
                if not db.execute("UPDATE visual_jobs SET status='submitting',submission_state='submitting',submitted_at=?,updated_at=? WHERE id=? AND status='queued'",
                                  (time.time(), time.time(), job_id)).rowcount:
                    return
            self.publish(job_id)
            row = self.job(job_id)
            request = json.loads(row['request_data'])
            sync_edit = bool(request.get('references')) and huanling_sync_edit(profile)
            try:
                response = await asyncio.to_thread(generate, profile, request['prompt'], request['references'],
                                                   self.attachments.max_bytes, row['idempotency_key'])
            except Exception as error:
                code = getattr(error, 'status', None)
                rejected = code is not None and 400 <= code < 500 and code != 408
                self.finish(row, 'failed' if rejected else 'unknown', redact_image_error(error, profile),
                            http_status=code, submission_state='rejected' if rejected else 'unknown')
                return
            if response.payload.get('error') and not (response.payload.get('task_id') or response.payload.get('id')):
                self.finish(row, 'failed', redact_image_error(json.dumps(response.payload['error'], ensure_ascii=False), profile),
                            http_status=response.status, submission_state='rejected')
                return
            if not sync_edit and (profile['resolved_mode'] == 'async' or response.status == 202):
                try:
                    accepted = self.receipt(row, profile, response)
                except ValueError as error:
                    self.finish(row, 'unknown', redact_image_error(error, profile), http_status=response.status, submission_state='unknown')
                    return
                if accepted:
                    await self.poll(self.job(job_id), profile, response)
                return
            self.update(job_id, submission_state='accepted', http_status=response.status)
            if not await self.deliver(self.job(job_id), profile, response):
                # A synchronous URL response can be retrieved again without another paid request.
                current = self.job(job_id)
                if current and self.can_resume(current):
                    await self.deliver(current, profile)
        except Exception as error:
            current = self.job(job_id)
            if current:
                status = 'download_failed' if current['status'] == 'delivering' else ('poll_failed' if current['upstream_id'] else 'unknown')
                self.finish(current, status, redact_image_error(error, profile),
                            http_status=getattr(error, 'status', None))


@dataclass(frozen=True)
class VisualRead:
    attachment: dict
    text: str
    prepared_source: dict | None = None
