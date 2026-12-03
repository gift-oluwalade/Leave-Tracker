from datetime import date, timedelta
from decimal import Decimal


def count_working_days(start: date, end: date) -> Decimal:
    """Weekdays (Mon–Fri) from start to end inclusive. Public holidays are not excluded yet."""
    if end < start:
        return Decimal(0)
    total_days = (end - start).days + 1
    full_weeks, remainder = divmod(total_days, 7)
    days = full_weeks * 5
    for offset in range(remainder):
        if (start + timedelta(days=full_weeks * 7 + offset)).weekday() < 5:
            days += 1
    return Decimal(days)


def add_working_days(start: date, n: int) -> date:
    """The date `n` working days after `start` (n=0 returns start rolled forward to a weekday)."""
    current = start
    while current.weekday() >= 5:
        current += timedelta(days=1)
    while n > 0:
        current += timedelta(days=1)
        if current.weekday() < 5:
            n -= 1
    return current
