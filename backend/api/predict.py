"""流失预测路由：单客户实时预测与批量文件预测。

批量预测为异步任务（202 + job_id 轮询），批次结果落库后可选择、导出 CSV 或删除；
每次批量预测完成后前端会广播 prediction:updated 事件，总览与名单页据此自动刷新。
"""
from fastapi import APIRouter, Depends, HTTPException, Request, Response, UploadFile

from backend.dependencies import get_current_user, get_db
from backend.schemas import SinglePredictRequest, success
from backend.services import BatchPredictionRunningError, PredictionService

router = APIRouter(prefix="/api/predict", tags=["流失预测"])


@router.post("/churn")
def churn(payload: SinglePredictRequest, request: Request, db=Depends(get_db), _=Depends(get_current_user)):
    """单客户预测：返回校准后概率、风险等级、Top12 SHAP 归因与挽留建议，并落库。"""
    try:
        return success(PredictionService(db, request.app.state.model_store).single(payload.record))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/batch", status_code=202)
async def batch(file: UploadFile, request: Request, _=Depends(get_current_user)):
    """提交批量预测任务（202）：返回 job_id 与总行数，前端轮询进度。"""
    try:
        frame, _ = await request.app.state.data_service.parse_upload(file)
        job = request.app.state.batch_service.submit(frame, file.filename or "customers.csv")
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except BatchPredictionRunningError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return success(job)


@router.get("/batch/{job_id}")
def batch_status(job_id: str, request: Request, _=Depends(get_current_user)):
    """轮询批量预测进度：processed/total/progress/status，成功后 result 含批次统计。"""
    try:
        return success(request.app.state.batch_service.status(job_id))
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/batches")
def batches(request: Request, db=Depends(get_db), _=Depends(get_current_user)):
    """最近 50 个批量预测批次，供总览页批次筛选与历史列表使用。"""
    return success(PredictionService(db, request.app.state.model_store).batches())


@router.get("/batches/{batch_id}/export")
def export(batch_id: str, request: Request, db=Depends(get_db), _=Depends(get_current_user)):
    """导出批次结果为 CSV（含 BOM，Excel 可直接打开），按流失概率降序。"""
    try:
        content = PredictionService(db, request.app.state.model_store).export(batch_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return Response(
        content=content.encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="churn_{batch_id}.csv"'},
    )


@router.delete("/batches/{batch_id}")
def delete_batch(batch_id: str, request: Request, db=Depends(get_db), _=Depends(get_current_user)):
    """删除批次及其全部预测记录，批次不存在返回 404。"""
    try:
        return success(PredictionService(db, request.app.state.model_store).delete_batch(batch_id))
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
