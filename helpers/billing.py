"""Local evidence only. Source permissions and credential scope come from the caller."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Price:
    kind: str
    currency: str
    input_rate: float
    output_rate: float
    fee: float
    covered: bool
    remaining: int | None
    overage_blocked: bool
    expires: float
    local: bool = False


def _number(n):
    return type(n) in (int, float) and 0 <= n < float('inf')


def resolve(entry, rows, *, scope, now, trusted):
    """Rates per million tokens, fee per request. None means unknown, never free."""
    if not entry.billing_ref or not isinstance(scope, str) or not scope.strip() or not _number(now):
        return None
    prices = set()
    for r in rows:
        if not isinstance(r, dict) or not isinstance(r.get('source'), str) or r['source'] not in trusted:
            continue
        if tuple(r.get(k) for k in ('provider', 'model', 'plan', 'scope')) != (
                entry.provider, entry.model, entry.billing_ref, scope):
            continue
        if not all(_number(r.get(k)) for k in ('observed', 'expires', 'input_rate', 'output_rate', 'fee')):
            return None
        if not r['observed'] <= now < r['expires']:
            continue
        currency = r.get('currency')
        if not (isinstance(currency, str) and len(currency) == 3 and currency.isascii()
                and currency.isalpha() and currency.isupper() and r.get('unit') == 'million_tokens'):
            return None
        kind = r.get('kind')
        if kind not in ('free', 'subscription', 'metered', 'prepaid', 'allowance'):
            return None
        rates = (r['input_rate'], r['output_rate'], r['fee'])
        if kind == 'free' and any(rates):
            return None
        quota = r.get('remaining')
        if quota is not None and (type(quota) is not int or quota < 0):
            return None
        if kind == 'allowance' and quota is None:
            return None
        flags = (r.get('covered', False), r.get('overage_blocked', False),
                 r.get('local', False))
        if not all(type(v) is bool for v in flags):
            return None
        prices.add(Price(kind, currency, *rates, flags[0], quota, flags[1],
                         r['expires'], local=flags[2]))
    return prices.pop() if len(prices) == 1 else None

def permits(price: Price | None, objective: str, *, now: float) -> bool:
    """Evaluate fresh, resolved evidence. A quota balance is not a reservation."""
    if not isinstance(price, Price) or not _number(now) or not _number(price.expires) or now >= price.expires:
        return False
    if objective not in ('free', 'no_credit', 'no_extra_charge') or price.remaining is not None:
        return False
    rates = (price.input_rate, price.output_rate, price.fee)
    if not all(_number(rate) for rate in rates):
        return False
    if price.kind == 'free':
        return not any(rates)
    return (objective == 'no_extra_charge' and price.kind == 'subscription'
            and price.covered is True and price.overage_blocked is True and price.fee == 0)


def free_variant(entry):
    name = entry.model
    return (isinstance(name, str) and len(name) > 5 and name.endswith(':free')
            and not any(c.isspace() for c in name))


def trusted_variant(entry, path):
    from urllib.parse import urlsplit
    from .policy_store import read_policy, PolicyError
    if entry.billing_ref or not free_variant(entry):
        return False
    try:
        url = urlsplit(entry.api_base)
        mapping = read_policy(path).policy.get('free_suffix_endpoints', {})
        endpoints = mapping.get(entry.provider) if isinstance(mapping, dict) else None
        return bool(url.scheme == 'https' and url.hostname and url.username is None
                    and not url.query and not url.fragment and entry.provider
                    and isinstance(endpoints, list) and entry.api_base in endpoints)
    except (ValueError, PolicyError):
        return False


def comparable_totals(entries, lookup, usage, clock):
    """Compare one common input/output workload, never inferred quota discounts."""
    if (not lookup or not isinstance(usage, (tuple, list)) or len(usage) != 2
            or not all(type(n) is int and 0 < n <= 10**9 for n in usage)):
        return {}
    try:
        prices = {e.preset_name: lookup(e) for e in entries}
    except Exception:
        return {}  # Optional pricing must not prevent ordinary routing.
    if len(prices) < 2 or len(prices) != len(entries):
        return {}
    now = clock().timestamp()
    totals = {}
    currency = None
    for name, price in prices.items():
        if (not isinstance(price, Price) or price.kind not in ('free', 'metered')
                or price.remaining is not None or not _number(price.expires) or now >= price.expires
                or not all(_number(v) for v in (price.input_rate, price.output_rate, price.fee))
                or not isinstance(price.currency, str) or len(price.currency) != 3
                or not price.currency.isascii() or not price.currency.isalpha()
                or not price.currency.isupper() or currency not in (None, price.currency)
                or (price.kind == 'free' and not permits(price, 'free', now=now))):
            return {}
        currency = price.currency
        total = price.fee + (usage[0]*price.input_rate + usage[1]*price.output_rate) / 1_000_000
        if not _number(total):
            return {}
        totals[name] = total
    return totals
