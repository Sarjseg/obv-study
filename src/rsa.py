"""
Main class and function to make the Relative Strength (RS) study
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
from config import (
    DEFAULT_PERIOD, DEFAULT_BENCHMARK, DEFAULT_RS_MA_WINDOW,
    RS_PLOT_CONFIG, AUTO_ADJUST, MULTI_LEVEL_INDEX, DOWNLOAD_PROGRESS,
    RS_BUY_ON_DETECTION_DAY, RESULTS_DIR
)
from src.utils import get_logger, log_execution_time, log_method_call

logger = get_logger(__name__)


class StockAnalyzerRS:
    def __init__(self, ticker: str, benchmark: str = DEFAULT_BENCHMARK):
        if not ticker or not isinstance(ticker, str):
            raise ValueError("Ticker must be a non-empty string")
        if not benchmark or not isinstance(benchmark, str):
            raise ValueError("Benchmark must be a non-empty string")
        self.ticker = ticker.upper()
        self.benchmark = benchmark.upper()
        self.df_data: pl.DataFrame = pl.DataFrame()
        self.df_breakout: pl.DataFrame = pl.DataFrame()
        self.df_breakdown: pl.DataFrame = pl.DataFrame()
        self.df_results_holding: pl.DataFrame = pl.DataFrame()
        self.df_results_sl: pl.DataFrame = pl.DataFrame()
        self.hold_period: int | None = None
        self.profit_target: float | None = None
        self.stop_loss: float | None = None

        logger.info(f"Initialized StockAnalyzerRS for ticker: {self.ticker}, benchmark: {self.benchmark}")

    @log_execution_time
    @log_method_call
    def detect_rs(self, period: str = DEFAULT_PERIOD, rs_ma_window: int = DEFAULT_RS_MA_WINDOW) -> None:
        """
        Download data for ticker and benchmark, calculate RS ratio and detect breakout/breakdown signals.

        Args:
            period (str): period time for stock data (e.g., '1y', '6mo').
            rs_ma_window (int): moving average window for RS ratio
        Returns:
            None
        """
        try:
            # Download stock data
            stock_data = yf.download(
                self.ticker, period=period, multi_level_index=MULTI_LEVEL_INDEX,
                auto_adjust=AUTO_ADJUST, progress=DOWNLOAD_PROGRESS
            ).reset_index()

            if stock_data.empty:
                raise ValueError(f"No data available for ticker: {self.ticker}")

            # Download benchmark data
            bench_data = yf.download(
                self.benchmark, period=period, multi_level_index=MULTI_LEVEL_INDEX,
                auto_adjust=AUTO_ADJUST, progress=DOWNLOAD_PROGRESS
            ).reset_index()

            if bench_data.empty:
                raise ValueError(f"No data available for benchmark: {self.benchmark}")

            logger.debug(f"Downloaded {len(stock_data)} rows for {self.ticker}, {len(bench_data)} rows for {self.benchmark}")

            # Convert to polars
            df_stock = pl.DataFrame(stock_data).select([
                pl.col("Date"),
                pl.col("Close").alias("Close_stock")
            ])
            df_bench = pl.DataFrame(bench_data).select([
                pl.col("Date"),
                pl.col("Close").alias("Close_bench")
            ])

            # Inner join on Date
            data = df_stock.join(df_bench, on="Date", how="inner")

            if data.is_empty():
                raise ValueError("No overlapping dates between stock and benchmark data")

            # Add metadata columns
            data = data.with_columns(
                ticker=pl.lit(self.ticker),
                benchmark=pl.lit(self.benchmark)
            )

            # Calculate normalized RS ratio: (stock/stock[0]) / (benchmark/benchmark[0])
            first_stock = data["Close_stock"][0]
            first_bench = data["Close_bench"][0]

            data = data.with_columns(
                RS_ratio=((pl.col("Close_stock") / first_stock) / (pl.col("Close_bench") / first_bench))
            )

            # RS moving average
            data = data.with_columns(
                RS_MA=pl.col("RS_ratio").rolling_mean(window_size=rs_ma_window)
            )

            # Detect crossover signals
            data = data.with_columns([
                (pl.col("RS_ratio") > pl.col("RS_MA")).alias("rs_above_ma"),
                (pl.col("RS_ratio").shift(1) <= pl.col("RS_MA").shift(1)).alias("rs_was_below_ma"),
                (pl.col("RS_ratio") < pl.col("RS_MA")).alias("rs_below_ma"),
                (pl.col("RS_ratio").shift(1) >= pl.col("RS_MA").shift(1)).alias("rs_was_above_ma"),
            ])

            # Fill nulls from shift
            data = data.with_columns(
                pl.col("rs_above_ma").fill_null(False),
                pl.col("rs_was_below_ma").fill_null(False),
                pl.col("rs_below_ma").fill_null(False),
                pl.col("rs_was_above_ma").fill_null(False),
            )

            # Breakout: RS crosses above MA (was below, now above)
            data = data.with_columns(
                pl.when(pl.col("rs_above_ma") & pl.col("rs_was_below_ma"))
                .then(1)
                .otherwise(0)
                .alias("breakout")
            )

            # Breakdown: RS crosses below MA (was above, now below)
            data = data.with_columns(
                pl.when(pl.col("rs_below_ma") & pl.col("rs_was_above_ma"))
                .then(1)
                .otherwise(0)
                .alias("breakdown")
            )

            self.df_data = data
            self.df_breakout = self.df_data.filter(pl.col("breakout") == 1)
            self.df_breakdown = self.df_data.filter(pl.col("breakdown") == 1)

            logger.info(f"Detected {self.df_breakout.height} breakout signals and {self.df_breakdown.height} breakdown signals")

        except Exception as e:
            logger.error(f"Error in detect_rs for {self.ticker}: {str(e)}", exc_info=True)

        return None

    def _create_figure(self, breakout_show: bool, breakdown_show: bool) -> go.Figure:

        colors = RS_PLOT_CONFIG["color_scheme"]

        fig = make_subplots(
            rows=2, cols=1,
            shared_xaxes=True,
            vertical_spacing=0.1,
            subplot_titles=(f'Price and RS signals for {self.ticker}', f'RS Ratio vs {self.benchmark}'),
            specs=[[{"secondary_y": False}], [{"secondary_y": False}]]
        )

        # First subplot -> Price and signal markers
        fig.add_trace(
            go.Scatter(
                x=self.df_data['Date'], y=self.df_data['Close_stock'],
                mode='lines', name='Close Price',
                line=dict(color=colors["price"])
            ), row=1, col=1
        )

        if breakout_show:
            fig.add_trace(
                go.Scatter(
                    x=self.df_breakout['Date'],
                    y=self.df_breakout['Close_stock'],
                    mode='markers', name='Breakout',
                    marker=dict(color=colors["breakout"], symbol='triangle-up', size=10)
                ), row=1, col=1
            )

        if breakdown_show:
            fig.add_trace(
                go.Scatter(
                    x=self.df_breakdown['Date'],
                    y=self.df_breakdown['Close_stock'],
                    mode='markers', name='Breakdown',
                    marker=dict(color=colors["breakdown"], symbol='triangle-down', size=10)
                ), row=1, col=1
            )

        # Second subplot -> RS Ratio and RS MA
        fig.add_trace(
            go.Scatter(
                x=self.df_data['Date'], y=self.df_data['RS_ratio'],
                mode='lines', name='RS Ratio',
                line=dict(color=colors["rs_ratio"])
            ), row=2, col=1
        )

        fig.add_trace(
            go.Scatter(
                x=self.df_data['Date'], y=self.df_data['RS_MA'],
                mode='lines', name='RS MA',
                line=dict(color=colors["rs_ma"], dash='dash')
            ), row=2, col=1
        )

        # Horizontal line at y=1 (stock matches benchmark performance)
        fig.add_hline(y=1, line_dash="solid", line_color="black", line_width=1, row=2, col=1)

        fig.update_layout(
            height=RS_PLOT_CONFIG["height"],
            showlegend=True,
            title_text=f"Relative Strength analysis for {self.ticker} vs {self.benchmark}",
            legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1)
        )
        fig.update_yaxes(title_text="Price", row=1, col=1)
        fig.update_yaxes(title_text="RS Ratio", row=2, col=1)
        fig.update_xaxes(title_text="Date", row=2, col=1)
        fig.update_xaxes(showgrid=True)
        fig.update_yaxes(showgrid=True)

        return fig

    @log_method_call
    def plot_data(
            self, breakout_show: bool = True, breakdown_show: bool = True, save_html: bool = True,
            output_dir: str = RESULTS_DIR, filename_prefix: str = 'plot_rs'
            ) -> None:
        """
        Plot price with RS signals, and RS ratio with MA. Write html with both plots.

        Args:
            breakout_show (bool): show breakout markers on plot
            breakdown_show (bool): show breakdown markers on plot
            save_html (bool): save the plot as html
            output_dir (str): output directory
            filename_prefix (str): prefix for the filename

        Returns:
            None
        """

        if self.df_data.is_empty():
            logger.warning(f"No data available to plot for {self.ticker}")
            print(f"No data available to plot for {self.ticker}")
            return None

        fig = self._create_figure(breakout_show, breakdown_show)
        fig.show()

        if save_html:
            output_path = Path(output_dir)
            output_path.mkdir(exist_ok=True)
            filename = os.path.join(output_path, f'{filename_prefix}_{self.ticker}.html')
            fig.write_html(filename)
            logger.info(f"Plot saved to {output_path}")

        return None

    def _validate_strategy_requirements(self) -> None:
        """Validate that detect_rs() has been run before calculating PnL"""
        if self.df_data is None or self.df_data.is_empty():
            raise ValueError("No data available. Run detect_rs() first.")

        if self.df_breakout is None or self.df_breakout.is_empty():
            raise ValueError("No breakout signals detected.")

    @log_execution_time
    @log_method_call
    def calc_pnl_holding(
            self, hold_period: int, bool_detect_buy: bool = RS_BUY_ON_DETECTION_DAY, save_results: bool = True,
            output_dir: str = RESULTS_DIR, filename_prefix: str = 'results_rs_holding'
            ) -> None:
        """
        Calculate PnL based on a holding time strategy using RS breakout signals

        Args:
            hold_period (int): number of holding days
            bool_detect_buy (bool): buy on detection day or next day
            save_results (bool): save results to excel
            output_dir (str): output directory
            filename_prefix (str): prefix for the filename

        Returns:
            None
        """
        self._validate_strategy_requirements()

        if hold_period <= 0:
            raise ValueError("hold_period must be positive")

        self.hold_period = hold_period
        df_dict = self.df_data.to_dicts()

        pnl_holding = []

        for row in self.df_breakout.to_dicts():
            date_detection = row['Date']

            # find start index, date and price
            index_entry = next((i for i, d in enumerate(df_dict) if d['Date'] == date_detection), -1) + int(not bool_detect_buy)

            if index_entry >= len(df_dict):
                print("Breakout detected for tomorrow, not shown today")
                continue

            date_buy = df_dict[index_entry]['Date']
            price_buy = df_dict[index_entry]['Close_stock']

            # find end index, date and price
            index_sell = index_entry + hold_period
            if 0 <= index_sell < len(df_dict):
                date_sell = df_dict[index_sell]['Date']
                price_sell = df_dict[index_sell]['Close_stock']
            else:
                date_sell = df_dict[len(df_dict) - 1]['Date']
                price_sell = df_dict[len(df_dict) - 1]['Close_stock']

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

        if save_results:
            output_path = Path(output_dir)
            output_path.mkdir(exist_ok=True)
            filename = os.path.join(output_path, f'{filename_prefix}_{self.ticker}.xlsx')
            self.df_results_holding.write_excel(filename)
            logger.info(f"RS Holding strategy results saved to {output_path}")

        return None

    @log_execution_time
    @log_method_call
    def calc_pnl_sl(
            self, profit_target: float, stop_loss: float, bool_detect_buy: bool = RS_BUY_ON_DETECTION_DAY, save_results: bool = True,
            output_dir: str = RESULTS_DIR, filename_prefix: str = 'results_rs_stop_loss'
            ) -> None:
        """
        Calculate PnL based on a stop loss strategy using RS breakout signals

        Args:
            profit_target (float): percentage of desired earning at max
            stop_loss (float): percentage of desired loss at max
            bool_detect_buy (bool): buy on detection day or next day
            save_results (bool): save results to excel
            output_dir (str): output directory
            filename_prefix (str): prefix for the filename

        Returns:
            None
        """
        self._validate_strategy_requirements()

        if stop_loss < 0:
            raise ValueError("Stop loss value must be 0 or positive, negative value added on code.")

        self.profit_target = profit_target
        self.stop_loss = stop_loss
        df_dict = self.df_data.to_dicts()
        pnl_sl = []

        for row in self.df_breakout.to_dicts():
            date_detection = row['Date']

            # find start index, date and price
            index_entry = next((i for i, d in enumerate(df_dict) if d['Date'] == date_detection), -1) + int(not bool_detect_buy)

            if index_entry >= len(df_dict):
                print("Breakout detected for tomorrow, not shown today")
                continue

            date_buy = df_dict[index_entry]['Date']
            price_buy = df_dict[index_entry]['Close_stock']

            for i in range(index_entry + 1, len(df_dict)):
                price_i = df_dict[i]['Close_stock']
                day_sell = df_dict[i]['Date']

                pnl_pu = (price_i - price_buy)
                rate_return = pnl_pu / price_buy * 100
                reason = None

                if rate_return / 100 >= profit_target:
                    reason = 'Take Profit'
                elif rate_return / 100 <= -stop_loss:
                    reason = 'Stop Loss'

                if reason is not None:
                    pnl_sl.append({
                        'date_entry': date_buy,
                        'price_buy': price_buy,
                        'day_sell': day_sell,
                        'price_sell': price_i,
                        'reason': reason,
                        'PnL_pu': pnl_pu,
                        'rate_return': rate_return
                    })
                    break

                # If we arrive to the end of data
                if i == len(df_dict) - 1:
                    pnl_pu = (price_i - price_buy)
                    rate_return = (price_i - price_buy) / price_buy
                    pnl_sl.append({
                        'date_entry': date_buy,
                        'price_buy': price_buy,
                        'day_sell': day_sell,
                        'price_sell': price_i,
                        'reason': 'End of data',
                        'PnL_pu': pnl_pu,
                        'rate_return': rate_return
                    })

        self.df_results_sl = pl.DataFrame(pnl_sl)

        if save_results:
            output_path = Path(output_dir)
            output_path.mkdir(exist_ok=True)
            filename = os.path.join(output_path, f'{filename_prefix}_{self.ticker}.xlsx')
            self.df_results_sl.write_excel(filename)
            logger.info(f"RS Stop Loss strategy results saved to {output_path}")

        return None

    def summary_holding(self) -> None:
        """
        Summary of strategy holding time, it is required to have executed calc_pnl_holding() function before
        """
        if self.df_results_holding.is_empty():
            logger.warning("No holding strategy results available")
            print("No holding strategy results. Run calc_pnl_holding() first.")
            return None

        df_aux = self.df_results_holding
        print(f"Strategy 1: holding {self.hold_period} days for {self.ticker} (benchmark: {self.benchmark})")
        mean_pnl_pu = df_aux['PnL_pu'].mean()
        mean_rr = df_aux['rate_return'].mean()
        success = df_aux.filter(pl.col('rate_return') > 0).height
        print(f"Mean PnL per unit: {mean_pnl_pu:.2f}")
        print(f"Mean rate of return: {mean_rr:.2f}")
        print(f"Number of successes: {success} de {df_aux.height}")
        print("Details:")
        with pl.Config(tbl_rows=df_aux.height + 1):
            print(df_aux)

        logger.info(f"RS Holding strategy summary calculated")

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
        print(f"Strategy 2: profit target {self.profit_target:.2%}, stop loss {self.stop_loss:.2%} for {self.ticker} (benchmark: {self.benchmark})")
        mean_pnl_pu = df_aux['PnL_pu'].mean()
        mean_rr = df_aux['rate_return'].mean()
        tp_count = df_aux.filter(pl.col('reason') == 'Take Profit').height
        sl_count = df_aux.filter(pl.col('reason') == 'Stop Loss').height

        print(f"Mean PnL per unit: {mean_pnl_pu:.2f}")
        print(f"Mean rate of return: {mean_rr:.2f}")
        print(f"Operations 'Take Profit' ({self.profit_target:.2%}%): {tp_count}")
        print(f"Operations 'Stop Loss' ({self.stop_loss:.2%}%): {sl_count}")
        print("Details:")
        with pl.Config(tbl_rows=df_aux.height + 1):
            print(df_aux)
        logger.info(f"RS Stop loss strategy summary calculated")

        return None
