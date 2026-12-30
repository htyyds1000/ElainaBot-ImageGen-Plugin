"""事件预处理钩子：清洗 @ 标记、补齐 mentions 字段。

照着社区里成熟插件的做法处理两个框架细节：

1. 框架 `sanitize_content` 剥 @ 用的正则是 `<@!?[A-Za-z0-9]+>`，openid 里带 `-`/`_`
   时会漏掉，残留的 `<@!xxx>` 留在正文开头，会让锚定的 `^画` 指令直接匹配失败
   （表现为「指令毫无反应」）。
2. 个别事件里 mentions 项没有 `member_openid`，只给了通用 `id`，补齐后
   「发放token @某人」才能拿到和 `event.user_id` 同一套命名空间的 ID。
"""

import re

from core.plugin.context import ctx

_AT_MARK_RE = re.compile(r'<@!?[^>\s]{1,120}>')


def strip_at_markers(text):
    return _AT_MARK_RE.sub('', str(text or '')).strip()


@ctx.hook('before_event', priority=50)
async def normalize_mentions(event):
    try:
        content = getattr(event, 'content', '') or ''
        if '<@' in content:
            cleaned = strip_at_markers(content)
            if cleaned != content:
                event.content = cleaned
                if not getattr(event, 'raw_content', ''):
                    event.raw_content = cleaned
        mentions = getattr(event, 'mentions', None)
        if isinstance(mentions, list):
            for mention in mentions:
                if isinstance(mention, dict) and not mention.get('member_openid'):
                    fallback = mention.get('id') or mention.get('user_openid')
                    if fallback:
                        mention['member_openid'] = fallback
    except Exception as error:  # 钩子绝不能影响正常消息分发
        ctx.log.debug(f'规范化 @ 提及失败: {error}')
    return event
