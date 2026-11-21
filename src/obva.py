"""
Main class and function to make the OBV study
"""

import yfinance as yf
import polars as pl
import plotly.graph_objects as go
from plotly.subplots import make_subplots
from pathlib import Path
import os

# import config and logging
import sys
config_path = str(Path(__file__).parent.parent)
sys.path.append(config_path)
from config import (  # noqa: E402
    DEFAULT_PERIOD, DEFAULT_WINDOW_SIZE, VOLUME_THRESHOLD_MULTIPLIER,
    TREND_MA_WINDOW, PLOT_CONFIG, AUTO_ADJUST, MULTI_LEVEL_INDEX,
    DOWNLOAD_PROGRESS, BUY_ON_DETECTION_DAY, RESULTS_DIR, BASE_DIR
)
from src.utils import get_logger, log_execution_time, log_method_call  # noqa: E402

logger = get_logger(__name__)


def _display_path(path: str | Path) -> str:
    """Return ``path`` relative to the project root when possible (keeps logs free of local paths)."""
    path = Path(path).resolve()
    try:
        return str(path.relative_to(Path(BASE_DIR).resolve()))
    except ValueError:
        return str(path)


class StockAnalyzerOBV:
    """Detect OBV accumulation/distribution days for one ticker and backtest entries on accumulation."""

    def __init__(self, ticker: str):
        if not ticker or not isinstance(ticker, str):
            raise ValueError("Ticker must be a non-empty string")
        self.ticker = ticker.upper()
        self.df_data: pl.DataFrame = pl.DataFrame()
        self.df_acc: pl.DataFrame = pl.DataFrame()
        self.df_dist: pl.DataFrame = pl.DataFrame()
        self.df_results_holding:pl.DataFrame = pl.DataFrame()
        self.df_results_sl: pl.DataFrame = pl.DataFrame()
        self.hold_period: int | None = None
        self.profit_target: float | None = None
        self.stop_loss: float | None = None
        self.trend_ma_window: int = TREND_MA_WINDOW

        logger.info(f"Initialized StockAnalyzerOBV for ticker: {self.ticker}")

    @log_execution_time
    @log_method_call
    def detect_acc(self, period : str = DEFAULT_PERIOD, window_size : int = DEFAULT_WINDOW_SIZE, volume_threshold_multiplier : float = VOLUME_THRESHOLD_MULTIPLIER, trend_ma_window : int = TREND_MA_WINDOW) -> None:
        """
        Download data from ticker and calculate different indicators, specifically accumulation and distribution

        Args:
            period (str): period of stock data to download (e.g., '1y', '6mo').
            window_size (int): window size for the rolling mean of volume.
            volume_threshold_multiplier (float): volume must exceed this multiple of its rolling mean.
            trend_ma_window (int): window size of the price moving average shown on the plot.
        Returns:
            None
        """
        if window_size <= 0:
            raise ValueError("window_size must be positive")

        if trend_ma_window <= 0:
            raise ValueError("trend_ma_window must be positive")

        if volume_threshold_multiplier <= 0:
            raise ValueError("volume_threshold_multiplier must be positive")

        try:

            data = yf.download(
                self.ticker, period=period, multi_level_index=MULTI_LEVEL_INDEX,
                auto_adjust = AUTO_ADJUST, progress=DOWNLOAD_PROGRESS
            ).reset_index()

            if data.empty:
                raise ValueError(f"No data available for ticker: {self.ticker}")

            logger.debug(f"Downloaded {len(data)} rows of data")

            # daily bars: keep Date as a plain date (cleaner tables / Excel than midnight datetimes)
            data = pl.DataFrame(data).with_columns(pl.col("Date").cast(pl.Date))
            data = data.with_columns(
                ticker = pl.lit(self.ticker),
                mean_volume=pl.col("Volume").rolling_mean(window_size=window_size)
            )

            obv_changes = (
                pl.when(pl.col("Close") > pl.col("Close").shift(1))
                .then(pl.col("Volume"))
                .when(pl.col("Close") < pl.col("Close").shift(1))
                .then(-pl.col("Volume"))
                .otherwise(0)
            )

            data = data.with_columns(
                OBV = obv_changes.cum_sum()
            )

            data = data.with_columns([
                (pl.col("Close") > pl.col("Close").shift(1)).alias("price_up"),
                (pl.col("Close") < pl.col("Close").shift(1)).alias("price_down"),
                (pl.col("Volume") > volume_threshold_multiplier * pl.col("mean_volume")).alias("volume_up"),
                (pl.col("OBV") > pl.col("OBV").shift(1)).alias("obv_up"),
                (pl.col("OBV") <= pl.col("OBV").shift(1)).alias("obv_not_up")
            ])

            # fill nulls (first row / warm-up window) BEFORE combining the conditions
            data = data.with_columns(
                pl.col('volume_up').fill_null(False),
                pl.col('price_up').fill_null(False),
                pl.col('obv_up').fill_null(False),
                pl.col('price_down').fill_null(False),
                pl.col('obv_not_up').fill_null(False),
            )

            data = data.with_columns(
                pl.when(pl.col("price_up") & pl.col("volume_up") & pl.col("obv_up"))
                .then(1)
                .otherwise(0)
                .alias("accumulation")
            )

            data = data.with_columns(
                pl.when(pl.col("price_down") & pl.col("volume_up") & pl.col("obv_not_up"))
                .then(1)
                .otherwise(0)
                .alias("distribution")
            )

            data = data.with_columns(
                pl.col("Close").rolling_mean(window_size=trend_ma_window).alias("trend_ma")
            )

            self.df_data = data
            self.trend_ma_window = trend_ma_window
            self.df_acc = self.df_data.filter((pl.col('accumulation') == 1))
            self.df_dist =  self.df_data.filter((pl.col('distribution') == 1))

            logger.info(f"Detected {self.df_acc.height} accumulation days and {self.df_dist.height} distribution days")

        except Exception as e:
            logger.error(f"Error in detect_acc for {self.ticker}: {str(e)}", exc_info=True)
            raise

        return None

    def _create_figure(self, acc_show : bool, dist_show : bool) -> go.Figure:

        colors = PLOT_CONFIG["color_scheme"]

        fig = make_subplots(
        rows=2, cols=1,
        shared_xaxes=True,
        vertical_spacing=0.1,
        subplot_titles=(f'Accumulation analysis for {self.ticker}', 'Volume and OBV'),
            specs=[[{"secondary_y": False}], [{"secondary_y": True}]]
        )

        # First subplot -> Price and Accumulation
        fig.add_trace(
            go.Scatter(
                x=self.df_data['Date'], y=self.df_data['Close'],
                mode='lines', name='Close Price',
                line=dict(color=colors["price"])
            ), row=1, col=1
        )

        if "trend_ma" in self.df_data.columns:
            fig.add_trace(
                go.Scatter(
                    x=self.df_data['Date'], y=self.df_data['trend_ma'],
                    mode='lines', name=f'SMA {self.trend_ma_window}',
                    line=dict(color=colors["trend_ma"], dash='dash', width=1.5)
                ), row=1, col=1
            )

        if acc_show:
            fig.add_trace(
                go.Scatter(
                    x=self.df_acc['Date'],
                    y=self.df_acc['Close'],
                    mode='markers', name='Accumulation',
                    marker=dict(color=colors["accumulation"], symbol='triangle-up', size=10)
                ), row=1, col=1
            )

        if dist_show:
            fig.add_trace(
                go.Scatter(
                    x=self.df_dist['Date'],
                    y=self.df_dist['Close'],
                    mode='markers', name='Distribution',
                    marker=dict(color=colors["distribution"], symbol='triangle-down', size=10)
                ), row=1, col=1
            )

        # Second subplot -> Volume (bars) and OBV (line)
        fig.add_trace(
            go.Bar(
                x=self.df_data['Date'], y=self.df_data['Volume'],
                name='Volume', marker_color=colors["volume"]
            ), row=2, col=1
        )

        fig.add_trace(
            go.Scatter(
                x=self.df_data['Date'], y=self.df_data['OBV'],
                mode='lines', name='OBV',
                line=dict(color=colors["obv"])
            ), row=2, col=1, secondary_y=True
        )

        fig.update_layout(
            height=PLOT_CONFIG["height"],
            showlegend=True,
            title_text=f"Accumulation analysis for {self.ticker}",
            legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1)
        )
        fig.update_yaxes(title_text="Price", row=1, col=1)
        fig.update_yaxes(title_text="Volume", row=2, col=1, secondary_y=False)
        fig.update_yaxes(title_text="OBV", row=2, col=1, secondary_y=True, showgrid=False)
        fig.update_xaxes(title_text="Date", row=2, col=1)
        fig.update_xaxes(showgrid=True)
        fig.update_yaxes(showgrid=True)

        return fig

    @log_method_call
    def plot_data(
            self, acc_show : bool = PLOT_CONFIG["show_accumulation"],
            dist_show : bool = PLOT_CONFIG["show_distribution"],
            save_html : bool = PLOT_CONFIG["save_html"],
            output_dir : str = RESULTS_DIR, filename_prefix : str = 'plot_obv'
            ) -> None:
        """
        Plot price and accumulation, and plot volume and OBV. Write a html with both plots in one.

        Args:
            acc_show (bool): show accumulation markers on the price plot
            dist_show (bool): show distribution markers on the price plot
            save_html (bool): save the figure as ``<output_dir>/<filename_prefix>_<TICKER>.html``
            output_dir (str): folder for the HTML file
            filename_prefix (str): prefix of the HTML file name

        Returns:
            None
        """

        if self.df_data.is_empty():
            logger.warning(f"No data available to plot for {self.ticker}")
            print(f"No data available to plot for {self.ticker}")
            return None

        fig = self._create_figure(acc_show, dist_show)
        fig.show()

        if save_html:
            output_path = Path(output_dir)
            output_path.mkdir(exist_ok=True)
            filename = os.path.join(output_path, f'{filename_prefix}_{self.ticker}.html')
            fig.write_html(filename)
            logger.info(f"Plot saved to {_display_path(filename)}")

        return None

    def _validate_strategy_requirements(self) -> None:
        """Validate that detect_acc() has been run before calculating PnL"""
        if self.df_data is None or self.df_data.is_empty():
            raise ValueError("No data available. Run detect_acc() first.")

        if self.df_acc is None or self.df_acc.is_empty():
            raise ValueError("No accumulation signals detected.")

    def _build_date_index_map(self, df_dict: list[dict]) -> dict:
        """Build a date-to-index mapping for O(1) lookups"""
        return {d['Date']: i for i, d in enumerate(df_dict)}

    @log_execution_time
    @log_method_call
    def calc_pnl_holding(
            self, hold_period: int, bool_detect_buy : bool = BUY_ON_DETECTION_DAY, save_result : bool = True,
            output_dir : str = RESULTS_DIR, filename_prefix : str = 'results_holding'
            ) -> None:
        """
        Calculate PnL based on a holding time strategy

        Args:
            hold_period (int): number of trading days to hold each position
            bool_detect_buy (bool): True = buy at the close of the detection day, False = next day's close
            save_result (bool): save the trades to ``<output_dir>/<filename_prefix>_<TICKER>.xlsx``

        Returns:
            None
        """
        if hold_period <= 0:
            raise ValueError("hold_period must be positive")

        self._validate_strategy_requirements()

        self.hold_period = hold_period
        df_dict = self.df_data.to_dicts()
        date_index_map = self._build_date_index_map(df_dict)

        # Strategy 1: Hold time
        pnl_holding = []

        for row in self.df_acc.to_dicts():
            date_detection = row['Date']

            # find start index, date and price
            index_entry = date_index_map.get(date_detection, -1) + int(not bool_detect_buy)

            if index_entry >= len(df_dict):
                logger.warning(f"Signal on {date_detection} is on the last bar: no next-day entry available yet")
                continue

            date_buy = df_dict[index_entry]['Date']
            price_buy = df_dict[index_entry]['Close']

            # find end index, date and price
            index_sell = index_entry + hold_period
            if 0 <= index_sell < len(df_dict):
                date_sell = df_dict[index_sell]['Date']
                price_sell = df_dict[index_sell]['Close']

            else:
                index_sell = len(df_dict) - 1
                date_sell = df_dict[index_sell]['Date']
                price_sell = df_dict[index_sell]['Close']


            pnl_pu = (price_sell - price_buy)
            rate_return = pnl_pu / price_buy * 100
            pnl_holding.append({
                'date_entry': date_buy,
                'price_buy': price_buy,
                'date_sell': date_sell,
                'price_sell': price_sell,
                'PnL_pu': pnl_pu,
                'rate_return': rate_return
            })

        self.df_results_holding = pl.DataFrame(pnl_holding)

        if save_result:
            output_path = Path(output_dir)
            output_path.mkdir(exist_ok=True)
            filename = os.path.join(output_path, f'{filename_prefix}_{self.ticker}.xlsx')
            self.df_results_holding.write_excel(filename)
            logger.info(f"Holding strategy results saved to {_display_path(filename)}")

        return None

    @log_execution_time
    @log_method_call
    def calc_pnl_sl(
            self, profit_target: float, stop_loss: float, bool_detect_buy : bool = BUY_ON_DETECTION_DAY, save_result : bool = True,
            output_dir : str = RESULTS_DIR, filename_prefix : str = 'results_stop_loss'
            ) -> None:
        """
        Calculate PnL based on a stop loss strategy

        Args:
            profit_target (float): take-profit level as a decimal (0.15 = +15%)
            stop_loss (float): stop-loss level as a decimal (0.07 = -7%)
            bool_detect_buy (bool): True = buy at the close of the detection day, False = next day's close
            save_result (bool): save the trades to ``<output_dir>/<filename_prefix>_<TICKER>.xlsx``

        Returns:
            None
        """
        if not (0 < profit_target <= 1):
            raise ValueError("profit_target must be between 0 and 1 (exclusive of 0)")

        if not (0 < stop_loss <= 1):
            raise ValueError("stop_loss must be between 0 and 1 (exclusive of 0)")

        self._validate_strategy_requirements()

        self.profit_target = profit_target
        self.stop_loss = stop_loss
        df_dict = self.df_data.to_dicts()
        date_index_map = self._build_date_index_map(df_dict)
        pnl_sl= []

        for row in self.df_acc.to_dicts():
            date_detection = row['Date']

            # find start index, date and price
            index_entry = date_index_map.get(date_detection, -1) + int(not bool_detect_buy)

            if index_entry >= len(df_dict):
                logger.warning(f"Signal on {date_detection} is on the last bar: no next-day entry available yet")
                continue

            date_buy = df_dict[index_entry]['Date']
            price_buy = df_dict[index_entry]['Close']

            # entry on the last bar: nothing to evaluate yet, close it flat (same as the holding strategy)
            if index_entry == len(df_dict) - 1:
                pnl_sl.append({
                    'date_entry': date_buy,
                    'price_buy': price_buy,
                    'date_sell': date_buy,
                    'price_sell': price_buy,
                    'reason': 'End of data',
                    'PnL_pu': 0.0,
                    'rate_return': 0.0
                })
                continue

            for i in range(index_entry + 1, len(df_dict)):
                price_i = df_dict[i]['Close']
                date_sell = df_dict[i]['Date']

                pnl_pu = (price_i - price_buy)
                rate_return = pnl_pu / price_buy * 100
                reason = None

                if rate_return/100 >= profit_target:
                    reason = 'Take Profit'
                elif rate_return/100 <= -stop_loss:
                    reason = 'Stop Loss'

                if reason is not None:
                    pnl_sl.append({
                        'date_entry': date_buy,
                        'price_buy': price_buy,
                        'date_sell': date_sell,
                        'price_sell': price_i,
                        'reason': reason,
                        'PnL_pu': pnl_pu,
                        'rate_return': rate_return
                    })
                    break

                # If we arrive to the end of data
                if i == len(df_dict) - 1:
                    pnl_pu = (price_i - price_buy)
                    rate_return = pnl_pu / price_buy * 100
                    pnl_sl.append({
                        'date_entry': date_buy,
                        'price_buy': price_buy,
                        'date_sell': date_sell,
                        'price_sell': price_i,
                        'reason': 'End of data',
                        'PnL_pu': pnl_pu,
                        'rate_return': rate_return
                    })


        self.df_results_sl = pl.DataFrame(pnl_sl)

        if save_result:
            output_path = Path(output_dir)
            output_path.mkdir(exist_ok=True)
            filename = os.path.join(output_path, f'{filename_prefix}_{self.ticker}.xlsx')
            self.df_results_sl.write_excel(filename)
            logger.info(f"Stop Loss strategy results saved to {_display_path(filename)}")

        return None

    def _compute_summary_metrics(self, df: pl.DataFrame) -> dict:
        """Compute common summary metrics for a results DataFrame"""
        returns = df['rate_return']
        total_trades = df.height
        wins = df.filter(pl.col('rate_return') > 0).height
        win_rate = (wins / total_trades * 100) if total_trades > 0 else 0.0
        mean_pnl = df['PnL_pu'].mean()
        mean_rr = returns.mean()
        median_rr = returns.median()
        total_cumulative_return = returns.sum()

        # worst single-trade return (not an equity-curve drawdown)
        worst_trade = returns.min()

        # Sharpe-like ratio: mean / std
        std_rr = returns.std()
        sharpe = (mean_rr / std_rr) if std_rr and std_rr > 0 else 0.0

        return {
            'total_trades': total_trades,
            'wins': wins,
            'win_rate': win_rate,
            'mean_pnl': mean_pnl,
            'mean_rr': mean_rr,
            'median_rr': median_rr,
            'total_cumulative_return': total_cumulative_return,
            'worst_trade': worst_trade,
            'sharpe': sharpe,
        }

    def summary_holding(self) -> None:
        """
        Summary of strategy holding time, it is required to have executed calc_pnl_holding() function before
        """
        if self.df_results_holding.is_empty():
            logger.warning("No holding strategy results available")
            print("No holding strategy results. Run calc_pnl_holding() first.")
            return None

        df_aux = self.df_results_holding
        m = self._compute_summary_metrics(df_aux)

        print(f"====== STRATEGY 1: HOLDING {self.hold_period} DAYS FOR {self.ticker} ======")
        print(f"Total Trades: {m['total_trades']}")
        print(f"Win Rate: {m['win_rate']:.2f}%")
        print(f"Mean PnL per unit: {m['mean_pnl']:.2f}")
        print(f"Mean Rate of Return: {m['mean_rr']:.2f}%")
        print(f"Median Rate of Return: {m['median_rr']:.2f}%")
        print(f"Total Cumulative Return: {m['total_cumulative_return']:.2f}%")
        print(f"Worst Trade: {m['worst_trade']:.2f}%")
        print(f"Sharpe-like Ratio: {m['sharpe']:.2f}")
        print(f"Number of Successes: {m['wins']} of {m['total_trades']}")
        print("Details:")
        with pl.Config(tbl_rows=df_aux.height+1):
            print(df_aux)

        logger.info("Holding strategy summary calculated")

        return None

    def summary_sl(self) -> None:
        """
        Summary of strategy stop loss, it is required to have executed calc_pnl_sl() function before
        """
        if self.df_results_sl is None or self.df_results_sl.is_empty():
            logger.warning("No stop loss strategy results available")
            print("No stop loss strategy results. Run calc_pnl_sl() first.")
            return None

        df_aux = self.df_results_sl
        m = self._compute_summary_metrics(df_aux)
        tp_count = df_aux.filter(pl.col('reason') == 'Take Profit').height
        sl_count = df_aux.filter(pl.col('reason') == 'Stop Loss').height
        eod_count = df_aux.filter(pl.col('reason') == 'End of data').height

        # Average holding period
        if 'date_entry' in df_aux.columns and 'date_sell' in df_aux.columns:
            holding_days = df_aux.with_columns(
                (pl.col('date_sell').cast(pl.Date) - pl.col('date_entry').cast(pl.Date)).dt.total_days().alias('hold_days')
            )['hold_days']
            avg_hold = holding_days.mean()
        else:
            avg_hold = None

        print(f"====== STRATEGY 2: PT {self.profit_target:.2%} / SL {self.stop_loss:.2%} FOR {self.ticker} ======")
        print(f"Total Trades: {m['total_trades']}")
        print(f"Win Rate: {m['win_rate']:.2f}%")
        print(f"Mean PnL per unit: {m['mean_pnl']:.2f}")
        print(f"Mean Rate of Return: {m['mean_rr']:.2f}%")
        print(f"Median Rate of Return: {m['median_rr']:.2f}%")
        print(f"Total Cumulative Return: {m['total_cumulative_return']:.2f}%")
        print(f"Worst Trade: {m['worst_trade']:.2f}%")
        print(f"Sharpe-like Ratio: {m['sharpe']:.2f}")
        if avg_hold is not None:
            print(f"Average Holding Period: {avg_hold:.1f} days")
        print(f"Take Profit: {tp_count}")
        print(f"Stop Loss: {sl_count}")
        if eod_count > 0:
            print(f"End of Data: {eod_count}")
        print("Details:")
        with pl.Config(tbl_rows=df_aux.height+1):
            print(df_aux)
        logger.info("Stop loss strategy summary calculated")

        return None
