"""权限：群白名单、用户白名单与管理员判定。"""

from core.base.config import cfg


def _clean(value):
    text = str(value or '').strip()
    return '' if text.lower() in ('none', 'null') else text


def identity_aliases(event):
    """当前用户可用于定位 token 账户的别名，按优先级排列。

    优先 UnionID（跨群、私聊统一）；否则用「appid:原始ID」，群成员 OpenID 与
    单聊 OpenID 在 QQ 平台不通用，两者会落到不同账户。
    """
    appid = _clean(getattr(event, 'appid', ''))
    aliases = []
    union = _clean(getattr(event, 'union_openid', ''))
    if union:
        aliases.append(f'union:{union}')
    for value in (
        getattr(event, 'raw_user_id', ''),
        getattr(event, 'user_id', ''),
        getattr(event, 'user_openid', ''),
    ):
        ident = _clean(value)
        if not ident:
            continue
        alias = f'{appid}:{ident}'
        if alias not in aliases:
            aliases.append(alias)
    if not aliases:
        aliases.append(f'{appid}:unknown')
    return aliases


def raw_ids(event):
    """当前用户的原始 ID 集合，用于白名单和管理员匹配。"""
    ids = set()
    for value in (
        getattr(event, 'union_openid', ''),
        getattr(event, 'raw_user_id', ''),
        getattr(event, 'user_id', ''),
        getattr(event, 'user_openid', ''),
    ):
        ident = _clean(value)
        if ident:
            ids.add(ident)
    return ids


def group_ids(event):
    ids = set()
    for value in (getattr(event, 'group_id', ''), getattr(event, 'union_group_openid', '')):
        ident = _clean(value)
        if ident:
            ids.add(ident)
    return ids


def owner_ids(appid):
    """当前机器人配置里的主人 OpenID 列表。"""
    appid = _clean(appid)
    if not appid:
        return set()
    try:
        bot = cfg.get_bot_config(appid)
    except Exception:
        return set()
    if not isinstance(bot, dict):
        return set()
    owners = bot.get('owner_ids') or []
    if isinstance(owners, str):
        owners = [owners]
    return {_clean(owner) for owner in owners if _clean(owner)}


def is_admin(event, settings):
    """机器人主人或配置里的 admin_ids 都是管理员。"""
    admins = {_clean(item) for item in settings.get('admin_ids') or [] if _clean(item)}
    admins |= owner_ids(getattr(event, 'appid', ''))
    if not admins:
        return False
    return bool(raw_ids(event) & admins)


def admin_targets(appid, settings):
    """所有管理员的 ID 列表（主人 + admin_ids），用于私聊通知。"""
    targets = []
    for item in owner_ids(appid):
        if item and item not in targets:
            targets.append(item)
    for item in settings.get('admin_ids') or []:
        ident = _clean(item)
        if ident and ident not in targets:
            targets.append(ident)
    return targets


def allow(event, settings):
    """返回 (是否允许, 拒绝原因)。白名单为空表示不限制。"""
    group_whitelist = {_clean(item) for item in settings.get('group_whitelist') or [] if _clean(item)}
    if group_whitelist and getattr(event, 'is_group', False):
        if not (group_ids(event) & group_whitelist):
            return False, 'group'
    user_whitelist = {_clean(item) for item in settings.get('user_whitelist') or [] if _clean(item)}
    if user_whitelist and not (raw_ids(event) & user_whitelist):
        return False, 'user'
    return True, ''


def target_mention(event):
    """消息里被 @ 的第一个真实用户，返回 (ID, 昵称)。"""
    for mention in getattr(event, 'mentions', None) or []:
        if not isinstance(mention, dict):
            continue
        if mention.get('is_you') or mention.get('bot') or mention.get('scope') == 'all':
            continue
        ident = _clean(mention.get('member_openid') or mention.get('id') or mention.get('op_member_openid'))
        if ident:
            nickname = _clean(mention.get('member_nickname') or mention.get('username'))
            return ident, nickname
    return '', ''
