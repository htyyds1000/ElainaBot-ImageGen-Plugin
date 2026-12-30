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


async def _mutate(aliases, mutate, *, appid='', name=''):
    """在锁内修改账户。mutate(record) 返回 (是否生效, 流水内容|None)。"""
    aliases = [str(alias) for alias in aliases if str(alias or '').strip()]
    if not aliases:
        return False, 0, {}
    async with _lock:
        state = await _load(STATE_FILE, _blank_state)
        key, record = _ensure(state, aliases, appid=appid, name=name)
        ok, entry = mutate(record)
        if not ok:
            return False, record['balance'], dict(record)
        record['updated_at'] = _now()
        await _save(STATE_FILE, state)
        if entry:
            await _write_ledger({'ts': _now(), 'key': key, **entry})
        return True, record['balance'], dict(record)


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


async def grant(aliases, amount, *, by='', note='', appid='', name=''):
    """发放 token。"""
    amount = max(0, int(amount))

    def mutate(record):
        record['balance'] += amount
        record['granted'] += amount
        entry = {'type': 'grant', 'amount': amount, 'by': by, 'balance': record['balance']}
        if note:
            entry['note'] = note
        return True, entry

    return await _mutate(aliases, mutate, appid=appid, name=name)


async def deduct(aliases, amount, *, by='', note='', appid='', name=''):
    """扣减 token，余额不足时扣到 0。"""
    amount = max(0, int(amount))

    def mutate(record):
        actual = min(record['balance'], amount)
        record['balance'] -= actual
        entry = {'type': 'deduct', 'amount': -actual, 'by': by, 'balance': record['balance']}
        if note:
            entry['note'] = note
        return True, entry

    return await _mutate(aliases, mutate, appid=appid, name=name)


async def set_balance(aliases, amount, *, by='', note='', appid='', name=''):
    """把余额直接设为某个值。"""
    amount = max(0, int(amount))

    def mutate(record):
        delta = amount - record['balance']
        record['balance'] = amount
        if delta > 0:
            record['granted'] += delta
        entry = {'type': 'set', 'amount': delta, 'by': by, 'balance': amount}
        if note:
            entry['note'] = note
        return True, entry

    return await _mutate(aliases, mutate, appid=appid, name=name)


async def reserve(aliases, cost, *, appid='', name=''):
    """生图前预扣，余额不足返回 False。"""
    cost = max(0, int(cost))

    def mutate(record):
        if record['balance'] < cost:
            return False, None
        record['balance'] -= cost
        record['used'] += cost
        return True, {'type': 'consume', 'amount': -cost, 'by': '', 'balance': record['balance']}

    return await _mutate(aliases, mutate, appid=appid, name=name)


async def refund(aliases, cost, *, note='', appid='', name=''):
    """生图失败时退还预扣的 token。"""
    cost = max(0, int(cost))

    def mutate(record):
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
