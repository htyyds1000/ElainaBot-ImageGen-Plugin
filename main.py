"""AI 生图插件入口。

指令：画 描述词 —— 只有出图成功才扣 token 与接口余额，失败/超时不动账。
token 由管理员用「发放token @某人 100」发放，面板里也有管理页面。
"""

from . import commands, config, hooks  # noqa: F401  # hooks 导入即注册 before_event 钩子
from . import panel  # noqa: F401  # 导入即注册 Web 面板页面与接口

__plugin_meta__ = {
    'name': 'AI 生图',
    'description': '画 描述词 生成图片并返回链接，独立 token 计费与白名单',
    'version': '1.0.0',
    'license': 'MIT',
}

config.init()
