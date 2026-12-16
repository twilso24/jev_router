"""Resolve trusted clock inputs without guessing a missing civil boundary."""
from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def _zone(name):
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, TypeError) as exc:
        raise ValueError('Unknown timezone') from exc


def instant(wall, zone):
    if wall.tzinfo is not None:
        raise ValueError('Expected local wall time')
    tz = _zone(zone)
    candidates = {wall.replace(tzinfo=tz, fold=f).astimezone(UTC) for f in (0, 1)}
    valid = [v for v in candidates if v.astimezone(tz).replace(tzinfo=None) == wall]
    if len(valid) != 1:
        raise ValueError('Nonexistent or ambiguous wall time')
    return valid[0]


def elapsed(now, seconds):
    if now.utcoffset() is None or not seconds > 0:
        raise ValueError('Expected aware clock and positive duration')
    return now.astimezone(UTC) + timedelta(seconds=seconds)


def day_end(now, zone):
    if now.utcoffset() is None:
        raise ValueError('Expected aware clock')
    tomorrow = now.astimezone(_zone(zone)).date() + timedelta(days=1)
    return instant(datetime.combine(tomorrow, time.min), zone)


_UNITS = {'seconds': 1, 'minutes': 60, 'hours': 3600, 'days': 86400}


def choices(message):
    """Expose literals, not instructions. The judge selects their meaning."""
    import re
    options = []
    numbers = dict.fromkeys(re.findall(r'(?<![\w.,:+-])[1-9][0-9]{0,6}(?!\w|[.,:]\d)', message))
    if len(numbers) <= 6:
        options.extend(f'elapsed:{n}:{unit}' for n in numbers for unit in _UNITS)
    zones = dict.fromkeys(re.findall(r'(?<![\w/])(?:UTC|[A-Za-z_]+(?:/[A-Za-z_0-9+-]+){1,2})(?![\w/])', message))
    if len(zones) <= 4:
        for zone in zones:
            try:
                _zone(zone)
            except ValueError:
                continue
            options.append('day_end:' + zone)
    return options


def resolve_deadline(start, value, configured, instance_zone, periods=None):
    if value.startswith('period:') or value.startswith('recurring_period:'):
        return period_end(start, (periods or {})[value.partition(':')[2]], configured, instance_zone)
    if value.startswith('elapsed:'):
        _, count, unit = value.split(':')
        return elapsed(start, int(count) * _UNITS[unit])
    if value.startswith('day_end:'):
        return day_end(start, value.partition(':')[2])
    if value != 'day_end':
        raise ValueError('Undefined period')
    zone = configured
    if zone in (None, '', 'instance'):
        zone = instance_zone() if instance_zone else None
    return day_end(start, zone)


def period_end(now, period, configured, instance_zone):
    """Return the exclusive UTC end of the current configured occurrence."""
    from . import schedules
    if now.utcoffset() is None or not isinstance(period, dict):
        raise ValueError('Invalid period')
    zone = period.get('timezone', configured)
    if zone in (None, '', 'instance'):
        zone = instance_zone() if instance_zone else None
    active, boundary = weekly_transition(now, dict(period, timezone=zone))
    if not active:
        raise ValueError('Outside configured period')
    return boundary


def weekly_transition(now, period):
    """Return (active, next UTC boundary) for a resolved weekly schedule."""
    from . import schedules
    if now.utcoffset() is None or not isinstance(period, dict):
        raise ValueError('Invalid clock or period')
    zone = period.get('timezone')
    days = period.get('days', [])
    window = period.get('window')
    if not isinstance(days, list) or any(
            not isinstance(d, str) or schedules.DAY_ALIASES.get(d, d) not in schedules.DAY_NAMES
            for d in days):
        raise ValueError('Invalid weekdays')
    if not isinstance(window, str) or window.count('-') != 1:
        raise ValueError('Invalid weekly window')
    lo, hi = map(schedules._parse_hhmm, window.split('-'))
    if None in (lo, hi) or lo == hi:
        raise ValueError('Invalid weekly boundaries')
    current = now.astimezone(UTC)
    today = current.astimezone(_zone(zone)).date()
    # Yesterday can own an overnight window; next week can own the next start.
    for offset in range(-1 if lo > hi else 0, 8):
        day = today + timedelta(days=offset)
        if not schedules.day_matches(days, day.weekday()):
            continue
        midnight = datetime.combine(day, time.min)
        end = instant(midnight + timedelta(days=int(lo > hi), minutes=hi), zone)
        if end <= current:
            continue
        start = instant(midnight + timedelta(minutes=lo), zone)
        if start >= end:
            raise ValueError('Invalid occurrence')
        return (False, start) if current < start else (True, end)
    raise ValueError('Missing weekly boundary')
