"""可视化分析路由：风险总览、重点客户名单、单客户 SHAP、全局特征与依赖关系。

数据来源分两类：
- 数据库中的预测结果（dashboard / risk / shap）：反映“当前预测范围内”的客户；
- 模型产物 explanations.json（features / dependency）：反映训练时的全局归因。
"""
from fastapi import APIRouter, Depends, HTTPException, Query, Request

from backend.dependencies import get_current_user, get_db
from backend.schemas import success
from backend.services import PredictionService

router = APIRouter(prefix="/api/analysis", tags=["可视化分析"])


@router.get("/shap")
def shap(customer_id: str, request: Request, db=Depends(get_db), _=Depends(get_current_user)):
    """单客户 SHAP 归因：取该客户最近一次预测记录，返回 Top 特征与挽留建议。"""
    try:
        return success(PredictionService(db, request.app.state.model_store).explanation(customer_id))
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/features")
def features(request: Request, _=Depends(get_current_user)):
    """全局特征重要性 Top20 + Top12 特征的蜂群图样本（来自模型解释产物）。"""
    explanations = request.app.state.model_store.explanations()
    global_items = explanations["global"][:20]
    top_names = {item["feature"] for item in global_items[:12]}
    swarm = [item for item in explanations.get("swarm", []) if item["feature"] in top_names]
    return success({"global": global_items, "swarm": swarm})


@router.get("/dependency")
def dependency(
    request: Request,
    feature: str | None = None,
    db=Depends(get_db),
    _=Depends(get_current_user),
):
    """单特征依赖数据：特征取值 vs SHAP 贡献；不传 feature 时默认取重要性第一名。"""
    try:
        return success(PredictionService(db, request.app.state.model_store).feature_dependency(feature))
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/risk")
def risk(
    request: Request,
    batch_id: str | None = None,
    risk_level: str | None = None,
    region: str | None = None,
    min_fee: float | None = None,
    customer_id: str | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=200),
    db=Depends(get_db),
    _=Depends(get_current_user),
):
    """重点客户分页查询：支持风险等级/区域/最低月费/客户 ID 组合筛选，按概率降序。"""
    service = PredictionService(db, request.app.state.model_store)
    return success(service.risk(batch_id, risk_level, region, min_fee, customer_id, page, page_size))


@router.get("/dashboard")
def dashboard(request: Request, batch_id: str | None = None, db=Depends(get_db), _=Depends(get_current_user)):
    """风险总览聚合：KPI、概率直方图、风险分布、区域高风险率、高风险名单与费用散点。"""
    service = PredictionService(db, request.app.state.model_store)
    return success(service.dashboard(request.app.state.data_service, batch_id=batch_id))
