"""Leakage-aware multi-horizon ML predictor and backtester for TradeDeck.

Data sources:
- Yahoo Finance daily OHLCV by default.
- User-provided Kaggle/other CSV via --csv (Date, Open, High, Low, Close,
  Volume; volume may be zero or unavailable for instruments such as spot FX).

Model selection is performed only on purged, expanding-window folds inside the
training/development period. The final chronological holdout is untouched until
final evaluation. The backtest is a non-overlapping long/flat simulation, not a
live-trading guarantee.
"""
import argparse
import json
import sys
import warnings
from pathlib import Path

import numpy as np
import pandas as pd

warnings.filterwarnings("ignore")

FEATURES = [
    "ret_1", "ret_2", "ret_5", "ret_10", "ret_20", "log_volume_change",
    "range_pct", "close_location", "volatility_5", "volatility_10",
    "volatility_20", "rsi_14", "macd_pct", "macd_signal_pct",
    "ema_10_gap", "ema_20_gap", "ema_50_gap", "sma_20_gap", "sma_50_gap",
    "atr_pct", "volume_z20", "momentum_10", "momentum_20",
    "trend_20_50", "volatility_ratio", "drawdown_60", "gap_pct",
    "range_mean_10", "return_skew_20",
]


def load_data(symbol, csv_path=None, period="5y"):
    if csv_path:
        df = pd.read_csv(csv_path)
        df.columns = [str(c).strip().lower().replace(" ", "_") for c in df.columns]
        if "adj_close" in df and "close" not in df:
            df["close"] = df["adj_close"]
        required = ["date", "open", "high", "low", "close"]
        missing = [c for c in required if c not in df]
        if missing:
            raise ValueError("CSV missing columns: " + ", ".join(missing))
        if "volume" not in df:
            df["volume"] = 0.0
        df["date"] = pd.to_datetime(df["date"], errors="coerce", utc=True)
        df = df.set_index("date")
    else:
        import yfinance as yf
        raw = yf.download(symbol, period=period, interval="1d", auto_adjust=True,
                          progress=False, threads=False)
        if raw is None or raw.empty:
            raise ValueError(f"No daily market history returned for {symbol}")
        if isinstance(raw.columns, pd.MultiIndex):
            raw.columns = raw.columns.get_level_values(0)
        df = raw.rename(columns=str.lower)
    df = df[["open", "high", "low", "close", "volume"]].copy()
    for c in df.columns:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df = df[~df.index.duplicated(keep="last")].sort_index().dropna(subset=["close"])
    df = df[df["close"] > 0]
    # Missing/zero volume is valid for spot FX. Preserve price rows and use
    # neutral volume features rather than dropping the whole instrument.
    df["volume"] = df["volume"].fillna(0).clip(lower=0)
    return df


def make_features(df):
    x = pd.DataFrame(index=df.index)
    close, high, low, volume = df.close, df.high, df.low, df.volume.fillna(0)
    for n in [1, 2, 5, 10, 20]:
        x[f"ret_{n}"] = close.pct_change(n)
    x["log_volume_change"] = np.log1p(volume).diff().replace([np.inf, -np.inf], np.nan).fillna(0)
    x["range_pct"] = (high - low) / close
    x["close_location"] = ((close - low) - (high - close)) / (high - low).replace(0, np.nan)
    returns = close.pct_change()
    for n in [5, 10, 20]:
        x[f"volatility_{n}"] = returns.rolling(n).std() * np.sqrt(252)
    delta = close.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean()
    loss = -delta.clip(upper=0).ewm(alpha=1 / 14, adjust=False).mean()
    rs = gain / loss.replace(0, np.nan)
    x["rsi_14"] = 100 - (100 / (1 + rs))
    ema12, ema26 = close.ewm(span=12, adjust=False).mean(), close.ewm(span=26, adjust=False).mean()
    macd = ema12 - ema26
    x["macd_pct"] = macd / close
    x["macd_signal_pct"] = macd.ewm(span=9, adjust=False).mean() / close
    for n in [10, 20, 50]:
        x[f"ema_{n}_gap"] = close / close.ewm(span=n, adjust=False).mean() - 1
    for n in [20, 50]:
        x[f"sma_{n}_gap"] = close / close.rolling(n).mean() - 1
    prev = close.shift(1)
    tr = pd.concat([(high - low), (high - prev).abs(), (low - prev).abs()], axis=1).max(axis=1)
    x["atr_pct"] = tr.rolling(14).mean() / close
    vol_mean, vol_std = volume.rolling(20).mean(), volume.rolling(20).std()
    x["volume_z20"] = ((volume - vol_mean) / vol_std.replace(0, np.nan))
    x["volume_z20"] = x["volume_z20"].replace([np.inf, -np.inf], np.nan).fillna(0)
    x["momentum_10"] = close / close.shift(10) - 1
    x["momentum_20"] = close / close.shift(20) - 1
    x["trend_20_50"] = close.rolling(20).mean() / close.rolling(50).mean() - 1
    x["volatility_ratio"] = x["volatility_5"] / x["volatility_20"].replace(0, np.nan)
    x["drawdown_60"] = close / close.rolling(60).max() - 1
    x["gap_pct"] = (df.open - close.shift(1)) / close.shift(1)
    x["range_mean_10"] = x["range_pct"].rolling(10).mean()
    x["return_skew_20"] = returns.rolling(20).skew()
    return x.replace([np.inf, -np.inf], np.nan)


def model_factories():
    """Return available diverse classifiers; optional boosters are auto-detected."""
    from sklearn.ensemble import ExtraTreesClassifier, RandomForestClassifier, HistGradientBoostingClassifier
    from sklearn.impute import SimpleImputer
    from sklearn.pipeline import make_pipeline

    factories = {
        "RandomForest": lambda: make_pipeline(SimpleImputer(strategy="median"), RandomForestClassifier(
            n_estimators=180, max_depth=8, min_samples_leaf=8, max_features="sqrt",
            class_weight="balanced_subsample", n_jobs=2, random_state=42)),
        "ExtraTrees": lambda: make_pipeline(SimpleImputer(strategy="median"), ExtraTreesClassifier(
            n_estimators=180, max_depth=9, min_samples_leaf=7, max_features="sqrt",
            class_weight="balanced", n_jobs=2, random_state=43)),
        "HistGradientBoosting": lambda: make_pipeline(SimpleImputer(strategy="median"), HistGradientBoostingClassifier(
            max_iter=120, learning_rate=0.04, max_leaf_nodes=12, l2_regularization=2.0,
            random_state=44)),
    }
    try:
        from xgboost import XGBClassifier
        factories["XGBoost"] = lambda: make_pipeline(SimpleImputer(strategy="median"), XGBClassifier(
            n_estimators=160, max_depth=3, learning_rate=0.035, subsample=0.85,
            colsample_bytree=0.85, reg_lambda=3.0, eval_metric="logloss",
            n_jobs=2, random_state=45))
    except Exception:
        pass
    try:
        from lightgbm import LGBMClassifier
        factories["LightGBM"] = lambda: make_pipeline(SimpleImputer(strategy="median"), LGBMClassifier(
            n_estimators=160, learning_rate=0.035, num_leaves=12, max_depth=-1,
            subsample=0.85, colsample_bytree=0.85, reg_lambda=2.0,
            verbosity=-1, n_jobs=2, random_state=46))
    except Exception:
        pass
    return factories


def positive_probability(model, X):
    classes = list(model.classes_)
    if 1 not in classes:
        return np.zeros(len(X), dtype=float)
    return model.predict_proba(X)[:, classes.index(1)]


def metric_pack(y_true, probs):
    from sklearn.metrics import (accuracy_score, balanced_accuracy_score, precision_score,
        recall_score, f1_score, roc_auc_score, brier_score_loss, log_loss)
    y_true = np.asarray(y_true, dtype=int)
    probs = np.clip(np.asarray(probs, dtype=float), 1e-6, 1 - 1e-6)
    pred = (probs >= 0.5).astype(int)
    out = {
        "accuracy": round(float(accuracy_score(y_true, pred)) * 100, 2),
        "balancedAccuracy": round(float(balanced_accuracy_score(y_true, pred)) * 100, 2),
        "precision": round(float(precision_score(y_true, pred, zero_division=0)) * 100, 2),
        "recall": round(float(recall_score(y_true, pred, zero_division=0)) * 100, 2),
        "f1": round(float(f1_score(y_true, pred, zero_division=0)) * 100, 2),
        "brierScore": round(float(brier_score_loss(y_true, probs)), 4),
        "logLoss": round(float(log_loss(y_true, probs, labels=[0, 1])), 4),
    }
    try:
        out["rocAuc"] = round(float(roc_auc_score(y_true, probs)) * 100, 2)
    except Exception:
        out["rocAuc"] = None
    return out


def backtest_long_flat(y_true_returns, probabilities, horizon, cost_bps=10.0,
                       entry_threshold=0.55, exit_threshold=0.48):
    """Non-overlapping long/flat simulation with costs charged on position changes.

    Each observation represents one horizon-length holding interval. The strategy
    enters at entry_threshold and remains long until probability falls below the
    lower exit threshold. A one-way cost is charged on each entry/exit transition.
    """
    returns = np.asarray(y_true_returns, dtype=float)
    probs = np.asarray(probabilities, dtype=float)
    stride = max(1, int(horizon))
    returns, probs = returns[::stride], probs[::stride]
    one_way_cost = float(cost_bps) / 10000.0
    positions = np.zeros(len(probs), dtype=int)
    prior = 0
    switches = np.zeros(len(probs), dtype=bool)
    entries = 0
    for i, probability in enumerate(probs):
        if prior == 0 and probability >= entry_threshold:
            current = 1
            entries += 1
        elif prior == 1 and probability < exit_threshold:
            current = 0
        else:
            current = prior
        switches[i] = current != prior
        positions[i] = current
        prior = current
    # Close any open position at the end of the test window.
    strategy = positions * returns
    strategy = strategy - switches.astype(float) * one_way_cost
    if len(positions) and positions[-1] == 1:
        strategy[-1] -= one_way_cost
    strategy = np.maximum(strategy, -0.999)
    equity = np.cumprod(1.0 + strategy) if len(strategy) else np.array([])
    peaks = np.maximum.accumulate(np.r_[1.0, equity])[1:] if len(equity) else np.array([])
    drawdowns = equity / peaks - 1.0 if len(equity) else np.array([])
    std = float(np.std(strategy, ddof=1)) if len(strategy) > 1 else 0.0
    sharpe = (float(np.mean(strategy)) / std * np.sqrt(252.0 / stride)) if std > 0 else None
    total = float(np.prod(1.0 + strategy) - 1.0) if len(strategy) else 0.0
    benchmark = float(np.prod(1.0 + returns) - 1.0) if len(returns) else 0.0
    active = strategy[positions == 1]
    return {
        "method": "Non-overlapping long/flat; hysteresis entry/exit; costs on position changes",
        "oneWayCostBps": round(float(cost_bps), 2),
        "entryProbability": round(float(entry_threshold), 3),
        "exitProbability": round(float(exit_threshold), 3),
        "observations": int(len(strategy)),
        "trades": int(entries),
        "exposurePct": round(float(positions.mean() * 100), 2) if len(positions) else 0.0,
        "winRatePct": round(float((active > 0).mean() * 100), 2) if len(active) else None,
        "strategyReturnPct": round(total * 100, 3),
        "buyHoldBenchmarkReturnPct": round(benchmark * 100, 3),
        "maxDrawdownPct": round(float(drawdowns.min() * 100), 3) if len(drawdowns) else 0.0,
        "annualizedSharpe": round(sharpe, 3) if sharpe is not None else None,
        "finalPositionOpen": bool(len(positions) and positions[-1] == 1),
    }


def fit_predict_horizon(features, close, horizon, cost_bps=10.0):
    from sklearn.model_selection import TimeSeriesSplit
    target_return = close.shift(-horizon) / close - 1
    usable = features.dropna(subset=FEATURES).index.intersection(target_return.dropna().index)
    if len(usable) < 320:
        raise ValueError(f"Insufficient clean history ({len(usable)} rows); need at least 320")
    X = features.loc[usable, FEATURES]
    y_returns = target_return.loc[usable].astype(float)
    y = (y_returns > 0).astype(int)

    # Reserve a final chronological holdout. Purge horizon observations at the
    # boundary because their forward labels would overlap the holdout period.
    split = max(int(len(X) * 0.8), 220)
    split = min(split, len(X) - 45)
    dev_end = max(180, split - horizon)
    X_dev, y_dev = X.iloc[:dev_end], y.iloc[:dev_end]
    X_test, y_test = X.iloc[split:], y.iloc[split:]
    ret_test = y_returns.iloc[split:]
    if len(X_test) < 35 or y_dev.nunique() < 2 or y_test.nunique() < 2:
        raise ValueError("Not enough chronological holdout observations from both market directions")

    factories = model_factories()
    # Model comparison uses only purged expanding-window folds in development data.
    oof_by_model = {name: [] for name in factories}
    y_oof_parts = []
    for train_idx, val_idx in TimeSeriesSplit(n_splits=3, gap=horizon).split(X_dev):
        y_train_fold, y_val_fold = y_dev.iloc[train_idx], y_dev.iloc[val_idx]
        if y_train_fold.nunique() < 2 or y_val_fold.nunique() < 2:
            continue
        y_oof_parts.append((val_idx, y_val_fold.to_numpy()))
        for name, factory in factories.items():
            try:
                model = factory()
                model.fit(X_dev.iloc[train_idx], y_train_fold)
                oof_by_model[name].append((val_idx, positive_probability(model, X_dev.iloc[val_idx])))
            except Exception:
                continue

    model_scores = []
    for name, parts in oof_by_model.items():
        if not parts:
            continue
        positions = np.concatenate([p[0] for p in parts])
        probs = np.concatenate([p[1] for p in parts])
        order = np.argsort(positions)
        positions, probs = positions[order], probs[order]
        actual = y_dev.iloc[positions].to_numpy()
        metrics = metric_pack(actual, probs)
        model_scores.append({"name": name, "brierScore": metrics["brierScore"],
                             "walkForwardAccuracy": metrics["accuracy"],
                             "balancedAccuracy": metrics["balancedAccuracy"], "oofSamples": int(len(actual))})
    if not model_scores:
        raise ValueError("All candidate models failed during purged walk-forward training")

    # Select up to three best candidates by development-only OOF Brier score.
    model_scores.sort(key=lambda item: item["brierScore"])
    selected = model_scores[:min(3, len(model_scores))]
    raw_weights = np.array([1.0 / max(s["brierScore"], 0.02) for s in selected], dtype=float)
    weights = raw_weights / raw_weights.sum()

    # Build a common, strictly out-of-fold ensemble series using development data only.
    oof_maps = {}
    for score in selected:
        parts = oof_by_model[score["name"]]
        oof_maps[score["name"]] = {int(idx): float(prob) for idxs, probs in parts
                                    for idx, prob in zip(idxs, probs)}
    common_positions = sorted(set.intersection(*(set(m.keys()) for m in oof_maps.values())))
    if len(common_positions) >= 80:
        ensemble_oof_raw = np.array([sum(float(w) * oof_maps[score["name"]][idx]
                                         for score, w in zip(selected, weights))
                                     for idx in common_positions])
        y_oof = y_dev.iloc[common_positions].to_numpy()
        # Platt scaling is trained only on development OOF predictions, never on holdout.
        from sklearn.linear_model import LogisticRegression
        eps = 1e-5
        oof_logits = np.log(np.clip(ensemble_oof_raw, eps, 1-eps) /
                            (1-np.clip(ensemble_oof_raw, eps, 1-eps))).reshape(-1, 1)
        calibrator = LogisticRegression(C=1.0, solver="lbfgs", random_state=47)
        calibrator.fit(oof_logits, y_oof)
        ensemble_oof = calibrator.predict_proba(oof_logits)[:, list(calibrator.classes_).index(1)]
        ensemble_oof_metrics = metric_pack(y_oof, ensemble_oof)
        calibration_info = {"method": "Platt scaling on development out-of-fold ensemble predictions",
                            "trainingSamples": int(len(y_oof)),
                            "slope": round(float(calibrator.coef_[0][0]), 5),
                            "intercept": round(float(calibrator.intercept_[0]), 5)}
    else:
        ensemble_oof_raw = np.array([])
        calibrator = None
        ensemble_oof_metrics = {"accuracy": None, "balancedAccuracy": None, "brierScore": None}
        calibration_info = {"method": "unavailable: insufficient out-of-fold samples", "trainingSamples": int(len(common_positions))}

    # Final untouched chronological holdout. Calibration is fitted only on development OOF data.
    holdout_prob_parts = []
    for score, weight in zip(selected, weights):
        model = factories[score["name"]]()
        model.fit(X_dev, y_dev)
        holdout_prob_parts.append(weight * positive_probability(model, X_test))
    holdout_raw = np.clip(np.sum(holdout_prob_parts, axis=0), 1e-6, 1 - 1e-6)
    if calibrator is not None:
        holdout_logits = np.log(holdout_raw / (1-holdout_raw)).reshape(-1, 1)
        holdout_probs = calibrator.predict_proba(holdout_logits)[:, list(calibrator.classes_).index(1)]
    else:
        holdout_probs = holdout_raw
    holdout_metrics = metric_pack(y_test, holdout_probs)
    raw_holdout_metrics = metric_pack(y_test, holdout_raw)
    backtest = backtest_long_flat(ret_test.to_numpy(), holdout_probs, horizon, cost_bps)

    # Refit selected models on all labelled observations for the current forecast.
    latest = features[FEATURES].iloc[[-1]]
    live_parts = []
    for score, weight in zip(selected, weights):
        model = factories[score["name"]]()
        model.fit(X, y)
        live_parts.append(weight * positive_probability(model, latest)[0])
    live_raw = float(np.clip(np.sum(live_parts), 1e-6, 1-1e-6))
    if calibrator is not None:
        live_logit = np.array([[np.log(live_raw / (1-live_raw))]])
        prob_up = float(calibrator.predict_proba(live_logit)[0, list(calibrator.classes_).index(1)])
    else:
        prob_up = live_raw

    signal = "HOLD" if 0.45 <= prob_up <= 0.55 else ("BUY" if prob_up > 0.55 else "SELL")
    recent_vol = float(features["volatility_20"].iloc[-1])
    train_returns = y_returns.iloc[:dev_end]
    train_labels = y.iloc[:dev_end]
    mean_up = float(train_returns[train_labels == 1].mean()) if (train_labels == 1).any() else 0.0
    mean_down = float(train_returns[train_labels == 0].mean()) if (train_labels == 0).any() else 0.0
    expected = prob_up * mean_up + (1 - prob_up) * mean_down

    return {
        "horizonDays": horizon,
        "signal": signal,
        "probabilityUp": round(prob_up * 100, 2),
        "probabilityDown": round((1 - prob_up) * 100, 2),
        "expectedReturnPct": round(expected * 100, 3),
        "validation": holdout_metrics,
        "rawValidation": raw_holdout_metrics,
        "calibration": {**calibration_info,
                         "holdoutBrierBefore": raw_holdout_metrics.get("brierScore"),
                         "holdoutBrierAfter": holdout_metrics.get("brierScore")},
        "walkForwardAccuracy": ensemble_oof_metrics["accuracy"],
        "walkForwardBalancedAccuracy": ensemble_oof_metrics["balancedAccuracy"],
        "walkForwardBrierScore": ensemble_oof_metrics["brierScore"],
        "validationSamples": int(len(y_test)),
        "trainingSamples": int(len(X)),
        "annualizedVolatilityPct": round(recent_vol * 100, 2) if np.isfinite(recent_vol) else None,
        "modelEnsemble": [{"name": s["name"], "weightPct": round(float(w * 100), 2),
                           "oofBrierScore": s["brierScore"],
                           "oofAccuracyPct": s["walkForwardAccuracy"]}
                          for s, w in zip(selected, weights)],
        "modelComparison": model_scores,
        "backtest": backtest,
    }


def run(symbol, csv_path=None, cost_bps=10.0):
    df = load_data(symbol, csv_path)
    if len(df) < 360:
        raise ValueError("At least 360 daily candles are required for training and holdout evaluation")
    features = make_features(df)
    outputs = [fit_predict_horizon(features, df.close, h, cost_bps) for h in (1, 5, 20)]
    latest = float(df.close.iloc[-1])
    for item in outputs:
        item["forecastPrice"] = round(latest * (1 + item["expectedReturnPct"] / 100), 6)
    return {
        "symbol": symbol,
        "current": latest,
        "asOf": str(df.index[-1]),
        "historyRows": int(len(df)),
        "system": "TradeDeck ML Ensemble v3",
        "dataSource": "Kaggle CSV" if csv_path else "Yahoo Finance daily history",
        "methodology": "Purged expanding-window model selection + OOF Platt calibration + untouched chronological holdout + hysteresis long/flat backtest",
        "backtestAssumptions": {"roundTripCostBps": round(float(cost_bps) * 2, 2),
                                "positioning": "Long only; BUY enters, HOLD/SELL stays in cash",
                                "overlappingHorizons": "Skipped by sampling every horizon-th holdout observation"},
        "horizons": outputs,
        "disclaimer": "Research output, not a guaranteed forecast. Probability calibration is fitted on development out-of-fold data and must be monitored for drift; historical backtests do not guarantee future results.",
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("symbol")
    parser.add_argument("--csv")
    parser.add_argument("--cost-bps", type=float, default=10.0,
                        help="One-way transaction cost in basis points; round-trip cost is twice this value")
    args = parser.parse_args()
    try:
        print(json.dumps(run(args.symbol, args.csv, args.cost_bps), allow_nan=False))
    except Exception as exc:
        print(json.dumps({"error": str(exc)}))
        sys.exit(1)
