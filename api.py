"""生图接口调用（OpenAI 兼容的 /v1/images/generations）。"""

import asyncio
import base64
import json

import aiohttp


class ImageError(Exception):
    """生图失败，message 直接给用户看。"""

    def __init__(self, message):
        super().__init__(message)
        self.message = message


def _error_text(payload, status):
    if isinstance(payload, dict):
        error = payload.get('error')
        if isinstance(error, dict):
            text = error.get('message') or error.get('msg')
            if text:
                return str(text)
        elif isinstance(error, str) and error:
            return error
        text = payload.get('message') or payload.get('msg') or payload.get('detail')
        if text:
            return str(text)
    return f'HTTP {status}'


def _pick_image(payload):
    """从响应里取第一张图：返回 (url, b64_json)。"""
    if not isinstance(payload, dict):
        raise ImageError('接口返回格式异常')
    items = payload.get('data')
    if isinstance(items, dict):
        items = [items]
    if not isinstance(items, list) or not items:
        for key in ('result', 'images', 'output'):
            value = payload.get(key)
            if isinstance(value, dict):
                items = [value]
                break
            if isinstance(value, list) and value:
                items = value
                break
    if not isinstance(items, list) or not items:
        raise ImageError('接口没有返回图片数据')
    first = items[0]
    if not isinstance(first, dict):
        raise ImageError('接口返回的图片数据无法解析')
    url = first.get('url') or first.get('image_url') or first.get('imageUrl') or ''
    if isinstance(url, str) and url.startswith(('http://', 'https://')):
        return url.strip(), ''
    b64 = first.get('b64_json') or first.get('b64') or ''
    if isinstance(b64, str) and b64:
        return '', b64
    raise ImageError('接口返回里没有 url 或 b64_json')


async def generate(prompt, settings):
    """调用生图接口，返回 (url, b64_json)，两者取其一。"""
    api_key = str(settings.get('api_key') or '').strip()
    if not api_key:
        raise ImageError('未配置 api_key，请在 data/config.yaml 里填写')
    api_base = str(settings.get('api_base') or '').strip()
    if not api_base:
        raise ImageError('未配置 api_base')
    timeout_seconds = int(settings.get('timeout') or 240)
    payload = {
        'model': settings.get('model'),
        'prompt': prompt,
        'size': settings.get('size'),
        'n': 1,
        'response_format': 'b64_json' if settings.get('response_format') == 'b64_json' else 'url',
    }
    headers = {
        'Content-Type': 'application/json',
        'Authorization': f'Bearer {api_key}',
    }
    timeout = aiohttp.ClientTimeout(total=timeout_seconds)
    try:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post(api_base, json=payload, headers=headers) as response:
                status = response.status
                text = await response.text()
    except asyncio.TimeoutError:
        raise ImageError(f'生图超时（超过 {timeout_seconds} 秒）') from None
    except aiohttp.ClientError as error:
        raise ImageError(f'无法连接生图接口：{error}') from None

    try:
        data = json.loads(text) if text else {}
    except ValueError:
        raise ImageError(f'接口返回不是合法 JSON（HTTP {status}）') from None
    if status >= 400:
        raise ImageError(f'接口返回错误：{_error_text(data, status)}')
    return _pick_image(data)


def decode_b64(b64_text):
    """b64_json → 图片字节。"""
    text = str(b64_text or '').strip()
    if text.startswith('data:') and ',' in text:
        text = text.split(',', 1)[1]
    try:
        return base64.b64decode(text)
    except Exception:
        raise ImageError('接口返回的 b64_json 无法解码') from None
