"""token 账本：余额、发放、扣费、退款与流水。

token_pool 是「上游生图接口还剩多少额度」（以 token 计，和 cost_per_image 同单位）：
  - 只有出图成功才扣 cost_per_image；
  - 生成失败 / 超时 / 取消一律不动账，没有预扣也没有退还；
  - 并发请求用内存里的「生成中占用」挡超支（不落盘，重启清零）；
  - 发放 token 只是内部记账不花钱，但发放后「所有用户余额之和」不能超过接口余额；
  - 把配置里的数字改掉 = 手动同步上游最新余额。

数据文件在 data/ 下：
  tokens.json  各账户余额
  ledger.json  最近 500 条发放/消费流水

账户用「别名」定位：同一个用户在不同场景下的 OpenID（群成员 OpenID、单聊 OpenID、
UnionID）都会记到同一账户的 aliases 里，只要命中任意一个别名即可操作该账户。
"""

import asyncio
import json
import time

from core.plugin.context import ctx

STATE_FILE = 'tokens.json'
LEDGER_FILE = 'ledger.json'
MAX_LEDGER = 500

_lock = asyncio.Lock()


def _now():
    return int(time.time())


def _blank_state():
    return {'users': {}}


def _blank_ledger():
    return {'records': []}


async def _load(filename, factory):
    try:
        raw = await ctx.read_data_async(filename)
    except Exception as error:  # 文件被占用或权限问题
        ctx.log.warning(f'读取 {filename} 失败: {error}')
        raw = None
    if not raw:
        return factory()
    try:
        data = json.loads(raw)
    except ValueError:
        ctx.log.warning(f'{filename} 不是合法 JSON，已按空数据继续')
        return factory()
    return data if isinstance(data, dict) else factory()


async def _save(filename, data):
    await ctx.save_data_async(filename, json.dumps(data, ensure_ascii=False, indent=2))


def _accounts(state):
    users = state.get('users')
    if not isinstance(users, dict):
        users = {}
        state['users'] = users
    return users


def _normalize(record):
    """补齐字段并保证数值类型合法。"""
    for field in ('balance', 'granted', 'used', 'updated_at'):
        try:
            record[field] = int(record.get(field) or 0)
        except (TypeError, ValueError):
            record[field] = 0
    for field in ('appid', 'name'):
        record[field] = str(record.get(field) or '')
    aliases = record.get('aliases')
    if not isinstance(aliases, list):
        aliases = []
    record['aliases'] = [str(alias) for alias in aliases if str(alias or '').strip()]
    return record


def _index(users):
    """别名 → 账户 key 的映射，先出现的优先。"""
    index = {}
    for key, record in users.items():
        if not isinstance(record, dict):
            continue
        index.setdefault(str(key), key)
        for alias in record.get('aliases') or []:
            index.setdefault(str(alias), key)
    return index


def _resolve(state, aliases):
    """按别名找到已有账户 key；找不到时返回首个别名（新账户用）。"""
    users = _accounts(state)
    index = _index(users)
    for alias in aliases:
        found = index.get(str(alias))
        if found is not None:
            return found
    return str(aliases[0])


def _ensure(state, aliases, appid='', name=''):
    users = _accounts(state)
    key = _resolve(state, aliases)
    record = users.get(key)
    if not isinstance(record, dict):
        record = {}
    _normalize(record)
    users[key] = record
    merged = list(record['aliases'])
    for alias in [key, *aliases]:
        alias = str(alias or '')
        if alias and alias not in merged:
            merged.append(alias)
    record['aliases'] = merged
    if appid:
        record['appid'] = str(appid)
    if name:
        record['name'] = str(name)
    return key, record


def _sum_granted(users):
    """所有账户累计发放量之和。

    token 池按这个口径走：发出去多少就永久占用多少，
    这里只做展示：池子看的是接口余额，发放不扣它。
    """
    total = 0
    for record in users.values():
        if isinstance(record, dict):
            try:
                total += int(record.get('granted') or 0)
            except (TypeError, ValueError):
                continue
    return total


def _sum_balances(users):
    """所有账户当前余额之和（只在面板展示用，不参与池子上限判断）。"""
    total = 0
    for record in users.values():
        if isinstance(record, dict):
            try:
                total += int(record.get('balance') or 0)
            except (TypeError, ValueError):
                continue
    return total


def _pool_node(state, pool=None):
    """同步 token 池余额，返回池子节点。

    token_pool 就是「池子余额」：
      - 配置值变了（含首次启用）→ 直接把它当成新的池子余额，改配置等于重设余额；
      - 没变 → 沿用已扣减过的余额，发放只减不增（用户消费/扣除都不回血）；
      - 配置 <= 0 → 不限制。
    pool=None 表示这次操作与池子无关（扣减等），保持现状不动。
    """
    node = state.get('pool')
    if not isinstance(node, dict):
        node = {}
    state['pool'] = node
    if pool is None:
        node.setdefault('setting', 0)
        node.setdefault('balance', 0)
        node.setdefault('unlimited', True)
        return node
    pool = max(0, int(pool or 0))
    if pool <= 0:
        node['setting'] = 0
        node['balance'] = 0
        node['unlimited'] = True
        return node
    balance = node.get('balance')
    if node.get('setting') != pool or not isinstance(balance, int):
        balance = pool
    node['setting'] = pool
    node['balance'] = max(0, int(balance))
    node['unlimited'] = False
    return node


def _pool_exhausted(node, cost):
    """生图前检查接口余额够不够扣这次的成本。"""
    if node.get('unlimited'):
        return None
    balance = int(node.get('balance') or 0)
    cost = max(0, int(cost))
    if balance >= cost:
        return None
    return {
        'reason': 'pool_exhausted',
        'limit': int(node.get('setting') or 0),
        'balance': balance,
        'amount': cost,
        'short': cost - balance,
    }


def _pool_room(node, allocated, amount):
    """发放前检查：已发出去的余额总量 + 本次，不能超过接口余额。"""
    if node.get('unlimited'):
        return None
    balance = int(node.get('balance') or 0)
    amount = max(0, int(amount))
    if allocated + amount <= balance:
        return None
    return {
        'reason': 'pool_exceeded',
        'limit': int(node.get('setting') or 0),
        'balance': balance,
        'allocated': allocated,
        'amount': amount,
        'short': allocated + amount - balance,
    }


# 生成中的占用（内存，不落盘）：账户 key → token 数；全局接口余额占用
_pending: dict = {}
_pool_pending = 0


def _release(key, cost, pending_key=''):
    """释放生成中占用。key / pending_key 只要有一个对得上就减。"""
    global _pool_pending
    for target in {str(key or ''), str(pending_key or '')}:
        if not target:
            continue
        held = _pending.get(target)
        if held:
            left = held - cost
            if left > 0:
                _pending[target] = left
            else:
                _pending.pop(target, None)
            _pool_pending = max(0, _pool_pending - cost)
            return


def _reserve_pool(cost):
    global _pool_pending
    _pool_pending += max(0, int(cost))


async def _write_ledger(entry):
    ledger = await _load(LEDGER_FILE, _blank_ledger)
    records = ledger.get('records')
    if not isinstance(records, list):
        records = []
        ledger['records'] = records
    records.append(entry)
    if len(records) > MAX_LEDGER:
        del records[:-MAX_LEDGER]
    await _save(LEDGER_FILE, ledger)


async def _mutate(aliases, mutate, *, appid='', name='', pool=None):
    """在锁内修改账户。

    mutate(record, node, allocated) 返回 (是否生效, 流水内容或失败原因)：
    node 是池子节点，allocated 是操作前所有用户余额之和。
    返回 (是否生效, 当前余额, 账户快照, 附加信息)。
    """
    aliases = [str(alias) for alias in aliases if str(alias or '').strip()]
    if not aliases:
        return False, 0, {}, {}
    async with _lock:
        state = await _load(STATE_FILE, _blank_state)
        users = _accounts(state)
        key, record = _ensure(state, aliases, appid=appid, name=name)
        node = _pool_node(state, pool)
        allocated = _sum_balances(users)
        ok, entry = mutate(record, node, allocated)
        if not ok:
            return False, record['balance'], dict(record), (entry if isinstance(entry, dict) else {})
        record['updated_at'] = _now()
        await _save(STATE_FILE, state)
        if entry:
            await _write_ledger({'ts': _now(), 'key': key, **entry})
        info = {
            'pool_unlimited': bool(node.get('unlimited')),
            'pool_limit': int(node.get('setting') or 0),
            'pool_balance': int(node.get('balance') or 0),
        }
        return True, record['balance'], dict(record), info


async def balance(aliases):
    """只读查询，不会创建空账户。"""
    aliases = [str(alias) for alias in aliases if str(alias or '').strip()]
    if not aliases:
        return {'key': '', 'balance': 0, 'granted': 0, 'used': 0, 'name': ''}
    async with _lock:
        state = await _load(STATE_FILE, _blank_state)
        users = _accounts(state)
        key = _resolve(state, aliases)
        record = users.get(key)
        if not isinstance(record, dict):
            return {'key': key, 'balance': 0, 'granted': 0, 'used': 0, 'name': ''}
        record = _normalize(record)
        return {
            'key': key,
            'balance': record['balance'],
            'granted': record['granted'],
            'used': record['used'],
            'name': record['name'],
        }


async def grant(aliases, amount, *, by='', note='', appid='', name='', pool=0):
    """发放 token。

    发放不消耗接口余额，但发放后「所有用户余额之和」不能超过接口余额，
    否则发出去的 token 根本花不掉，所以这里只做检查。超过时返回超限说明。
    """
    amount = max(0, int(amount))

    def mutate(record, node, allocated):
        blocked = _pool_room(node, allocated, amount)
        if blocked:
            return False, blocked
        record['balance'] += amount
        record['granted'] += amount
        entry = {'type': 'grant', 'amount': amount, 'by': by, 'balance': record['balance']}
        if note:
            entry['note'] = note
        return True, entry

    return await _mutate(aliases, mutate, appid=appid, name=name, pool=pool)


async def deduct(aliases, amount, *, by='', note='', appid='', name=''):
    """扣减 token，余额不足时扣到 0。"""
    amount = max(0, int(amount))

    def mutate(record, node, allocated):
        actual = min(record['balance'], amount)
        record['balance'] -= actual
        entry = {'type': 'deduct', 'amount': -actual, 'by': by, 'balance': record['balance']}
        if note:
            entry['note'] = note
        return True, entry

    return await _mutate(aliases, mutate, appid=appid, name=name)


async def set_balance(aliases, amount, *, by='', note='', appid='', name='', pool=0):
    """把余额直接设为某个值。调高时同样要满足「余额总和 ≤ 接口余额」。"""
    amount = max(0, int(amount))

    def mutate(record, node, allocated):
        delta = amount - record['balance']
        blocked = _pool_room(node, allocated, delta)
        if blocked:
            return False, blocked
        record['balance'] = amount
        if delta > 0:
            record['granted'] += delta
        entry = {'type': 'set', 'amount': delta, 'by': by, 'balance': amount}
        if note:
            entry['note'] = note
        return True, entry

    return await _mutate(aliases, mutate, appid=appid, name=name, pool=pool)


async def begin_draw(aliases, cost, *, appid='', name='', pool=0):
    """生图前只做检查并登记「生成中占用」，不扣任何账。

    返回 (是否允许, 附加信息)。失败原因看 info['reason']：
      balance_insufficient —— 用户 token 不够
      pool_exhausted       —— 上游接口额度不够
    成功时 info 里带 pending_key，供 commit_draw / cancel_draw 使用。
    """
    cost = max(0, int(cost))
    aliases = [str(alias) for alias in aliases if str(alias or '').strip()]
    if not aliases:
        return False, {'reason': 'balance_insufficient', 'balance': 0, 'amount': cost}
    async with _lock:
        state = await _load(STATE_FILE, _blank_state)
        node = _pool_node(state, pool)
        users = _accounts(state)
        key, record = _ensure(state, aliases, appid=appid, name=name)
        balance = int(record['balance'] or 0)
        pending_user = _pending.get(key, 0)
        if balance - pending_user < cost:
            return False, {
                'reason': 'balance_insufficient',
                'balance': balance,
                'pending': pending_user,
                'amount': cost,
            }
        blocked = _pool_exhausted(node, cost + _pool_pending)
        if blocked:
            blocked['pending'] = _pool_pending
            blocked['short'] = max(0, cost - max(0, int(node.get('balance') or 0) - _pool_pending))
            return False, blocked
        _pending[key] = pending_user + cost
        _reserve_pool(cost)
        return True, {
            'pending_key': key,
            'balance': balance,
            'cost': cost,
            'pool_unlimited': bool(node.get('unlimited')),
            'pool_limit': int(node.get('setting') or 0),
            'pool_balance': int(node.get('balance') or 0),
        }


async def commit_draw(aliases, cost, *, appid='', name='', pool=0, pending_key=''):
    """出图成功后真正扣账：用户 token 和接口余额各扣一次，并写 consume 流水。"""
    cost = max(0, int(cost))
    async with _lock:
        state = await _load(STATE_FILE, _blank_state)
        node = _pool_node(state, pool)
        users = _accounts(state)
        key, record = _ensure(state, aliases, appid=appid, name=name)
        _release(key, cost, pending_key)
        actual = min(int(record['balance'] or 0), cost)
        record['balance'] = int(record['balance'] or 0) - actual
        record['used'] = int(record['used'] or 0) + actual
        if not node.get('unlimited'):
            node['balance'] = max(0, int(node.get('balance') or 0) - cost)
        record['updated_at'] = _now()
        await _save(STATE_FILE, state)
        entry = {'ts': _now(), 'key': key, 'type': 'consume', 'amount': -actual, 'by': '', 'balance': record['balance']}
        if actual != cost:
            entry['note'] = f'余额不足，实扣 {actual}'
        await _write_ledger(entry)
        return True, record['balance'], dict(record), {
            'pending_key': key,
            'deducted': actual,
            'pool_unlimited': bool(node.get('unlimited')),
            'pool_limit': int(node.get('setting') or 0),
            'pool_balance': int(node.get('balance') or 0),
        }


async def cancel_draw(cost, *, pending_key=''):
    """生成失败 / 超时 / 取消：只释放「生成中占用」，账目一点都不动。"""
    cost = max(0, int(cost))
    async with _lock:
        _release(pending_key, cost, pending_key)
    return True


async def history(aliases, limit=10):
    """最近的流水，按时间倒序。"""
    aliases = [str(alias) for alias in aliases if str(alias or '').strip()]
    if not aliases:
        return []
    async with _lock:
        state = await _load(STATE_FILE, _blank_state)
        key = _resolve(state, aliases)
        ledger = await _load(LEDGER_FILE, _blank_ledger)
    records = ledger.get('records')
    if not isinstance(records, list):
        return []
    mine = [entry for entry in records if isinstance(entry, dict) and str(entry.get('key')) == str(key)]
    mine.reverse()
    return mine[: max(1, int(limit))]


async def pool_status(pool=0, cost=0):
    """接口余额状态。

    balance 是上游还能生成的额度（每成功一张扣 cost_per_image）；
    balance_total 是用户手上还没花掉的余额合计（发放时受它约束）；
    granted_total 是历史累计发放量，仅供展示。
    """
    async with _lock:
        state = await _load(STATE_FILE, _blank_state)
        node = _pool_node(state, pool)
        users = _accounts(state)
        granted_total = _sum_granted(users)
        balance_total = _sum_balances(users)
    balance = int(node.get('balance') or 0)
    cost = max(0, int(cost or 0))
    return {
        'unlimited': bool(node.get('unlimited')),
        'limit': int(node.get('setting') or 0),
        'balance': balance,
        'images_left': (balance // cost) if (cost and not node.get('unlimited')) else 0,
        'granted_total': granted_total,
        'balance_total': balance_total,
    }


async def take_pool_alert(pool=0, cost=0, threshold_images=5):
    """接口余额快用完时返回一次告警信息（同一余额只提醒一次）。

    返回 None 表示不用提醒；否则返回 pool_status 的结果，
    由调用方决定怎么通知管理员。配置里的 token_pool 改过（余额被重设）后会重新提醒。
    """
    threshold_images = max(0, int(threshold_images or 0))
    cost = max(0, int(cost or 0))
    if not threshold_images or not cost:
        return None
    async with _lock:
        state = await _load(STATE_FILE, _blank_state)
        before = dict(state.get('pool') or {}) if isinstance(state.get('pool'), dict) else {}
        node = _pool_node(state, pool)
        if node.get('unlimited'):
            return None
        balance = int(node.get('balance') or 0)
        images_left = balance // cost
        if images_left > threshold_images:
            if node.get('alerted'):
                node['alerted'] = False
                await _save(STATE_FILE, state)
            return None
        if node.get('alerted') and before.get('setting') == node.get('setting') and before.get('alerted'):
            return None
        node['alerted'] = True
        await _save(STATE_FILE, state)
        users = _accounts(state)
        return {
            'unlimited': False,
            'limit': int(node.get('setting') or 0),
            'balance': balance,
            'images_left': images_left,
            'threshold_images': threshold_images,
            'cost': cost,
            'balance_total': _sum_balances(users),
        }


async def list_accounts(limit=200):
    """给面板用的账户列表，按余额倒序。"""
    async with _lock:
        state = await _load(STATE_FILE, _blank_state)
        users = _accounts(state)
        accounts = []
        for key, record in users.items():
            if not isinstance(record, dict):
                continue
            record = _normalize(record)
            accounts.append(
                {
                    'key': str(key),
                    'balance': record['balance'],
                    'granted': record['granted'],
                    'used': record['used'],
                    'name': record['name'],
                    'appid': record['appid'],
                    'aliases': list(record['aliases']),
                    'updated_at': record['updated_at'],
                }
            )
    accounts.sort(key=lambda item: (-item['balance'], -item['updated_at']))
    return accounts[: max(1, int(limit))]
