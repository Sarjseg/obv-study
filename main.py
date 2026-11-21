"""
Interactive entry point for the OBV study.

Edit the parameters below, then run ``uv run python main.py``.
If ``TICKER`` is left as ``None`` you will be prompted for one.
For a scriptable interface use ``main_cli.py`` instead.
"""

import sys

from src.obva import StockAnalyzerOBV
from src.utils import setup_logging
from config import (
    LOGGING_CONFIG, DEFAULT_PERIOD, DEFAULT_WINDOW_SIZE,
    HOLDING_STRATEGY, SL_TP_STRATEGY, VOLUME_THRESHOLD_MULTIPLIER,
    BUY_ON_DETECTION_DAY
)

# ==================== PARAMETERS CONFIGURATION ====================
# Stock to analyze (None = ask via prompt)
TICKER = None
# Data download and calculation settings
PERIOD = DEFAULT_PERIOD  # Options: '1d', '5d', '1mo', '3mo', '6mo', '1y', '2y', '5y', '10y', 'ytd', 'max'
WINDOW_SIZE = DEFAULT_WINDOW_SIZE
VOLUME_THRESHOLD = VOLUME_THRESHOLD_MULTIPLIER
# Entry timing: True = buy at the detection day's close, False = next day's close
BUY_ON_DETECTION = BUY_ON_DETECTION_DAY
# Strategy 1: Holding Period
RUN_HOLDING_STRATEGY = True
HOLD_PERIOD = HOLDING_STRATEGY["default_hold_period"]
# Strategy 2: Stop Loss / Take Profit
RUN_SL_STRATEGY = True
PROFIT_TARGET = SL_TP_STRATEGY["default_profit_target"]
STOP_LOSS = SL_TP_STRATEGY["default_stop_loss"]
# Output settings
SHOW_PLOTS = True
SAVE_RESULTS = True  # Excel results and the plot HTML go to results/
# ==================================================================


def get_ticker_from_user_input() -> str | None:
    """Ask the user for a ticker; returns None if nothing was entered."""
    ticker = input("Enter ticker value: ").strip()
    return ticker or None


def main(ticker: str | None = TICKER) -> int:
    """Main execution function. Returns a process exit code."""
    # Polars tables use box-drawing characters; without this, redirected output on Windows (cp1252) crashes
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    setup_logging(LOGGING_CONFIG)

    if ticker is None:
        ticker = get_ticker_from_user_input()
        if ticker is None:
            print("No ticker entered.")
            return 1

    print(f"OBV STUDY - {ticker.upper()}")

    try:
        print(f"Initializing analyzer for {ticker}...\n")
        analyzer = StockAnalyzerOBV(ticker)

        print(f"Downloading data for {ticker} (period: {PERIOD}, window: {WINDOW_SIZE})")
        analyzer.detect_acc(period=PERIOD, window_size=WINDOW_SIZE, volume_threshold_multiplier=VOLUME_THRESHOLD)

        print(f"Downloaded {analyzer.df_data.height} rows of data")
        print(f"Detected {analyzer.df_acc.height} accumulation signals")
        print(f"Detected {analyzer.df_dist.height} distribution signals\n")

        if SHOW_PLOTS:
            print("Generating plots...")
            analyzer.plot_data(save_html=SAVE_RESULTS)
            print("Plot displayed in browser\n")

        if analyzer.df_acc.is_empty():
            print("No accumulation signals in this period: nothing to backtest.")
            return 0

        if RUN_HOLDING_STRATEGY:
            print(f"Running Holding strategy ({HOLD_PERIOD} days)...")
            analyzer.calc_pnl_holding(
                hold_period=HOLD_PERIOD,
                bool_detect_buy=BUY_ON_DETECTION,
                save_result=SAVE_RESULTS
            )
            analyzer.summary_holding()

        if RUN_SL_STRATEGY:
            print(f"Running Stop loss strategy (TP: {PROFIT_TARGET:.1%}, SL: {STOP_LOSS:.1%})...")
            analyzer.calc_pnl_sl(
                profit_target=PROFIT_TARGET,
                stop_loss=STOP_LOSS,
                bool_detect_buy=BUY_ON_DETECTION,
                save_result=SAVE_RESULTS
            )
            analyzer.summary_sl()

        print("Analysis completed successfully!")
        return 0

    except ValueError as e:
        print(f"\nConfiguration error: {e}\n")
        print("Please check your parameters at the top of this script.\n")
        return 1

    except Exception as e:
        print(f"\nUnexpected error: {e}\n")
        import traceback
        traceback.print_exc()
        return 1


if __name__ == "__main__":
    exit_code = main()

    # keep the console window open when launched by double-click
    input("\nPress Enter to close...")
    raise SystemExit(exit_code)
