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
