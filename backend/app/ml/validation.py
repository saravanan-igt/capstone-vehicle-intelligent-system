"""Model validation report for model-risk review: data quality, discrimination, calibration, fairness by segment,
and a feature baseline for drift monitoring (Population Stability Index)."""

from typing import Any

import numpy as np
import pandas as pd

from app.ml.features import CATEGORICAL_FEATURES, NUMERIC_FEATURES

SEGMENT_COLUMNS = ("employment_category", "region", "vehicle_type", "audit_segment")
DISPARATE_IMPACT_FLOOR = 0.8  # four-fifths rule
PSI_MODERATE, PSI_SIGNIFICANT = 0.1, 0.25


def _calibration(y: np.ndarray, proba: np.ndarray, bins: int = 10) -> dict[str, Any]:
    edges = np.linspace(0, 1, bins + 1)
    rows, ece = [], 0.0
    for lo, hi in zip(edges[:-1], edges[1:], strict=True):
        mask = (proba >= lo) & ((proba < hi) if hi < 1 else (proba <= hi))
        n = int(mask.sum())
        if n == 0:
            continue
        predicted, observed = float(proba[mask].mean()), float(y[mask].mean())
        ece += n / len(y) * abs(predicted - observed)
        rows.append({"bin": f"{lo:.1f}-{hi:.1f}", "n": n, "mean_predicted": round(predicted, 4),
                     "observed_rate": round(observed, 4)})
    return {"bins": rows, "expected_calibration_error": round(ece, 4)}


def _fairness(segments: pd.DataFrame, y: np.ndarray, pred: np.ndarray) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for col in segments.columns:
        groups = []
        for value, idx in segments.groupby(segments[col].fillna("unknown").astype(str)).groups.items():
            mask = segments.index.isin(idx)
            n = int(mask.sum())
            if n < 20:
                continue
            yt, yp = y[mask], pred[mask]
            positives, negatives = (yt == 1).sum(), (yt == 0).sum()
            groups.append({"group": value, "n": n, "predicted_approval_rate": round(float(yp.mean()), 4),
                           "actual_approval_rate": round(float(yt.mean()), 4),
                           "true_positive_rate": round(float(yp[yt == 1].mean()), 4) if positives else None,
                           "false_positive_rate": round(float(yp[yt == 0].mean()), 4) if negatives else None})
        if len(groups) < 2:
            continue
        rates = [g["predicted_approval_rate"] for g in groups]
        tprs = [g["true_positive_rate"] for g in groups if g["true_positive_rate"] is not None]
        ratio = round(min(rates) / max(rates), 4) if max(rates) > 0 else None
        out[col] = {"groups": groups, "disparate_impact_ratio": ratio,
                    "equal_opportunity_gap": round(max(tprs) - min(tprs), 4) if len(tprs) > 1 else None,
                    "passes_four_fifths_rule": ratio is not None and ratio >= DISPARATE_IMPACT_FLOOR}
    return out


def feature_baseline(x: pd.DataFrame) -> dict[str, Any]:
    baseline: dict[str, Any] = {}
    for col in NUMERIC_FEATURES:
        values = x[col].dropna().to_numpy(dtype=float)
        if len(values) == 0:
            continue
        edges = np.unique(np.quantile(values, np.linspace(0, 1, 11)))
        if len(edges) < 2:
            continue
        counts, _ = np.histogram(np.clip(values, edges[0], edges[-1]), bins=edges)
        baseline[col] = {"type": "numeric", "edges": [float(e) for e in edges],
                         "proportions": [round(float(c) / len(values), 6) for c in counts]}
    for col in CATEGORICAL_FEATURES:
        shares = x[col].fillna("unknown").astype(str).value_counts(normalize=True)
        baseline[col] = {"type": "categorical", "proportions": {k: round(float(v), 6) for k, v in shares.items()}}
    return baseline


def psi(expected: list[float], actual: list[float]) -> float:
    e = np.clip(np.asarray(expected, dtype=float), 1e-4, None)
    a = np.clip(np.asarray(actual, dtype=float), 1e-4, None)
    return float(np.sum((a - e) * np.log(a / e)))


def drift(baseline: dict[str, Any], current: pd.DataFrame) -> dict[str, Any]:
    features: dict[str, Any] = {}
    for col, spec in baseline.items():
        if col not in current.columns:
            continue
        if spec["type"] == "numeric":
            values = current[col].dropna().to_numpy(dtype=float)
            if len(values) == 0:
                continue
            edges = np.asarray(spec["edges"])
            counts, _ = np.histogram(np.clip(values, edges[0], edges[-1]), bins=edges)
            actual = (counts / len(values)).tolist()
            score = psi(spec["proportions"], actual)
        else:
            shares = current[col].fillna("unknown").astype(str).value_counts(normalize=True)
            keys = sorted(set(spec["proportions"]) | set(shares.index))
            score = psi([spec["proportions"].get(k, 0.0) for k in keys], [float(shares.get(k, 0.0)) for k in keys])
        level = "significant" if score >= PSI_SIGNIFICANT else "moderate" if score >= PSI_MODERATE else "stable"
        features[col] = {"psi": round(score, 4), "level": level}
    worst = max((f["psi"] for f in features.values()), default=0.0)
    return {"features": features, "max_psi": round(worst, 4),
            "status": "significant" if worst >= PSI_SIGNIFICANT else "moderate" if worst >= PSI_MODERATE else "stable"}


def validation_report(raw: pd.DataFrame, df: pd.DataFrame, x_train: pd.DataFrame, x_test: pd.DataFrame,
                      y_test: np.ndarray, proba: np.ndarray, threshold: float,
                      test_metrics: dict[str, Any]) -> dict[str, Any]:
    pred = (proba >= threshold).astype(int)
    seg_cols = [c for c in SEGMENT_COLUMNS if c in df.columns]
    fairness = _fairness(df.loc[x_test.index, seg_cols], y_test, pred) if seg_cols else {}
    missing = {c: round(float(raw[c].isna().mean()), 4) for c in raw.columns if raw[c].isna().any()}
    calibration = _calibration(y_test, proba)
    warnings = []
    if test_metrics["roc_auc"] < 0.7:
        warnings.append(f"Weak discrimination: test ROC AUC {test_metrics['roc_auc']} is below 0.70")
    if calibration["expected_calibration_error"] > 0.1:
        warnings.append("Probabilities are poorly calibrated (ECE > 0.10); review the policy threshold")
    for col, result in fairness.items():
        if not result["passes_four_fifths_rule"]:
            warnings.append(f"Disparate impact on '{col}' (ratio {result['disparate_impact_ratio']} < 0.80)")
    if "audit_segment" not in df.columns:
        warnings.append("No 'audit_segment' column supplied: fairness across protected groups was not measured")
    if len(df) < 5000:
        warnings.append(f"Small sample ({len(df)} rows); estimates have wide confidence intervals")
    return {
        "data_quality": {"rows_raw": int(len(raw)), "rows_clean": int(len(df)),
                         "duplicates_removed": int(len(raw) - len(df)), "missing_rate_by_column": missing},
        "discrimination": {k: test_metrics[k] for k in ("roc_auc", "pr_auc", "precision_approved",
                                                         "recall_approved", "false_approval_rate")},
        "calibration": calibration,
        "fairness": fairness,
        "recommended_threshold": threshold,
        "feature_baseline": feature_baseline(x_train),
        "warnings": warnings,
        "protected_attributes_used_as_features": False,
    }
