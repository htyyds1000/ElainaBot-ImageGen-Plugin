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


# 请求里不再带 response_format，接口返回什么就按什么解析。
_URL_KEYS = ('url', 'image_url', 'imageUrl', 'img_url', 'image', 'uri', 'link')
_B64_KEYS = ('b64_json', 'b64', 'base64', 'image_base64', 'imageBase64', 'b64_data')

# 顶层可能承载图片列表的键，按优先级尝试。
_LIST_KEYS = ('data', 'result', 'results', 'images', 'output', 'outputs', 'artifacts')


def _first_item(payload):
    """从常见的响应结构里找出「第一张图」那一项。"""
    for key in _LIST_KEYS:
        value = payload.get(key)
        if isinstance(value, dict):
            return value
        if isinstance(value, list) and value:
            return value[0]
    return None


def _text_of(value):
    return value.strip() if isinstance(value, str) else ''


def _from_dict(item):
    """直接从一个 dict 里读 url / b64_json。"""
    for key in _URL_KEYS:
        url = _text_of(item.get(key))
        if url.startswith(('http://', 'https://')):
            return url, ''
    for key in _B64_KEYS:
        b64 = _text_of(item.get(key))
        if b64:
            return '', b64
    return None


def _as_string_item(text):
    text = str(text or '').strip()
    if text.startswith(('http://', 'https://')):
        return text, ''
    if len(text) > 128:  # 一长串就是 base64
        return '', text
    return None


def _pick_image(payload, depth=0):
    """从响应里取第一张图：返回 (url, b64_json)，两者取其一。

    不依赖 response_format，接口返回 url 还是 b64_json 都能取到；
    常见结构（data/result/images/output 数组或对象、嵌套一层）都会尝试。
    """
    if not isinstance(payload, dict):
        raise ImageError('接口返回格式异常')
    found = _from_dict(payload)
    if found:
        return found
    item = _first_item(payload)
    if isinstance(item, str):
        found = _as_string_item(item)
        if found:
            return found
        raise ImageError('接口返回的图片数据无法解析')
    if depth >= 4:
        raise ImageError('接口返回里没有可用的 url 或 b64_json')
    if isinstance(item, dict):
        found = _from_dict(item)
        if found:
            return found
    values = []
    if isinstance(item, dict):
        values.extend(item.values())
    values.extend(value for key, value in payload.items() if key not in _LIST_KEYS)
    for value in values:
        if isinstance(value, str):
            found = _as_string_item(value)
            if found:
                return found
        elif isinstance(value, dict):
            try:
                return _pick_image(value, depth + 1)
            except ImageError:
                continue
        elif isinstance(value, list) and value:
            try:
                return _pick_image({'data': value}, depth + 1)
            except ImageError:
                continue
    raise ImageError('接口返回里没有可用的 url 或 b64_json')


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
