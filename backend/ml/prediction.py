"""在线预测器：复用训练产物 bundle，保证训练与推理的特征口径完全一致。

关键约定：
- 概率：使用 calibrated_model（Sigmoid 校准后）输出，作为页面展示的流失概率；
- 归因：使用未校准的 XGBoost（TreeExplainer）计算，单位为对数几率（log-odds），
  output_value = base_value + Σ SHAP，与校准后的概率同向但不等于概率；
- 特征：prepare_features 派生特征后按 bundle["feature_columns"] 重排列，
  缺失列补 NaN 交由管道内中位数填补，多出的列直接丢弃。
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import shap

from backend.ml.preprocessing import prepare_features
from backend.ml.risk import retention_advice, risk_level


class ChurnPredictor:
    """单客户与批量预测的统一入口。

    参数 bundle：ArtifactStore.load_active() 返回的模型产物字典，
    必须包含 model、calibrated_model（可选）、feature_columns。
    """

    def __init__(self, bundle: dict):
        self.bundle = bundle
        self.model = bundle["model"]
        self.probability_model = bundle.get("calibrated_model", self.model)
        self.feature_columns = bundle["feature_columns"]
        self.explainer = shap.TreeExplainer(self.model.named_steps["classifier"])

    def _matrix(self, frame: pd.DataFrame) -> pd.DataFrame:
        """原始记录 → 与训练时列顺序一致的数值矩阵（缺失列补 NaN）。"""
        features = prepare_features(frame)
        return features.reindex(columns=self.feature_columns)

    def predict(self, frame: pd.DataFrame) -> dict:
        """单客户预测（frame 必须恰好 1 行）。

        返回：
        - probability：校准后流失概率；risk_level：按 0.4/0.7 归档；
        - top_features：按 |SHAP| 降序的前 12 个特征贡献（含原始取值）；
        - base_value：SHAP 基线期望值（对数几率）；output_value = base_value + ΣSHAP；
        - advice：基于概率与正负归因规则生成的中文挽留建议。
        """
        if len(frame) != 1:
            raise ValueError("单客户预测需要且只能输入一条记录")
        matrix = self._matrix(frame)
        transformed = self.model.named_steps["imputer"].transform(matrix)
        probability = float(self.probability_model.predict_proba(matrix)[0, 1])
        values = np.asarray(self.explainer.shap_values(transformed))[0]
        expected = self.explainer.expected_value
        base_value = float(np.asarray(expected).reshape(-1)[-1])
        contributions = [
            {
                "feature": name,
                "feature_value": float(matrix.iloc[0][name]) if pd.notna(matrix.iloc[0][name]) else None,
                "shap_value": float(value),
            }
            for name, value in zip(self.feature_columns, values)
        ]
        contributions.sort(key=lambda item: abs(item["shap_value"]), reverse=True)
        top_features = contributions[:12]
        return {
            "probability": probability,
            "risk_level": risk_level(probability),
            "top_features": top_features,
            "base_value": base_value,
            "output_value": base_value + float(values.sum()),
            "advice": retention_advice(probability, top_features),
        }

    def predict_batch(self, frame: pd.DataFrame) -> tuple[np.ndarray, pd.DataFrame]:
        """批量预测：返回 (校准后概率数组, 对齐后的特征矩阵)。

        特征矩阵一并返回，因为批量预测还需用它的原始取值拼装 SHAP 归因明细。
        """
        matrix = self._matrix(frame)
        probabilities = self.probability_model.predict_proba(matrix)[:, 1]
        return probabilities, matrix
