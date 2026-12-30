"""image_gen 插件离线验收脚本。

不需要 QQ 凭据：用本地 aiohttp 服务器模拟生图接口，覆盖成功、报错、超时、
白名单、token 发放与扣费等分支。用法：

    python check_image_gen.py
"""

import asyncio
import base64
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

SERVER_STATE = {'mode': 'ok', 'calls': 0, 'prompts': []}


async def image_endpoint(request):
    body = await request.json()
    SERVER_STATE['calls'] += 1
    SERVER_STATE['prompts'].append(body.get('prompt'))
    mode = SERVER_STATE['mode']
    if mode == 'error':
        return web.json_response({'error': {'message': '上游余额不足', 'type': 'insufficient_quota'}}, status=402)
    if mode == 'timeout':
        await asyncio.sleep(5)
        return web.json_response({'data': [{'url': 'https://img.example.com/late.png'}]})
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


async def send(plugins, sender, event):
    """走一遍 before_event 管道再分发，和真实事件链路一致。"""
    sender.reset_mock()
    prepared = await get_hook_manager().pipeline('before_event', event)
    assert prepared is not None, 'before_event 钩子拦截了事件'
    await plugins.dispatch(prepared, sender, wait_handlers=True)
    return [call.args[1] if len(call.args) > 1 else call.kwargs.get('content', '') for call in sender.reply.await_args_list]


def call_kwargs(sender, index=0):
    return sender.reply.await_args_list[index].kwargs


def write_plugin_config(root, api_base, **overrides):
    data = {
        'api_base': api_base,
        'api_key': 'sk-test',
        'model': 'gpt-image-2',
        'size': '1024x1024',
        'response_format': 'url',
        'timeout': 5,
        'cost_per_image': 20,
        'require_space': True,
        'group_whitelist': [],
        'user_whitelist': [],
        'admin_ids': ['ADMIN1'],
        'max_concurrent': 3,
        'user_cooldown': 0,
        'deny_notice': True,
        'reply_with_image': False,
        'max_prompt_length': 1000,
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

    # 5. 生图成功：扣 20 token
    SERVER_STATE['mode'] = 'ok'
    replies = await send(plugins, sender, group_event('m5', '画 一只戴着围巾的橘猫'))
    assert replies and 'https://img.example.com/cat.png' in replies[0], replies
    assert '剩余 80 token' in replies[0], replies
    assert SERVER_STATE['prompts'][-1] == '一只戴着围巾的橘猫', SERVER_STATE['prompts']

    # 6. 接口报错：退还 token
    SERVER_STATE['mode'] = 'error'
    replies = await send(plugins, sender, group_event('m6', '画 一只狗'))
    assert replies and '生图失败' in replies[0] and '已退还 20 token' in replies[0], replies
    assert '当前余额 80' in replies[0], replies

    # 7. 接口超时：退还 token（把超时设为 2 秒，接口要睡 5 秒）
    write_plugin_config(root, api_base, timeout=2)
    SERVER_STATE['mode'] = 'timeout'
    replies = await send(plugins, sender, group_event('m7', '画 一只鸟'))
    assert replies and '生图超时' in replies[0] and '已退还 20 token' in replies[0], replies
    assert '当前余额 80' in replies[0], replies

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
    write_plugin_config(root, api_base, response_format='b64_json')
    SERVER_STATE['mode'] = 'b64'
    replies = await send(plugins, sender, group_event('m11', '画 一张白纸'))
    assert replies and ('生图失败' in replies[0] or 'https://' in replies[0]), replies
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
    assert replies and 'https://img.example.com/cat.png' in replies[0], replies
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
    assert replies and 'https://img.example.com/cat.png' in replies[0], replies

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

    # 20. 帮助与裸 token 查询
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
