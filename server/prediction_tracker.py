"""Settle stored TradeDeck forecasts against subsequent Yahoo Finance daily closes."""
import json
import sys
from pathlib import Path


def main(log_path):
    import pandas as pd
    import yfinance as yf

    path = Path(log_path)
    try:
        records = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(records, list):
            records = []
    except Exception:
        records = []

    pending_symbols = sorted({r.get("symbol") for r in records
                              if any(h.get("outcomeStatus") == "pending" for h in r.get("horizons", []))
                              and r.get("symbol")})
    settled = 0
    still_pending = 0
    errors = []
    for symbol in pending_symbols:
        try:
            raw = yf.download(symbol, period="6mo", interval="1d", auto_adjust=True,
                              progress=False, threads=False)
            if raw is None or raw.empty:
                errors.append(f"{symbol}: no daily data")
                continue
            if isinstance(raw.columns, pd.MultiIndex):
                raw.columns = raw.columns.get_level_values(0)
            closes = raw["Close"].dropna()
            if closes.empty:
                errors.append(f"{symbol}: no close prices")
                continue
            dates = pd.to_datetime(closes.index).tz_localize(None).normalize()
            values = closes.to_numpy(dtype=float)
            for record in records:
                if record.get("symbol") != symbol:
                    continue
                try:
                    asof = pd.Timestamp(record.get("asOf")).tz_localize(None).normalize()
                except Exception:
                    continue
                matching = [i for i, d in enumerate(dates) if d >= asof]
                if not matching:
                    continue
                base_idx = matching[0]
                for horizon in record.get("horizons", []):
                    if horizon.get("outcomeStatus") != "pending":
                        continue
                    target_idx = base_idx + int(horizon.get("horizonDays", 0))
                    if target_idx >= len(values):
                        still_pending += 1
                        continue
                    base_price = float(values[base_idx])
                    target_price = float(values[target_idx])
                    if base_price <= 0:
                        continue
                    actual_return = (target_price / base_price - 1.0) * 100.0
                    predicted_return = float(horizon.get("expectedReturnPct", 0.0))
                    horizon["outcomeStatus"] = "settled"
                    horizon["actualReturnPct"] = round(actual_return, 4)
                    horizon["directionCorrect"] = bool((predicted_return >= 0) == (actual_return >= 0))
                    horizon["targetDate"] = str(dates[target_idx].date())
                    horizon["settledAt"] = pd.Timestamp.utcnow().isoformat()
                    settled += 1
        except Exception as exc:
            errors.append(f"{symbol}: {exc}")

    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(records[-5000:], indent=2), encoding="utf-8")
    temp.replace(path)
    return {"settled": settled, "pending": still_pending,
            "trackedSymbols": len(pending_symbols), "errors": errors,
            "message": "Outcomes are settled only after the requested trading horizon has elapsed."}


if __name__ == "__main__":
    try:
        print(json.dumps(main(sys.argv[1]), allow_nan=False))
    except Exception as exc:
        print(json.dumps({"error": str(exc)}))
        sys.exit(1)
