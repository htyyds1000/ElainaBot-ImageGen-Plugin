"""token 账本：余额、发放、扣费、退款与流水。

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
    用户把 token 花掉、生图失败退还、管理员扣除都不会让它回血。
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
    pool=None 表示这次操作与池子无关（预扣、退还、扣减），保持现状不动。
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


def _pool_blocked(node, amount):
    """返回 None 表示可以发放，否则返回超限说明。"""
    if node.get('unlimited'):
        return None
    balance = int(node.get('balance') or 0)
    amount = max(0, int(amount))
    if amount <= balance:
        return None
    return {
        'reason': 'pool_exceeded',
        'limit': int(node.get('setting') or 0),
        'balance': balance,
        'amount': amount,
        'short': amount - balance,
    }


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

    mutate(record, node) 返回 (是否生效, 流水内容或失败原因)，node 是 token 池节点。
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
        ok, entry = mutate(record, node)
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
    """发放 token。总量超过 pool（>0 时生效）直接失败，返回的附加信息里带超限说明。"""
    amount = max(0, int(amount))

    def mutate(record, node):
        blocked = _pool_blocked(node, amount)
        if blocked:
            return False, blocked
        if not node.get('unlimited'):
            node['balance'] = int(node.get('balance') or 0) - amount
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

    def mutate(record, node):
        actual = min(record['balance'], amount)
        record['balance'] -= actual
        entry = {'type': 'deduct', 'amount': -actual, 'by': by, 'balance': record['balance']}
        if note:
            entry['note'] = note
        return True, entry

    return await _mutate(aliases, mutate, appid=appid, name=name)


async def set_balance(aliases, amount, *, by='', note='', appid='', name='', pool=0):
    """把余额直接设为某个值。调高时同样受 pool 限制。"""
    amount = max(0, int(amount))

    def mutate(record, node):
        delta = amount - record['balance']
        blocked = _pool_blocked(node, delta)
        if blocked:
            return False, blocked
        if delta > 0 and not node.get('unlimited'):
            node['balance'] = int(node.get('balance') or 0) - delta
        record['balance'] = amount
        if delta > 0:
            record['granted'] += delta
        entry = {'type': 'set', 'amount': delta, 'by': by, 'balance': amount}
        if note:
            entry['note'] = note
        return True, entry

    return await _mutate(aliases, mutate, appid=appid, name=name, pool=pool)


async def reserve(aliases, cost, *, appid='', name=''):
    """生图前预扣，余额不足返回 False。"""
    cost = max(0, int(cost))

    def mutate(record, node):
        if record['balance'] < cost:
            return False, None
        record['balance'] -= cost
        record['used'] += cost
        return True, {'type': 'consume', 'amount': -cost, 'by': '', 'balance': record['balance']}

    return await _mutate(aliases, mutate, appid=appid, name=name)


async def refund(aliases, cost, *, note='', appid='', name=''):
    """生图失败时退还预扣的 token。"""
    cost = max(0, int(cost))

    def mutate(record, node):
        record['balance'] += cost
        record['used'] = max(0, record['used'] - cost)
        entry = {'type': 'refund', 'amount': cost, 'by': '', 'balance': record['balance']}
        if note:
            entry['note'] = note
        return True, entry

    return await _mutate(aliases, mutate, appid=appid, name=name)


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


async def pool_status(pool=0):
    """token 池状态。

    balance 是池子还剩多少可发放额度（发放只减不增）；
    granted_total 是所有账户历史累计发放量，balance_total 是用户手上未消费的余额合计，
    两者都只用于面板展示。
    """
    async with _lock:
        state = await _load(STATE_FILE, _blank_state)
        node = _pool_node(state, pool)
        users = _accounts(state)
        granted_total = _sum_granted(users)
        balance_total = _sum_balances(users)
    return {
        'unlimited': bool(node.get('unlimited')),
        'limit': int(node.get('setting') or 0),
        'balance': int(node.get('balance') or 0),
        'granted_total': granted_total,
        'balance_total': balance_total,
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
