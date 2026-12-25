"""模型管理路由：评估指标、阈值曲线、解释性评估、评估摘要导出，
以及训练/敏感性/Lasso 三类后台任务的提交与状态轮询、模型版本切换与删除。

所有耗时操作（训练、敏感性、特征筛选）都通过 202 + job_id 异步返回，
前端轮询 .../{job_id} 获取进度；写操作仅管理员可调用。
"""
from fastapi import APIRouter, Depends, HTTPException, Request, Response

from backend.artifacts import ActiveModelDeletionError
from backend.dependencies import get_current_user, get_db, require_admin
from backend.ml.report import build_evaluation_report
from backend.ml.threshold_curve import build_threshold_curve
from backend.ml.training import train_models
from backend.schemas import TrainRequest, VersionRequest, success
from backend.services import (
    FeatureSelectionRunningError,
    PredictionService,
    SensitivityRunningError,
    TrainingAlreadyRunningError,
)

router = APIRouter(prefix="/api/model", tags=["模型管理"])


@router.get("/evaluate")
def evaluate(request: Request, _=Depends(get_current_user)):
    """当前上线模型的完整版本元数据（指标、数据划分、阈值、校准与清洗报告）。"""
    bundle = request.app.state.model_store.load_active()
    return success(bundle["metadata"])


@router.get("/threshold-curve")
def threshold_curve(request: Request, _=Depends(get_current_user)):
    """阈值-指标权衡曲线。

    计算需重新划分数据并预测，因此按（模型版本, 数据版本）做进程内缓存，
    模型或数据任一变化都会自动失效重算。
    """
    app = request.app
    bundle = app.state.model_store.load_active()
    cache_key = (bundle["metadata"].get("version"), app.state.data_service.active_version())
    cache = getattr(app.state, "threshold_curve_cache", None)
    if cache and cache.get("key") == cache_key:
        return success(cache["payload"])
    payload = build_threshold_curve(app.state.data_service.train(), bundle)
    app.state.threshold_curve_cache = {"key": cache_key, "payload": payload}
    return success(payload)


@router.get("/explainability")
def explainability(request: Request, db=Depends(get_db), _=Depends(get_current_user)):
    """解释性评估：归因集中度、与逻辑回归的模型一致率、分风险等级 Top 归因。"""
    return success(PredictionService(db, request.app.state.model_store).explainability())


@router.get("/evaluation-report")
def evaluation_report(request: Request, db=Depends(get_db), _=Depends(get_current_user)):
    """导出 Markdown 评估摘要；解释性评估失败时该节留空，不影响整体导出。"""
    store = request.app.state.model_store
    metadata = store.load_active()["metadata"]
    try:
        explainability = PredictionService(db, store).explainability()
    except Exception:
        explainability = None
    sensitivity = request.app.state.sensitivity_service.latest()
    content = build_evaluation_report(metadata, explainability, sensitivity)
    version = metadata.get("version", "report")
    return Response(
        content=content.encode("utf-8"),
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="model_evaluation_{version}.md"'},
    )


@router.get("/feature-selection")
def latest_feature_selection(request: Request, _=Depends(get_current_user)):
    """最近一次 Lasso 特征筛选实验结果；从未运行过返回 null。"""
    return success(request.app.state.feature_selection_service.latest())


@router.post("/feature-selection", status_code=202)
def run_feature_selection(payload: TrainRequest, request: Request, _=Depends(require_admin)):
    """启动特征筛选实验（202）：返回 job_id，已有任务在跑时返回 409。"""
    try:
        job = request.app.state.feature_selection_service.submit(quick=payload.quick)
    except FeatureSelectionRunningError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return success(job)


@router.get("/feature-selection/{job_id}")
def feature_selection_status(job_id: str, request: Request, _=Depends(get_current_user)):
    """轮询特征筛选进度：completed/total/current_label/progress/status。"""
    try:
        return success(request.app.state.feature_selection_service.status(job_id))
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/sensitivity")
def latest_sensitivity(request: Request, _=Depends(get_current_user)):
    """最近一次最大树深敏感性实验结果；从未运行过返回 null。"""
    return success(request.app.state.sensitivity_service.latest())


@router.post("/sensitivity", status_code=202)
def run_sensitivity(payload: TrainRequest, request: Request, _=Depends(require_admin)):
    """启动参数敏感性实验（202）：返回 job_id，已有任务在跑时返回 409。"""
    try:
        job = request.app.state.sensitivity_service.submit(quick=payload.quick)
    except SensitivityRunningError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return success(job)


@router.get("/sensitivity/{job_id}")
def sensitivity_status(job_id: str, request: Request, _=Depends(get_current_user)):
    """轮询敏感性实验进度：completed/total/current_depth/progress/status。"""
    try:
        return success(request.app.state.sensitivity_service.status(job_id))
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/train", status_code=202)
def train(payload: TrainRequest, request: Request, _=Depends(require_admin)):
    """提交训练任务（202）。

    训练产物只写入新的版本目录，不会自动上线；需管理员在页面确认后再调用 /activate。
    """
    try:
        job = request.app.state.training_service.submit(quick=payload.quick, trainer=train_models)
    except TrainingAlreadyRunningError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return success(job)


@router.get("/train/{job_id}")
def training_status(job_id: str, request: Request, _=Depends(get_current_user)):
    """轮询训练进度：status 为 queued/running/succeeded/failed，成功后 result 含指标。"""
    try:
        return success(request.app.state.training_service.status(job_id))
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/versions")
def versions(request: Request, _=Depends(get_current_user)):
    """列出全部模型版本（含指标、创建时间与 active 标记）。"""
    return success(request.app.state.model_store.versions())


@router.post("/activate")
def activate(payload: VersionRequest, request: Request, _=Depends(require_admin)):
    """切换上线模型：只改写 active.json 指针，历史版本与预测结果均保留。"""
    try:
        request.app.state.model_store.activate(payload.version)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return success({"version": payload.version, "active": True})


@router.delete("/versions/{version}")
def delete_version(version: str, request: Request, _=Depends(require_admin)):
    """删除指定模型版本：当前上线版本返回 409，版本不存在返回 404。"""
    try:
        request.app.state.model_store.delete(version)
    except ActiveModelDeletionError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return success({"version": version, "deleted": True})
