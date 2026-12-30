"""统一回复样式：跟随机器人的 Markdown 设置，群聊 @ 触发者、指令可点击、带快捷按钮。"""

from core.base.config import cfg
from core.plugin.context import ctx


def use_markdown(appid):
    try:
        return bool(cfg.get_bot_setting(appid, 'message.use_markdown', True))
    except Exception:
        return True


def command_tag(text, show=None):
    """Markdown 里可点击的蓝字指令，点了直接发出该指令。"""
    body = str(text or '').strip()
    shown = str(show or body).strip()
    return f'<qqbot-cmd-input text="{body}" show="{shown}" />'


def mention_prefix(event):
    """群聊 @ 触发者；私聊不加。"""
    if not getattr(event, 'is_group', False):
        return ''
    user_id = str(getattr(event, 'user_id', '') or getattr(event, 'user_openid', '') or '').strip()
    return f'<@{user_id}>' if user_id else ''


def plain_mention(event):
    """纯文本模式下无法渲染 <@..>，退化成 @昵称。"""
    if not getattr(event, 'is_group', False):
        return ''
    name = str(getattr(event, 'member_nickname', '') or getattr(event, 'username', '') or '').strip()
    return f'@{name}' if name else ''


def quick_buttons(*labels, primary=None):
    """快捷键盘：type=2 的输入型按钮，点一下把 data 当消息发出去。

    labels 里每项可以是字符串（3 个一行）或列表（单独一行）。
    """
    rows = []
    for item in labels:
        row = item if isinstance(item, (list, tuple)) else [item]
        buttons = []
        for label in row:
            text = str(label).strip()
            if not text:
                continue
            style = 4 if (primary and text == primary) else 1
            buttons.append({'text': text, 'data': text, 'type': 2, 'style': style, 'enter': True})
        if buttons:
            rows.append(buttons)
    return rows


async def send(event, text, *, buttons=None):
    """按机器人配置发送回复。Markdown 模式带 @ 与按钮，富文本失败时降级纯文本。"""
    body = str(text or '').strip()
    if not body:
        return None
    appid = getattr(event, 'appid', '')
    markdown = use_markdown(appid)
    prefix = mention_prefix(event) if markdown else plain_mention(event)
    content = f'{prefix} {body}' if prefix else body
    msg_type = 2 if markdown else 0
    if buttons:
        try:
            return await event.reply(content, msg_type=msg_type, buttons=buttons)
        except Exception as error:
            ctx.log.warning(f'带按钮的回复发送失败，改为纯文本重试: {error}')
    return await event.reply(content, msg_type=msg_type)
