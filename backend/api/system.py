"""系统信息路由：运行时环境、当前模型与数据版本、依赖版本与功能模块清单。"""
from __future__ import annotations

import platform
import sys

from fastapi import APIRouter, Depends, Request

from backend.dependencies import get_current_user
from backend.schemas import success

router = APIRouter(prefix="/api/system", tags=["系统信息"])

MODULES = [
    {"name": "风险总览", "description": "按预测批次汇总客户风险规模、概率分布、区域差异与高风险客户清单。"},
    {"name": "重点客户", "description": "按风险等级、区域、费用和客户编号筛选客户，并可查看单客户 SHAP 归因。"},
    {"name": "特征分析", "description": "展示全局 SHAP 重要性、蜂群图和单特征依赖关系。"},
    {"name": "流失预测", "description": "支持单客户实时预测与批量文件预测，批量任务在后台执行并可查看进度。"},
    {"name": "数据与模型", "description": "管理训练数据版本、模型版本、模型评估、解释性评估与参数敏感性实验。"},
    {"name": "系统信息", "description": "展示运行时环境、当前模型与数据版本、依赖版本和功能模块。"},
]


def _version(module_name: str) -> str | None:
    """读取依赖包版本；未安装时返回 None，由前端显示“未安装”。"""
    try:
        module = __import__(module_name)
    except ImportError:
        return None
    return getattr(module, "__version__", None)


@router.get("/info")
def info(request: Request, _=Depends(get_current_user)):
    """汇总系统信息。

    模型信息整体包在 try 中：未上线模型时返回 model=None，页面仍可展示环境与依赖，
    不至于因模型缺失导致“系统信息”页整体报错。
    """
    app = request.app
    store = app.state.model_store
    model = None
    try:
        bundle = store.load_active()
        metadata = bundle["metadata"]
        metrics = (metadata.get("metrics") or {}).get("xgboost") or {}
        model = {
            "version": metadata.get("version"),
            "created_at": metadata.get("created_at"),
            "rows": metadata.get("rows"),
            "feature_count": len(bundle.get("feature_columns") or []),
            "auc": metrics.get("auc"),
            "recall": metrics.get("recall"),
        }
    except Exception:
        model = None
    settings = app.state.settings
    return success(
        {
            "name": "电信客户流失预测与可视化分析系统",
            "version": app.version,
            "python": sys.version.split()[0],
            "platform": platform.platform(),
            "database": {"engine": "SQLite", "file": settings.database_path.name},
            "model": model,
            "data_version": app.state.data_service.active_version(),
            "dependencies": {
                "fastapi": _version("fastapi"),
                "xgboost": _version("xgboost"),
                "shap": _version("shap"),
                "pandas": _version("pandas"),
                "numpy": _version("numpy"),
                "scikit-learn": _version("sklearn"),
            },
            "modules": MODULES,
        }
    )
