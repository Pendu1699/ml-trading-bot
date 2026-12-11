"""Machine-learning model: gradient-boosted trees predicting which ETFs beat the pack.

Walk-forward training: the model is only ever tested on data AFTER the data
it was trained on, with a gap (embargo) so labels can't leak future prices.
"""
from __future__ import annotations

from datetime import datetime, timezone

import joblib
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.metrics import roc_auc_score

from .config import MODEL_DIR, Settings, ensure_dirs
from .features import feature_columns

MODEL_PATH = MODEL_DIR / "model.joblib"


def make_model() -> HistGradientBoostingClassifier:
    # Deliberately small and regularised: financial data is noisy and
    # big models just memorise noise.
    return HistGradientBoostingClassifier(
        max_depth=3,
        learning_rate=0.05,
        max_iter=250,
        min_samples_leaf=200,
        l2_regularization=1.0,
        early_stopping=False,
        random_state=42,
    )


def _dates(panel: pd.DataFrame) -> pd.DatetimeIndex:
    return panel.index.get_level_values("date").unique().sort_values()


def walk_forward(panel: pd.DataFrame, s: Settings, verbose: bool = True) -> tuple[pd.Series, dict]:
    """Out-of-sample probabilities for every (date, ticker) after the first training window."""
    cols = feature_columns(panel)
    dates = _dates(panel)
    level_dates = panel.index.get_level_values("date")
    preds = []
    for i in range(s.min_train_days, len(dates), s.retrain_every):
        cutoff = dates[i - s.horizon_days - 1]  # embargo: training labels end before test starts
        train = panel[level_dates <= cutoff].dropna(subset=["label"])
        test = panel[level_dates.isin(dates[i:i + s.retrain_every])]
        if train["label"].nunique() < 2 or test.empty:
            continue
        m = make_model().fit(train[cols], train["label"].astype(int))
        preds.append(pd.Series(m.predict_proba(test[cols])[:, 1], index=test.index))
        if verbose and len(preds) % 8 == 1:
            print(f"  walk-forward: trained through {cutoff.date()}, predicting {dates[i].date()}")
    probs = pd.concat(preds).sort_index()

    lab = panel.loc[probs.index, "label"]
    ok = lab.notna()
    stats = {
        "oos_auc": float(roc_auc_score(lab[ok], probs[ok])),
        "oos_accuracy": float(((probs[ok] > 0.5) == (lab[ok] == 1)).mean()),
        "oos_rows": int(ok.sum()),
        "folds": len(preds),
    }
    return probs, stats


def train_final(panel: pd.DataFrame, s: Settings) -> dict:
    ensure_dirs()
    cols = feature_columns(panel)
    train = panel.dropna(subset=["label"])
    m = make_model().fit(train[cols], train["label"].astype(int))
    bundle = {
        "model": m,
        "features": cols,
        "trained_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "data_end": str(train.index.get_level_values("date").max().date()),
        "universe": sorted(panel.index.get_level_values("ticker").unique()),
    }
    joblib.dump(bundle, MODEL_PATH)
    return bundle


def load_model() -> dict | None:
    return joblib.load(MODEL_PATH) if MODEL_PATH.exists() else None


def model_age_days(bundle: dict) -> float:
    trained = datetime.fromisoformat(bundle["trained_at"])
    return (datetime.now(timezone.utc) - trained).total_seconds() / 86400


def predict_date(panel: pd.DataFrame, bundle: dict, day: pd.Timestamp) -> pd.Series:
    rows = panel.xs(day, level="date", drop_level=False)
    p = bundle["model"].predict_proba(rows[bundle["features"]])[:, 1]
    return pd.Series(p, index=rows.index)
