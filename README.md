# ElainaBot v2 生图插件（image_gen）

给 [ElainaBot v2](https://github.com/ElainaCore/ElainaBot_v2) 用的 AI 生图插件：`画 描述词` 生成图片并返回链接，
自带 **token 计费**、**群 / 用户白名单**、**管理员发放**，还有一个 Web 面板管理页。

```text
画 一只戴着围巾的橘猫，水彩风格
→ ✅ 生图完成
  🖼 https://.../xxx.png
  💰 消耗 20 token，剩余 80 token
```

## 特性

- **指令简单**：`画` + 描述词，直接返回图片链接。
- **4 分钟超时**：接口默认 240 秒超时（`timeout` 可调，上限 240），超时自动退还 token。
- **独立 token 系统**：每张图固定 20 token（`cost_per_image` 可调）。生图前预扣，
  接口报错 / 超时 / 没返回链接都会**自动退还**，每笔进出都写流水。
- **只有管理员能发放**：机器人配置里的 `owner_ids` 自动是管理员，还可在插件配置追加 `admin_ids`。
- **两层白名单**：群白名单、用户白名单，留空表示不限制。
- **双入口**：聊天指令 + Web 面板「生图 token」页（列表、发放 / 扣除 / 设置、流水）。
- **OpenAI 兼容接口**：`/v1/images/generations`，填 `api_base` / `api_key` / `model` 即可换服务商；
  返回 `url` 直接回链接，返回 `b64_json` 时自动走图床模块转成链接。

## 安装

1. 把本仓库的 `plugins/image_gen` 拷到 ElainaBot v2 根目录的 `plugins/` 下（本仓库已按机器人根目录结构摆放）。
2. 在 Web 面板「插件」里刷新并启用 `image_gen`，应看到 **8 个处理器**。
3. 首次加载会自动生成 `plugins/image_gen/data/config.yaml`，填入你的接口密钥：

```yaml
api_base: https://api.xyjun.fun/v1/images/generations
api_key: sk-你的密钥
model: gpt-image-2
size: 1024x1024
response_format: url
timeout: 240            # 4 分钟超时
cost_per_image: 20      # 每张图消耗的 token
require_space: true     # 只接受「画 描述词」，false 时「画描述词」也生效
group_whitelist: []     # 群白名单，留空不限制
user_whitelist: []      # 用户白名单，留空不限制
admin_ids: []           # 额外管理员（OpenID / UnionID），机器人主人始终可用
max_concurrent: 3       # 同时生图数上限
user_cooldown: 10       # 同一用户两次生图间隔秒数，0 关闭
deny_notice: true       # 白名单拦截时是否回一句提示
reply_with_image: false # true 时除链接外再把图片发出来
max_prompt_length: 1000
```

> `plugins/image_gen/data/` 里有密钥和用户 token 数据，已被 `.gitignore` 排除，不要提交。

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

发放目标二选一：

- **群里 @ 对方**：`发放token @小明 100`（推荐）。QQ 会把 @ 替换成 OpenID，插件从 `mentions` 取目标。
- **直接写 ID**：`发放token <OpenID 或 UnionID> 100`。

## Web 面板

启用插件后，面板侧边栏多出「生图 token」页：可以看所有账户余额、按昵称或 key 筛选、
发放 / 扣除 / 设置余额、查看某个账户的流水。页面走面板自身的登录认证，不需要额外配置。

插件注册的接口：

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `GET` | `/api/ext/image_gen/tokens` | 账户列表与当前配置摘要 |
| `POST` | `/api/ext/image_gen/tokens` | 发放 / 扣除 / 设置余额 |
| `GET` | `/api/ext/image_gen/ledger?key=...` | 某个账户的流水 |

## 关于身份（重要）

QQ 平台的**群成员 OpenID 与单聊 OpenID 不通用**，所以账户按下面的别名归档：

1. 平台提供了 `union_openid` 时以它为主别名，群聊和私聊共享同一个账户；
2. 否则用 `appid:原始ID`，此时**群里的余额在私聊里看不到**，反之亦然。

因此推荐：**在群里 @ 对方发放，并在同一个群使用**；或让管理员用 UnionID 发放。
同一个用户在群里被 @ 过一次后，各场景的 ID 都会记到同一账户，之后两边都能命中。

## 离线验收

不需要 QQ 凭据：脚本用本地 aiohttp 服务器模拟生图接口，覆盖成功、报错、超时、白名单、
token 发放与扣费等 16 个场景。

```bash
cd /path/to/ElainaBot_v2      # 机器人根目录
python check_image_gen.py
# → image_gen 验收通过
```

## 目录结构

```text
plugins/image_gen/
├── main.py              # 入口：注册指令与面板，__plugin_meta__
├── commands.py          # 画 / 我的token / 发放token 等指令
├── config.py            # 配置默认值与读取
├── api.py               # 生图接口调用，240 秒超时
├── tokens.py            # token 账本：余额、发放、扣费、退款、流水
├── perms.py             # 白名单与管理员判定
├── panel.py             # Web 面板页面与接口
├── config.options.yaml  # 面板下拉选项
├── assets/panel.html    # token 管理页
├── README.md            # 插件内部说明与排错
└── data/                # 运行时生成（config.yaml / tokens.json / ledger.json），不入库
```

## 许可

MIT
