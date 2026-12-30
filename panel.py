"""Web 面板：生图 token 管理页、生图记录页与接口。"""

from aiohttp import web

from core.plugin.context import ctx
from core.plugin.decorators import on_unload
from core.plugin.web_pages import register_page, register_route, unregister_page

try:
    from . import config, gallery, tokens
except ImportError as exc:  # 半截解压/拷贝时，缺文件会报成「cannot import name 'config'」
    raise RuntimeError(
        '插件文件不完整或加载方式不对（缺少 config.py / tokens.py / gallery.py 等文件）。'
        '请确认目录里有 main.py / config.py 等全部文件，建议直接 git clone 整个仓库再启用。'
    ) from exc

PAGE_KEY = 'image-gen-tokens'
GALLERY_PAGE_KEY = 'image-gen-gallery'


def _error(message, status=400):
    return web.json_response({'success': False, 'error': message}, status=status)


register_page(
    key=PAGE_KEY,
    label='生图 token',
    source='plugin',
    source_name=ctx.name,
    html_file=ctx.get_resource_path('assets/panel.html'),
    icon='image',
)


register_page(
    key=GALLERY_PAGE_KEY,
    label='生图记录',
    source='plugin',
    source_name=ctx.name,
    html_file=ctx.get_resource_path('assets/gallery.html'),
    icon='images',
)


@on_unload
def cleanup_page():
    unregister_page(PAGE_KEY)
    unregister_page(GALLERY_PAGE_KEY)


@register_route('GET', '/api/ext/image_gen/tokens')
async def list_accounts(request):
    settings = config.current()
    accounts = await tokens.list_accounts(limit=500)
    pool = await tokens.pool_status(settings['token_pool'], settings['cost_per_image'])
    return web.json_response(
        {
            'success': True,
            'accounts': accounts,
            'cost_per_image': settings['cost_per_image'],
            'token_pool': pool['limit'],
            'pool_balance': pool['balance'],
            'pool_images_left': pool['images_left'],
            'pool_unlimited': pool['unlimited'],
            'pool_granted_total': pool['granted_total'],
            'balance_total': pool['balance_total'],
            'api_configured': bool(settings['api_key']),
            'group_whitelist': settings['group_whitelist'],
            'user_whitelist': settings['user_whitelist'],
        }
    )


@register_route('POST', '/api/ext/image_gen/tokens')
async def change_tokens(request):
    try:
        body = await request.json()
    except Exception:
        return _error('请求体不是合法 JSON')
    if not isinstance(body, dict):
        return _error('请求体格式错误')
    key = str(body.get('key') or '').strip()
    if not key:
        return _error('缺少账户 key')
    action = str(body.get('action') or 'grant').strip().lower()
    if action not in ('grant', 'deduct', 'set'):
        return _error('action 只能是 grant / deduct / set')
    try:
        amount = int(body.get('amount'))
    except (TypeError, ValueError):
        return _error('数量必须是整数')
    if amount < 0:
        return _error('数量不能为负数')
    name = str(body.get('name') or '').strip()
    pool = config.current()['token_pool']
    if action == 'grant':
        ok, balance, record, info = await tokens.grant([key], amount, by='面板', note='面板操作', name=name, pool=pool)
    elif action == 'deduct':
        ok, balance, record, info = await tokens.deduct([key], amount, by='面板', note='面板操作', name=name)
    else:
        ok, balance, record, info = await tokens.set_balance(
            [key], amount, by='面板', note='面板操作', name=name, pool=pool
        )
    if not ok and info.get('reason') == 'pool_exceeded':
        return _error(
            f'用户余额合计 {info["allocated"]} + 本次 {info["amount"]} 会超过生图接口余额 '
            f'{info["balance"]}（超出 {info["short"]}）。上游充值后把 data/config.yaml 里的 '
            f'token_pool 改成最新余额即可。'
        )
    return web.json_response({'success': True, 'balance': balance, 'account': record})


@register_route('GET', '/api/ext/image_gen/ledger')
async def ledger(request):
    key = str(request.query.get('key') or '').strip()
    if not key:
        return _error('缺少 key 参数')
    try:
        limit = max(1, min(100, int(request.query.get('limit') or 20)))
    except ValueError:
        limit = 20
    records = await tokens.history([key], limit=limit)
    return web.json_response({'success': True, 'records': records})


@register_route('GET', '/api/ext/image_gen/images')
async def list_images(request):
    """后台查看所有生成过的图片。"""
    try:
        limit = max(1, min(200, int(request.query.get('limit') or 60)))
    except ValueError:
        limit = 60
    try:
        offset = max(0, int(request.query.get('offset') or 0))
    except ValueError:
        offset = 0
    keyword = str(request.query.get('q') or '')
    total, records = await gallery.search(limit=limit, offset=offset, keyword=keyword)
    return web.json_response({'success': True, 'total': total, 'records': records, 'offset': offset, 'limit': limit})
