"""Display formats for result columns: decimals, thousands separators, %, prefix and suffix.

Only how a number looks. The tables keep their numbers, so sorting, filters,
conditions and CSV attachments are unchanged.
"""
from __future__ import annotations

import math
from typing import Iterable, Optional

import pandas as pd

from heimdall.core.models import ColumnFormat


def format_value(v, f: ColumnFormat) -> str:
    """One value as text; anything that is not a number is left as it is."""
    if v is None or isinstance(v, bool):
        return "" if v is None else str(v)
    try:
        x = float(v)
    except (TypeError, ValueError):
        return str(v)
    if math.isnan(x):
        return ""
    sep = "," if f.thousands else ""
    if f.decimals is not None:
        s = f"{x:{sep}.{f.decimals}f}"
    elif x.is_integer() and abs(x) < 1e15:
        s = f"{int(x):{sep}}"
    else:
        s = f"{x:{sep}}"
    return f"{f.prefix}{s}{'%' if f.percent else ''}{f.suffix}"


def by_column(formats: Iterable[ColumnFormat], columns: Iterable) -> dict[str, ColumnFormat]:
    """The formats that apply to these columns, by column name (the last one wins)."""
    names = {str(c) for c in columns}
    return {f.column: f for f in formats if f.column in names}


def formatted(df: Optional[pd.DataFrame], formats: Iterable[ColumnFormat]) -> Optional[pd.DataFrame]:
    """A copy whose formatted columns are text, for tables people read (the mail)."""
    if df is None or df.empty:
        return df
    fmt = by_column(formats, df.columns)
    if not fmt:
        return df
    out = df.copy()
    for c in out.columns:
        f = fmt.get(str(c))
        if f is not None:
            out[c] = [format_value(v, f) for v in out[c].tolist()]
    return out


def _hms(td) -> str:
    """A q time or timespan as HH:MM:SS, with milliseconds when it has them."""
    if pd.isna(td):
        return ""
    ms = int(round(td.total_seconds() * 1000))
    sign, ms = ("-", -ms) if ms < 0 else ("", ms)
    h, rest = divmod(ms, 3_600_000)
    m, rest = divmod(rest, 60_000)
    s, ms = divmod(rest, 1000)
    return f"{sign}{h:02d}:{m:02d}:{s:02d}" + (f".{ms:03d}" if ms else "")


def _stamp(ts, dates_only: bool) -> str:
    if pd.isna(ts):
        return ""
    if dates_only:
        return ts.strftime("%Y-%m-%d")
    out = ts.strftime("%Y-%m-%d %H:%M:%S")
    return out + (f".{ts.microsecond // 1000:03d}" if ts.microsecond else "")


def readable(df: Optional[pd.DataFrame]) -> Optional[pd.DataFrame]:
    """Dates and times as people write them: a q date as 2026-12-17 (not 2026-12-17 00:00:00),
    a q time as 09:15:00.123 (not 0 days 09:15:00.123000). Other columns are left alone."""
    if df is None or df.empty:
        return df
    out = None
    for c in df.columns:
        col = df[c]
        if pd.api.types.is_datetime64_any_dtype(col):
            v = col.dropna()
            dates_only = bool((v == v.dt.normalize()).all()) if len(v) else True
            text = [_stamp(x, dates_only) for x in col.tolist()]
        elif pd.api.types.is_timedelta64_dtype(col):
            text = [_hms(x) for x in col.tolist()]
        else:
            continue
        if out is None:
            out = df.copy()
        out[c] = text
    return df if out is None else out
