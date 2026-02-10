"""
Unit tests for StockAnalyzerRS class
Run with: pytest tests/test_rsa.py -v
"""

import pytest
import polars as pl
from pathlib import Path
import sys

# Add parent directory to path
sys.path.append(str(Path(__file__).parent.parent))

from src.rsa import StockAnalyzerRS


class TestStockAnalyzerRSInit:
    """Tests for StockAnalyzerRS initialization"""

    def test_init_valid_ticker(self):
        """Test initialization with valid ticker"""
        analyzer = StockAnalyzerRS("AAPL")
        assert analyzer.ticker == "AAPL"
        assert analyzer.benchmark == "^GSPC"

    def test_init_custom_benchmark(self):
        """Test initialization with custom benchmark"""
        analyzer = StockAnalyzerRS("AAPL", "^IXIC")
        assert analyzer.benchmark == "^IXIC"

    def test_init_lowercase_ticker(self):
        """Test ticker is converted to uppercase"""
        analyzer = StockAnalyzerRS("aapl")
        assert analyzer.ticker == "AAPL"

    def test_init_lowercase_benchmark(self):
        """Test benchmark is converted to uppercase"""
        analyzer = StockAnalyzerRS("AAPL", "^ixic")
        assert analyzer.benchmark == "^IXIC"

    def test_init_invalid_ticker(self):
        """Test initialization with invalid ticker raises error"""
        with pytest.raises(ValueError, match="Ticker must be a non-empty string"):
            StockAnalyzerRS("")

    def test_init_invalid_benchmark(self):
        """Test initialization with invalid benchmark raises error"""
        with pytest.raises(ValueError, match="Benchmark must be a non-empty string"):
            StockAnalyzerRS("AAPL", "")

    def test_init_attributes(self):
        """Test all attributes are properly initialized"""
        analyzer = StockAnalyzerRS("MSFT")
        assert analyzer.hold_period is None
        assert analyzer.profit_target is None
        assert analyzer.stop_loss is None
        assert isinstance(analyzer.df_data, pl.DataFrame)
        assert isinstance(analyzer.df_breakout, pl.DataFrame)
        assert isinstance(analyzer.df_breakdown, pl.DataFrame)
        assert isinstance(analyzer.df_results_holding, pl.DataFrame)
        assert isinstance(analyzer.df_results_sl, pl.DataFrame)


class TestDetectRS:
    """Tests for detect_rs method"""

    @pytest.fixture
    def analyzer(self):
        """Create analyzer instance for testing"""
        return StockAnalyzerRS("AAPL")

    def test_detect_rs_invalid_ticker(self):
        """Test detect_rs with invalid ticker leaves data empty"""
        analyzer = StockAnalyzerRS("INVALID_TICKER_XYZ123")
        analyzer.detect_rs(period="1mo")
        assert analyzer.df_data.is_empty()

    def test_detect_rs_creates_dataframes(self, analyzer):
        """Test that detect_rs creates the required DataFrames"""
        analyzer.detect_rs(period="3mo", rs_ma_window=5)

        assert analyzer.df_data is not None
        assert isinstance(analyzer.df_data, pl.DataFrame)
        assert not analyzer.df_data.is_empty()
        assert analyzer.df_breakout is not None
        assert analyzer.df_breakdown is not None

    def test_detect_rs_columns_exist(self, analyzer):
        """Test that required columns exist after detect_rs"""
        analyzer.detect_rs(period="3mo", rs_ma_window=5)

        required_columns = [
            'Date', 'Close_stock', 'Close_bench',
            'RS_ratio', 'RS_MA', 'breakout', 'breakdown'
        ]

        for col in required_columns:
            assert col in analyzer.df_data.columns

    def test_detect_rs_ratio_starts_near_one(self, analyzer):
        """Test that RS ratio starts near 1.0 (normalized)"""
        analyzer.detect_rs(period="3mo", rs_ma_window=5)

        # The first non-null RS ratio should be close to 1.0
        first_rs = analyzer.df_data["RS_ratio"][0]
        assert abs(first_rs - 1.0) < 0.01


class TestCalculatePnLHolding:
    """Tests for calc_pnl_holding method"""

    @pytest.fixture
    def analyzer_with_data(self):
        """Create analyzer with downloaded data"""
        analyzer = StockAnalyzerRS("AAPL")
        analyzer.detect_rs(period="3mo", rs_ma_window=5)
        return analyzer

    def test_calc_pnl_holding_without_data(self):
        """Test calc_pnl_holding fails without data"""
        analyzer = StockAnalyzerRS("AAPL")
        with pytest.raises(ValueError, match="Run detect_rs"):
            analyzer.calc_pnl_holding(hold_period=5)

    def test_calc_pnl_holding_invalid_period(self, analyzer_with_data):
        """Test calc_pnl_holding with invalid hold period"""
        with pytest.raises(ValueError, match="hold_period must be positive"):
            analyzer_with_data.calc_pnl_holding(hold_period=0)

        with pytest.raises(ValueError, match="hold_period must be positive"):
            analyzer_with_data.calc_pnl_holding(hold_period=-5)

    def test_calc_pnl_holding_creates_results(self, analyzer_with_data):
        """Test that calc_pnl_holding creates results DataFrame"""
        analyzer_with_data.calc_pnl_holding(hold_period=5, save_results=False)

        assert analyzer_with_data.df_results_holding is not None
        assert isinstance(analyzer_with_data.df_results_holding, pl.DataFrame)

    def test_calc_pnl_holding_result_columns(self, analyzer_with_data):
        """Test that results have required columns"""
        analyzer_with_data.calc_pnl_holding(hold_period=5, save_results=False)

        if not analyzer_with_data.df_results_holding.is_empty():
            required_columns = [
                'date_entry', 'price_buy', 'date_sell',
                'price_sell', 'PnL_pu', 'rate_return'
            ]

            for col in required_columns:
                assert col in analyzer_with_data.df_results_holding.columns


class TestCalculatePnLSL:
    """Tests for calc_pnl_sl method"""

    @pytest.fixture
    def analyzer_with_data(self):
        """Create analyzer with downloaded data"""
        analyzer = StockAnalyzerRS("AAPL")
        analyzer.detect_rs(period="3mo", rs_ma_window=5)
        return analyzer

    def test_calc_pnl_sl_without_data(self):
        """Test calc_pnl_sl fails without data"""
        analyzer = StockAnalyzerRS("AAPL")
        with pytest.raises(ValueError, match="Run detect_rs"):
            analyzer.calc_pnl_sl(profit_target=0.05, stop_loss=0.03)

    def test_calc_pnl_sl_creates_results(self, analyzer_with_data):
        """Test that calc_pnl_sl creates results DataFrame"""
        analyzer_with_data.calc_pnl_sl(
            profit_target=0.05,
            stop_loss=0.03,
            save_results=False
        )

        assert analyzer_with_data.df_results_sl is not None
        assert isinstance(analyzer_with_data.df_results_sl, pl.DataFrame)

    def test_calc_pnl_sl_result_columns(self, analyzer_with_data):
        """Test that results have required columns"""
        analyzer_with_data.calc_pnl_sl(
            profit_target=0.05,
            stop_loss=0.03,
            save_results=False
        )

        if not analyzer_with_data.df_results_sl.is_empty():
            required_columns = [
                'date_entry', 'price_buy', 'day_sell',
                'price_sell', 'reason', 'PnL_pu', 'rate_return'
            ]

            for col in required_columns:
                assert col in analyzer_with_data.df_results_sl.columns


class TestSummaryMethods:
    """Tests for summary methods"""

    @pytest.fixture
    def analyzer_with_results(self):
        """Create analyzer with calculated results"""
        analyzer = StockAnalyzerRS("AAPL")
        analyzer.detect_rs(period="3mo", rs_ma_window=5)
        analyzer.calc_pnl_holding(hold_period=5, save_results=False)
        analyzer.calc_pnl_sl(profit_target=0.05, stop_loss=0.03, save_results=False)
        return analyzer

    def test_summary_holding_with_results(self, analyzer_with_results, capsys):
        """Test summary_holding prints output"""
        analyzer_with_results.summary_holding()
        captured = capsys.readouterr()
        assert "Strategy 1" in captured.out or "holding" in captured.out.lower()

    def test_summary_sl_with_results(self, analyzer_with_results, capsys):
        """Test summary_sl prints output"""
        analyzer_with_results.summary_sl()
        captured = capsys.readouterr()
        assert "Strategy 2" in captured.out or "profit target" in captured.out.lower()

    def test_summary_without_results(self, capsys):
        """Test summary methods without results"""
        analyzer = StockAnalyzerRS("AAPL")

        analyzer.summary_holding()
        captured = capsys.readouterr()
        assert "Run calc_pnl_holding" in captured.out


# Run tests if executed directly
if __name__ == "__main__":
    pytest.main([__file__, "-v"])
