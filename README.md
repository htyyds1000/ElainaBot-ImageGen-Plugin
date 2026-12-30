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
- **上游接口余额**：`token_pool`（默认 5000）就是**生图接口那边还剩多少额度**——**只有出图成功才扣**
  `cost_per_image`，失败/超时/取消一律不动账（没有预扣，也就没有退还）；发放 token 不扣它，
  但发放后「所有用户余额之和」不能超过它；上游充值后把这个数字改掉就等于同步最新余额
  （`0` 表示不限制）。
- **余额不足会提醒**：剩余不足 `pool_alert_images`（默认 5）张时给管理员发一条提醒，同一余额只提醒一次。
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
token_pool: 5000        # 上游生图接口余额（每成功一张扣 cost_per_image）；改这个数字=同步上游最新余额；0 不限制
pool_alert_images: 5    # 接口余额不足这么多张时提醒管理员（只提醒一次），0 不提醒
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

### 上游接口余额（token 池）

`token_pool` 记录的就是生图接口那边还剩多少额度，单位是 token（和 `cost_per_image` 一致）：

| 动作 | 接口余额 | 用户 token |
| --- | --- | --- |
| 发放 100 给 A | 不变（不花钱） | A +100 |
| A 生图**成功** 1 张 | **-20** | A -20 |
| 生图失败 / 超时 / 取消 | **不变** | **不变**（不扣也没有退还记录） |
| 管理员 `扣除token` | 不变 | 用户 -N |
| 上游充值后改 `token_pool: 1000` | 直接变成 1000 | 不变 |
| `token_pool: 0` | 不限制 | — |

永远成立的约束：**所有用户余额之和 ≤ 接口余额**（`begin_draw` / `grant` 都在同一把锁里校验）。
因为改成「成功才扣」，生图期间的占用记在内存里（`_pending`），只挡并发超支、不落盘，
插件重启后清零，账目文件里永远只有真正成功的那一笔 `consume`。
发放会破坏这个约束时会被拒绝：

```text
❌ 发放失败：用户余额合计 200 + 本次 100 会超过生图接口余额 250（超出 50）。
已经发出去的 token 还没花掉，接口余额不够再发这么多；
上游充值后把 data/config.yaml 里的 token_pool 改成最新余额即可。
```

接口余额不够出图时（用户 token 还有剩余也一样会被拦下）：

```text
🪫 生图接口额度不足，暂时无法出图，请联系管理员。
```

管理员自己触发时会额外看到「池子剩多少 / 本次需要多少 / 还差多少 / 设定值」。
剩余张数掉到 `pool_alert_images` 以下时，会主动私聊机器人主人与 `admin_ids`
（触发者本人是管理员时直接在当前会话提示），同一余额只提醒一次，改过 `token_pool` 后重新提醒。

## Web 面板

启用插件后，面板侧边栏多出两个页面，都走面板自身的登录认证，不需要额外配置：

- **生图 token**：所有账户余额、按昵称或 key 筛选、发放 / 扣除 / 设置余额、查看某个账户的流水；
  顶部卡片显示「生图接口余额」「约还能出图 N 张」「用户余额合计」「累计已发放」。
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
- **只在成功时扣费**：`begin_draw()` 只检查余额并在内存里登记「生成中占用」，
  `commit_draw()` 在出图成功后于同一把 `asyncio.Lock` 内一次扣掉「用户 token + 接口余额」并写流水，
  `cancel_draw()` 失败时只释放内存占用、账目一点不动。这样没有预扣也没有退还，
  并发时靠内存占用挡住超支（余额只够 1 张时同时发两条只会成功 1 条）。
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
后台生图记录落盘、生图成功才扣接口余额 / 失败不动账且无退还流水 / 并发只够 1 张时只成功 1 次 /
余额耗尽拒绝出图且不调接口 /
发放不得超过接口余额 / 改配置即同步余额 / `token_pool=0` 不限制 /
余额不足提醒管理员且同一余额只提醒一次 / 充值后能重新提醒、
`<@!xxx>` 清洗、mentions 补齐、纯文本降级…）。

```bash
cd /path/to/ElainaBot_v2      # 机器人根目录
python plugins/image_gen/tests/check_image_gen.py
# → image_gen 验收通过
```

## 许可

MIT，见 [LICENSE](LICENSE)。
