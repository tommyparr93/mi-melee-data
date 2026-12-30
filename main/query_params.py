"""Dates and years typed into the address bar. Bad values become None, never an error page."""
import datetime

from django.utils.dateparse import parse_date


def safe_date(value):
    """'2026-12-01' -> date; anything that isn't a real date -> None."""
    try:
        return parse_date((value or '').strip())
    except ValueError:      # right shape, impossible date, e.g. 2026-13-45
        return None


def safe_year(value):
    """A year the database can filter on, else None."""
    try:
        year = int(value)
    except (TypeError, ValueError):
        return None
    return year if datetime.MINYEAR < year < datetime.MAXYEAR else None
