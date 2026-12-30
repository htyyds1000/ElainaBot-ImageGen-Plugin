# AI 生图插件（image_gen）

`画 描述词` → 调生图接口 → 回复图片链接。自带 token 计费、群/用户白名单、管理员发放与 Web 管理页。

目录结构：

```text
plugins/image_gen/
├── main.py              # 入口：注册指令与面板，__plugin_meta__
├── commands.py          # 画 / 我的token / 发放token 等指令
├── config.py            # 配置默认值与读取（data/config.yaml）
├── api.py               # 生图接口调用，240 秒超时
├── tokens.py            # token 账本：余额、发放、扣费、退款、流水
├── perms.py             # 白名单与管理员判定
├── panel.py             # Web 面板页面与接口
├── config.options.yaml  # 面板下拉选项
├── assets/panel.html    # token 管理页
└── data/
    ├── config.yaml      # 接口地址、密钥、白名单等（含密钥，勿公开）
    ├── tokens.json      # 各账户余额（运行后生成）
    └── ledger.json      # 流水（运行后生成）
```

## 指令

| 指令 | 权限 | 说明 |
| --- | --- | --- |
| `画 一只猫` | 白名单内 + 有 token | 生图，回复图片链接与剩余 token |
| `画` | 所有人 | 用法提示，不扣费 |
| `画帮助` / `生图帮助` | 所有人 | 用法、单价、自己的余额与白名单状态 |
| `我的token`（也可发 `token`） | 所有人 | 余额与累计消耗 |
| `发放token @某人 100` | 管理员 | 发放 token |
| `扣除token @某人 50` | 管理员 | 扣减，余额不足扣到 0 |
| `设置token @某人 100` | 管理员 | 直接把余额设为 100 |
| `token流水 @某人` | 管理员 | 最近 10 条流水 |
| `token排行` | 管理员 | 余额前 10 |

目标用户写法二选一：

- 群里 @ 对方：`发放token @小明 100`（推荐，@ 会被平台替换成 OpenID）。
- 直接写 ID：`发放token <OpenID 或 UnionID> 100`。

## 管理员

- `config/bot.yaml` 里该机器人的 `owner_ids` 自动是管理员。
- 另可在 `data/config.yaml` 的 `admin_ids` 追加 OpenID / UnionID。

## 白名单

- `group_whitelist`：只约束群聊，名单为空表示不限群。
- `user_whitelist`：约束所有场景的用户，名单为空表示不限人。
- 任一名单非空且未命中即拒绝；`deny_notice: false` 时静默拒绝。

## token 计费

- 每张图消耗 `cost_per_image`（默认 20）。
- 生图前预扣，接口报错、超时、没有返回链接都会**自动退还**，并在流水里记 `refund`。
- 同一用户两次生图间隔 `user_cooldown` 秒，`0` 关闭。
- 生图并发上限 `max_concurrent`。

## 身份说明（重要）

QQ 平台的群成员 OpenID 与单聊 OpenID 不通用。账户按下列别名归档：

1. 平台提供了 `union_openid` 时，用它作为主别名，群聊和私聊共享同一账户；
2. 否则用 `appid:原始ID`，此时**群里的余额在私聊里看不到**，反之亦然。

因此推荐：**在群里 @ 对方发放，并在同一个群使用**；或者让管理员用 UnionID 发放。同一个用户在群里 @ 过之后，别名会被记到同一账户，后续两个场景都能命中。

## 配置项

`data/config.yaml` 各字段在文件里都有注释，面板里打开「生图 token」页可直接管理 token 余额。
`size`、`response_format`、`require_space`、`reply_with_image` 在面板配置页是下拉框。

## 常见问题

- **没有任何回复**：检查插件是否在面板启用；群里发指令需要 @ 机器人；`require_space: true` 时必须是「画 描述词」（带空格）。
- **生图失败：接口返回错误**：多半是接口余额或密钥问题，回复里会带上游的错误原因，token 已退还。
- **b64_json 模式失败**：该模式需要图床模块把 base64 转成链接，未启用图床时会提示失败并退还 token。
- **数据文件损坏**：`tokens.json` / `ledger.json` 不是合法 JSON 时会被当作空数据继续运行，日志里有 warning，删掉文件即可重建。

## 发布注意

`data/config.yaml` 里含接口密钥，发布或分享插件时请删除 `data/` 目录。
