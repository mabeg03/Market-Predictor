# TradeDeck ML Predictor v2

## Included

- Daily OHLCV ingestion from Yahoo Finance or a user-supplied Kaggle/other CSV.
- Separate 1, 5 and 20 trading-session classifiers.
- Candidate models: Random Forest, Extra Trees and HistGradientBoosting; XGBoost and LightGBM are automatically included when installed.
- Purged expanding-window model comparison on the development period. Model selection uses only development-fold out-of-fold Brier scores.
- Final chronological holdout metrics are computed after model selection and are not used to select models.
- Non-overlapping long/flat holdout backtest with configurable transaction costs, a buy-and-hold benchmark, exposure, trade count, win rate, total return, max drawdown and Sharpe estimate.
- Zero/missing volume is supported for spot FX; price rows are not discarded because volume is unavailable.

## Install

From `server/`:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements-ml.txt
```

Optional advanced boosters (the core engine works without these):

```powershell
python -m pip install xgboost lightgbm
```

On Windows, ensure Node invokes the same interpreter as the virtual environment. In the same terminal used to start Node:

```powershell
$env:PYTHON_BIN = (Resolve-Path ".\.venv\Scripts\python.exe").Path
npm start
```

If `.venv` is in the project root rather than `server/`, use `..\.venv\Scripts\python.exe` instead.

## Run

```powershell
python .\ml_predictor.py AAPL
python .\ml_predictor.py EURUSD=X --cost-bps 10
```

The API remains `POST /api/predict` with `{ "symbol": "AAPL" }`. It returns all three horizons. Restart the Node process after changing Python code; cached API results may remain for up to 15 minutes.

## Kaggle CSV training/evaluation

```powershell
python .\ml_predictor.py AAPL --csv .\datasets\AAPL.csv --cost-bps 10
```

CSV needs `Date, Open, High, Low, Close`; `Volume` is optional and defaults to zero. Ensure the dataset is licensed for your use, contains one instrument, has no future-derived columns, and is correctly adjusted for splits/dividends. This project does not automatically download a Kaggle dataset; supply the CSV you have downloaded.

## Interpretation and limitations

- The holdout is chronological and excluded from model selection. A horizon-sized purge is applied at the development/holdout boundary and within expanding-window folds to reduce overlapping-label leakage.
- `walkForwardAccuracy` is development-only out-of-fold accuracy for the selected ensemble; `validation` metrics are from the final untouched holdout.
- Backtest samples are spaced by the forecast horizon to avoid overlapping forward returns. It is a long/flat simulation: BUY enters long, HOLD/SELL remains in cash. It does not model short selling, spreads, taxes, funding, market impact, execution latency or intraday stops.
- `cost-bps` is an assumed one-way cost; the report deducts twice that amount for a completed round trip. Actual costs vary substantially by asset, broker, venue and liquidity.
- Probabilities are not calibrated probabilities. A 60% model estimate must not be interpreted as a verified 60% real-world chance.
- Daily horizons are trading sessions, not calendar days. Yahoo Finance coverage and symbol conventions vary by instrument.
- A high historical metric can be caused by regime effects, sample composition or residual data issues. Inspect class balance, baselines, sample counts and repeated out-of-sample performance before relying on results.
