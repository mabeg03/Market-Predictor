# TradeDeck ML Ensemble v3

This upgrade extends the existing TradeDeck project with three coordinated improvements:

1. **Prediction research:** additional market-regime/trend/volatility features, development-only out-of-fold model selection, and Platt probability calibration trained only on development OOF predictions. The final chronological holdout remains separate.
2. **Backtesting:** non-overlapping horizon intervals, long/flat positions, separate entry/exit probability thresholds, and one-way transaction costs charged only when positions change. Results include strategy and buy/hold returns, drawdown, exposure, trade count, win rate, and an annualized Sharpe estimate.
3. **Prediction tracking/dashboard:** new forecasts are saved to `server/prediction_log.json`; the UI shows recent forecasts and settled outcomes. Outcomes can be refreshed using subsequent Yahoo Finance daily closes.

## Install and run on Windows

From the project root:

```powershell
cd server
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements-ml.txt
python -m pip install xgboost lightgbm
npm install
$env:PYTHON_BIN = (Resolve-Path ".\.venv\Scripts\python.exe").Path
npm start
```

If `.venv` already exists, do not recreate it; activate it and install the requirements.

In a second terminal, test the API:

```powershell
Invoke-RestMethod `
  -Uri "http://localhost:4000/api/predict" `
  -Method POST `
  -ContentType "application/json" `
  -Body '{"symbol":"AAPL"}' | ConvertTo-Json -Depth 15
```

Run the frontend from another terminal:

```powershell
cd client
npm install
$env:VITE_API_BASE = "http://localhost:4000"
npm run dev
```

## New endpoints

- `GET /api/predictions/history?limit=50` — recent saved prediction records.
- `POST /api/predictions/settle` — checks whether saved 1/5/20 trading-day horizons have elapsed and records actual return/directional correctness when data is available.

`POST /api/predict` continues to return all three horizons. New non-cached forecasts are automatically appended to the prediction log.

## Important methodology notes

- Calibration is fitted on development out-of-fold predictions, then assessed on the untouched chronological holdout. Calibration can drift and should be monitored; it is not proof that probabilities are perfectly calibrated.
- Model comparisons are based on historical development folds. Model selection can still overfit the development sample.
- The backtest is a research simulation, not a broker execution simulator. It does not model intraday fills, spread variation, borrow costs, taxes, market impact, partial fills, or corporate-action execution details.
- Outcome tracking uses Yahoo Finance daily closes and marks results pending until enough subsequent trading sessions exist.
- Do not interpret a signal as an instruction to trade. Historical performance does not guarantee future results.
