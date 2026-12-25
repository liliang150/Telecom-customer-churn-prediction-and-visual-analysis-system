"""数据管理路由：数据概览、EDA、上传校验/确认、数据版本恢复与字段级处理演示。

上传采用“两阶段”流程：
1. POST /upload 解析并校验，文件落在暂存区，返回预览与清洗报告；
2. POST /confirm 才真正生成版本快照并替换生效数据（仅管理员）。
这样误传文件不会直接污染训练数据。
"""
from fastapi import APIRouter, Depends, HTTPException, Request, UploadFile

from backend.dependencies import get_current_user, require_admin
from backend.ml.eda import build_eda
from backend.ml.preprocessing import clean_dataframe, prepare_features
from backend.schemas import DataConfirmRequest, VersionRequest, success
from backend.services import records

router = APIRouter(prefix="/api/data", tags=["数据管理"])


@router.get("/overview")
def overview(request: Request, _=Depends(get_current_user)):
    """数据概览：规模、缺失、重复 ID、标签分布、质量报告与当前数据版本。"""
    return success(request.app.state.data_service.overview())


@router.get("/sample")
def sample(request: Request, _=Depends(get_current_user)):
    """取预测数据首行作为单客户预测页的演示样本。"""
    return success(request.app.state.data_service.sample())


@router.get("/eda")
def eda(request: Request, _=Depends(get_current_user)):
    """基于训练集的探索性分析：相关性 Top 特征、分箱流失率与相关矩阵。"""
    return success(build_eda(request.app.state.data_service.train()))


@router.post("/upload")
async def upload(kind: str, file: UploadFile, request: Request, _=Depends(get_current_user)):
    """上传并校验数据文件（第一阶段）。

    参数 kind：train（训练数据，必须有 0/1 标签）或 predict（待预测数据）。
    返回暂存文件名与预览；校验失败返回 422 及具体原因。
    """
    if kind not in {"train", "predict"}:
        raise HTTPException(status_code=422, detail="kind 必须为 train 或 predict")
    service = request.app.state.data_service
    try:
        frame, content = await service.parse_upload(file)
        cleaned, report = service.validate_upload(kind, frame)
        saved_name = service.save_upload(file.filename or "data.csv", content)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return success(
        {"saved_name": saved_name, "kind": kind, "status": "pending", "report": report, "preview": records(cleaned.head(8))}
    )


@router.post("/confirm")
def confirm_upload(payload: DataConfirmRequest, request: Request, _=Depends(require_admin)):
    """确认替换生效数据（第二阶段，仅管理员）：生成数据版本快照并切换指针。"""
    try:
        return success(request.app.state.data_service.confirm_upload(payload.saved_name, payload.kind))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/versions")
def data_versions(request: Request, _=Depends(get_current_user)):
    """列出训练/预测数据的历史版本，标注当前生效版本。"""
    return success(request.app.state.data_service.versions())


@router.post("/versions/activate")
def activate_data_version(payload: VersionRequest, request: Request, _=Depends(require_admin)):
    """恢复指定数据版本（仅管理员），只替换该版本对应的 train.csv 或 test.csv。"""
    try:
        return success(request.app.state.data_service.activate_version(payload.version))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/clean")
async def clean(file: UploadFile, request: Request, _=Depends(get_current_user)):
    """演示数据清洗：返回去重前后的行数统计与前 8 行预览，不写入任何数据。"""
    try:
        frame, _ = await request.app.state.data_service.parse_upload(file)
        cleaned, report = clean_dataframe(frame)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return success({"report": report, "preview": records(cleaned.head(8))})


@router.post("/features/generate")
async def generate_features(file: UploadFile, request: Request, _=Depends(get_current_user)):
    """演示特征派生：返回派生后的特征列名、行数与前 8 行预览，不写入任何数据。"""
    try:
        frame, _ = await request.app.state.data_service.parse_upload(file)
        features = prepare_features(frame)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return success({"rows": len(features), "feature_columns": features.columns.tolist(), "preview": records(features.head(8))})
