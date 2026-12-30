"""生图记录：所有成功生成的图片都留一份，供 Web 面板「生图记录」页查看。

数据文件在 data/gallery.json，最多保留 MAX_RECORDS 条（新的在前）。
"""

import asyncio
import json
import time

from core.plugin.context import ctx

GALLERY_FILE = 'gallery.json'
MAX_RECORDS = 300

_lock = asyncio.Lock()


def _blank():
    return {'records': []}


async def _load():
    try:
        raw = await ctx.read_data_async(GALLERY_FILE)
    except Exception as error:
        ctx.log.warning(f'读取 {GALLERY_FILE} 失败: {error}')
        raw = None
    if not raw:
        return _blank()
    try:
        data = json.loads(raw)
    except ValueError:
        ctx.log.warning(f'{GALLERY_FILE} 不是合法 JSON，已按空数据继续')
        return _blank()
    if not isinstance(data, dict) or not isinstance(data.get('records'), list):
        return _blank()
    return data


async def _save(data):
    await ctx.save_data_async(GALLERY_FILE, json.dumps(data, ensure_ascii=False, indent=2))


async def add(*, url, prompt, size='', cost=0, user='', user_key='', group_id='', appid=''):
    """记录一张已生成的图片，返回写入的记录。"""
    record = {
        'ts': int(time.time()),
        'url': str(url or ''),
        'prompt': str(prompt or ''),
        'size': str(size or ''),
        'cost': int(cost or 0),
        'user': str(user or ''),
        'user_key': str(user_key or ''),
        'group_id': str(group_id or ''),
        'appid': str(appid or ''),
    }
    async with _lock:
        data = await _load()
        records = data['records']
        record['id'] = f'{record["ts"]}-{len(records) % 1000}'
        records.insert(0, record)
        if len(records) > MAX_RECORDS:
            del records[MAX_RECORDS:]
        await _save(data)
    return record


async def search(*, limit=60, offset=0, keyword=''):
    """倒序分页查询，返回 (总数, 记录列表)。"""
    async with _lock:
        data = await _load()
        records = [item for item in data['records'] if isinstance(item, dict)]
    keyword = str(keyword or '').strip().lower()
    if keyword:
        records = [
            item
            for item in records
            if keyword in str(item.get('prompt', '')).lower()
            or keyword in str(item.get('user', '')).lower()
            or keyword in str(item.get('user_key', '')).lower()
        ]
    total = len(records)
    limit = max(1, min(200, int(limit)))
    offset = max(0, int(offset))
    return total, records[offset : offset + limit]
