"""
Unit tests for StockAnalyzerOBV class
Run with: pytest tests/test_obva.py -v
"""

import pytest
import polars as pl
from pathlib import Path
import sys

# Add parent directory to path
sys.path.append(str(Path(__file__).parent.parent))

from src.obva import StockAnalyzerOBV
from src.utils import validate_ticker


class TestTickerValidation:
    """Tests for ticker validation"""
    
    @pytest.mark.network
    def test_valid_ticker(self):
        """Test valid ticker symbols"""
        assert validate_ticker("AAPL") == "AAPL"
        assert validate_ticker("msft") == "MSFT"
        assert validate_ticker("  tsla  ") == "TSLA"
    
    @pytest.mark.network
    def test_ticker_with_special_chars(self):
        """Test tickers with valid special characters"""
        assert validate_ticker("BRK-B") == "BRK-B"
        assert validate_ticker("^GSPC") == "^GSPC"
    
    def test_invalid_ticker_empty(self):
        """Test empty ticker raises error"""
        with pytest.raises(ValueError, match="non-empty string"):
            validate_ticker("")
    
    def test_invalid_ticker_none(self):
        """Test None ticker raises error"""
        with pytest.raises(ValueError, match="non-empty string"):
            validate_ticker(None)
    
    def test_invalid_ticker_whitespace(self):
        """Test whitespace-only ticker raises error"""
        with pytest.raises(ValueError, match="cannot be empty"):
            validate_ticker("   ")


class TestStockAnalyzerOBVInit:
    """Tests for StockAnalyzerOBV initialization"""
    
    def test_init_valid_ticker(self):
        """Test initialization with valid ticker"""
        analyzer = StockAnalyzerOBV("AAPL")
        assert analyzer.ticker == "AAPL"
        assert isinstance(analyzer.df_data, pl.DataFrame)
        assert isinstance(analyzer.df_acc, pl.DataFrame)
        assert isinstance(analyzer.df_dist, pl.DataFrame)
    
    def test_init_lowercase_ticker(self):
        """Test ticker is converted to uppercase"""
        analyzer = StockAnalyzerOBV("aapl")
        assert analyzer.ticker == "AAPL"
    
    def test_init_invalid_ticker(self):
        """Test initialization with invalid ticker raises error"""
        with pytest.raises(ValueError):
            StockAnalyzerOBV("")
    
    def test_init_attributes(self):
        """Test all attributes are properly initialized"""
        analyzer = StockAnalyzerOBV("MSFT")
        assert analyzer.hold_period is None
        assert analyzer.profit_target is None
        assert analyzer.stop_loss is None
        assert isinstance(analyzer.df_results_holding, pl.DataFrame)
        assert isinstance(analyzer.df_results_sl, pl.DataFrame)


class TestDetectAcc:
    """Tests for detect_acc method"""
    
    @pytest.fixture
    def analyzer(self):
        """Create analyzer instance for testing"""
        return StockAnalyzerOBV("AAPL")
    
    def test_detect_acc_invalid_window_size(self, analyzer):
        """Test detect_acc with invalid window size"""
        with pytest.raises(ValueError, match="window_size must be positive"):
            analyzer.detect_acc(window_size=0)
        
        with pytest.raises(ValueError, match="window_size must be positive"):
            analyzer.detect_acc(window_size=-1)
    
    @pytest.mark.network
    def test_detect_acc_invalid_ticker(self):
        """Test detect_acc with invalid ticker"""
        analyzer = StockAnalyzerOBV("INVALID_TICKER_XYZ123")
        with pytest.raises(Exception):
            analyzer.detect_acc(period="1mo")
    
    @pytest.mark.network
    def test_detect_acc_creates_dataframes(self, analyzer):
        """Test that detect_acc creates the required DataFrames"""
        analyzer.detect_acc(period="1mo", window_size=5)
        
        assert analyzer.df_data is not None
        assert isinstance(analyzer.df_data, pl.DataFrame)
        assert analyzer.df_acc is not None
        assert analyzer.df_dist is not None
    
    @pytest.mark.network
    def test_detect_acc_columns_exist(self, analyzer):
        """Test that required columns exist after detect_acc"""
        analyzer.detect_acc(period="1mo", window_size=5)
        
        required_columns = [
            'Date', 'Close', 'Volume', 'OBV', 
            'accumulation', 'distribution'
        ]
        
        for col in required_columns:
            assert col in analyzer.df_data.columns


class TestCalculatePnLHolding:
    """Tests for calc_pnl_holding method"""

    @pytest.fixture
    def analyzer_with_data(self):
        """Create analyzer with downloaded data"""
        analyzer = StockAnalyzerOBV("AAPL")
        analyzer.detect_acc(period="3mo", window_size=5, volume_threshold_multiplier=1.0)
        return analyzer
    
    def test_calc_pnl_holding_without_data(self):
        """Test calc_pnl_holding fails without data"""
        analyzer = StockAnalyzerOBV("AAPL")
        with pytest.raises(ValueError, match="Run detect_acc"):
            analyzer.calc_pnl_holding(hold_period=5)
    
    @pytest.mark.network
    def test_calc_pnl_holding_invalid_period(self, analyzer_with_data):
        """Test calc_pnl_holding with invalid hold period"""
        with pytest.raises(ValueError, match="hold_period must be positive"):
            analyzer_with_data.calc_pnl_holding(hold_period=0)
        
        with pytest.raises(ValueError, match="hold_period must be positive"):
            analyzer_with_data.calc_pnl_holding(hold_period=-5)
    
    @pytest.mark.network
    def test_calc_pnl_holding_creates_results(self, analyzer_with_data):
        """Test that calc_pnl_holding creates results DataFrame"""
        analyzer_with_data.calc_pnl_holding(hold_period=5, save_result=False)
        
        assert analyzer_with_data.df_results_holding is not None
        assert isinstance(analyzer_with_data.df_results_holding, pl.DataFrame)
    
    @pytest.mark.network
    def test_calc_pnl_holding_result_columns(self, analyzer_with_data):
        """Test that results have required columns"""
        analyzer_with_data.calc_pnl_holding(hold_period=5, save_result=False)
        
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
        analyzer = StockAnalyzerOBV("AAPL")
        analyzer.detect_acc(period="3mo", window_size=5, volume_threshold_multiplier=1.0)
        return analyzer
    
    def test_calc_pnl_sl_without_data(self):
        """Test calc_pnl_sl fails without data"""
        analyzer = StockAnalyzerOBV("AAPL")
        with pytest.raises(ValueError, match="Run detect_acc"):
            analyzer.calc_pnl_sl(profit_target=0.05, stop_loss=0.03)
    
    @pytest.mark.network
    def test_calc_pnl_sl_invalid_profit_target(self, analyzer_with_data):
        """Test calc_pnl_sl with invalid profit target"""
        with pytest.raises(ValueError, match="profit_target must be between"):
            analyzer_with_data.calc_pnl_sl(profit_target=0, stop_loss=0.03)
        
        with pytest.raises(ValueError, match="profit_target must be between"):
            analyzer_with_data.calc_pnl_sl(profit_target=1.5, stop_loss=0.03)
    
    @pytest.mark.network
    def test_calc_pnl_sl_invalid_stop_loss(self, analyzer_with_data):
        """Test calc_pnl_sl with invalid stop loss"""
        with pytest.raises(ValueError, match="stop_loss must be between"):
            analyzer_with_data.calc_pnl_sl(profit_target=0.05, stop_loss=0)
        
        with pytest.raises(ValueError, match="stop_loss must be between"):
            analyzer_with_data.calc_pnl_sl(profit_target=0.05, stop_loss=1.5)
    
    @pytest.mark.network
    def test_calc_pnl_sl_creates_results(self, analyzer_with_data):
        """Test that calc_pnl_sl creates results DataFrame"""
        analyzer_with_data.calc_pnl_sl(
            profit_target=0.05, 
            stop_loss=0.03, 
            save_result=False
        )
        
        assert analyzer_with_data.df_results_sl is not None
        assert isinstance(analyzer_with_data.df_results_sl, pl.DataFrame)
    
    @pytest.mark.network
    def test_calc_pnl_sl_result_columns(self, analyzer_with_data):
        """Test that results have required columns"""
        analyzer_with_data.calc_pnl_sl(
            profit_target=0.05, 
            stop_loss=0.03, 
            save_result=False
        )
        
        required_columns = [
            'date_entry', 'price_buy', 'date_sell', 
            'price_sell', 'reason', 'PnL_pu', 'rate_return'
        ]
        
        for col in required_columns:
            assert col in analyzer_with_data.df_results_sl.columns


class TestSummaryMethods:
    """Tests for summary methods"""
    
    @pytest.fixture
    def analyzer_with_results(self):
        """Create analyzer with calculated results"""
        analyzer = StockAnalyzerOBV("AAPL")
        analyzer.detect_acc(period="2mo", window_size=5, volume_threshold_multiplier=1.0)
        analyzer.calc_pnl_holding(hold_period=5, save_result=False)
        analyzer.calc_pnl_sl(profit_target=0.05, stop_loss=0.03, save_result=False)
        return analyzer
    
    @pytest.mark.network
    def test_summary_holding_with_results(self, analyzer_with_results, capsys):
        """Test summary_holding prints output"""
        analyzer_with_results.summary_holding()
        captured = capsys.readouterr()
        assert "STRATEGY 1" in captured.out
        assert "Total Trades" in captured.out
    
    @pytest.mark.network
    def test_summary_sl_with_results(self, analyzer_with_results, capsys):
        """Test summary_sl prints output"""
        analyzer_with_results.summary_sl()
        captured = capsys.readouterr()
        assert "STRATEGY 2" in captured.out
        assert "Take Profit" in captured.out
    
    @pytest.mark.network
    def test_summary_without_results(self, capsys):
        """Test summary methods without results"""
        analyzer = StockAnalyzerOBV("AAPL")
        analyzer.detect_acc(period="1mo", window_size=5)
        
        analyzer.summary_holding()
        captured = capsys.readouterr()
        assert "Run calc_pnl_holding" in captured.out


# Run tests if executed directly
if __name__ == "__main__":
    pytest.main([__file__, "-v"])