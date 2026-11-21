"""
Offline tests for StockAnalyzerOBV.

``yfinance.download`` is replaced by a synthetic price series, so these tests are
deterministic, need no internet and run in CI. They pin down the signal logic and the
exact trades/returns both backtests produce.
Run with: uv run pytest tests/test_obva_offline.py -v
"""

import sys
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
import polars as pl
import pytest

sys.path.append(str(Path(__file__).parent.parent))

import src.obva as obva  # noqa: E402
from src.obva import StockAnalyzerOBV  # noqa: E402

BASE_VOLUME = 100
SPIKE_VOLUME = 1_000  # 10x the base volume -> always above 2.5x the 5-day mean


def make_prices(closes: list[float], volumes: list[int]) -> pd.DataFrame:
    """Build a frame shaped like ``yf.download(..., multi_level_index=False)``."""
    dates = pd.bdate_range("2024-01-01", periods=len(closes), name="Date")
    return pd.DataFrame(
        {"Open": closes, "High": closes, "Low": closes, "Close": closes, "Volume": volumes},
        index=dates,
    )


def scenario(after_signal: list[float], signal_close: float = 101.0, flat_days: int = 20) -> pd.DataFrame:
    """Flat at 100, one high-volume up day (the accumulation signal), then ``after_signal`` closes."""
    closes = [100.0] * flat_days + [signal_close] + after_signal
    volumes = [BASE_VOLUME] * flat_days + [SPIKE_VOLUME] + [BASE_VOLUME] * len(after_signal)
    return make_prices(closes, volumes)


@pytest.fixture
def fake_download(monkeypatch):
    """Return a setter that makes ``yf.download`` return the given frame."""
    def _set(frame: pd.DataFrame) -> None:
        monkeypatch.setattr(obva.yf, "download", lambda *args, **kwargs: frame.copy())
    return _set


def analyze(frame: pd.DataFrame, fake_download) -> StockAnalyzerOBV:
    fake_download(frame)
    analyzer = StockAnalyzerOBV("TEST")
    analyzer.detect_acc(period="1y", window_size=5, trend_ma_window=5)
    return analyzer


class TestSignalDetection:
    def test_single_accumulation_day(self, fake_download):
        analyzer = analyze(scenario([101.0] * 10), fake_download)
        assert analyzer.df_acc.height == 1
        assert analyzer.df_acc["Close"][0] == 101.0
        assert analyzer.df_dist.height == 0

    def test_distribution_day(self, fake_download):
        closes = [100.0] * 20 + [99.0] + [99.0] * 5
        volumes = [BASE_VOLUME] * 20 + [SPIKE_VOLUME] + [BASE_VOLUME] * 5
        analyzer = analyze(make_prices(closes, volumes), fake_download)
        assert analyzer.df_acc.height == 0
        assert analyzer.df_dist.height == 1

    def test_up_day_without_volume_is_not_a_signal(self, fake_download):
        closes = [100.0] * 20 + [105.0] + [105.0] * 5
        analyzer = analyze(make_prices(closes, [BASE_VOLUME] * len(closes)), fake_download)
        assert analyzer.df_acc.is_empty()

    def test_obv_is_cumulative_signed_volume(self, fake_download):
        closes = [10.0, 11.0, 10.5, 10.5, 12.0]
        volumes = [100, 200, 300, 400, 500]
        analyzer = analyze(make_prices(closes, volumes), fake_download)
        # first bar has no previous close -> 0; then +200, -300, 0, +500
        assert analyzer.df_data["OBV"].to_list() == [0, 200, -100, -100, 400]

    def test_warm_up_rows_never_signal(self, fake_download):
        # a spike inside the first window has no rolling mean yet -> must not signal
        closes = [100.0, 101.0, 101.0, 101.0, 101.0, 101.0]
        volumes = [BASE_VOLUME, SPIKE_VOLUME, BASE_VOLUME, BASE_VOLUME, BASE_VOLUME, BASE_VOLUME]
        analyzer = analyze(make_prices(closes, volumes), fake_download)
        assert analyzer.df_acc.is_empty()

    def test_empty_download_raises(self, fake_download):
        fake_download(pd.DataFrame())
        with pytest.raises(ValueError, match="No data available"):
            StockAnalyzerOBV("TEST").detect_acc()

    @pytest.mark.parametrize("kwargs, message", [
        ({"trend_ma_window": 0}, "trend_ma_window must be positive"),
        ({"volume_threshold_multiplier": 0}, "volume_threshold_multiplier must be positive"),
    ])
    def test_invalid_parameters(self, kwargs, message):
        with pytest.raises(ValueError, match=message):
            StockAnalyzerOBV("TEST").detect_acc(**kwargs)


class TestHoldingStrategy:
    def test_next_day_entry_and_exit(self, fake_download):
        # signal at idx 20 (101), entry next day idx 21 (102), exit 5 bars later idx 26 (110)
        analyzer = analyze(scenario([102.0, 103.0, 104.0, 105.0, 106.0, 110.0, 110.0]), fake_download)
        analyzer.calc_pnl_holding(hold_period=5, bool_detect_buy=False, save_result=False)

        trade = analyzer.df_results_holding.row(0, named=True)
        assert analyzer.df_results_holding.height == 1
        assert trade["price_buy"] == 102.0
        assert trade["price_sell"] == 110.0
        assert trade["PnL_pu"] == pytest.approx(8.0)
        assert trade["rate_return"] == pytest.approx(8 / 102 * 100)

    def test_buy_on_detection_day(self, fake_download):
        analyzer = analyze(scenario([102.0, 103.0, 104.0, 105.0, 106.0, 110.0]), fake_download)
        analyzer.calc_pnl_holding(hold_period=5, bool_detect_buy=True, save_result=False)
        trade = analyzer.df_results_holding.row(0, named=True)
        assert trade["price_buy"] == 101.0
        assert trade["price_sell"] == 106.0

    def test_exit_is_clamped_to_last_bar(self, fake_download):
        analyzer = analyze(scenario([102.0, 104.0]), fake_download)
        analyzer.calc_pnl_holding(hold_period=30, save_result=False)
        trade = analyzer.df_results_holding.row(0, named=True)
        assert trade["price_sell"] == 104.0

    def test_signal_on_last_bar_is_skipped_for_next_day_entry(self, fake_download):
        analyzer = analyze(scenario([]), fake_download)
        assert analyzer.df_acc.height == 1
        analyzer.calc_pnl_holding(hold_period=5, bool_detect_buy=False, save_result=False)
        assert analyzer.df_results_holding.is_empty()

    def test_saves_excel(self, fake_download, tmp_path):
        analyzer = analyze(scenario([102.0] * 6), fake_download)
        analyzer.calc_pnl_holding(hold_period=5, save_result=True, output_dir=str(tmp_path))
        assert (tmp_path / "results_holding_TEST.xlsx").exists()


class TestStopLossStrategy:
    def test_take_profit(self, fake_download):
        # entry 100 (idx 21) -> 116 is +16% >= 15% target
        analyzer = analyze(scenario([100.0, 105.0, 116.0, 120.0], signal_close=100.5), fake_download)
        analyzer.calc_pnl_sl(profit_target=0.15, stop_loss=0.07, save_result=False)
        trade = analyzer.df_results_sl.row(0, named=True)
        assert trade["reason"] == "Take Profit"
        assert trade["price_sell"] == 116.0

    def test_stop_loss(self, fake_download):
        # entry 100 -> 92 is -8% <= -7% stop
        analyzer = analyze(scenario([100.0, 97.0, 92.0, 80.0], signal_close=100.5), fake_download)
        analyzer.calc_pnl_sl(profit_target=0.15, stop_loss=0.07, save_result=False)
        trade = analyzer.df_results_sl.row(0, named=True)
        assert trade["reason"] == "Stop Loss"
        assert trade["price_sell"] == 92.0

    def test_end_of_data(self, fake_download):
        analyzer = analyze(scenario([100.0, 101.0, 103.0], signal_close=100.5), fake_download)
        analyzer.calc_pnl_sl(profit_target=0.15, stop_loss=0.07, save_result=False)
        trade = analyzer.df_results_sl.row(0, named=True)
        assert trade["reason"] == "End of data"
        assert trade["price_sell"] == 103.0

    def test_entry_on_last_bar_is_recorded_flat(self, fake_download):
        analyzer = analyze(scenario([]), fake_download)
        analyzer.calc_pnl_sl(profit_target=0.15, stop_loss=0.07, bool_detect_buy=True, save_result=False)
        trade = analyzer.df_results_sl.row(0, named=True)
        assert trade["reason"] == "End of data"
        assert trade["rate_return"] == 0.0


class TestSummaryAndPlot:
    def test_summary_metrics(self):
        df = pl.DataFrame({"PnL_pu": [2.0, -1.0, 3.0], "rate_return": [2.0, -1.0, 3.0]})
        m = StockAnalyzerOBV("TEST")._compute_summary_metrics(df)
        assert m["total_trades"] == 3
        assert m["wins"] == 2
        assert m["win_rate"] == pytest.approx(200 / 3)
        assert m["total_cumulative_return"] == pytest.approx(4.0)
        assert m["worst_trade"] == -1.0
        assert m["median_rr"] == 2.0

    def test_summary_metrics_zero_std(self):
        df = pl.DataFrame({"PnL_pu": [1.0, 1.0], "rate_return": [1.0, 1.0]})
        assert StockAnalyzerOBV("TEST")._compute_summary_metrics(df)["sharpe"] == 0.0

    def test_plot_writes_html(self, fake_download, tmp_path, monkeypatch):
        monkeypatch.setattr(go.Figure, "show", lambda self, *a, **k: None)
        analyzer = analyze(scenario([102.0] * 5), fake_download)
        analyzer.plot_data(save_html=True, output_dir=str(tmp_path))
        assert (tmp_path / "plot_obv_TEST.html").exists()
