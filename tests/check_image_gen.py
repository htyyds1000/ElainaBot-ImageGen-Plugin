"""image_gen 插件离线验收脚本。

不需要 QQ 凭据：用本地 aiohttp 服务器模拟生图接口，覆盖成功、报错、超时、
白名单、token 发放与扣费等分支。用法：

    python check_image_gen.py
"""

import asyncio
import base64
import json
import shutil
import sys
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock

import yaml
from aiohttp import web

# 允许从任意目录运行：把当前目录（机器人根目录）加入 sys.path
_ROOT = Path.cwd()
if (_ROOT / 'core').is_dir():
    sys.path.insert(0, str(_ROOT))

try:
    from core.base.config import cfg
except ModuleNotFoundError:
    raise SystemExit('请在 ElainaBot v2 的根目录下运行：cd 你的机器人根目录 && python <本脚本路径>') from None
from core.message.event import Event
from core.module.hook import get_hook_manager
from core.plugin.manager import PluginManager

PLUGIN_DIR = Path(__file__).resolve().parents[1]  # 插件自身目录（tests/ 的上一级）

# 1x1 透明 PNG，用于 b64_json 分支
PNG_BYTES = base64.b64decode(
    'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=='
)

SERVER_STATE = {'mode': 'ok', 'calls': 0, 'prompts': [], 'payloads': []}


async def image_endpoint(request):
    body = await request.json()
    SERVER_STATE['calls'] += 1
    SERVER_STATE['prompts'].append(body.get('prompt'))
    SERVER_STATE['payloads'].append(body)
    mode = SERVER_STATE['mode']
    if mode == 'error':
        return web.json_response({'error': {'message': '上游余额不足', 'type': 'insufficient_quota'}}, status=402)
    if mode == 'timeout':
        await asyncio.sleep(5)
        return web.json_response({'data': [{'url': 'https://img.example.com/late.png'}]})
    if mode == 'slow':
        await asyncio.sleep(1.0)
    if mode == 'b64':
        return web.json_response({'data': [{'b64_json': base64.b64encode(PNG_BYTES).decode()}]})
    return web.json_response({'data': [{'url': 'https://img.example.com/cat.png'}]})


def group_event(msg_id, content, user='U1', nickname='小明', mentions=None):
    return Event.from_websocket(
        'demo',
        {
            't': 'GROUP_AT_MESSAGE_CREATE',
            'd': {
                'id': msg_id,
                'content': content,
                'group_openid': 'G1',
                'author': {'id': user, 'member_openid': user, 'member_nickname': nickname},
                'mentions': mentions if mentions is not None else [{'id': 'BOT', 'is_you': True}],
            },
        },
    )


def direct_event(msg_id, content, user='U1'):
    return Event.from_websocket(
        'demo',
        {
            't': 'C2C_MESSAGE_CREATE',
            'd': {
                'id': msg_id,
                'content': content,
                'author': {'id': user, 'user_openid': user, 'username': '小明'},
            },
        },
    )


async def send(plugins, sender, event, *, replies=None):
    """走一遍 before_event 管道再分发，和真实事件链路一致。

    sender.reply 默认返回成功响应 {'id': ...}；需要模拟某次发送失败时传 replies=[...]。
    """
    sender.reset_mock()
    sender.reply.side_effect = list(replies) if replies is not None else None
    sender.reply.return_value = {'id': 'msg-ok'}
    prepared = await get_hook_manager().pipeline('before_event', event)
    assert prepared is not None, 'before_event 钩子拦截了事件'
    await plugins.dispatch(prepared, sender, wait_handlers=True)
    return [call.args[1] if len(call.args) > 1 else call.kwargs.get('content', '') for call in sender.reply.await_args_list]


def joined(replies):
    return '\n'.join(replies)


def call_kwargs(sender, index=0):
    return sender.reply.await_args_list[index].kwargs


def write_plugin_config(root, api_base, **overrides):
    data = {
        'api_base': api_base,
        'api_key': 'sk-test',
        'model': 'gpt-image-2',
        'size': '1024x1024',
        'timeout': 5,
        'cost_per_image': 20,
        'token_pool': 5000,
        'pool_alert_images': 0,
        'require_space': True,
        'group_whitelist': [],
        'user_whitelist': [],
        'admin_ids': ['ADMIN1'],
        'max_concurrent': 3,
        'user_cooldown': 0,
        'deny_notice': True,
        'max_prompt_length': 1000,
        'backend_name': 'gpt2',
        'estimate_seconds': 45,
    }
    data.update(overrides)
    path = root / 'plugins' / 'image_gen' / 'data' / 'config.yaml'
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding='utf-8')


async def check(root, api_base):
    plugins = PluginManager(root / 'plugins')
    await plugins.load_all()
    names = [item['name'] for item in plugins.get_plugin_list()]
    assert 'image_gen' in names, f'插件未加载: {plugins.get_plugin_list()}'
    sender = AsyncMock()

    # 1. 余额为 0 时生图被拒
    replies = await send(plugins, sender, group_event('m1', '画 一只猫'))
    assert replies and 'token 不足' in replies[0], replies
    assert SERVER_STATE['calls'] == 0, '余额不足时不应该调用接口'

    # 2. 非管理员不能发放
    replies = await send(plugins, sender, group_event('m2', '发放token 100', user='U1'))
    assert replies and '只有管理员' in replies[0], replies

    # 3. 管理员（owner_ids）发放成功
    replies = await send(plugins, sender, group_event('m3', '发放token U1 100', user='OWNER1', nickname='主人'))
    assert replies and '发放 100 token' in replies[0], replies

    # 4. 管理员 @ 他人发放
    mention = [
        {'id': 'BOT', 'is_you': True},
        {'id': 'U2', 'member_openid': 'U2', 'member_nickname': '小红'},
    ]
    replies = await send(plugins, sender, group_event('m4', '发放token  <@!U2> 100', user='ADMIN1', mentions=mention))
    assert replies and '发放 100 token' in replies[0], replies

    # 4b. 生图接口余额（token_pool）：每成功一张扣 cost_per_image，失败不扣
    await send(plugins, sender, group_event('m4a1', '设置token U1 0', user='OWNER1'))
    await send(plugins, sender, group_event('m4a2', '设置token U2 0', user='OWNER1'))
    write_plugin_config(root, api_base, token_pool=250, pool_alert_images=0)
    replies = await send(plugins, sender, group_event('m4b', '发放token U1 100', user='OWNER1'))
    assert '发放 100 token' in joined(replies), replies
    replies = await send(plugins, sender, group_event('m4c', '发放token U2 100', user='OWNER1'))
    assert '发放 100 token' in joined(replies), replies
    help_text = joined(await send(plugins, sender, group_event('m4d', '画帮助', user='U2')))
    assert '生图接口余额 **250**，约还能出 **12** 张' in help_text, help_text
    # 发放只是内部记账不扣接口余额，但「用户余额合计 + 本次」不能超过接口余额
    replies = await send(plugins, sender, group_event('m4e', '发放token U1 100', user='OWNER1'))
    text = joined(replies)
    assert '发放失败' in text, replies
    assert '用户余额合计 200 + 本次 100' in text and '超出 50' in text, replies
    replies = await send(plugins, sender, direct_event('m4f', '我的token', user='U1'))
    assert '余额：**100**' in replies[0], replies
    # 成功出图扣接口余额
    SERVER_STATE['mode'] = 'ok'
    replies = await send(plugins, sender, group_event('m4g', '画 一只猫', user='U1'))
    assert '![img #1024px #1024px](https://img.example.com/cat.png)' in joined(replies), replies
    help_text = joined(await send(plugins, sender, group_event('m4h', '画帮助', user='U1')))
    assert '生图接口余额 **230**' in help_text, help_text
    replies = await send(plugins, sender, direct_event('m4i', '我的token', user='U1'))
    assert '余额：**80**' in replies[0], replies
    # 接口报错 → 用户 token 和接口余额都退回
    SERVER_STATE['mode'] = 'error'
    await send(plugins, sender, group_event('m4j', '画 一只狗', user='U1'))
    help_text = joined(await send(plugins, sender, group_event('m4k', '画帮助', user='U1')))
    assert '生图接口余额 **230**' in help_text, help_text
    replies = await send(plugins, sender, direct_event('m4l', '我的token', user='U1'))
    assert '余额：**80**' in replies[0], replies
    # 接口余额耗尽 → 拒绝出图（用户余额还够）
    write_plugin_config(root, api_base, token_pool=20, pool_alert_images=0)
    SERVER_STATE['mode'] = 'ok'
    replies = await send(plugins, sender, group_event('m4m', '画 一只猫', user='U1'))
    assert '![img #1024px #1024px]' in joined(replies), replies
    calls_before = SERVER_STATE['calls']
    replies = await send(plugins, sender, group_event('m4n', '画 一只猫', user='U1'))
    text = joined(replies)
    assert '生图接口额度不足' in text, replies
    assert SERVER_STATE['calls'] == calls_before, '接口余额不足时不应该调用接口'
    replies = await send(plugins, sender, direct_event('m4o', '我的token', user='U1'))
    assert '余额：**60**' in replies[0], replies
    # 上游充值后把 token_pool 改成新余额 → 又能出图
    write_plugin_config(root, api_base, token_pool=1000, pool_alert_images=0)
    replies = await send(plugins, sender, group_event('m4p', '画 一只猫', user='U1'))
    assert '![img #1024px #1024px]' in joined(replies), replies
    # token_pool=0 表示不限制
    write_plugin_config(root, api_base, token_pool=0, pool_alert_images=0)
    help_text = joined(await send(plugins, sender, group_event('m4q', '画帮助', user='U1')))
    assert '生图接口余额：不限制' in help_text, help_text
    replies = await send(plugins, sender, group_event('m4r', '画 一只猫', user='U1'))
    assert '![img #1024px #1024px]' in joined(replies), replies

    # 4d. 并发不超支：余额只够 1 张时同时发两条，只会有 1 条成功
    write_plugin_config(root, api_base, token_pool=5000, pool_alert_images=0)
    await send(plugins, sender, group_event('m5c1', '设置token U3 20', user='OWNER1'))
    SERVER_STATE['mode'] = 'slow'
    calls_before = SERVER_STATE['calls']
    sender_a, sender_b = AsyncMock(), AsyncMock()
    for one in (sender_a, sender_b):
        one.reply.return_value = {'id': 'ok'}
    events = [group_event('m5c2', '画 一只猫', user='U3'), group_event('m5c3', '画 一只猫', user='U3')]
    prepared = [await get_hook_manager().pipeline('before_event', item) for item in events]
    await asyncio.gather(
        plugins.dispatch(prepared[0], sender_a, wait_handlers=True),
        plugins.dispatch(prepared[1], sender_b, wait_handlers=True),
    )
    texts = []
    for one in (sender_a, sender_b):
        texts += [call.args[1] for call in one.reply.await_args_list]
    assert any('token 不足' in item for item in texts), texts
    assert SERVER_STATE['calls'] == calls_before + 1, f'并发时只应调用接口 1 次: {SERVER_STATE["calls"]}'
    replies = await send(plugins, sender, direct_event('m5c4', '我的token', user='U3'))
    assert '余额：**0**' in replies[0], replies
    SERVER_STATE['mode'] = 'ok'
    await send(plugins, sender, group_event('m5c5', '设置token U3 0', user='OWNER1'))

    # 4c. 接口余额不足时提醒管理员（触发者本人是管理员 → 当前会话提示），同一余额只提醒一次
    await send(plugins, sender, group_event('m4s1', '设置token U1 0', user='OWNER1'))
    await send(plugins, sender, group_event('m4s2', '设置token U2 0', user='OWNER1'))
    write_plugin_config(root, api_base, token_pool=100, pool_alert_images=5)
    await send(plugins, sender, group_event('m4s3', '设置token OWNER1 100', user='OWNER1'))
    replies = await send(plugins, sender, group_event('m4s4', '画 一只猫', user='OWNER1'))
    text = joined(replies)
    assert '生图接口额度不足' in text and '约能再出 4 张' in text, replies
    replies = await send(plugins, sender, group_event('m4s5', '画 一只猫', user='OWNER1'))
    assert '生图接口额度不足' not in joined(replies), f'同一余额只提醒一次: {replies}'
    # 充值/改配置后能重新提醒
    write_plugin_config(root, api_base, token_pool=200, pool_alert_images=5)
    replies = await send(plugins, sender, group_event('m4s6', '画 一只猫', user='OWNER1'))
    assert '生图接口额度不足' not in joined(replies), replies  # 180 → 9 张，超过阈值
    write_plugin_config(root, api_base, token_pool=100, pool_alert_images=5)
    replies = await send(plugins, sender, group_event('m4s7', '画 一只猫', user='OWNER1'))
    assert '生图接口额度不足' in joined(replies), replies
    # 恢复默认配置与余额
    write_plugin_config(root, api_base)
    await send(plugins, sender, group_event('m4t1', '设置token U1 100', user='OWNER1'))
    await send(plugins, sender, group_event('m4t2', '设置token U2 0', user='OWNER1'))
    await send(plugins, sender, group_event('m4t3', '设置token OWNER1 0', user='OWNER1'))
    SERVER_STATE['mode'] = 'ok'

    # 5. 生图成功：先回「正在出图」，再用 Markdown 图片发结果
    SERVER_STATE['mode'] = 'ok'
    replies = await send(plugins, sender, group_event('m5', '画 一只戴着围巾的橘猫'))
    assert len(replies) == 2, replies
    progress = replies[0]
    assert '🎨 正在出图' in progress, progress
    assert '后端 gpt2' in progress and '9 字提示词' in progress, progress
    assert '预计花费时间45秒' in progress, progress
    result = replies[1]
    assert '![img #1024px #1024px](https://img.example.com/cat.png)' in result, result
    assert '剩余 80 token' in result, result
    image_kwargs = call_kwargs(sender, 1)
    assert image_kwargs.get('msg_type') == 2, image_kwargs
    assert image_kwargs.get('force_verify_image_resource') is True, image_kwargs
    assert SERVER_STATE['prompts'][-1] == '一只戴着围巾的橘猫', SERVER_STATE['prompts']
    # 请求体里不再带 response_format，返回什么就按什么解析
    assert 'response_format' not in SERVER_STATE['payloads'][-1], SERVER_STATE['payloads'][-1]
    assert SERVER_STATE['payloads'][-1]['size'] == '1024x1024', SERVER_STATE['payloads'][-1]

    # 6. 接口报错：退还 token
    SERVER_STATE['mode'] = 'error'
    replies = await send(plugins, sender, group_event('m6', '画 一只狗'))
    text = joined(replies)
    assert '正在出图' in replies[0], replies
    assert '生图失败' in text and '本次不扣 token' in text, replies
    assert '当前余额 80' in text, replies
    # 失败不动账：流水里不该出现退还记录
    ledger = json.loads((root / 'plugins' / 'image_gen' / 'data' / 'ledger.json').read_text(encoding='utf-8'))
    assert not [r for r in ledger['records'] if r.get('type') == 'refund'], ledger['records'][-3:]

    # 7. 接口超时：退还 token（把超时设为 2 秒，接口要睡 5 秒）
    write_plugin_config(root, api_base, timeout=2)
    SERVER_STATE['mode'] = 'timeout'
    replies = await send(plugins, sender, group_event('m7', '画 一只鸟'))
    text = joined(replies)
    assert '生图超时' in text and '本次不扣 token' in text, replies
    assert '当前余额 80' in text, replies

    # 8. 不足空格不触发（require_space=true）
    write_plugin_config(root, api_base)
    SERVER_STATE['mode'] = 'ok'
    calls_before = SERVER_STATE['calls']
    replies = await send(plugins, sender, group_event('m8', '画面很模糊'))
    assert not replies, f'「画面很模糊」不应触发，实际回复: {replies}'
    assert SERVER_STATE['calls'] == calls_before

    # 9. 只发「画」给用法提示
    replies = await send(plugins, sender, group_event('m9', '画'))
    assert replies and '描述词' in replies[0], replies

    # 10. 余额查询
    replies = await send(plugins, sender, direct_event('m10', '我的token'))
    assert replies and '余额：**80**' in replies[0], replies

    # 11. b64_json 走图床失败路径 → 不扣费
    SERVER_STATE['mode'] = 'b64'
    replies = await send(plugins, sender, group_event('m11', '画 一张白纸'))
    text = joined(replies)
    assert '生图失败' in text or 'https://' in text, replies
    replies = await send(plugins, sender, direct_event('m12', '我的token'))
    assert '余额：**80**' in replies[0], replies  # 失败已退还，成功则仍是 80（b64 无图床时按失败处理）

    # 12. 白名单：群白名单未命中时拒绝
    write_plugin_config(root, api_base, group_whitelist=['G_OTHER'], user_whitelist=['U1'])
    replies = await send(plugins, sender, group_event('m13', '画 一只猫'))
    assert replies and '白名单' in replies[0], replies

    # 13. 用户白名单命中后允许
    write_plugin_config(root, api_base, user_whitelist=['U1'])
    SERVER_STATE['mode'] = 'ok'
    replies = await send(plugins, sender, group_event('m14', '画 一只猫', user='U1'))
    assert '![img #1024px #1024px](https://img.example.com/cat.png)' in joined(replies), replies
    replies = await send(plugins, sender, direct_event('m15', '画 一只猫', user='U_OTHER'))
    assert replies and '白名单' in replies[0], replies
    # deny_notice=false 时静默拒绝
    write_plugin_config(root, api_base, user_whitelist=['U1'], deny_notice=False)
    replies = await send(plugins, sender, direct_event('m15b', '画 一只猫', user='U_OTHER'))
    assert not replies, f'deny_notice=false 时不应有回复: {replies}'

    # 14. 管理员指令：扣除 / 设置 / 流水 / 排行
    write_plugin_config(root, api_base)
    replies = await send(plugins, sender, direct_event('m16', '扣除token OWNER1 40', user='OWNER1'))
    assert replies and '已扣除' in replies[0], replies
    replies = await send(plugins, sender, direct_event('m17', '设置token OWNER1 100', user='OWNER1'))
    assert replies and 'token 余额设为 100' in replies[0], replies
    replies = await send(plugins, sender, direct_event('m18', 'token流水 OWNER1', user='OWNER1'))
    assert replies and '流水' in replies[0], replies
    replies = await send(plugins, sender, direct_event('m19', 'token排行', user='OWNER1'))
    assert replies and '排行' in replies[0], replies

    # 15. 用户名加入 admin_ids 后即可管理
    write_plugin_config(root, api_base, admin_ids=['ADMIN1'])
    replies = await send(plugins, sender, direct_event('m20', '发放token OWNER1 20', user='ADMIN1'))
    assert replies and '发放 20 token' in replies[0], replies

    # 16. Markdown 模式：群聊回复 @ 触发者，带 msg_type=2 与快捷按钮
    replies = await send(plugins, sender, group_event('m30', '我的token', user='U1'))
    assert replies and replies[0].startswith('<@U1>'), replies
    assert call_kwargs(sender).get('msg_type') == 2, call_kwargs(sender)
    replies = await send(plugins, sender, group_event('m31', '画帮助', user='U1'))
    assert call_kwargs(sender).get('buttons'), '帮助回复应带快捷按钮'
    assert '<qqbot-cmd-input' in replies[0], replies

    # 17. openid 带 - _ 时残留 <@!xxx>，before_event 钩子清洗后仍能命中指令
    replies = await send(plugins, sender, group_event('m32', '<@!BOT-a_b> 画 一只猫', user='U1'))
    assert '![img #1024px #1024px](https://img.example.com/cat.png)' in joined(replies), replies

    # 17b. Markdown 图片发送失败时，自动退回链接文本
    replies = await send(
        plugins, sender, group_event('m32b', '画 一只猫', user='U1'),
        replies=[{'id': 'p'}, {'code': 40034, 'message': 'markdown image verify failed'}, {'id': 'f'}],
    )
    assert len(replies) == 3, replies
    assert '![img #1024px #1024px]' in replies[1], replies
    assert '🖼 https://img.example.com/cat.png' in replies[2], replies
    assert '消耗 20 token' in replies[2], replies

    # 17c. 纯文本模式下直接发链接（不使用 Markdown 图片）
    cfg.set_bot_setting('demo', 'message.use_markdown', False)
    replies = await send(plugins, sender, group_event('m32c', '画 一只猫', user='U1'))
    assert '🖼 https://img.example.com/cat.png' in joined(replies), replies
    assert '![img' not in joined(replies), replies
    cfg.set_bot_setting('demo', 'message.use_markdown', True)

    # 18. mentions 缺少 member_openid 时由钩子补齐，@ 发放依然生效
    write_plugin_config(root, api_base)
    thin_mention = [{'id': 'BOT', 'is_you': True}, {'id': 'U9', 'member_nickname': '小九'}]
    replies = await send(
        plugins, sender,
        group_event('m33', '发放token 100', user='OWNER1', mentions=thin_mention),
    )
    assert replies and '发放 100 token' in replies[0], replies
    replies = await send(plugins, sender, group_event('m34', '我的token', user='U9'))
    assert replies and '余额：**100**' in replies[0], replies

    # 19. 纯文本模式（use_markdown=false）降级为 @昵称，不带可点击标签
    cfg.set_bot_setting('demo', 'message.use_markdown', False)
    replies = await send(plugins, sender, group_event('m35', '画帮助', user='U1'))
    assert replies and replies[0].startswith('@'), replies
    assert '<qqbot-cmd-input' not in replies[0], replies
    assert call_kwargs(sender).get('msg_type') == 0, call_kwargs(sender)
    cfg.set_bot_setting('demo', 'message.use_markdown', True)

    # 20. 后台能看到所有生成过的图片（data/gallery.json）
    gallery_file = root / 'plugins' / 'image_gen' / 'data' / 'gallery.json'
    assert gallery_file.is_file(), '没有写入生图记录'
    records = json.loads(gallery_file.read_text(encoding='utf-8'))['records']
    assert records, '生图记录为空'
    assert records[0]['url'] == 'https://img.example.com/cat.png', records[0]
    assert records[0]['size'] == '1024x1024', records[0]
    assert any(item['prompt'] == '一只戴着围巾的橘猫' for item in records), records
    assert all(item['ts'] and item['user_key'] for item in records), records

    # 21. 响应解析：几种常见的返回结构都能取到图
    import plugins.image_gen.api as api_module

    pick = api_module._pick_image
    assert pick({'data': [{'url': 'https://a/1.png'}]}) == ('https://a/1.png', '')
    assert pick({'data': [{'b64_json': 'QUJD'}]}) == ('', 'QUJD')
    assert pick({'data': {'url': 'https://a/2.png'}}) == ('https://a/2.png', '')
    assert pick({'images': ['https://a/3.png']}) == ('https://a/3.png', '')
    assert pick({'data': [{'image': {'url': 'https://a/4.png'}}]}) == ('https://a/4.png', '')
    assert pick({'data': [{'image_base64': 'REVG'}]}) == ('', 'REVG')
    assert api_module.decode_b64('data:image/png;base64,QUJD') == b'ABC'
    for bad in ({'data': []}, {'foo': 1}, {'data': [{'nope': 1}]}):
        try:
            pick(bad)
        except api_module.ImageError:
            pass
        else:
            raise AssertionError(f'应该解析失败: {bad}')

    # 21b. token 池用量查询
    import plugins.image_gen.tokens as tokens_module

    status = await tokens_module.pool_status(1000, 20)
    assert status['unlimited'] is False and status['limit'] == 1000, status
    assert 0 <= status['balance'] <= 1000, status
    assert status['images_left'] == status['balance'] // 20, status
    assert 'granted_total' in status and 'balance_total' in status, status
    unlimited = await tokens_module.pool_status(0, 20)
    assert unlimited['unlimited'] is True and unlimited['images_left'] == 0, unlimited

    # 22. 面板：两个页面都注册、HTML 可读，生图记录接口能查到数据
    from core.plugin.web_pages import get_page_html, get_pages

    keys = {page['key'] for page in get_pages()}
    assert {'image-gen-tokens', 'image-gen-gallery'} <= keys, keys
    token_html = get_page_html('image-gen-tokens') or ''
    gallery_html = get_page_html('image-gen-gallery') or ''
    assert '生图 token' in token_html, token_html[:80]
    assert '生图记录' in gallery_html, gallery_html[:80]
    assert '/api/ext/image_gen/images' in gallery_html, '记录页没请求图片接口'
    import plugins.image_gen.gallery as gallery_module

    total, found = await gallery_module.search(limit=10, keyword='橘猫')
    assert total >= 1 and found[0]['url'], (total, found)

    # 23. 帮助与裸 token 查询
    replies = await send(plugins, sender, group_event('m21', '画帮助'))
    assert replies and 'AI 生图' in replies[0], replies
    replies = await send(plugins, sender, group_event('m22', '生图帮助'))
    assert replies and 'token 余额' in replies[0], replies
    replies = await send(plugins, sender, direct_event('m23', 'token', user='U1'))
    assert replies and 'token 余额' in replies[0], replies

    await plugins.unload('image_gen')


async def main():
    root = Path(tempfile.mkdtemp(prefix='image_gen_check_'))
    (root / 'config').mkdir()
    shutil.copytree(PLUGIN_DIR, root / 'plugins' / 'image_gen',
                    ignore=shutil.ignore_patterns('__pycache__', 'data', 'tests'))
    (root / 'config' / 'bot.yaml').write_text(
        yaml.safe_dump(
            {
                'bots': [
                    {
                        'enabled': True,
                        'appid': 'demo',
                        'secret': 'x',
                        'owner_ids': ['OWNER1'],
                        'non_at_message': {'enabled': False},
                    }
                ]
            },
            allow_unicode=True,
            sort_keys=False,
        ),
        encoding='utf-8',
    )
    cfg._ready = False
    cfg.init(root / 'config')

    app = web.Application()
    app.router.add_post('/v1/images/generations', image_endpoint)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, '127.0.0.1', 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    api_base = f'http://127.0.0.1:{port}/v1/images/generations'
    write_plugin_config(root, api_base)

    try:
        await check(root, api_base)
        print('image_gen 验收通过')
    finally:
        await runner.cleanup()
        shutil.rmtree(root, ignore_errors=True)


if __name__ == '__main__':
    if not (PLUGIN_DIR / 'main.py').is_file():
        raise SystemExit(f'找不到插件入口: {PLUGIN_DIR / "main.py"}')
    asyncio.run(main())
