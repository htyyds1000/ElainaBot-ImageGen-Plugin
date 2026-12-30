# ElainaBot v2 生图插件（image_gen）

给 [ElainaBot v2](https://github.com/ElainaCore/ElainaBot_v2) 用的 AI 生图插件：`画 描述词` 生成图片并返回链接，
自带 **token 计费**、**群 / 用户白名单**、**管理员发放**，还有一个 Web 面板管理页。

```text
画 一只戴着围巾的橘猫，水彩风格
→ 🎨 正在出图…（后端 gpt2，15 字提示词）预计花费时间45秒。
→ ✅ 生图完成，消耗 20 token，剩余 80 token
  ![img #1024px #1024px](https://.../xxx.png)
```

## 特性

- **指令简单**：`画` + 描述词。先回一条「正在出图」进度，再按 Markdown 图片发结果
  （`![img #1024px #1024px](链接)`，尺寸取自 `size`）。
- **发图失败自动兜底**：纯文本模式、图片转存校验不通过或发送报错时，自动退回图片链接文本。
- **后台看所有图**：Web 面板「生图记录」页列出全部生成过的图片（提示词 / 用户 / 时间 / 尺寸 / 花费）。
- **4 分钟超时**：接口默认 240 秒超时（`timeout` 可调，上限 240），超时自动退还 token。
- **独立 token 系统**：每张图固定 20 token（`cost_per_image` 可调）。生图前预扣，
  接口报错 / 超时 / 没返回链接都会**自动退还**，每笔进出都写流水。
- **token 池余额控制**：`token_pool`（默认 5000）就是**池子里还剩多少可发放额度**——发一次扣一次，
  用户消费、管理员扣除、生图失败退还都**不会**让池子回血；不够就拒绝发放并告知还差多少。
  把配置里的数字改掉就等于直接重设池子余额（`0` 表示不限制）。
- **只有管理员能发放**：机器人配置里的 `owner_ids` 自动是管理员，还可在插件配置追加 `admin_ids`。
- **两层白名单**：群白名单、用户白名单，留空表示不限制。
- **双入口**：聊天指令 + Web 面板「生图 token」页（列表、发放 / 扣除 / 设置、流水）。
- **跟随机器人消息样式**：默认 Markdown 下发可点击蓝字指令、群聊 @ 触发者、常用指令带快捷按钮；
  `message.use_markdown: false` 时自动降级成纯文本 `@昵称` + 图片链接。
- **OpenAI 兼容接口**：`/v1/images/generations`，填 `api_base` / `api_key` / `model` 即可换服务商。
  请求里不带 `response_format`，**接口返回什么就按什么解析**：`url` 直接用，`b64_json` 解码后走图床
  或 QQ 素材转成链接；`data` / `result` / `images` / `output` 数组或对象、再嵌一层都认得。

## 安装

本仓库**整个目录就是插件目录**，克隆到机器人根目录的 `plugins/` 下即可（目录名就是插件名）：

```bash
cd 你的ElainaBot_v2/plugins
git clone https://github.com/htyyds1000/ElainaBot-ImageGen-Plugin.git image_gen
```

不想用 git 就新建 `plugins/image_gen/`，把本仓库文件（除 `.git`）拷进去。结构：

```text
ElainaBot_v2/
└── plugins/
    └── image_gen/            # 本仓库
        ├── main.py           # 唯一入口
        ├── commands.py       # 指令处理器
        ├── reply.py          # 统一回复样式（Markdown / @ / 按钮）
        ├── hooks.py          # before_event：清洗 <@!xxx>、补齐 mentions
        ├── config.py api.py tokens.py gallery.py perms.py panel.py
        ├── config.options.yaml
        ├── assets/panel.html assets/gallery.html
        └── tests/check_image_gen.py
```

然后在 Web 面板「插件」里刷新并启用 `image_gen`，应看到 **8 个处理器**。
首次加载会自动生成 `data/config.yaml`，填入接口密钥：

```yaml
api_base: https://api.xyjun.fun/v1/images/generations
api_key: sk-你的密钥
model: gpt-image-2
size: 1024x1024
timeout: 240            # 4 分钟超时
cost_per_image: 20      # 每张图消耗的 token
token_pool: 5000        # token 池余额（还能发放的总量）；改这个数字就等于重设池子余额；0 表示不限制
require_space: true     # 只接受「画 描述词」，false 时「画描述词」也生效
group_whitelist: []     # 群白名单，留空不限制
user_whitelist: []      # 用户白名单，留空不限制
admin_ids: []           # 额外管理员（OpenID / UnionID），机器人主人始终可用
max_concurrent: 3       # 同时生图数上限
user_cooldown: 10       # 同一用户两次生图间隔秒数，0 关闭
deny_notice: true       # 白名单拦截时是否回一句提示
max_prompt_length: 1000
backend_name: gpt2      # 「正在出图」提示里显示的后端名，留空则用 model
estimate_seconds: 45    # 「正在出图」提示里显示的预计耗时（秒），仅用于提示
```

> `data/` 里有密钥、token 余额、流水和生图记录，已被 `.gitignore` 排除，不要提交。
> `size`、`require_space` 在面板配置页是下拉框（`config.options.yaml`）。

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

发放受 **token 池**限制，不够时会这样回：

```text
❌ 发放失败：token 池只剩 50，本次需要 100（还差 50）。
把 data/config.yaml 里的 token_pool 改大即可（改这个数字就等于直接重设池子余额）。
```

口径是**池子余额**：

- `token_pool: 5000` 表示现在还能发 5000；发 100 给 A → 池子剩 4900。
- A 花掉 20、管理员 `扣除token`、生图失败退还 —— 池子余额都**不变**（不回血）。
- 池子用完后想再发 1000，把配置改成 `token_pool: 1000` 就行，等于重新注了 1000 的额度。
- `token_pool: 0` 表示不限制。
- `扣除token`、`设置token`（调低）只改用户余额，不占池子；`设置token`（调高）和发放一样从池子里扣。

发放目标二选一：

- **群里 @ 对方**：`发放token @小明 100`（推荐）。QQ 会把 @ 替换成 OpenID，插件从 `mentions` 取目标。
- **直接写 ID**：`发放token <OpenID 或 UnionID> 100`。

## Web 面板

启用插件后，面板侧边栏多出两个页面，都走面板自身的登录认证，不需要额外配置：

- **生图 token**：所有账户余额、按昵称或 key 筛选、发放 / 扣除 / 设置余额、查看某个账户的流水；
  顶部卡片显示「token 池余额」「池子设定值」「累计已发放」「用户余额合计」，不够发时会被拒绝并提示。
- **生图记录**：所有生成成功的图片，卡片式列出图片、提示词、用户、时间、尺寸、花费，
  支持按提示词 / 用户搜索、加载更多、复制链接、新窗口打开。

插件注册的接口（都在 `/api/ext/image_gen/` 下，默认复用面板登录鉴权）：

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `GET` | `/api/ext/image_gen/tokens` | 账户列表与当前配置摘要 |
| `POST` | `/api/ext/image_gen/tokens` | 发放 / 扣除 / 设置余额 |
| `GET` | `/api/ext/image_gen/ledger?key=...` | 某个账户的流水 |
| `GET` | `/api/ext/image_gen/images?limit=&offset=&q=` | 生图记录（分页 + 搜索） |

## 排错

**`cannot import name 'config' from 'plugins.xxx.commands'`**

插件目录当时**不完整**（缺 `main.py` 时框架会退化成「逐个 .py 文件加载」，此时再缺 `config.py`
就是这条报错）。多半是 zip 解压/上传被截断，或者解压到一半就被面板加载了。

```bash
cd 你的ElainaBot_v2/plugins/<插件目录>
ls -1
```

应当看到这些文件：`main.py` `commands.py` `config.py` `api.py` `tokens.py` `perms.py`
`reply.py` `hooks.py` `panel.py` `config.options.yaml` `assets/panel.html` `__init__.py`。

补齐后到面板「插件」里关掉再打开（或重启框架）即可。推荐直接用 git 克隆，避免漏文件；
目录名也建议用 `image_gen` 而不是 zip 带来的 `ElainaBot-ImageGen-Plugin-main`
（面板里显示的名字就是目录名）：

```bash
cd 你的ElainaBot_v2/plugins
rm -rf ElainaBot-ImageGen-Plugin-main
git clone https://github.com/htyyds1000/ElainaBot-ImageGen-Plugin.git image_gen
```

加载成功后，面板「插件」里应显示 **8 个处理器**，另有 1 个 `before_event` 钩子、
1 个「生图 token」页面和 3 个 `/api/ext/image_gen/` 接口。

## 关于身份（重要）

QQ 平台的**群成员 OpenID 与单聊 OpenID 不通用**，所以账户按下面的别名归档：

1. 平台提供了 `union_openid` 时以它为主别名，群聊和私聊共享同一个账户；
2. 否则用 `appid:原始ID`，此时**群里的余额在私聊里看不到**，反之亦然。

因此推荐：**在群里 @ 对方发放，并在同一个群使用**；或让管理员用 UnionID 发放。
同一个用户在群里被 @ 过一次后，各场景的 ID 都会记到同一账户，之后两边都能命中。

## 实现说明

几个踩过的框架细节，代码里都处理了：

- **`<@!openid>` 残留**：框架 `sanitize_content` 剥 @ 的正则是 `<@!?[A-Za-z0-9]+>`，
  openid 里带 `-`/`_` 时会漏掉，残留的标记留在正文开头会让锚定的 `^画` 指令直接匹配失败
  （表现为「指令毫无反应」）。`hooks.py` 用 `before_event` 钩子统一清洗，顺便补齐
  `mentions` 里缺失的 `member_openid`。
- **超时不阻塞别人**：处理器最长等待 300 秒，而框架给每条事件开独立任务，所以 240 秒的生图
  不会卡住其他消息；另加 `max_concurrent` 并发上限和 `user_cooldown` 冷却兜底。
- **`画面很模糊` 不该出图**：`require_space: true` 时只认带空格的「画 描述词」，
  不带空格的句子静默跳过，避免误扣 token。
- **扣费原子性**：`tokens.py` 里所有读改写都在 `asyncio.Lock` 内完成，先预扣再调用接口，
  失败 / 超时 / 被取消都会退还并记流水。池子余额的扣减也在同一把锁内做，并发发放不会超额；
  预扣 / 退还 / 扣减这些与池子无关的操作不会碰池子状态。
- **面板归属**：注册页面用 `source_name=ctx.name`，插件目录改名也能正确归属。
- **Markdown 图片与兜底**：结果消息用 `msg_type=2` 发 `![img #1024px #1024px](链接)`，并带
  `force_verify_image_resource=True`，图片转存校验不通过就不发，转而回一条链接文本，
  保证用户总能拿到图。
- **返回结构自适应**：`api.py` 的 `_pick_image` 递归找第一张图，`url` / `image_url` /
  `b64_json` / `base64` 等常见字段名都认，取不到才报错，不写死某一家网关的返回格式。

## 离线验收

不需要 QQ 凭据：脚本用本地 aiohttp 服务器模拟生图接口，覆盖 20 多个场景
（余额不足、非管理员被拒、发放 / 扣除 / 设置 / 流水 / 排行、进度提示与 9 字提示词计数、
Markdown 图片 `![img #1024px #1024px](url)`、图片发送失败退回链接、纯文本模式回链接、
成功扣费、上游报错退款、超时退款、`画面很模糊` 不误触发、白名单、b64 无图床失败退款、
后台生图记录落盘、token 池余额扣减 / 不够则拒绝并提示还差多少 / 用户消费后不回血 /
扣除后不回血 / 改配置即重设余额后可再发 1000 / token_pool=0 不限制 / 设置余额调高也扣池子、
`<@!xxx>` 清洗、mentions 补齐、纯文本降级…）。

```bash
cd /path/to/ElainaBot_v2      # 机器人根目录
python plugins/image_gen/tests/check_image_gen.py
# → image_gen 验收通过
```

## 许可

MIT，见 [LICENSE](LICENSE)。
