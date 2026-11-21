"""
Screening utilities for the OBV study.

``screen_obv`` scans a watchlist for stocks with a recent high-volume accumulation
day (price up, volume > multiplier × mean volume, OBV rising). It returns a list of
passing tickers plus the accumulation rows, and never prints, so it can be reused from
notebooks, scripts, or tests. It assumes a *list* of several tickers (multi-ticker
yfinance download).
"""

from __future__ import annotations

import sys
import warnings
import datetime as dt
from pathlib import Path

import pandas as pd
import polars as pl
import polars.selectors as cs
import yfinance as yf

# Make the project root importable so ``config`` resolves regardless of CWD.
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from config import DEFAULT_WINDOW_SIZE, VOLUME_THRESHOLD_MULTIPLIER  # noqa: E402

# ── Screening defaults ───────────────────────────────────────────────────────
OBV_DAYS_BACK = 3
OBV_PERIOD = "3mo"


# ── yfinance helpers ─────────────────────────────────────────────────────────
def _parse_yf_download(list_tickers: list[str], period: str) -> pl.DataFrame:
    """Download several tickers and flatten the multi-index columns into a Polars frame."""
    # yfinance builds wide multi-ticker frames column by column, which makes pandas emit a
    # harmless "DataFrame is highly fragmented" PerformanceWarning on reset_index()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", category=pd.errors.PerformanceWarning)
        data = yf.download(
            list_tickers, period=period, multi_level_index=False,
            auto_adjust=True, progress=False, group_by="column",
        ).reset_index()
    data = pl.from_pandas(data)
    data.columns = [
        x.replace("(", "").replace(")", "").replace("'", "").replace(",", "")
        for x in data.columns
    ]
    if "Date " in data.columns:
        data = data.rename({"Date ": "Date"})
    return data


def _unpivot(data: pl.DataFrame, prefix: str, value_name: str) -> pl.DataFrame:
    """Unpivot the ``<prefix> <TICKER>`` columns into long format (Date, Ticker, value)."""
    return data.unpivot(
        on=cs.starts_with(f"{prefix} "), index="Date",
        variable_name="Ticker", value_name=value_name,
    ).with_columns(pl.col("Ticker").str.replace(f"{prefix} ", ""))


# ── OBV pass ─────────────────────────────────────────────────────────────────
def screen_obv(
    list_tickers: list[str],
    days_back: int = OBV_DAYS_BACK,
    period: str = OBV_PERIOD,
    vol_window: int = DEFAULT_WINDOW_SIZE,
    vol_multiplier: float = VOLUME_THRESHOLD_MULTIPLIER,
) -> tuple[list[str], pl.DataFrame]:
    """
    Screen ``list_tickers`` for recent OBV accumulation events.
    Returns ``(passing_tickers, df_acc)`` where ``df_acc`` holds the accumulation rows.
    """
    data = _parse_yf_download(list_tickers, period=period)
    df = _unpivot(data, "Close", "Close").join(
        _unpivot(data, "Volume", "Volume"), on=["Date", "Ticker"], how="inner"
    )

    df = df.sort(["Ticker", "Date"]).with_columns(
        pl.col("Volume").rolling_mean(window_size=vol_window).over("Ticker").alias("mean_volume")
    )

    obv_changes = (
        pl.when(pl.col("Close") > pl.col("Close").shift(1)).then(pl.col("Volume"))
        .when(pl.col("Close") < pl.col("Close").shift(1)).then(-pl.col("Volume"))
        .otherwise(0)
    )

    df_acc = (
        df.filter(pl.col("mean_volume").is_not_null())
        .with_columns(OBV=obv_changes.cum_sum().over("Ticker"))
        .with_columns([
            (pl.col("Close") > pl.col("Close").shift(1).over("Ticker")).alias("price_up"),
            (pl.col("Volume") > vol_multiplier * pl.col("mean_volume")).alias("volume_up"),
            (pl.col("OBV") > pl.col("OBV").shift(1).over("Ticker")).alias("obv_up"),
        ])
        .with_columns(
            pl.when(pl.col("price_up") & pl.col("volume_up") & pl.col("obv_up"))
            .then(1).otherwise(0).alias("accumulation")
        )
        .filter(pl.col("accumulation") == 1)
        .filter(pl.col("Date").cast(pl.Date) >= dt.date.today() - dt.timedelta(days=days_back))
        .sort(["Date", "Volume"])
    )

    tickers = df_acc["Ticker"].unique().to_list()
    return tickers, df_acc
