"""Forecast registry: distinct statistical forecasting models with 90% confidence intervals.

Models:
- `moving_average`: 7-point rolling mean with empirical volatility band.
- `demand_forecast` (Holt's Double Exponential Smoothing): adaptive level + trend with widening forecast horizon uncertainty.
- `duration_forecast` (OLS Linear Trend): ordinary least-squares slope + intercept with residual standard error band.
"""
from __future__ import annotations

import math
from datetime import datetime, timezone

_REGISTRY: dict[str, dict] = {}


def register(name: str, version: str = "2.0", inputs: list[str] | None = None,
             outputs: list[str] | None = None, metrics: dict | None = None,
             fn=None) -> dict:
    rec = {
        "name": name,
        "version": version,
        "inputs": inputs or [],
        "outputs": outputs or [],
        "metrics": metrics or {},
        "registered_at": datetime.now(timezone.utc).isoformat(),
    }
    if fn is not None:
        rec["_fn"] = fn
    _REGISTRY[name] = rec
    return {k: v for k, v in rec.items() if not k.startswith("_")}


def list_models() -> list[dict]:
    return [{k: v for k, v in r.items() if not k.startswith("_")} for r in _REGISTRY.values()]


def _std(vals: list[float]) -> float:
    if len(vals) < 2:
        return abs(vals[0]) * 0.05 if vals else 0.0
    mu = sum(vals) / len(vals)
    var = sum((x - mu) ** 2 for x in vals) / max(1, len(vals) - 1)
    return math.sqrt(var)


def forecast_moving_average(series: list[float], horizon: int = 30) -> dict:
    horizon = max(1, min(int(horizon or 30), 365))
    vals = [float(v) for v in (series or []) if isinstance(v, (int, float))]
    if not vals:
        return {"method": "moving_average", "horizon": horizon, "predictions": [0.0] * horizon,
                "lower_90": [0.0] * horizon, "upper_90": [0.0] * horizon, "based_on_points": 0}
    window = vals[-min(7, len(vals)):]
    avg = sum(window) / len(window)
    sd = _std(window)
    preds = [round(avg, 2) for _ in range(horizon)]
    lo = [round(max(0.0, avg - 1.645 * sd * math.sqrt(1 + i / 14.0)), 2) for i in range(horizon)]
    hi = [round(avg + 1.645 * sd * math.sqrt(1 + i / 14.0), 2) for i in range(horizon)]
    return {"method": "moving_average", "horizon": horizon, "predictions": preds,
            "lower_90": lo, "upper_90": hi, "based_on_points": len(vals)}


def forecast_holt_exponential(series: list[float], horizon: int = 30, alpha: float = 0.35, beta: float = 0.15) -> dict:
    """Holt's Double Exponential Smoothing (level + linear trend)."""
    horizon = max(1, min(int(horizon or 30), 365))
    vals = [float(v) for v in (series or []) if isinstance(v, (int, float))]
    if not vals:
        return {"method": "holt_exponential_smoothing", "horizon": horizon, "predictions": [0.0] * horizon,
                "lower_90": [0.0] * horizon, "upper_90": [0.0] * horizon, "based_on_points": 0}
    if len(vals) == 1:
        base = vals[0]
        return {"method": "holt_exponential_smoothing", "horizon": horizon,
                "predictions": [round(base, 2)] * horizon,
                "lower_90": [round(max(0.0, base * (1 - 0.08 * math.sqrt(i + 1))), 2) for i in range(horizon)],
                "upper_90": [round(base * (1 + 0.08 * math.sqrt(i + 1)), 2) for i in range(horizon)],
                "trend_per_step": 0.0, "based_on_points": 1}

    level = vals[0]
    trend = vals[1] - vals[0]
    residuals = []
    for y in vals[1:]:
        pred_one = level + trend
        residuals.append(y - pred_one)
        prev_level = level
        level = alpha * y + (1.0 - alpha) * pred_one
        trend = beta * (level - prev_level) + (1.0 - beta) * trend
    sd = _std(residuals) if residuals else _std(vals)
    preds, lo, hi = [], [], []
    for step in range(1, horizon + 1):
        # Damped trend so long horizons stay physically bounded
        damped = sum(0.95 ** k for k in range(1, step + 1))
        y_hat = max(0.0, level + trend * damped)
        band = 1.645 * sd * math.sqrt(step)
        preds.append(round(y_hat, 2))
        lo.append(round(max(0.0, y_hat - band), 2))
        hi.append(round(y_hat + band, 2))
    return {"method": "holt_exponential_smoothing", "horizon": horizon, "predictions": preds,
            "lower_90": lo, "upper_90": hi, "trend_per_step": round(trend, 4), "based_on_points": len(vals)}


def forecast_linear_trend(series: list[float], horizon: int = 30) -> dict:
    """Ordinary Least Squares linear regression forecast with residual prediction intervals."""
    horizon = max(1, min(int(horizon or 30), 365))
    vals = [float(v) for v in (series or []) if isinstance(v, (int, float))]
    if not vals:
        return {"method": "ols_linear_trend", "horizon": horizon, "predictions": [0.0] * horizon,
                "lower_90": [0.0] * horizon, "upper_90": [0.0] * horizon, "based_on_points": 0}
    n = len(vals)
    if n == 1:
        base = vals[0]
        return {"method": "ols_linear_trend", "horizon": horizon,
                "predictions": [round(base, 2)] * horizon,
                "lower_90": [round(max(0.0, base * 0.9), 2)] * horizon,
                "upper_90": [round(base * 1.1, 2)] * horizon,
                "slope": 0.0, "based_on_points": 1}
    xs = list(range(n))
    mx = sum(xs) / n
    my = sum(vals) / n
    sxx = sum((x - mx) ** 2 for x in xs) or 1.0
    slope = sum((x - mx) * (y - my) for x, y in zip(xs, vals)) / sxx
    intercept = my - slope * mx
    residuals = [y - (intercept + slope * x) for x, y in zip(xs, vals)]
    sd = _std(residuals)
    preds, lo, hi = [], [], []
    for step in range(horizon):
        x = n + step
        y_hat = max(0.0, intercept + slope * x)
        band = 1.645 * sd * math.sqrt(1.0 + (1.0 / n) + ((x - mx) ** 2) / sxx)
        preds.append(round(y_hat, 2))
        lo.append(round(max(0.0, y_hat - band), 2))
        hi.append(round(y_hat + band, 2))
    return {"method": "ols_linear_trend", "horizon": horizon, "predictions": preds,
            "lower_90": lo, "upper_90": hi, "slope": round(slope, 4), "based_on_points": n}


def run(name: str, series: list[float] | None = None, horizon: int = 30,
        target: str = "") -> dict:
    rec = _REGISTRY.get(name)
    version = rec["version"] if rec else "2.0"
    fn = rec.get("_fn") if rec and "_fn" in rec else None
    if fn is not None:
        try:
            out = fn(series or [], horizon)
            return {"model": name, "version": version, "target": target, "horizon": horizon, **out}
        except Exception as e:
            return {"model": name, "version": version, "target": target, "error": f"{type(e).__name__}: {e}"}
    out = forecast_moving_average(series or [], horizon)
    return {"model": name or "moving_average", "version": version, "target": target, **out}


register("moving_average", version="2.0", inputs=["series", "horizon"],
         outputs=["predictions", "lower_90", "upper_90"],
         metrics={"algorithm": "rolling_7d_mean"}, fn=forecast_moving_average)
register("demand_forecast", version="2.0", inputs=["series", "horizon"],
         outputs=["predictions", "lower_90", "upper_90", "trend_per_step"],
         metrics={"algorithm": "holt_double_exponential_smoothing"}, fn=forecast_holt_exponential)
register("duration_forecast", version="2.0", inputs=["series", "horizon"],
         outputs=["predictions", "lower_90", "upper_90", "slope"],
         metrics={"algorithm": "ols_linear_trend"}, fn=forecast_linear_trend)
