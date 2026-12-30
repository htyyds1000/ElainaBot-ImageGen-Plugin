"""生图插件配置：默认值、注释与读取。

配置文件为 data/config.yaml，面板改完即可生效，无需重载插件。
"""

import re

from core.plugin.context import ctx

DEFAULTS = {
    'api_base': 'https://api.xyjun.fun/v1/images/generations',
    'api_key': '',
    'model': 'gpt-image-2',
    'size': '1024x1024',
    'timeout': 240,
    'cost_per_image': 20,
    'token_pool': 5000,
    'pool_alert_images': 5,
    'require_space': True,
    'group_whitelist': [],
    'user_whitelist': [],
    'admin_ids': [],
    'max_concurrent': 3,
    'user_cooldown': 10,
    'deny_notice': True,
    'max_prompt_length': 1000,
    'backend_name': 'gpt2',
    'estimate_seconds': 45,
}

COMMENTS = {
    'api_base': '生图接口地址（OpenAI 兼容的 /v1/images/generations）',
    'api_key': '接口密钥，形如 sk-xxx。不要提交到仓库或分享出去',
    'model': '模型名',
    'size': '图片尺寸',
    'timeout': '单次生图超时秒数，1-240，默认 240 即 4 分钟',
    'cost_per_image': '每张图消耗的 token 数',
    'token_pool': '上游生图接口余额（以 token 计，只有出图成功才扣 cost_per_image）；改这个数字等于手动同步上游最新余额；0 表示不限制',
    'pool_alert_images': '接口余额不足这么多张时提醒管理员（只提醒一次），0 表示不提醒',
    'require_space': 'true 只接受「画 描述词」，false 时「画描述词」也生效',
    'group_whitelist': '群白名单（群 OpenID），留空表示不限制',
    'user_whitelist': '用户白名单（OpenID / UnionID），留空表示不限制',
    'admin_ids': '额外管理员（OpenID / UnionID），机器人主人始终可管理 token',
    'max_concurrent': '同时进行的生图数量上限',
    'user_cooldown': '同一用户两次生图的最短间隔秒数，0 表示关闭',
    'deny_notice': '被白名单拦截时是否回复一句提示',
    'max_prompt_length': '描述词最大长度',
    'backend_name': '「正在出图」提示里显示的后端名，留空则用 model',
    'estimate_seconds': '「正在出图」提示里显示的预计耗时（秒），仅用于提示',
}


def init():
    """首次加载时生成 data/config.yaml 并补齐缺少的字段。"""
    return ctx.ensure_config(DEFAULTS, comments=COMMENTS)


def _text(value, default=''):
    if value is None:
        return default
    text = str(value).strip()
    return text or default


def _as_int(value, default):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _as_bool(value, default):
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in ('true', 'yes', 'on', '1'):
        return True
    if text in ('false', 'no', 'off', '0'):
        return False
    return default


def _as_list(value):
    """兼容列表和「用逗号或空格分隔的字符串」。"""
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        items = [str(item).strip() for item in value]
    elif isinstance(value, str):
        items = [part.strip() for part in re.split(r'[,，\s]+', value)]
    else:
        items = [str(value).strip()]
    result = []
    for item in items:
        if item and item not in result:
            result.append(item)
    return result


def current():
    """读取最新配置，缺失或非法的字段回落到默认值。"""
    raw = ctx.read_config() or {}
    if not isinstance(raw, dict):
        raw = {}

    def pick(key):
        return raw[key] if key in raw and raw[key] is not None else DEFAULTS[key]

    timeout = _as_int(pick('timeout'), DEFAULTS['timeout'])
    return {
        'api_base': _text(pick('api_base'), DEFAULTS['api_base']),
        'api_key': _text(pick('api_key')),
        'model': _text(pick('model'), DEFAULTS['model']),
        'size': _text(pick('size'), DEFAULTS['size']),
        'timeout': max(1, min(240, timeout)),
        'cost_per_image': max(0, _as_int(pick('cost_per_image'), DEFAULTS['cost_per_image'])),
        'token_pool': max(0, _as_int(pick('token_pool'), DEFAULTS['token_pool'])),
        'pool_alert_images': max(0, _as_int(pick('pool_alert_images'), DEFAULTS['pool_alert_images'])),
        'require_space': _as_bool(pick('require_space'), DEFAULTS['require_space']),
        'group_whitelist': _as_list(pick('group_whitelist')),
        'user_whitelist': _as_list(pick('user_whitelist')),
        'admin_ids': _as_list(pick('admin_ids')),
        'max_concurrent': max(1, _as_int(pick('max_concurrent'), DEFAULTS['max_concurrent'])),
        'user_cooldown': max(0, _as_int(pick('user_cooldown'), DEFAULTS['user_cooldown'])),
        'deny_notice': _as_bool(pick('deny_notice'), DEFAULTS['deny_notice']),
        'max_prompt_length': max(1, _as_int(pick('max_prompt_length'), DEFAULTS['max_prompt_length'])),
        'backend_name': _text(pick('backend_name'), DEFAULTS['backend_name']),
        'estimate_seconds': max(0, _as_int(pick('estimate_seconds'), DEFAULTS['estimate_seconds'])),
    }
