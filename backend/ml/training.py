"""模型训练主流程：分层切分 → 双模型拟合 → Sigmoid 概率校准 → 阈值优化 → 评估与 SHAP 归因。

数据划分采用三层结构（均按标签分层，random_state=42 保证可复现）：
    全部训练数据
    ├── 拟合集 50%      ：训练 XGBoost 与逻辑回归
    ├── 校准集 25%      ：拟合 Platt Sigmoid，并对校准后概率选择分类阈值
    └── 内部验证集 25%  ：只用于最终指标计算（未参与拟合、校准、阈值选择）
最终产物写入 artifacts/<版本号>/：model.joblib（bundle）、metadata.json、explanations.json。
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import shap
from sklearn.calibration import CalibratedClassifierCV
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (
    average_precision_score,
    brier_score_loss,
    confusion_matrix,
    f1_score,
    precision_recall_curve,
    precision_score,
    recall_score,
    roc_auc_score,
    roc_curve,
)
from sklearn.model_selection import StratifiedKFold, cross_val_score, train_test_split
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler
from xgboost import XGBClassifier

from backend.ml.preprocessing import (
    ID_COLUMN,
    LABEL_COLUMN,
    NEGATIVE_INVALID_COLUMNS,
    SENTINEL_MISSING_COLUMNS,
    SENTINEL_VALUE,
    clean_dataframe,
    prepare_features,
)


def _json_value(value):
    """递归把 numpy 类型（ndarray / float32 / int64 等）转换为原生 Python 类型。

    joblib 产物可以保存 numpy 对象，但 metadata.json 与接口响应必须是标准 JSON。
    """
    if isinstance(value, dict):
        return {key: _json_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_value(item) for item in value]
    if isinstance(value, np.ndarray):
        return _json_value(value.tolist())
    if isinstance(value, (np.floating, np.integer)):
        return value.item()
    return value


def _curve_points(x, y, limit=160):
    """把曲线坐标抽稀到最多 limit 个点，避免 ROC/PR 全量点撑大接口响应。

    点数超过上限时按等间距取索引，保留曲线整体形状与首尾端点。
    """
    if len(x) <= limit:
        indices = np.arange(len(x))
    else:
        indices = np.linspace(0, len(x) - 1, limit, dtype=int)
    return [{"x": float(x[index]), "y": float(y[index])} for index in indices]


def evaluate_model(model: Pipeline, matrix: pd.DataFrame, labels: pd.Series, threshold: float = 0.5) -> dict:
    """在给定数据集上计算二分类评估指标。

    输入：
    - model：已校准的分类器（predict_proba 输出正类概率）；
    - matrix / labels：特征矩阵与真实标签；
    - threshold：判定为正类的概率阈值，默认 0.5，本系统实际传入校准集选出的阈值。
    输出：AUC、PR-AUC、Recall、Precision、F1、Brier（概率校准误差）、KS（TPR-FPR 最大值）、
          混淆矩阵，以及抽稀后的 ROC / PR 曲线点，供前端直接绘图。
    """
    probabilities = model.predict_proba(matrix)[:, 1]
    predictions = (probabilities >= threshold).astype(int)
    false_positive, true_positive, _ = roc_curve(labels, probabilities)
    precision, recall, _ = precision_recall_curve(labels, probabilities)
    matrix_values = confusion_matrix(labels, predictions)
    return {
        "auc": float(roc_auc_score(labels, probabilities)),
        "pr_auc": float(average_precision_score(labels, probabilities)),
        "recall": float(recall_score(labels, predictions, zero_division=0)),
        "precision": float(precision_score(labels, predictions, zero_division=0)),
        "f1": float(f1_score(labels, predictions, zero_division=0)),
        "brier": float(brier_score_loss(labels, probabilities)),
        "ks": float(np.max(true_positive - false_positive)),
        "threshold": float(threshold),
        "confusion_matrix": matrix_values.tolist(),
        "roc_curve": _curve_points(false_positive, true_positive),
        "pr_curve": _curve_points(recall, precision),
    }


def optimize_threshold(labels, probabilities, min_recall: float = 0.75) -> dict:
    """在校准集上选择分类阈值。

    业务背景：流失预测更怕漏判（把会流失的客户判成不流失），因此先约束召回率，
    再在满足约束的阈值中挑 F1 最高的一个。

    算法步骤（全向量化，避免逐阈值遍历样本）：
    1. 候选阈值 = 全部去重后的预测概率 + 0 与 1；
    2. 按概率降序排列，用累积和得到“阈值取 t 时被预测为正的样本中真实正例数”；
    3. 由累积正例数换算每个阈值的 recall / precision / F1；
    4. 过滤出 recall ≥ min_recall 的候选（若无满足项则退化为全部候选）；
    5. np.lexsort 依次比较 F1 → precision → recall → 阈值（大者优先），取最优。
    返回：阈值及该阈值下的召回率、精确率、F1、约束是否达成与优化口径说明。
    """
    labels = np.asarray(labels, dtype=int)
    probabilities = np.asarray(probabilities, dtype=float)
    thresholds = np.unique(np.concatenate(([0.0], probabilities, [1.0])))

    order = np.argsort(-probabilities, kind="mergesort")
    sorted_labels = labels[order]
    sorted_probabilities = probabilities[order]
    true_positive = np.cumsum(sorted_labels)
    total_positive = int(true_positive[-1]) if len(true_positive) else 0

    predicted = np.searchsorted(-sorted_probabilities, -thresholds, side="right")
    tp = np.where(predicted > 0, true_positive[np.maximum(predicted - 1, 0)], 0)
    recalls = tp / total_positive if total_positive else np.zeros_like(tp, dtype=float)
    precisions = np.divide(tp, predicted, out=np.zeros_like(tp, dtype=float), where=predicted > 0)
    f1s = np.divide(
        2 * precisions * recalls,
        precisions + recalls,
        out=np.zeros_like(tp, dtype=float),
        where=(precisions + recalls) > 0,
    )

    eligible = recalls >= min_recall
    target_met = bool(eligible.any())
    candidates = np.where(eligible)[0] if target_met else np.arange(len(thresholds))
    ranked = candidates[
        np.lexsort((-thresholds[candidates], recalls[candidates], precisions[candidates], f1s[candidates]))
    ]
    selected = int(ranked[-1])
    return {
        "threshold": float(thresholds[selected]),
        "recall": float(recalls[selected]),
        "precision": float(precisions[selected]),
        "f1": float(f1s[selected]),
        "min_recall": float(min_recall),
        "target_met": target_met,
        "objective": "满足最低召回率约束后最大化 F1；无可用阈值时最大化 F1",
        "optimized_on": "校准集",
    }


def train_models(frame: pd.DataFrame, output_dir: str | Path, quick: bool = False) -> dict:
    """训练并评估 XGBoost 主模型与逻辑回归基线，生成一个新模型版本。

    参数：
    - frame：训练数据（含“是否流失”标签，取值 0/1）；
    - output_dir：模型产物根目录（artifacts/）；
    - quick：True 时使用小参数（24 棵树、深度 4、2 折交叉验证、300 样本 SHAP），
      仅用于冒烟测试与自动 bootstrap，正式答辩指标应使用 quick=False。

    返回：版本号、两模型指标、交叉验证结果、特征列表、全局 SHAP、阈值与校准信息等，
          同时落盘 model.joblib / metadata.json / explanations.json。
    """
    cleaned, cleaning_report = clean_dataframe(frame)
    if LABEL_COLUMN not in cleaned.columns:
        raise ValueError(f"训练数据必须包含标签字段：{LABEL_COLUMN}")
    labels = pd.to_numeric(cleaned[LABEL_COLUMN], errors="raise").astype(int)
    if labels.nunique() != 2 or not set(labels.unique()).issubset({0, 1}):
        raise ValueError("标签字段必须同时包含 0 和 1 两类样本")
    features = prepare_features(cleaned)
    if features.shape[1] == 0:
        raise ValueError("没有可用于训练的特征")

    # 第一步：先切出 25% 内部验证集，剩余 75% 作为开发集
    development_x, validation_x, development_y, validation_y = train_test_split(
        features, labels, test_size=0.25, random_state=42, stratify=labels
    )
    # 第二步：开发集再按 1/3 切分，得到 50% 拟合集与 25% 校准集
    # stratify 保证三个子集的正负样本比例与总体一致，避免小样本类别失衡
    fit_x, calibration_x, fit_y, calibration_y = train_test_split(
        development_x, development_y, test_size=1 / 3, random_state=42, stratify=development_y
    )
    # 负正样本比作为 scale_pos_weight，抵消流失样本偏少带来的预测偏置
    class_ratio = float((fit_y == 0).sum() / max((fit_y == 1).sum(), 1))
    xgboost = Pipeline(
        [
            # 中位数填补放在管道内，保证训练与推理使用同一套填补统计量
            ("imputer", SimpleImputer(strategy="median")),
            (
                "classifier",
                XGBClassifier(
                    objective="binary:logistic",
                    n_estimators=24 if quick else 800,
                    max_depth=4 if quick else 10,
                    learning_rate=0.1 if quick else 0.03,
                    subsample=0.9,
                    colsample_bytree=0.85 if quick else 0.5,
                    min_child_weight=2 if quick else 15,
                    reg_lambda=2 if quick else 15,
                    scale_pos_weight=class_ratio,
                    random_state=42,
                    n_jobs=2 if quick else 8,
                    tree_method="hist",
                    eval_metric="logloss",
                ),
            ),
        ]
    )
    # 基线模型：中位数填补 + 标准化 + 类别平衡的逻辑回归，用于对比判别能力
    logistic = Pipeline(
        [
            ("imputer", SimpleImputer(strategy="median")),
            ("scaler", StandardScaler()),
            ("classifier", LogisticRegression(max_iter=800, class_weight="balanced", random_state=42)),
        ]
    )
    xgboost.fit(fit_x, fit_y)
    logistic.fit(fit_x, fit_y)
    # 固定配置的分层 K 折交叉验证：只在拟合集上做，用于观察稳定性，不参与调参
    folds = 2 if quick else 3
    splitter = StratifiedKFold(n_splits=folds, shuffle=True, random_state=42)
    cross_validation = {}
    for name, estimator in (("xgboost", xgboost), ("logistic_regression", logistic)):
        scores = cross_val_score(estimator, fit_x, fit_y, scoring="roc_auc", cv=splitter, n_jobs=1)
        cross_validation[name] = {
            "folds": folds,
            "auc_mean": float(scores.mean()),
            "auc_std": float(scores.std()),
            "scores": scores.tolist(),
            "note": "仅在拟合集上进行固定配置交叉验证，用于稳定性观察，不等同于嵌套调参评估",
        }

    # 第三步：Sigmoid（Platt）概率校准
    # cv="prefit" 表示模型已训练好，这里只用校准集拟合一个一维逻辑回归，
    # 把 XGBoost 的原始输出分数映射为更可信的流失概率，不改变树结构。
    calibrated_xgboost = CalibratedClassifierCV(xgboost, method="sigmoid", cv="prefit")
    calibrated_logistic = CalibratedClassifierCV(logistic, method="sigmoid", cv="prefit")
    calibrated_xgboost.fit(calibration_x, calibration_y)
    calibrated_logistic.fit(calibration_x, calibration_y)
    # 第四步：在校准集上分别优化两个模型的分类阈值（最低召回率 0.75）
    threshold_optimization = {
        "xgboost": optimize_threshold(calibration_y, calibrated_xgboost.predict_proba(calibration_x)[:, 1]),
        "logistic_regression": optimize_threshold(calibration_y, calibrated_logistic.predict_proba(calibration_x)[:, 1]),
    }
    # 第五步：用未参与训练/校准/阈值选择的内部验证集计算最终指标
    metrics = {
        "xgboost": evaluate_model(
            calibrated_xgboost, validation_x, validation_y, threshold_optimization["xgboost"]["threshold"]
        ),
        "logistic_regression": evaluate_model(
            calibrated_logistic, validation_x, validation_y, threshold_optimization["logistic_regression"]["threshold"]
        ),
    }
    # 第六步：SHAP 全局归因与蜂群图样本
    # 说明：解释对象是未校准的 XGBoost 分类器，SHAP 单位为对数几率（log-odds）；
    # 先做与训练一致的中位数填补再计算，保证特征矩阵对齐。
    sample = validation_x.sample(n=min(180 if quick else 300, len(validation_x)), random_state=42)
    transformed = xgboost.named_steps["imputer"].transform(sample)
    explainer = shap.TreeExplainer(xgboost.named_steps["classifier"])
    shap_values = np.asarray(explainer.shap_values(transformed))
    # 全局重要性 = 每个特征 |SHAP| 在样本上的均值，按降序排列
    mean_values = np.abs(shap_values).mean(axis=0)
    global_shap = sorted(
        [
            {"feature": name, "importance": float(score)}
            for name, score in zip(features.columns, mean_values)
        ],
        key=lambda item: item["importance"],
        reverse=True,
    )
    # 蜂群图长表：每个样本 × 每个特征一条 {特征, 原始取值, SHAP 值}
    swarm = []
    for row_index in range(min(120 if quick else 300, len(sample))):
        for feature_index, name in enumerate(features.columns):
            swarm.append(
                {
                    "feature": name,
                    "value": float(sample.iloc[row_index, feature_index]) if pd.notna(sample.iloc[row_index, feature_index]) else None,
                    "shap_value": float(shap_values[row_index, feature_index]),
                }
            )

    # 第七步：落盘。版本号 v+UTC 微秒时间戳；训练数据哈希用于溯源
    version = datetime.now(timezone.utc).strftime("v%Y%m%d%H%M%S%f")
    version_dir = Path(output_dir) / version
    version_dir.mkdir(parents=True, exist_ok=False)
    data_hash = hashlib.sha256(pd.util.hash_pandas_object(cleaned, index=False).values.tobytes()).hexdigest()
    metadata = {
        "version": version,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "model_name": "XGBoost",
        "training_data_hash": data_hash,
        "rows": int(len(cleaned)),
        "test_rows": int(len(validation_x)),
        "validation_rows": int(len(validation_x)),
        "data_split": {
            "fit_rows": int(len(fit_x)),
            "calibration_rows": int(len(calibration_x)),
            "validation_rows": int(len(validation_x)),
        },
        "threshold": threshold_optimization["xgboost"]["threshold"],
        "threshold_optimization": threshold_optimization,
        "calibration": {"method": "sigmoid", "rows": int(len(calibration_x)), "fitted_on": "校准集"},
        # 风险分级阈值：与 backend/ml/risk.py、前端 utils/format.js 保持一致
        "risk_thresholds": {"medium": 0.4, "high": 0.7},
        "evaluation_scope": "内部验证集（未参与模型拟合、概率校准或阈值选择）",
        "cleaning_report": cleaning_report,
        "missing_value_handling": {
            "sentinel_value": SENTINEL_VALUE,
            "sentinel_columns": sorted(SENTINEL_MISSING_COLUMNS),
            "negative_invalid_columns": sorted(NEGATIVE_INVALID_COLUMNS),
            "imputation": "中位数填补",
        },
        "metrics": metrics,
        "cross_validation": cross_validation,
    }
    # bundle 是运行时唯一的模型入口：预测用 calibrated_model，SHAP 用未校准的 model
    bundle = {
        "model": xgboost,
        "baseline_model": logistic,
        "calibrated_model": calibrated_xgboost,
        "calibrated_baseline_model": calibrated_logistic,
        "feature_columns": features.columns.tolist(),
        "raw_feature_columns": [column for column in cleaned.columns if column not in {ID_COLUMN, LABEL_COLUMN}],
        "metadata": metadata,
        "global_shap": global_shap,
    }
    joblib.dump(bundle, version_dir / "model.joblib")
    (version_dir / "metadata.json").write_text(
        json.dumps(_json_value(metadata), ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (version_dir / "explanations.json").write_text(
        json.dumps(_json_value({"global": global_shap, "swarm": swarm}), ensure_ascii=False),
        encoding="utf-8",
    )
    # 返回给前端的结果与 metadata 对齐，便于训练完成后直接展示候选模型指标
    return _json_value(
        {
            "version": version,
            "metrics": metrics,
            "cross_validation": cross_validation,
            "feature_columns": features.columns.tolist(),
            "global_shap": global_shap,
            "training_data_hash": data_hash,
            "validation_rows": int(len(validation_x)),
            "data_split": metadata["data_split"],
            "threshold": metadata["threshold"],
            "threshold_optimization": threshold_optimization,
            "calibration": metadata["calibration"],
            "evaluation_scope": metadata["evaluation_scope"],
            "cleaning_report": cleaning_report,
        }
    )