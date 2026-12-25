"""数据预处理：原始 CSV → 可建模数值矩阵，以及字段级数据质量报告。

处理链路：
1. 列名去空格、丢弃 Excel 导出的 Unnamed 空列、按客户 ID 去重；
2. 全部特征转数值，无穷大转缺失；
3. 业务哨兵值 -1（表示“未知/无记录”）按缺失处理，负的天数/费用视为异常也置缺失；
4. 派生 5 个业务特征（变化率与均值类），供 XGBoost 与前端表单共用；
5. 缺失值不在这一步填补，而是在训练管道中用中位数 imputer 完成，
   保证训练、单客户预测、批量预测三处口径完全一致。
"""
from __future__ import annotations

import numpy as np
import pandas as pd

# 标识列与监督标签列：建模时必须剔除 ID，并单独取出标签
ID_COLUMN = "客户ID"
LABEL_COLUMN = "是否流失"

# 派生特征表：键为模型内使用的英文特征名，值为数据集中对应的原始中文列
# 两个“百分比变化”列除以 100，把百分数换算成小数比例，便于模型与前端展示统一
ENGINEERED_FEATURES = {
    "usage_change_rate": "当月使用分钟数与前三个月平均值的百分比变化",
    "monthly_fee_change_rate": "当月费用与前三个月平均值的百分比变化",
    "service_call_count": "平均客户服务电话次数",
    "dropped_call_count": "平均掉线语音呼叫数",
    "avg_call_minutes_3m": "过去三个月的平均每月使用分钟数",
}

# 数据集中以下字段用 -1 表示“未知/无记录”，属于哨兵值而非真实取值，建模前需转成缺失
SENTINEL_VALUE = -1.0
SENTINEL_MISSING_COLUMNS = frozenset(
    {
        "预计收入",
        "家庭成人人数",
        "是否翻新机",
        "是否双频",
        "婚姻状况",
        "信用卡指示器",
        "手机网络功能",
        "信息库匹配",
        "当前手机价格",
        "过去六个月的平均月费用",
        "过去六个月的平均每月使用分钟数",
        "过去六个月的平均每月通话次数",
        "每月平均使用分钟数",
        "平均超额使用分钟数",
        "平均超额费用",
        "平均语音费用",
        "数据超载的平均费用",
        "平均漫游呼叫数",
        "平均月费用",
    }
)

# 天数与费用在业务上不可能为负，负值属于数据异常，建模前按缺失处理
NEGATIVE_INVALID_COLUMNS = frozenset({"当前设备使用天数", "平均月费用"})


def clean_dataframe(frame: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    """结构性清洗：统一列名、删空列、去重。

    输入：原始 DataFrame（上传文件或 CSV 读取结果）。
    输出：(清洗后 DataFrame, 报告)，报告含清洗前后行数、去重条数、缺失值总数与列数。
    说明：只做行级/列级结构清洗，不做缺失填补与特征派生，避免影响后续建模口径。
    """
    data = frame.copy()
    data.columns = [str(column).strip() for column in data.columns]
    rows_before = len(data)
    # 丢弃 pandas 读取 Excel 时生成的 “Unnamed: 3” 一类空列
    data = data.loc[:, ~data.columns.str.match(r"^Unnamed(?::|\s|$)")]
    data = data.dropna(axis=1, how="all")
    duplicates_removed = 0
    if ID_COLUMN in data.columns:
        # 有客户 ID 时按 ID 去重（保留首次出现），否则按整行去重
        duplicates_removed = int(data[ID_COLUMN].duplicated().sum())
        data = data.drop_duplicates(subset=[ID_COLUMN], keep="first")
    else:
        duplicates_removed = int(data.duplicated().sum())
        data = data.drop_duplicates(keep="first")
    data = data.reset_index(drop=True)
    report = {
        "rows_before": int(rows_before),
        "rows_after": int(len(data)),
        "duplicates_removed": duplicates_removed,
        "missing_values": int(data.isna().sum().sum()),
        "column_count": int(len(data.columns)),
    }
    return data, report


def _number(value):
    return None if pd.isna(value) else float(value)


def _field_profile(series: pd.Series) -> dict:
    """单字段画像：缺失（含无穷值）、唯一值数、非数值个数、-1 哨兵个数与数值统计。

    非数值与无穷值都会计入 missing，避免下游统计被异常值污染。
    """
    numeric = pd.to_numeric(series, errors="coerce")
    finite = numeric[np.isfinite(numeric)]
    infinite = int(np.isinf(numeric).sum())
    invalid = series.notna() & numeric.isna()
    cleaned = series.replace([np.inf, -np.inf], np.nan)
    profile = {
        "name": str(series.name),
        "dtype": str(series.dtype),
        "missing": int(series.isna().sum() + infinite),
        "missing_rate": float((series.isna().sum() + infinite) / max(len(series), 1)),
        "unique": int(cleaned.nunique(dropna=True)),
        "non_numeric": int(invalid.sum()),
        "infinite": infinite,
        "minus_one": int((numeric == -1).sum()),
        "numeric": None,
    }
    if len(finite):
        profile["numeric"] = {
            "mean": _number(finite.mean()),
            "std": _number(finite.std()),
            "min": _number(finite.min()),
            "max": _number(finite.max()),
        }
    return profile


def _dataset_profile(frame: pd.DataFrame) -> dict:
    """整表画像：逐字段调用 _field_profile，供质量报告表格展示。"""
    return {"row_count": int(len(frame)), "fields": [_field_profile(frame[column]) for column in frame.columns]}


def _population_stability_index(train: pd.Series, test: pd.Series) -> float | None:
    """计算训练集与预测集之间的 PSI（群体稳定性指数），衡量分布漂移。

    算法步骤：
    1. 以训练集的 10 个分位点（0%、10%…100%）作为分箱边界，首尾改为 ±∞；
    2. 分别统计训练/预测样本落在各箱的比例作为期望分布与真实分布；
    3. 比例下限截断到 1e-6 防止除零/取对数发散；
    4. PSI = Σ (实际比例 - 期望比例) × ln(实际比例 / 期望比例)。
    返回 None 表示样本过少或训练值几乎恒定，无法计算。
    经验判读：< 0.1 稳定，0.1–0.25 轻微漂移，≥ 0.25 显著漂移。
    """
    train_values = pd.to_numeric(train, errors="coerce")
    test_values = pd.to_numeric(test, errors="coerce")
    train_values = train_values[np.isfinite(train_values)].to_numpy(dtype=float)
    test_values = test_values[np.isfinite(test_values)].to_numpy(dtype=float)
    if len(train_values) < 2 or len(test_values) == 0 or np.unique(train_values).size < 2:
        return None
    quantiles = np.unique(np.quantile(train_values, np.linspace(0, 1, 11)))
    if len(quantiles) < 2:
        return None
    bins = quantiles.copy()
    bins[0], bins[-1] = -np.inf, np.inf
    expected = np.histogram(train_values, bins=bins)[0] / len(train_values)
    actual = np.histogram(test_values, bins=bins)[0] / len(test_values)
    expected = np.clip(expected, 1e-6, None)
    actual = np.clip(actual, 1e-6, None)
    return float(np.sum((actual - expected) * np.log(actual / expected)))


def build_quality_report(train: pd.DataFrame, test: pd.DataFrame | None = None) -> dict:
    """构建训练/预测数据质量报告。

    参数 train：训练集（含标签）；test：预测集，可为 None。
    输出：
    - train / test：两表各自的字段画像；
    - schema：预测集相对训练集缺失/多余的字段与类型不一致字段；
    - drift：共同数值字段的 PSI 与漂移判定，按 PSI 降序；
    - drift_note：判读口径说明，直接展示在前端表格上方。
    """
    train_columns = {column for column in train.columns if column != LABEL_COLUMN}
    if test is None or test.empty:
        return {
            "train": _dataset_profile(train),
            "test": None,
            "schema": None,
            "drift": [],
            "drift_note": "未提供预测数据，跳过 schema 对比与 PSI 漂移分析",
        }
    test_columns = set(test.columns)
    common = [column for column in train.columns if column in test_columns and column not in {ID_COLUMN, LABEL_COLUMN}]
    type_mismatches = [
        column
        for column in common
        if pd.api.types.is_numeric_dtype(train[column]) != pd.api.types.is_numeric_dtype(test[column])
    ]
    drift = []
    for column in common:
        psi = _population_stability_index(train[column], test[column])
        status = "样本不足" if psi is None else "显著漂移" if psi >= 0.25 else "轻微漂移" if psi >= 0.1 else "稳定"
        drift.append({"name": column, "psi": psi, "status": status})
    drift.sort(key=lambda item: item["psi"] if item["psi"] is not None else -1, reverse=True)
    return {
        "train": _dataset_profile(train),
        "test": _dataset_profile(test),
        "schema": {
            "missing_in_test": sorted(train_columns - test_columns),
            "extra_in_test": sorted(test_columns - train_columns),
            "missing_in_train": sorted(test_columns - train_columns),
            "type_mismatches": type_mismatches,
        },
        "drift": drift,
        "drift_note": "PSI < 0.1 为稳定，0.1–0.25 为轻微漂移，≥ 0.25 为显著漂移；仅比较共同数值字段",
    }


def prepare_features(frame: pd.DataFrame) -> pd.DataFrame:
    """原始记录 → 模型输入特征矩阵。

    输入：含中文原始字段的 DataFrame（训练集、预测集或单客户记录均可）。
    输出：仅含数值列的 DataFrame，列顺序与训练时一致（批量预测会再按 bundle 重排）。
    处理步骤：
    1. 去掉客户 ID 与标签列，丢弃全空列；
    2. 全部转数值，非数值/无穷值变为缺失；
    3. 业务哨兵值 -1 与非法负值按缺失处理（见文件顶部常量说明）；
    4. 追加 ENGINEERED_FEATURES 中的 5 个派生特征（原始列存在时）。
    注意：本函数不做缺失填补，填补统一交给训练管道中的 SimpleImputer。
    """
    data = frame.copy()
    data.columns = [str(column).strip() for column in data.columns]
    data = data.loc[:, ~data.columns.str.match(r"^Unnamed(?::|\s|$)")]
    features = data.drop(columns=[ID_COLUMN, LABEL_COLUMN], errors="ignore")
    features = features.dropna(axis=1, how="all")
    for column in features.columns:
        features[column] = pd.to_numeric(features[column], errors="coerce")
    features = features.replace([float("inf"), float("-inf")], pd.NA)

    sentinel_columns = [column for column in features.columns if column in SENTINEL_MISSING_COLUMNS]
    if sentinel_columns:
        features[sentinel_columns] = features[sentinel_columns].mask(
            features[sentinel_columns] == SENTINEL_VALUE
        )

    # 天数与费用不可能为负，负值属于数据异常，按缺失处理
    negative_columns = [column for column in features.columns if column in NEGATIVE_INVALID_COLUMNS]
    if negative_columns:
        features[negative_columns] = features[negative_columns].mask(features[negative_columns] < 0)

    for target, source in ENGINEERED_FEATURES.items():
        if source in data.columns:
            values = pd.to_numeric(data[source], errors="coerce")
            if target in {"usage_change_rate", "monthly_fee_change_rate"}:
                values = values / 100.0
            features[target] = values
    return features
