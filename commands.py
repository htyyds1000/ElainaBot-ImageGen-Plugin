"""生图指令与 token 管理指令。"""

import asyncio
import re
import time

from core.message.event import MESSAGE_TYPES
from core.plugin.context import ctx
from core.plugin.decorators import handler

try:
    from . import api, config, gallery, perms, reply, tokens
except ImportError as exc:  # 半截解压/拷贝时，缺文件会报成「cannot import name 'config'」
    raise RuntimeError(
        '插件文件不完整或加载方式不对（缺少 api.py / config.py 等文件）。'
        '请确认目录里有 main.py / config.py 等全部文件，建议直接 git clone 整个仓库再启用。'
    ) from exc

_ACTIONS = {
    '发放': 'grant',
    '增加': 'grant',
    '充值': 'grant',
    '扣除': 'deduct',
    '扣减': 'deduct',
    '设置': 'set',
    '设为': 'set',
}

_cooldowns: dict = {}
_semaphore = None
_semaphore_size = 0

_HELP_ACTIONS = '发放token @某人 100 / 扣除token @某人 50 / 设置token @某人 100'


def _clean(value):
    return str(value or '').strip()


def _display_name(event):
    return _clean(getattr(event, 'member_nickname', '')) or _clean(getattr(event, 'username', ''))


def _usage(settings, markdown=True):
    """用法说明。Markdown 模式下把指令做成可点击蓝字。"""
    cost = settings['cost_per_image']
    if markdown:
        cmd = reply.command_tag
        lines = [
            '🎨 **AI 生图**',
            f'发送 {cmd("画 一只戴着围巾的橘猫")} 即可出图',
            f'💰 每张消耗 **{cost}** token，超时时间 {settings["timeout"]} 秒',
            f'📊 查余额 {cmd("我的token")}',
            f'👑 管理员：{cmd("发放token @某人 100")} 发放，{cmd("画帮助")} 看全部',
        ]
    else:
        lines = [
            '🎨 AI 生图：画 描述词',
            '例如：画 一只戴着围巾的橘猫',
            f'💰 每张消耗 {cost} token，超时时间 {settings["timeout"]} 秒',
            '📊 发送「我的token」查余额',
            '👑 管理员可用：' + _HELP_ACTIONS,
        ]
    return '\n'.join(lines)


def _cooldown_left(key, cooldown):
    if cooldown <= 0:
        return 0
    last = _cooldowns.get(key, 0)
    left = int(cooldown - (time.monotonic() - last))
    return left if left > 0 else 0


def _touch_cooldown(key):
    _cooldowns[key] = time.monotonic()
    if len(_cooldowns) > 4096:
        cutoff = time.monotonic() - 86400
        for item in [k for k, v in _cooldowns.items() if v < cutoff]:
            _cooldowns.pop(item, None)


def _get_semaphore(size):
    global _semaphore, _semaphore_size
    size = max(1, int(size))
    if _semaphore is None or _semaphore_size != size:
        _semaphore = asyncio.Semaphore(size)
        _semaphore_size = size
    return _semaphore


async def _refund(aliases, cost, appid, name, pool):
    try:
        await tokens.refund(aliases, cost, note='生图失败退还', appid=appid, name=name, pool=pool)
    except Exception as error:
        ctx.log.exception(f'退还 token 失败: {error}')


async def _notify_pool_low(event, settings):
    """接口余额快用完时提醒管理员（同一余额只提醒一次）。"""
    try:
        info = await tokens.take_pool_alert(
            settings['token_pool'], settings['cost_per_image'], settings['pool_alert_images']
        )
    except Exception as error:
        ctx.log.warning(f'接口余额告警检查失败: {error}')
        return
    if not info:
        return
    text = (
        f'⚠️ 生图接口额度不足：还剩 {info["balance"]}（约能再出 {info["images_left"]} 张），'
        f'提醒阈值 {info["threshold_images"]} 张。\n'
        f'到上游充值后，把 data/config.yaml 里的 token_pool 改成最新余额即可。'
    )
    ctx.log.warning(
        f'生图接口额度不足: 余额 {info["balance"]} token, 约 {info["images_left"]} 张'
    )
    if perms.is_admin(event, settings):
        await reply.send(event, text)
        return
    for target in perms.admin_targets(_clean(event.appid), settings):
        try:
            ok, _, _ = await event.send_to_user(target, text)
        except Exception as error:
            ctx.log.debug(f'私聊管理员 {target} 失败: {error}')
            continue
        if ok:
            return
    ctx.log.warning('接口余额不足提醒未能送达任何管理员，请在面板日志查看')


async def _upload_b64(event, b64_text):
    """b64_json 转可访问链接：先用图床模块，再退到 QQ 素材预览地址。"""
    try:
        image_bytes = api.decode_b64(b64_text)
    except api.ImageError:
        return ''
    try:
        from core.application import get_app

        app = get_app()
        hosting = app.module_manager.get('image_hosting') if app and app.module_manager else None
        if hosting:
            url = await hosting.upload_any(image_bytes, 'draw.png', sender=event.sender)
            if isinstance(url, str) and url.startswith('http'):
                return url
    except Exception as error:
        ctx.log.warning(f'图床上传失败: {error}')
    try:
        result = await event.sender.upload_media_image(image_bytes, file_name='draw.png', return_error=True)
    except Exception as error:
        ctx.log.warning(f'上传 QQ 素材失败: {error}')
        return ''
    image = result[0] if isinstance(result, (tuple, list)) and result else None
    if isinstance(image, dict):
        preview = image.get('preview_url') or ''
        if isinstance(preview, str) and preview.startswith('http'):
            return preview
    return ''


# ==================== 生图 ====================


@handler(r'^画帮助$', name='生图帮助(别名)', desc='查看生图用法', priority=20, block=True, event_types=MESSAGE_TYPES)
@handler(r'^(?:生图帮助|生图说明)$', name='生图帮助', desc='查看生图用法', priority=20, block=True, event_types=MESSAGE_TYPES)
async def draw_help(event, match):
    settings = config.current()
    markdown = reply.use_markdown(getattr(event, 'appid', ''))
    info = await tokens.balance(perms.identity_aliases(event))
    allowed, reason = perms.allow(event, settings)
    pool = await tokens.pool_status(settings['token_pool'], settings['cost_per_image'])
    lines = [_usage(settings, markdown), f'💰 你的 token 余额：**{info["balance"]}**']
    if pool['unlimited']:
        lines.append('🏦 生图接口余额：不限制')
    else:
        lines.append(
            f'🏦 生图接口余额 **{pool["balance"]}**，约还能出 **{pool["images_left"]}** 张'
            f'（设定值 {pool["limit"]}）'
        )
    if not allowed:
        text = '当前群未加入生图白名单' if reason == 'group' else '你不在生图用户白名单内'
        lines.append(f'🚫 {text}，暂时无法生图')
    buttons = reply.quick_buttons(['我的token', '画 一只猫'], primary='画 一只猫')
    await reply.send(event, '\n'.join(lines), buttons=buttons)


@handler(r'^画$', name='生图用法', desc='只发「画」时给出用法', priority=20, block=True, event_types=MESSAGE_TYPES)
async def draw_usage(event, match):
    settings = config.current()
    markdown = reply.use_markdown(getattr(event, 'appid', ''))
    tip = reply.command_tag('画 一只戴着围巾的橘猫') if markdown else '画 一只戴着围巾的橘猫'
    await reply.send(event, f'请在「画」后面加上描述词，例如：{tip}\n每张消耗 {settings["cost_per_image"]} token。')


@handler(r'^画(\s+)?(.+)$', name='AI 生图', desc='画 描述词', event_types=MESSAGE_TYPES)
async def draw(event, match):
    settings = config.current()
    spaced = match.group(1) is not None
    if not spaced and settings['require_space']:
        # 「画面很模糊」这类句子不算指令，静默跳过
        return
    prompt = (match.group(2) or '').strip()
    if not prompt:
        await reply.send(event, _usage(settings, reply.use_markdown(getattr(event, 'appid', ''))))
        return
    if len(prompt) > settings['max_prompt_length']:
        await reply.send(event, f'描述词太长了，请控制在 {settings["max_prompt_length"]} 字以内。')
        return

    allowed, reason = perms.allow(event, settings)
    if not allowed:
        if settings['deny_notice']:
            text = '当前群未加入生图白名单。' if reason == 'group' else '你不在生图用户白名单内。'
            await reply.send(event, f'🚫 {text}')
        return

    aliases = perms.identity_aliases(event)
    cost = settings['cost_per_image']
    appid = _clean(event.appid)
    name = _display_name(event)

    left = _cooldown_left(aliases[0], settings['user_cooldown'])
    if left > 0:
        await reply.send(event, f'⏳ 生成太快了，请 {left} 秒后再试。')
        return

    pool_setting = settings['token_pool']
    ok, balance, _, info = await tokens.reserve(
        aliases, cost, appid=appid, name=name, pool=pool_setting
    )
    if not ok:
        if info.get('reason') == 'pool_exhausted':
            detail = ''
            if perms.is_admin(event, settings):
                detail = (
                    f'\n接口余额｜池子剩 {info["balance"]}，本次需要 {info["amount"]}'
                    f'（还差 {info["short"]}），设定值 {info["limit"]}。'
                    f'\n到上游充值后改 data/config.yaml 里的 token_pool 即可。'
                )
            await reply.send(event, f'🪫 生图接口额度不足，暂时无法出图，请联系管理员。{detail}')
            await _notify_pool_low(event, settings)
            return
        await reply.send(
            event,
            f'💸 token 不足：本次需要 {cost}，当前余额 {balance}。\n'
            f'请联系管理员在群里 @ 你并发送「发放token @你 {cost}」。',
        )
        return

    backend = settings['backend_name'] or settings['model']
    estimate = settings['estimate_seconds']
    await reply.send(
        event,
        f'🎨 正在出图…（后端 {backend}，{len(prompt)} 字提示词）预计花费时间{estimate}秒。',
    )

    image_url = ''
    error_message = ''
    semaphore = _get_semaphore(settings['max_concurrent'])
    try:
        async with semaphore:
            url, b64_text = await api.generate(prompt, settings)
            if not url and b64_text:
                url = await _upload_b64(event, b64_text)
        if url:
            image_url = url
        else:
            error_message = '接口没有返回可用的图片链接'
    except api.ImageError as error:
        error_message = error.message
    except asyncio.CancelledError:
        await _refund(aliases, cost, appid, name, pool_setting)
        raise
    except Exception as error:
        ctx.log.exception(f'生图异常: {error}')
        error_message = '生图过程出现异常'

    if not image_url:
        await _refund(aliases, cost, appid, name, pool_setting)
        await reply.send(event, f'❌ 生图失败：{error_message}\n已退还 {cost} token，当前余额 {balance + cost}。')
        return

    _touch_cooldown(aliases[0])
    summary = f'✅ 生图完成，消耗 {cost} token，剩余 {balance} token'
    sent = await reply.send_image(event, image_url, size_text=settings['size'], caption=summary)
    if not sent:
        # 纯文本模式、图片转存校验不通过或发送报错时，退回链接文本
        buttons = reply.quick_buttons(['我的token', '画帮助'])
        await reply.send(event, f'{summary}\n🖼 {image_url}', buttons=buttons)

    try:
        await gallery.add(
            url=image_url,
            prompt=prompt,
            size=settings['size'],
            cost=cost,
            user=name,
            user_key=aliases[0],
            group_id=_clean(getattr(event, 'group_id', '')),
            appid=appid,
        )
    except Exception as error:
        ctx.log.warning(f'写入生图记录失败: {error}')

    await _notify_pool_low(event, settings)


# ==================== token 查询 ====================


@handler(
    r'(?i)^(?:我的\s*token|token\s*余额|查\s*token|token)$',
    name='查询 token',
    desc='查看自己的 token 余额',
    event_types=MESSAGE_TYPES,
)
async def my_tokens(event, match):
    info = await tokens.balance(perms.identity_aliases(event))
    await reply.send(
        event,
        f'💰 token 余额：**{info["balance"]}**\n累计获得 {info["granted"]}，累计消耗 {info["used"]}',
    )


# ==================== token 管理（管理员） ====================


def _parse_amount(text):
    """从参数里取出末尾的数量，剩下的当作目标 ID。"""
    parts = [part for part in _clean(text).split() if part]
    amount = None
    if parts and re.fullmatch(r'\d+', parts[-1]):
        amount = int(parts.pop())
    return ' '.join(parts).strip(), amount


def _target_aliases(event, target_text):
    """返回 (别名列表, 展示名)。"""
    appid = _clean(event.appid)
    if target_text:
        ident = target_text.strip()
        if ident.startswith('union:'):
            return [ident], ident
        return [f'{appid}:{ident}', f'union:{ident}'], ident
    ident, nickname = perms.target_mention(event)
    if ident:
        return [f'{appid}:{ident}', f'union:{ident}'], nickname or ident
    return [], ''


@handler(
    r'(?i)^(发放|增加|充值|扣除|扣减|设置|设为)\s*token(?:\s+(.*))?$',
    name='token 管理',
    desc='发放token @某人 100',
    event_types=MESSAGE_TYPES,
)
async def manage_tokens(event, match):
    settings = config.current()
    if not perms.is_admin(event, settings):
        await reply.send(event, '❌ 只有管理员可以发放或调整 token。')
        return

    action = _ACTIONS.get(match.group(1), 'grant')
    target_text, amount = _parse_amount(match.group(2) or '')
    aliases, label = _target_aliases(event, target_text)
    if not aliases:
        await reply.send(event, f'没找到目标用户。请在群里 @ 对方，或直接写 OpenID：\n{_HELP_ACTIONS}')
        return
    if amount is None or amount < 0:
        await reply.send(event, f'请给出数量，例如：{_HELP_ACTIONS}')
        return
    if action in ('grant', 'deduct') and amount == 0:
        await reply.send(event, '数量需要大于 0。')
        return

    by = _display_name(event) or _clean(event.raw_user_id)
    appid = _clean(event.appid)
    pool = settings['token_pool']
    if action == 'grant':
        ok, balance, _, info = await tokens.grant(aliases, amount, by=by, appid=appid, name=label, pool=pool)
        text = f'✅ 已给 {label} 发放 {amount} token，当前余额 {balance}。'
    elif action == 'deduct':
        ok, balance, _, info = await tokens.deduct(aliases, amount, by=by, appid=appid, name=label)
        text = f'✅ 已扣除 {label} 的 {amount} token，当前余额 {balance}。'
    else:
        ok, balance, _, info = await tokens.set_balance(aliases, amount, by=by, appid=appid, name=label, pool=pool)
        text = f'✅ 已将 {label} 的 token 余额设为 {balance}。'
    if not ok and info.get('reason') == 'pool_exceeded':
        await reply.send(
            event,
            f'❌ 发放失败：用户余额合计 {info["allocated"]} + 本次 {info["amount"]} '
            f'会超过生图接口余额 {info["balance"]}（超出 {info["short"]}）。\n'
            f'已经发出去的 token 还没花掉，接口余额不够再发这么多；'
            f'上游充值后把 data/config.yaml 里的 token_pool 改成最新余额即可。',
        )
        return
    if not ok:
        await reply.send(event, '❌ 操作失败，请稍后再试。')
        return
    await reply.send(event, text)


@handler(
    r'(?i)^token\s*(?:流水|记录)(?:\s+(.*))?$',
    name='token 流水',
    desc='查看某个用户的 token 流水',
    event_types=MESSAGE_TYPES,
)
async def token_history(event, match):
    settings = config.current()
    if not perms.is_admin(event, settings):
        await reply.send(event, '❌ 只有管理员可以查看 token 流水。')
        return
    target_text = _clean(match.group(1))
    aliases, label = _target_aliases(event, target_text)
    if not aliases:
        aliases = perms.identity_aliases(event)
        label = _display_name(event) or '自己'
    records = await tokens.history(aliases, limit=10)
    if not records:
        await reply.send(event, f'{label} 还没有 token 流水。')
        return
    lines = [f'📜 {label} 最近 {len(records)} 条流水：']
    for entry in records:
        stamp = time.strftime('%m-%d %H:%M', time.localtime(int(entry.get('ts') or 0)))
        kind = {'grant': '发放', 'consume': '生图', 'refund': '退还', 'deduct': '扣除', 'set': '设置'}.get(
            str(entry.get('type')), str(entry.get('type'))
        )
        amount = int(entry.get('amount') or 0)
        sign = '+' if amount > 0 else ''
        by = _clean(entry.get('by'))
        suffix = f'（{by}）' if by else ''
        lines.append(f'{stamp} {kind} {sign}{amount} → 余额 {entry.get("balance")}{suffix}')
    await reply.send(event, '\n'.join(lines))


@handler(r'(?i)^token\s*(?:列表|排行|榜单)$', name='token 排行', desc='查看 token 余额排行', event_types=MESSAGE_TYPES)
async def token_ranking(event, match):
    settings = config.current()
    if not perms.is_admin(event, settings):
        await reply.send(event, '❌ 只有管理员可以查看 token 排行。')
        return
    accounts = await tokens.list_accounts(limit=10)
    if not accounts:
        await reply.send(event, '还没有任何 token 账户。')
        return
    lines = ['🏆 token 余额排行（前 10）']
    for index, account in enumerate(accounts, start=1):
        who = account['name'] or account['key']
        lines.append(f'{index}. {who} — **{account["balance"]}**（已消耗 {account["used"]}）')
    await reply.send(event, '\n'.join(lines))
