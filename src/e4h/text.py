"""Small formatting helpers shared by the core code and the app."""

import pandas as pd


def nice_date(day, with_year=True):
    """'1 Sep 2026' (or '1 Sep'). Blank dates come out as '-'."""
    if day is None or pd.isna(day):
        return "-"
    if with_year:
        return f"{day.day} {day:%b %Y}"
    return f"{day.day} {day:%b}"
