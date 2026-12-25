"""业务服务层：数据版本管理、四类后台任务与预测/解释服务。

本模块是路由与算法之间的粘合层，包含五类服务：
- DataService：CSV 读取缓存、上传校验清洗、数据快照与版本指针；
- TrainingJobService：模型训练后台任务（串行执行，前端轮询状态）；
- PredictionService：单客户/批量预测落库，以及总览、风险名单、SHAP 解释、导出等查询；
- BatchPredictionJobService：批量预测后台任务（带进度上报）；
- SensitivityJobService / FeatureSelectionJobService：参数敏感性与 Lasso 特征筛选实验。

后台任务统一采用“单 worker 线程池 + 内存任务表 + 互斥锁”的轻量实现：
同一类任务同时只允许一个在跑，任务状态（queued/running/succeeded/failed）由前端轮询获取。
"""
from __future__ import annotations

import hashlib
import io
import json
import re
import shutil
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd
from fastapi import UploadFile
from sqlalchemy import Integer, cast, func

from backend.artifacts import ArtifactStore
from backend.database import Prediction, PredictionBatch
from backend.ml.prediction import ChurnPredictor
from backend.ml.preprocessing import ID_COLUMN, LABEL_COLUMN, build_quality_report, clean_dataframe, prepare_features
from backend.ml.risk import retention_advice, risk_level
from backend.ml.feature_selection import LASSO_C_VALUES, evaluate_feature_selection
from backend.ml.sensitivity import DEFAULT_DEPTHS, evaluate_depth_sensitivity
from backend.ml.training import train_models


def records(frame: pd.DataFrame) -> list[dict]:
    """把 DataFrame 转成可直接 JSON 序列化的记录列表（保留中文、NaN 转 null）。"""
    return json.loads(frame.to_json(orient="records", force_ascii=False))


class DataService:
    """训练/预测数据的读写与版本管理。

    文件布局：
        数据集/train.csv、数据集/test.csv     # 当前生效数据
        data/uploads/                        # 上传暂存区（确认前不影响生效数据）
        data/versions/d<20位时间戳>/         # 每次确认替换生成一个不可变快照
            train.csv | test.csv + metadata.json
        data/versions/active.json            # {"version": 训练版本, "predict_version": 预测版本}
    训练数据与预测数据各自维护版本指针，互不影响。
    """

    def __init__(self, train_path: Path, test_path: Path, upload_dir: Path):
        self.train_path = train_path
        self.test_path = test_path
        self.upload_dir = upload_dir
        self.upload_dir.mkdir(parents=True, exist_ok=True)
        self.versions_dir = upload_dir.parent / "versions"

    @property
    def version_pointer(self) -> Path:
        """数据版本指针文件（与上传目录同级）。"""
        return self.versions_dir / "active.json"

    @staticmethod
    @lru_cache(maxsize=8)
    def _read_cached(path: str, modified: int) -> pd.DataFrame:
        """按“路径 + 文件修改时间(ns)”缓存原始 DataFrame。

        键里带 mtime，任何一次数据替换都会让旧缓存自然失效，无需手工清理；
        最多缓存 8 个文件，足够覆盖 train/test 与其相邻版本。
        """
        return pd.read_csv(path)

    def _read(self, path: Path) -> pd.DataFrame:
        """读取 CSV 并返回副本，避免调用方修改污染缓存对象。"""
        if not path.is_file():
            return pd.DataFrame()
        return self._read_cached(str(path), path.stat().st_mtime_ns).copy()

    def train(self) -> pd.DataFrame:
        """当前训练数据（含标签列“是否流失”）。"""
        return self._read(self.train_path)

    def test(self) -> pd.DataFrame:
        """当前待预测数据（无标签，仅用于批量预测演示）。"""
        return self._read(self.test_path)

    def test_exists(self) -> bool:
        """判断预测数据文件是否存在且非空。"""
        return self.test_path.is_file() and self.test_path.stat().st_size > 0

    def overview(self) -> dict:
        """数据概览：规模、缺失、重复 ID、标签分布、前 8 行预览与质量报告。

        供“数据与模型”页的数据资产面板使用，同时返回当前生效数据版本号。
        """
        train = self.train()
        test = self.test()
        test_has_data = self.test_exists() and len(test) > 0
        label_distribution = {}
        if LABEL_COLUMN in train.columns:
            counts = train[LABEL_COLUMN].value_counts().sort_index()
            label_distribution = {str(int(key)): int(value) for key, value in counts.items()}
        overview = {
            "train_rows": int(len(train)),
            "test_rows": int(len(test)) if test_has_data else None,
            "test_available": test_has_data,
            "column_count": int(len(train.columns)),
            "missing_values": int(train.isna().sum().sum()),
            "duplicate_ids": int(train[ID_COLUMN].duplicated().sum()) if ID_COLUMN in train else 0,
            "label_distribution": label_distribution,
            "feature_columns": [column for column in train.columns if column not in {ID_COLUMN, LABEL_COLUMN}],
            "preview": records(train.head(8)),
            "test_has_label": bool(test_has_data and LABEL_COLUMN in test.columns),
            "data_version": self.active_version(),
            "quality_report": build_quality_report(train, test if test_has_data else None),
        }
        return overview

    def sample(self) -> dict:
        """取预测数据首行作为“演示客户”，供单客户预测页一键填表。"""
        if not self.test_exists():
            return {"customer_id": None, "record": {}}
        test = self.test()
        if test.empty:
            return {"customer_id": None, "record": {}}
        row = test.iloc[[0]]
        customer_id = int(row.iloc[0][ID_COLUMN]) if ID_COLUMN in row.columns else None
        record_frame = row.drop(columns=[LABEL_COLUMN], errors="ignore")
        return {"customer_id": customer_id, "record": records(record_frame)[0] if len(record_frame) > 0 else {}}

    @staticmethod
    def parse_content(filename: str, content: bytes) -> pd.DataFrame:
        """按扩展名把上传字节流解析为 DataFrame。

        仅接受 .csv/.xlsx/.xls；解析失败或结果为空时抛 ValueError，
        由路由层统一转换为 422 错误提示。
        """
        suffix = Path(filename).suffix.lower()
        if suffix not in {".csv", ".xlsx", ".xls"}:
            raise ValueError("仅支持 CSV、XLSX 或 XLS 文件")
        if not content:
            raise ValueError("上传文件为空")
        try:
            if suffix == ".csv":
                frame = pd.read_csv(io.BytesIO(content))
            else:
                frame = pd.read_excel(io.BytesIO(content))
        except Exception as exc:
            raise ValueError(f"文件解析失败：{exc}") from exc
        if frame.empty:
            raise ValueError("文件中没有可处理的数据")
        return frame

    @classmethod
    async def parse_upload(cls, file: UploadFile) -> tuple[pd.DataFrame, bytes]:
        """读取上传文件并解析，返回 (DataFrame, 原始字节)，原始字节用于暂存落盘。"""
        content = await file.read()
        return cls.parse_content(file.filename or "", content), content

    def save_upload(self, filename: str, content: bytes) -> str:
        """把上传内容写入暂存区，返回带时间戳前缀的安全文件名。

        文件名中除字母数字、下划线、点、短横线、中文外的字符统一替换为下划线，
        并加 UTC 微秒时间戳前缀，避免同名覆盖与路径穿越。
        """
        safe_name = re.sub(r"[^\w.\-\u4e00-\u9fff]", "_", filename or "data.csv")
        path = self.upload_dir / f"{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S%f')}_{safe_name}"
        path.write_bytes(content)
        return path.name

    def validate_upload(self, kind: str, frame: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
        """上传数据校验：清洗 → 训练数据还需校验标签 → 校验字段齐备。

        参数 kind："train" 表示替换训练数据，"predict" 表示替换待预测数据。
        返回 (清洗后的 DataFrame, 清洗报告)；任一项不满足即抛 ValueError。
        校验字段时以当前训练数据的列（除标签外）为基准，保证与模型输入一致。
        """
        if kind not in {"train", "predict"}:
            raise ValueError("kind 必须为 train 或 predict")
        cleaned, report = clean_dataframe(frame)
        if kind == "train":
            # 标签必须同时含有 0 与 1，否则无法训练二分类模型
            if LABEL_COLUMN not in cleaned.columns:
                raise ValueError(f"训练数据必须包含标签字段：{LABEL_COLUMN}")
            labels = pd.to_numeric(cleaned[LABEL_COLUMN], errors="coerce")
            if labels.isna().any() or labels.nunique() != 2 or not set(labels.unique()).issubset({0, 1}):
                raise ValueError("标签字段必须同时包含 0 和 1 两类有效样本")
        required = [column for column in self.train().columns if column != LABEL_COLUMN]
        missing = [column for column in required if column not in cleaned.columns]
        if missing:
            raise ValueError("文件缺少必需特征：" + "、".join(missing[:6]))
        if prepare_features(cleaned).shape[1] == 0:
            raise ValueError("文件没有可用于建模或预测的特征")
        return cleaned, report

    def _staged_path(self, saved_name: str) -> Path:
        """定位暂存文件；拒绝包含目录成分的文件名，防止越界读写。"""
        if Path(saved_name).name != saved_name:
            raise ValueError("暂存文件名无效")
        path = self.upload_dir / saved_name
        if not path.is_file():
            raise FileNotFoundError("暂存文件不存在或已处理")
        return path

    def _read_pointer(self) -> dict:
        """读取版本指针；文件缺失或损坏时返回空字典。"""
        if not self.version_pointer.is_file():
            return {}
        try:
            return json.loads(self.version_pointer.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return {}

    @staticmethod
    def _pointer_key(kind: str) -> str:
        """训练数据与预测数据分别对应指针里的不同键，互不覆盖。"""
        return "version" if kind == "train" else "predict_version"

    def active_version(self) -> str | None:
        """当前生效的训练数据版本号。"""
        return self._read_pointer().get("version")

    def active_predict_version(self) -> str | None:
        """当前生效的预测数据版本号。"""
        return self._read_pointer().get("predict_version")

    def _set_active_version(self, version: str, kind: str) -> None:
        """更新指针中的对应键，并以“临时文件 + replace”方式原子写入。"""
        pointer = self._read_pointer()
        pointer[self._pointer_key(kind)] = version
        self.versions_dir.mkdir(parents=True, exist_ok=True)
        temporary = self.versions_dir / "active.tmp"
        temporary.write_text(json.dumps(pointer), encoding="utf-8")
        temporary.replace(self.version_pointer)

    @staticmethod
    def _copy_atomic(source: Path, target: Path) -> None:
        """先复制到同目录临时文件再替换目标，避免读取方看到写了一半的 CSV。"""
        temporary = target.with_name(target.name + ".tmp")
        shutil.copyfile(source, temporary)
        temporary.replace(target)

    @staticmethod
    def _file_hash(path: Path) -> str:
        """计算文件 SHA-256，写入版本元数据用于溯源与完整性核对。"""
        return hashlib.sha256(path.read_bytes()).hexdigest()

    def confirm_upload(self, saved_name: str, kind: str) -> dict:
        """确认替换数据：二次校验 → 生成版本快照 → 原子覆盖生效文件 → 更新指针 → 删除暂存。

        返回版本元数据（版本号、来源文件、行数、文件哈希等），active 标记为 True。
        注意：确认后当前模型不会自动重训，需在“数据与模型”页手动训练候选模型。
        """
        staged = self._staged_path(saved_name)
        frame = self.parse_content(saved_name, staged.read_bytes())
        cleaned, _ = self.validate_upload(kind, frame)
        # 版本号 d+UTC 微秒时间戳，既唯一又可按名称排序
        version = datetime.now(timezone.utc).strftime("d%Y%m%d%H%M%S%f")
        version_dir = self.versions_dir / version
        version_dir.mkdir(parents=True, exist_ok=False)
        target = self.train_path if kind == "train" else self.test_path
        snapshot = version_dir / target.name
        cleaned.to_csv(snapshot, index=False)
        row_count = int(len(cleaned))
        metadata = {
            "version": version,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "kind": kind,
            "source_file": saved_name,
            "row_count": row_count,
            "file_hash": self._file_hash(snapshot),
        }
        (version_dir / "metadata.json").write_text(
            json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        self._copy_atomic(snapshot, target)
        self._set_active_version(version, kind)
        staged.unlink()
        return {**metadata, "active": True}

    def versions(self) -> list[dict]:
        """列出全部数据版本，标注 kind、active 与 restorable（快照是否还在）。"""
        pointer = self._read_pointer()
        items = []
        for path in self.versions_dir.glob("d*/metadata.json"):
            metadata = json.loads(path.read_text(encoding="utf-8"))
            kind = metadata.get("kind", "train")
            metadata["kind"] = kind
            metadata.setdefault("row_count", metadata.get("train_rows"))
            metadata["active"] = metadata["version"] == pointer.get(self._pointer_key(kind))
            metadata["restorable"] = (path.parent / ("train.csv" if kind == "train" else "test.csv")).is_file()
            items.append(metadata)
        items.sort(key=lambda item: item["created_at"], reverse=True)
        return items

    def activate_version(self, version: str) -> dict:
        """恢复历史数据版本：把该版本快照复制回生效文件并更新指针。

        仅替换该版本对应的 train.csv 或 test.csv，不影响另一类数据与当前模型。
        """
        if Path(version).name != version:
            raise ValueError("数据版本无效")
        version_dir = self.versions_dir / version
        metadata_path = version_dir / "metadata.json"
        if not metadata_path.is_file():
            raise FileNotFoundError(f"数据版本不存在：{version}")
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        kind = metadata.get("kind", "train")
        snapshot = version_dir / ("train.csv" if kind == "train" else "test.csv")
        if not snapshot.is_file():
            raise FileNotFoundError(f"数据版本不存在：{version}")
        target = self.train_path if kind == "train" else self.test_path
        self._copy_atomic(snapshot, target)
        self._set_active_version(version, kind)
        return {**metadata, "kind": kind, "active": True}


class TrainingAlreadyRunningError(RuntimeError):
    """已有训练任务在执行时抛出（路由映射为 409）。"""


class TrainingJobService:
    """模型训练后台任务服务。

    使用单线程池串行执行训练，天然避免两个训练同时读写 artifacts/；
    _active_job_id 记录在跑的任务，用于拒绝重复提交；
    任务结果只写入磁盘新版本目录，不会自动切换上线模型。
    """

    def __init__(self, data_service: DataService, output_dir: Path, trainer=None):
        self.data_service = data_service
        self.output_dir = output_dir
        self._trainer = trainer
        self._jobs: dict[str, dict] = {}
        self._active_job_id: str | None = None
        self._lock = threading.Lock()
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="model-training")

    def submit(self, quick: bool = False, trainer=None) -> dict:
        """提交训练任务并立即返回初始状态（status=queued）。

        参数 quick：True 时用少量树与浅层参数快速跑通流程；
        参数 trainer：可注入训练函数，单元测试用它替换真实训练。
        """
        with self._lock:
            if self._active_job_id is not None:
                raise TrainingAlreadyRunningError("已有模型训练任务正在执行，请等待完成后再试")
            job_id = uuid.uuid4().hex[:16]
            self._jobs[job_id] = {
                "job_id": job_id,
                "status": "queued",
                "created_at": datetime.now(timezone.utc).isoformat(),
                "result": None,
                "error": None,
            }
            self._active_job_id = job_id
            self._executor.submit(self._run, job_id, quick, trainer)
            return dict(self._jobs[job_id])

    def _run(self, job_id: str, quick: bool, trainer) -> None:
        """线程池中实际执行：running →（succeeded | failed），结束后释放占位。"""
        with self._lock:
            self._jobs[job_id]["status"] = "running"
            self._jobs[job_id]["started_at"] = datetime.now(timezone.utc).isoformat()
        try:
            handler = trainer or self._trainer or train_models
            result = handler(self.data_service.train(), self.output_dir, quick=quick)
            with self._lock:
                self._jobs[job_id].update(
                    status="succeeded", result=result, finished_at=datetime.now(timezone.utc).isoformat()
                )
        except Exception as exc:
            with self._lock:
                self._jobs[job_id].update(
                    status="failed", error=str(exc), finished_at=datetime.now(timezone.utc).isoformat()
                )
        finally:
            with self._lock:
                self._active_job_id = None

    def status(self, job_id: str) -> dict:
        """查询训练任务状态；任务 ID 不存在时抛 LookupError（路由转 404）。"""
        with self._lock:
            if job_id not in self._jobs:
                raise LookupError("训练任务不存在")
            return dict(self._jobs[job_id])


class PredictionService:
    """预测与解释查询服务。

    职责边界：
    - 写：单客户预测与批量预测均落库，供总览、名单、导出复用；
    - 读：风险总览、重点客户分页、单客户 SHAP、蜂群/依赖图、解释性评估汇总。
    所有“当前预测范围”默认取最近批次（batch_id 为空时回退到单客户记录）。
    """

    def __init__(self, db, store: ArtifactStore):
        self.db = db
        self.store = store

    @staticmethod
    def _region(record: dict) -> str | None:
        """从原始记录取“地理区域”作为筛选维度，缺失时存 None。"""
        value = record.get("地理区域")
        return None if pd.isna(value) else str(value)

    @staticmethod
    def _monthly_fee(record: dict) -> float | None:
        """从原始记录取“平均月费用”，用于费用筛选与散点图。"""
        value = record.get("平均月费用")
        return None if pd.isna(value) else float(value)

    def single(self, record: dict) -> dict:
        """单客户实时预测。

        输入：record 为原始字段字典（至少含训练时使用的原始特征）。
        输出：customer_id、model_version、predicted_at、probability、risk_level、
              top_features（Top12 SHAP，按 |SHAP| 降序）、base_value、output_value、advice。
        副作用：把本次结果写入 predictions 表（batch_id 为空）。
        """
        if not record:
            raise ValueError("客户特征不能为空")
        bundle = self.store.load_active()
        predictor = ChurnPredictor(bundle)
        frame = pd.DataFrame([record])
        result = predictor.predict(frame)
        version = bundle["metadata"]["version"]
        customer_id = str(record.get(ID_COLUMN, f"single-{uuid.uuid4().hex[:8]}"))
        entity = Prediction(
            batch_id=None,
            customer_id=customer_id,
            probability=result["probability"],
            risk_level=result["risk_level"],
            region=self._region(record),
            monthly_fee=self._monthly_fee(record),
            model_version=version,
            payload_json=json.dumps(record, ensure_ascii=False, default=str),
            shap_json=json.dumps(result, ensure_ascii=False),
            advice=result["advice"],
        )
        self.db.add(entity)
        self.db.commit()
        return {
            "customer_id": customer_id,
            "model_version": version,
            "predicted_at": entity.created_at.isoformat(),
            **result,
        }

    def batch(self, frame: pd.DataFrame, filename: str, progress=None) -> dict:
        """批量预测：清洗 → 校验字段 → 校准概率 → 分块计算 SHAP → 落库并返回批次统计。

        参数 progress：可选回调 progress(已处理行数, 总行数)，供后台任务上报进度。
        SHAP 按 2000 行分块计算，控制单次内存占用；每行只保留 |SHAP| 最大的 12 个特征，
        与单客户预测的展示口径保持一致。
        """
        bundle = self.store.load_active()
        cleaned, report = clean_dataframe(frame)
        # 字段以训练时的原始特征为准，缺列直接拒绝，避免静默产生错误预测
        missing = [column for column in bundle["raw_feature_columns"] if column not in cleaned.columns]
        if missing:
            raise ValueError("文件缺少必需特征：" + "、".join(missing[:6]))
        predictor = ChurnPredictor(bundle)
        probabilities, matrix = predictor.predict_batch(cleaned)
        total = len(cleaned)
        if progress:
            progress(0, total)
        transformed = predictor.model.named_steps["imputer"].transform(matrix)
        if total:
            blocks = []
            chunk_size = 2000
            for start in range(0, total, chunk_size):
                stop = min(start + chunk_size, total)
                blocks.append(np.asarray(predictor.explainer.shap_values(transformed[start:stop])))
                if progress:
                    progress(stop, total)
            values = np.vstack(blocks)
        else:
            values = np.zeros((0, len(predictor.feature_columns)))
        version = bundle["metadata"]["version"]
        batch_id = uuid.uuid4().hex[:16]
        levels = [risk_level(float(value)) for value in probabilities]
        counts = {level: levels.count(level) for level in ["低风险", "中风险", "高风险"]}
        batch = PredictionBatch(
            id=batch_id,
            filename=filename,
            total=len(cleaned),
            low=counts["低风险"],
            medium=counts["中风险"],
            high=counts["高风险"],
            model_version=version,
        )
        self.db.add(batch)
        self.db.flush()
        now = datetime.now(timezone.utc)
        rows = []
        source_records = records(cleaned)
        for index, (probability, level, record) in enumerate(zip(probabilities, levels, source_records)):
            # 按 |SHAP| 降序取前 12 个特征：正负方向都保留，兼顾“推高/降低”两类因素
            order = np.argsort(-np.abs(values[index]))[:12]
            top_features = [
                {
                    "feature": predictor.feature_columns[feature_index],
                    "feature_value": float(matrix.iloc[index, feature_index]) if pd.notna(matrix.iloc[index, feature_index]) else None,
                    "shap_value": float(values[index, feature_index]),
                }
                for feature_index in order
            ]
            rows.append(
                {
                    "batch_id": batch_id,
                    "customer_id": str(record.get(ID_COLUMN, index)),
                    "probability": float(probability),
                    "risk_level": level,
                    "region": self._region(record),
                    "monthly_fee": self._monthly_fee(record),
                    "model_version": version,
                    "payload_json": None,
                    "shap_json": json.dumps(top_features, ensure_ascii=False),
                    "advice": retention_advice(float(probability), top_features),
                    "created_at": now,
                }
            )
        if rows:
            self.db.execute(Prediction.__table__.insert(), rows)
        self.db.commit()
        if progress:
            progress(total, total)
        return {
            "batch_id": batch_id,
            "filename": filename,
            "total": len(cleaned),
            "low": counts["低风险"],
            "medium": counts["中风险"],
            "high": counts["高风险"],
            "model_version": version,
            "cleaning_report": report,
        }

    @staticmethod
    def _latest_batch_id(db) -> str | None:
        """取最近创建的批次 ID；时间相同再按 ID 倒序，保证结果稳定。"""
        return db.query(PredictionBatch.id).order_by(PredictionBatch.created_at.desc(), PredictionBatch.id.desc()).limit(1).scalar()

    def _prediction_scope(self, batch_id: str | None = None):
        """确定查询范围，返回 (查询对象, 生效的批次 ID)。

        指定 batch_id 时查该批次；未指定时自动取最新批次；
        系统里没有任何批次时回退到 batch_id 为空的单客户预测记录。
        """
        selected = batch_id if batch_id is not None else self._latest_batch_id(self.db)
        query = self.db.query(Prediction)
        if selected:
            return query.filter(Prediction.batch_id == selected), selected
        return query.filter(Prediction.batch_id.is_(None)), None

    @staticmethod
    def _risk_aggregates(base):
        """在当前范围内统计风险等级分布与各区域高风险率。

        返回 (distribution, regions)：
        - distribution：{"低风险": n, "中风险": n, "高风险": n}，缺失等级补 0；
        - regions：[{region, total, high, high_rate}]，按客户数降序。
        """
        distribution_rows = base.with_entities(Prediction.risk_level, func.count(Prediction.id)).group_by(Prediction.risk_level).all()
        distribution = {level: 0 for level in ["低风险", "中风险", "高风险"]}
        distribution.update({level: int(count) for level, count in distribution_rows})
        region_rows = base.with_entities(
            Prediction.region,
            func.count(Prediction.id),
            func.sum(cast(Prediction.risk_level == "高风险", Integer)),
        ).group_by(Prediction.region).all()
        regions = [
            {"region": name or "未知", "total": int(total), "high": int(high or 0), "high_rate": float((high or 0) / total)}
            for name, total, high in region_rows
        ]
        regions.sort(key=lambda item: item["total"], reverse=True)
        return distribution, regions

    def risk(self, batch_id=None, risk_level_filter=None, region=None, min_fee=None, customer_id=None, page=1, page_size=20):
        """重点客户分页查询。

        参数：批次（默认最新）、风险等级、区域、最低平均月费、客户 ID 模糊匹配、
        页码与每页条数。结果按流失概率降序，便于确定挽留优先级；
        同时返回当前范围的风险等级分布与区域汇总，供页面顶部指标卡使用。
        """
        base, selected_batch = self._prediction_scope(batch_id)
        distribution, regions = self._risk_aggregates(base)

        query = base
        if risk_level_filter:
            query = query.filter(Prediction.risk_level == risk_level_filter)
        if region is not None and region != "":
            query = query.filter(Prediction.region == str(region))
        if min_fee is not None:
            query = query.filter(Prediction.monthly_fee >= min_fee)
        if customer_id:
            query = query.filter(Prediction.customer_id.contains(str(customer_id)))
        total = query.count()
        items_query = query.order_by(Prediction.probability.desc())
        if page_size is not None:
            items_query = items_query.offset((page - 1) * page_size).limit(page_size)
        items = items_query.all()
        return {
            "batch_id": selected_batch,
            "total": int(total),
            "page": page,
            "page_size": page_size,
            "distribution": distribution,
            "regions": regions[:20],
            "items": [self._list_item(item) for item in items],
        }

    @staticmethod
    def _list_item(item: Prediction) -> dict:
        """把落库记录精简成列表行：只带前 3 个归因特征，减小响应体。"""
        snapshot = json.loads(item.shap_json)
        top_features = snapshot["top_features"] if isinstance(snapshot, dict) else snapshot
        return {
            "customer_id": item.customer_id,
            "probability": item.probability,
            "risk_level": item.risk_level,
            "region": item.region or "未知",
            "monthly_fee": item.monthly_fee,
            "model_version": item.model_version,
            "top_features": top_features[:3],
            "advice": retention_advice(float(item.probability), top_features),
        }

    def explanation(self, customer_id: str) -> dict:
        """查询单客户最近一次的 SHAP 归因。

        兼容两种历史存储格式：批量预测存的是 Top 特征列表，
        单客户预测存的是含 base_value / output_value 的完整字典。
        客户没有任何预测记录时抛 LookupError（路由转 404）。
        """
        item = self.db.query(Prediction).filter(Prediction.customer_id == str(customer_id)).order_by(Prediction.created_at.desc()).first()
        if item is None:
            raise LookupError("未找到该客户的预测记录，请先完成预测")
        snapshot = json.loads(item.shap_json)
        if isinstance(snapshot, list):
            snapshot = {"top_features": snapshot, "base_value": None, "output_value": None}
        return {
            "customer_id": item.customer_id,
            "probability": item.probability,
            "risk_level": item.risk_level,
            "model_version": item.model_version,
            "top_features": snapshot["top_features"],
            "advice": retention_advice(float(item.probability), snapshot["top_features"]),
            "base_value": snapshot.get("base_value"),
            "output_value": snapshot.get("output_value"),
        }

    @staticmethod
    def _dashboard_item(item) -> dict:
        """总览页高风险客户行：只保留首要归因特征，控制 500 行列表的体积。"""
        snapshot = json.loads(item.shap_json)
        top_features = snapshot["top_features"] if isinstance(snapshot, dict) else snapshot
        return {
            "customer_id": item.customer_id,
            "probability": item.probability,
            "risk_level": item.risk_level,
            "region": item.region or "未知",
            "monthly_fee": item.monthly_fee,
            "top_features": [{"feature": top_features[0]["feature"]}] if top_features else [],
        }

    def dashboard(self, data_service: DataService, batch_id: str | None = None) -> dict:
        """风险总览数据聚合。

        输出四个板块：
        - kpis：训练客户数、训练集实际流失率、预测客户数、高风险数与占比、当前模型 AUC；
        - probability_distribution：0–1 按 0.1 分十档的概率直方图；
        - risk_distribution / regions：风险等级分布、区域高风险率（前 10）；
        - high_risk_customers、fee_risk_points：高风险名单（全量）与费用-概率散点（最多 500 点）。
        """
        base, batch_id = self._prediction_scope(batch_id)
        probabilities = [float(value[0]) for value in base.with_entities(Prediction.probability).all()]
        histogram = np.histogram(probabilities, bins=np.linspace(0, 1, 11)) if probabilities else (np.zeros(10, dtype=int), np.linspace(0, 1, 11))
        train = data_service.train()
        distribution, regions = self._risk_aggregates(base)
        high = distribution["高风险"]
        high_rows = base.with_entities(
            Prediction.customer_id,
            Prediction.probability,
            Prediction.risk_level,
            Prediction.region,
            Prediction.monthly_fee,
            Prediction.shap_json,
        ).filter(Prediction.risk_level == "高风险").order_by(Prediction.probability.desc()).all()
        points = base.with_entities(Prediction.monthly_fee, Prediction.probability, Prediction.risk_level).limit(500).all()
        return {
            "kpis": {
                "train_customers": len(train),
                "actual_churn_rate": self._actual_churn_rate(train),
                "predicted_customers": len(probabilities),
                "high_risk_customers": high,
                "high_risk_rate": high / len(probabilities) if probabilities else 0,
                "model_auc": self.store.load_active()["metadata"]["metrics"]["xgboost"]["auc"],
            },
            "batch_id": batch_id,
            "probability_distribution": [
                {"range": f"{index / 10:.1f}-{(index + 1) / 10:.1f}", "count": int(count)}
                for index, count in enumerate(histogram[0])
            ],
            "risk_distribution": [{"name": key, "value": value} for key, value in distribution.items()],
            "regions": regions[:10],
            "high_risk_customers": [self._dashboard_item(item) for item in high_rows],
            "fee_risk_points": [{"fee": fee, "probability": probability, "risk_level": level} for fee, probability, level in points if fee is not None],
        }

    def feature_dependency(self, feature: str | None = None) -> dict:
        """单特征依赖数据：横轴为特征原始取值，纵轴为该特征的 SHAP 贡献。

        样本来自训练时保存的蜂群图长表；未指定 feature 时默认取全局重要性第一名。
        特征顺序优先沿用全局重要性排序，其余特征按名称补齐，供前端下拉框使用。
        """
        explanations = self.store.explanations()
        swarm = explanations.get("swarm", [])
        available = {item.get("feature") for item in swarm if item.get("feature")}
        if not available:
            raise LookupError("当前模型缺少 SHAP 解释样本")
        global_order = [item["feature"] for item in explanations.get("global", []) if item.get("feature") in available]
        features = global_order + sorted(available - set(global_order))
        selected = feature or features[0]
        points = [
            {"value": item.get("value"), "shap_value": float(item.get("shap_value") or 0.0)}
            for item in swarm
            if item.get("feature") == selected
        ]
        if not points:
            raise LookupError("该特征没有可用的解释样本")
        return {
            "feature": selected,
            "features": features,
            "points": points,
            "note": "横轴为特征原始取值，纵轴为 SHAP 贡献；SHAP > 0 推高流失风险，SHAP < 0 降低流失风险。",
        }

    @staticmethod
    def _logistic_top_features(bundle: dict, limit: int = 10) -> list[str]:
        """取逻辑回归基线中 |系数| 最大的特征名，用于计算与 XGBoost 的“模型一致率”。

        逻辑回归管道含标准化层，系数可直接横向比较大小。
        """
        model = bundle.get("baseline_model")
        if model is None:
            return []
        try:
            coefficients = np.abs(np.asarray(model.named_steps["classifier"].coef_[0], dtype=float))
        except (AttributeError, KeyError, IndexError):
            return []
        columns = bundle["feature_columns"]
        order = np.argsort(-coefficients)[:limit]
        return [columns[index] for index in order if index < len(columns)]

    def explainability(self) -> dict:
        """解释性评估：归因集中度、模型一致率与分风险等级的 Top 归因。

        算法步骤：
        1. 取全局平均 |SHAP| 前 10 名，计算其占全部重要性的比例（集中度）；
        2. 取逻辑回归 |系数| 前 N 名，与 XGBoost 前 N 名求交集得到一致率；
        3. 把蜂群图长表还原成“样本 × 特征”矩阵，用当前模型重新预测风险等级，
           按等级对 |SHAP| 求均值后取前 8 名，刻画不同风险层的关键因素差异。
        第 3 步要求长表行数能被特征数整除且特征顺序完全一致，否则跳过分组统计。
        """
        bundle = self.store.load_active()
        explanations = self.store.explanations()
        global_items = explanations.get("global", [])
        swarm = explanations.get("swarm", [])
        columns = bundle["feature_columns"]
        size = len(columns)

        top_global = [item["feature"] for item in global_items[:10]]
        total_importance = float(sum(item["importance"] for item in global_items))
        top_share = float(sum(item["importance"] for item in global_items[:10]) / total_importance) if total_importance else 0.0

        logistic_top = self._logistic_top_features(bundle, limit=len(top_global) or 10)
        overlap = len(set(top_global) & set(logistic_top))

        groups: dict[str, dict] = {}
        sample_count = 0
        if size and swarm and len(swarm) % size == 0:
            rows = [swarm[index:index + size] for index in range(0, len(swarm), size)]
            if all([cell["feature"] for cell in row] == columns for row in rows):
                frame = pd.DataFrame(
                    [[cell.get("value") for cell in row] for row in rows],
                    columns=columns,
                )
                probabilities, _ = ChurnPredictor(bundle).predict_batch(frame)
                for probability, row in zip(probabilities, rows):
                    level = risk_level(float(probability))
                    bucket = groups.setdefault(level, {"count": 0, "scores": np.zeros(size)})
                    bucket["count"] += 1
                    bucket["scores"] += np.abs([float(cell.get("shap_value") or 0.0) for cell in row])
                sample_count = len(rows)

        risk_groups = {}
        for level, bucket in groups.items():
            averages = bucket["scores"] / max(bucket["count"], 1)
            order = np.argsort(-averages)[:8]
            risk_groups[level] = {
                "count": int(bucket["count"]),
                "top_features": [
                    {"feature": columns[index], "mean_abs_shap": float(averages[index])}
                    for index in order
                ],
            }

        return {
            "sample_count": sample_count,
            "concentration": {
                "top10_share": top_share,
                "features": [
                    {"feature": item["feature"], "importance": float(item["importance"])}
                    for item in global_items[:10]
                ],
            },
            "model_agreement": {
                "overlap": overlap,
                "total": len(top_global),
                "rate": overlap / len(top_global) if top_global else 0.0,
                "logistic_top_features": logistic_top,
            },
            "risk_groups": risk_groups,
            "note": "集中度表示前 10 个特征占全部平均 |SHAP| 的比例；模型一致率表示 XGBoost SHAP 与逻辑回归系数前 N 名的重合比例。",
        }

    @staticmethod
    def _actual_churn_rate(train: pd.DataFrame) -> float:
        """训练集实际流失率（标签均值），作为预测结果合理性的参照。"""
        if LABEL_COLUMN not in train or not len(train):
            return 0.0
        return float(pd.to_numeric(train[LABEL_COLUMN], errors="coerce").mean())

    def batches(self) -> list[dict]:
        """最近 50 个批量预测批次，按创建时间倒序。"""
        items = self.db.query(PredictionBatch).order_by(PredictionBatch.created_at.desc()).limit(50).all()
        return [
            {
                "batch_id": item.id,
                "filename": item.filename,
                "total": item.total,
                "low": item.low,
                "medium": item.medium,
                "high": item.high,
                "model_version": item.model_version,
                "created_at": item.created_at.isoformat(),
            }
            for item in items
        ]

    def delete_batch(self, batch_id: str) -> dict:
        """删除批次及其全部逐条预测记录（先删子表再删主表）。"""
        batch = self.db.query(PredictionBatch).filter(PredictionBatch.id == batch_id).first()
        if batch is None:
            raise LookupError("批次不存在")
        self.db.query(Prediction).filter(Prediction.batch_id == batch_id).delete()
        self.db.delete(batch)
        self.db.commit()
        return {"batch_id": batch_id, "deleted": True}

    def export(self, batch_id: str) -> str:
        """导出批次预测结果为 CSV 文本。

        按流失概率降序排列；开头补 UTF-8 BOM（\\ufeff）以便 Excel 正确识别中文；
        挽留建议按概率与归因重新生成，保证导出内容与页面展示一致。
        """
        items = self.db.query(Prediction).filter(Prediction.batch_id == batch_id).order_by(Prediction.probability.desc()).all()
        if not items:
            raise LookupError("批次不存在或没有预测结果")
        rows = []
        for item in items:
            top = json.loads(item.shap_json)
            rows.append(
                {
                    "客户ID": item.customer_id,
                    "流失概率": round(item.probability, 6),
                    "风险等级": item.risk_level,
                    "地理区域": item.region,
                    "平均月费用": item.monthly_fee,
                    "首要风险因素": top[0]["feature"] if top else "",
                    "模型版本": item.model_version,
                    "挽留建议": retention_advice(float(item.probability), top),
                }
            )
        return "\ufeff" + pd.DataFrame(rows).to_csv(index=False)


class BatchPredictionRunningError(RuntimeError):
    """已有批量预测任务在执行时抛出（路由映射为 409）。"""


class BatchPredictionJobService:
    """批量预测后台任务服务。

    与训练任务相同的“单线程池 + 任务表”模式，区别在于：
    - 在独立数据库会话中执行，任务失败会 rollback，不影响请求会话；
    - 通过 progress 回调持续更新 processed / progress，前端轮询展示进度条。
    """

    def __init__(self, session_factory, store: ArtifactStore):
        self.session_factory = session_factory
        self.store = store
        self._jobs: dict[str, dict] = {}
        self._active_job_id: str | None = None
        self._lock = threading.Lock()
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="batch-prediction")

    def submit(self, frame: pd.DataFrame, filename: str) -> dict:
        """提交批量预测：校验是否已有任务在跑，创建任务记录并丢进线程池。"""
        with self._lock:
            if self._active_job_id is not None:
                raise BatchPredictionRunningError("已有批量预测任务正在执行，请等待完成后再试")
            job_id = uuid.uuid4().hex[:16]
            total = int(len(frame))
            self._jobs[job_id] = {
                "job_id": job_id,
                "status": "queued",
                "filename": filename,
                "total": total,
                "processed": 0,
                "progress": 0.0,
                "created_at": datetime.now(timezone.utc).isoformat(),
                "result": None,
                "error": None,
            }
            self._active_job_id = job_id
            self._executor.submit(self._run, job_id, frame, filename)
            return dict(self._jobs[job_id])

    def _report(self, job_id: str, processed: int, total: int) -> None:
        """进度回调：只在内存中更新计数，不加锁做耗时操作，避免拖慢预测。"""
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return
            job["processed"] = int(processed)
            job["progress"] = float(processed / total) if total else 1.0

    def _run(self, job_id: str, frame: pd.DataFrame, filename: str) -> None:
        """线程池中执行批量预测，使用独立会话，失败回滚并记录错误信息。"""
        with self._lock:
            self._jobs[job_id]["status"] = "running"
            self._jobs[job_id]["started_at"] = datetime.now(timezone.utc).isoformat()
        session = self.session_factory()
        try:
            result = PredictionService(session, self.store).batch(
                frame, filename, progress=lambda processed, total: self._report(job_id, processed, total)
            )
            with self._lock:
                self._jobs[job_id].update(
                    status="succeeded",
                    result=result,
                    processed=self._jobs[job_id]["total"],
                    progress=1.0,
                    finished_at=datetime.now(timezone.utc).isoformat(),
                )
        except Exception as exc:
            session.rollback()
            with self._lock:
                self._jobs[job_id].update(
                    status="failed",
                    error=str(exc),
                    finished_at=datetime.now(timezone.utc).isoformat(),
                )
        finally:
            session.close()
            with self._lock:
                self._active_job_id = None

    def status(self, job_id: str) -> dict:
        with self._lock:
            if job_id not in self._jobs:
                raise LookupError("批量预测任务不存在")
            return dict(self._jobs[job_id])


class SensitivityRunningError(RuntimeError):
    """已有敏感性实验在执行时抛出（路由映射为 409）。"""


class SensitivityJobService:
    """最大树深敏感性实验后台任务。

    实验完成后结果写入 artifacts/sensitivity.json，latest() 直接读取该文件，
    因此刷新页面仍能看到上一次实验结果。
    """

    def __init__(self, data_service: DataService, store: ArtifactStore, evaluator=None):
        self.data_service = data_service
        self.store = store
        self._evaluator = evaluator
        self._jobs: dict[str, dict] = {}
        self._active_job_id: str | None = None
        self._lock = threading.Lock()
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="model-sensitivity")

    @property
    def result_path(self) -> Path:
        """实验结果文件路径（与模型版本目录同级，不区分版本）。"""
        return self.store.root / "sensitivity.json"

    def submit(self, quick: bool = False) -> dict:
        """提交实验任务；total 为待遍历的树深数量，用于前端进度条百分比。"""
        with self._lock:
            if self._active_job_id is not None:
                raise SensitivityRunningError("已有参数敏感性实验正在执行，请等待完成后再试")
            job_id = uuid.uuid4().hex[:16]
            total = len(DEFAULT_DEPTHS)
            self._jobs[job_id] = {
                "job_id": job_id,
                "status": "queued",
                "created_at": datetime.now(timezone.utc).isoformat(),
                "completed": 0,
                "total": total,
                "current_depth": None,
                "progress": 0.0,
                "result": None,
                "error": None,
            }
            self._active_job_id = job_id
            self._executor.submit(self._run, job_id, quick)
            return dict(self._jobs[job_id])

    def _report(self, job_id: str, done: int, total: int, depth: int) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return
            job["completed"] = int(done)
            job["total"] = int(total)
            job["current_depth"] = int(depth)
            job["progress"] = float(done / total) if total else 1.0

    def _run(self, job_id: str, quick: bool) -> None:
        with self._lock:
            self._jobs[job_id]["status"] = "running"
            self._jobs[job_id]["started_at"] = datetime.now(timezone.utc).isoformat()
        try:
            handler = self._evaluator or evaluate_depth_sensitivity
            result = handler(
                self.data_service.train(),
                quick=quick,
                progress=lambda done, total, depth: self._report(job_id, done, total, depth),
            )
            self.result_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
            with self._lock:
                self._jobs[job_id].update(
                    status="succeeded",
                    result=result,
                    completed=self._jobs[job_id]["total"],
                    current_depth=None,
                    progress=1.0,
                    finished_at=datetime.now(timezone.utc).isoformat(),
                )
        except Exception as exc:
            with self._lock:
                self._jobs[job_id].update(
                    status="failed",
                    error=str(exc),
                    finished_at=datetime.now(timezone.utc).isoformat(),
                )
        finally:
            with self._lock:
                self._active_job_id = None

    def status(self, job_id: str) -> dict:
        with self._lock:
            if job_id not in self._jobs:
                raise LookupError("参数敏感性实验任务不存在")
            return dict(self._jobs[job_id])

    def latest(self) -> dict | None:
        """读取最近一次实验结果；文件不存在或损坏返回 None，不影响页面加载。"""
        if not self.result_path.is_file():
            return None
        try:
            return json.loads(self.result_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None


class FeatureSelectionRunningError(RuntimeError):
    """已有特征筛选实验在执行时抛出（路由映射为 409）。"""


class FeatureSelectionJobService:
    """Lasso 特征筛选实验后台任务。

    实验流程：先跑全特征基线，再依次跑不同正则强度 C 的 Lasso 子集，
    结果写入 artifacts/feature_selection.json，供页面比较是否“掉点”。
    """

    def __init__(self, data_service: DataService, store: ArtifactStore, evaluator=None):
        self.data_service = data_service
        self.store = store
        self._evaluator = evaluator
        self._jobs: dict[str, dict] = {}
        self._active_job_id: str | None = None
        self._lock = threading.Lock()
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="feature-selection")

    @property
    def result_path(self) -> Path:
        """实验结果文件路径（与模型版本目录同级，不区分版本）。"""
        return self.store.root / "feature_selection.json"

    def submit(self, quick: bool = False) -> dict:
        """提交实验任务；total = Lasso 取值个数 + 1（含全特征基线）。"""
        with self._lock:
            if self._active_job_id is not None:
                raise FeatureSelectionRunningError("已有特征筛选实验正在执行，请等待完成后再试")
            job_id = uuid.uuid4().hex[:16]
            total = len(LASSO_C_VALUES) + 1
            self._jobs[job_id] = {
                "job_id": job_id,
                "status": "queued",
                "created_at": datetime.now(timezone.utc).isoformat(),
                "completed": 0,
                "total": total,
                "current_label": None,
                "progress": 0.0,
                "result": None,
                "error": None,
            }
            self._active_job_id = job_id
            self._executor.submit(self._run, job_id, quick)
            return dict(self._jobs[job_id])

    def _report(self, job_id: str, done: int, total: int, label: str) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return
            job["completed"] = int(done)
            job["total"] = int(total)
            job["current_label"] = label
            job["progress"] = float(done / total) if total else 1.0

    def _run(self, job_id: str, quick: bool) -> None:
        with self._lock:
            self._jobs[job_id]["status"] = "running"
            self._jobs[job_id]["started_at"] = datetime.now(timezone.utc).isoformat()
        try:
            handler = self._evaluator or evaluate_feature_selection
            result = handler(
                self.data_service.train(),
                quick=quick,
                progress=lambda done, total, label: self._report(job_id, done, total, label),
            )
            self.result_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
            with self._lock:
                self._jobs[job_id].update(
                    status="succeeded",
                    result=result,
                    completed=self._jobs[job_id]["total"],
                    current_label=None,
                    progress=1.0,
                    finished_at=datetime.now(timezone.utc).isoformat(),
                )
        except Exception as exc:
            with self._lock:
                self._jobs[job_id].update(
                    status="failed",
                    error=str(exc),
                    finished_at=datetime.now(timezone.utc).isoformat(),
                )
        finally:
            with self._lock:
                self._active_job_id = None

    def status(self, job_id: str) -> dict:
        with self._lock:
            if job_id not in self._jobs:
                raise LookupError("特征筛选实验任务不存在")
            return dict(self._jobs[job_id])

    def latest(self) -> dict | None:
        if not self.result_path.is_file():
            return None
        try:
            return json.loads(self.result_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None


def select_latest_batch():
    """构造“取最新批次 ID”的 select 语句，供需要直接使用 SQLAlchemy 语句的调用方复用。"""
    from sqlalchemy import select

    return select(PredictionBatch.id).order_by(PredictionBatch.created_at.desc(), PredictionBatch.id.desc()).limit(1)
