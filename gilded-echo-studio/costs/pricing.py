"""Versioned pricing. Quotes are estimates; only reconciled provider charges are actual."""
import datetime as dt
import hashlib
import json
from decimal import Decimal, InvalidOperation, ROUND_CEILING
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MICROS = Decimal(1000000)


def decimal(value):
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise ValueError('amount must be a finite non-negative decimal') from None
    if not result.is_finite() or result < 0:
        raise ValueError('amount must be a finite non-negative decimal')
    return result


def money(value):
    return int((decimal(value) * MICROS).to_integral_value(rounding=ROUND_CEILING))


def dollars(micros):
    return str(Decimal(micros) / MICROS)


class Registry:
    def __init__(self, path=None):
        self.path = Path(path or ROOT / 'config/pricing.v1.json')
        raw = self.path.read_bytes()
        self.data = json.loads(raw)
        if self.data.get('schema_version') != 1 or self.data.get('currency') != 'USD':
            raise ValueError('pricing registry must use schema 1 and USD')
        for name in ('version', 'effective_date', 'source', 'rates', 'cloud_worker', 'fixed_monthly'):
            if name not in self.data:
                raise ValueError(f'missing pricing field: {name}')
        dt.date.fromisoformat(self.data['effective_date'])
        self.digest = hashlib.sha256(raw).hexdigest()
        seen=set()
        for row in self.data['rates']:
            dt.date.fromisoformat(row['effective_date'])
            key=(row['provider'],row['kind'],row['metric'])
            if key in seen:
                raise ValueError('duplicate provider/kind/metric rate')
            seen.add(key)
            decimal(row['usd_per_unit'])
            if not all(row.get(k) for k in ('provider', 'kind', 'metric', 'effective_date', 'source')):
                raise ValueError('every rate needs provider, kind, metric, date, and source')
        worker = self.data['cloud_worker'].get('usd_per_hour')
        if worker is not None:
            decimal(worker)
            dt.date.fromisoformat(self.data['cloud_worker']['effective_date'])
            if not self.data['cloud_worker'].get('source'):
                raise ValueError('cloud worker quote needs a source')
        for row in self.data['fixed_monthly']:
            decimal(row['usd'])
            dt.date.fromisoformat(row['effective_date'])
            if not row.get('source') or not row.get('provider'):
                raise ValueError('fixed monthly costs need a source and provider')

    def quote(self, provider, kind, units):
        rows = [r for r in self.data['rates'] if r['provider'] == provider and r['kind'] == kind]
        matched = [r for r in rows if r['metric'] in units]
        if not matched:
            return None
        # Every priced dimension must be declared in the reservation; adapters must
        # provide upper bounds for all billable dimensions (e.g. both token types).
        if any(r['metric'] not in units for r in rows):
            raise ValueError('reservation omits a priced usage dimension')
        total = sum((decimal(units[r['metric']]) * decimal(r['usd_per_unit']) for r in matched), Decimal(0))
        return money(total)

    def cloud_quote(self, seconds):
        worker=self.data['cloud_worker']
        rate=worker.get('usd_per_hour')
        if rate is None:
            return None
        if not worker.get('billing_terms_verified',False):
            raise ValueError('cloud billing minimum and quantum must be verified before using a quote')
        quantum=decimal(worker['billing_quantum_seconds'])
        minimum=decimal(worker['minimum_billable_seconds'])
        if quantum<=0:
            raise ValueError('billing quantum must be positive')
        charged=(max(decimal(seconds),minimum)/quantum).to_integral_value(rounding=ROUND_CEILING)*quantum
        return money(charged * decimal(rate) / Decimal(3600))

    def snapshot(self):
        return dict(self.data, sha256=self.digest)
