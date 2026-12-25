"""模型产物仓库：管理 artifacts/ 下的多版本模型与“当前上线”指针。

目录布局（版本号形如 v20250101123000123456，取 UTC 时间到微秒，天然按时间有序）：
    artifacts/
      active.json                 # {"version": "v..."}，指向当前上线模型
      v.../model.joblib           # joblib 序列化的训练产物 bundle
      v.../metadata.json          # 数据划分、指标、阈值、校准、清洗报告等元数据
      v.../explanations.json      # 全局 SHAP 重要性与蜂群图样本
切换版本只改 active.json，不移动文件，因此历史版本可随时回切、对比。
"""
from __future__ import annotations

import json
import re
import shutil
import threading
from pathlib import Path

import joblib


class ModelNotReadyError(RuntimeError):
    """尚未上线模型，或上线版本缺少必要产物（由 main.py 统一映射为 HTTP 409）。"""


class ActiveModelDeletionError(RuntimeError):
    """试图删除当前上线模型时抛出，保护正在服务的版本。"""


class ArtifactStore:
    """模型版本仓库。bundle 按版本号缓存在内存中，避免每次预测重复反序列化。

    _lock 使用可重入以外的普通互斥锁保护“加载缓存”和“写 active.json”，
    因为批量预测、训练完成回调等都可能并发触达。
    """

    def __init__(self, root: Path):
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)
        self._cache: dict[str, dict] = {}
        self._lock = threading.Lock()

    @property
    def active_pointer(self) -> Path:
        """上线指针文件路径。"""
        return self.root / "active.json"

    def active_version(self) -> str | None:
        """返回当前上线版本号；指针缺失或损坏时返回 None。"""
        if not self.active_pointer.exists():
            return None
        try:
            return json.loads(self.active_pointer.read_text(encoding="utf-8"))["version"]
        except (json.JSONDecodeError, KeyError, OSError):
            return None

    def activate(self, version: str) -> None:
        """切换上线版本：先校验 model.joblib 存在，再原子替换 active.json。

        写入临时文件后 replace，避免进程中断留下半截 JSON 导致指针失效。
        """
        with self._lock:
            if not (self.root / version / "model.joblib").is_file():
                raise FileNotFoundError(f"模型版本不存在：{version}")
            temporary = self.root / "active.tmp"
            temporary.write_text(json.dumps({"version": version}), encoding="utf-8")
            temporary.replace(self.active_pointer)

    def delete(self, version: str) -> None:
        """删除指定版本目录。

        版本号必须严格匹配 v+20 位数字，防止传入 ../ 之类的路径穿越；
        当前上线版本禁止删除，删除后同步清理内存缓存。
        """
        if not re.fullmatch(r"v\d{20}", version):
            raise FileNotFoundError(f"模型版本不存在：{version}")
        with self._lock:
            if version == self.active_version():
                raise ActiveModelDeletionError("当前上线模型不能删除")
            path = self.root / version
            if not (path / "model.joblib").is_file():
                raise FileNotFoundError(f"模型版本不存在：{version}")
            shutil.rmtree(path)
            self._cache.pop(version, None)

    def load_active(self) -> dict:
        """加载当前上线模型的 bundle（首次加载后常驻缓存）。

        bundle 结构见 backend/ml/training.py：model（XGBoost 管道）、calibrated_model、
        baseline_model、feature_columns、raw_feature_columns、metadata、global_shap。
        """
        version = self.active_version()
        if not version:
            raise ModelNotReadyError("尚未上线模型，请先完成模型训练")
        with self._lock:
            if version not in self._cache:
                path = self.root / version / "model.joblib"
                if not path.is_file():
                    raise ModelNotReadyError("当前模型文件不可用，请重新训练或切换版本")
                self._cache[version] = joblib.load(path)
            return self._cache[version]

    def explanations(self) -> dict:
        """读取当前版本的 SHAP 解释产物，返回 {"global": [...], "swarm": [...]}。

        global 为按平均 |SHAP| 降序的特征重要性；swarm 为长表形式的样本级归因，
        每个样本 × 每个特征一条记录，前端据此绘制蜂群图与依赖散点图。
        """
        version = self.active_version()
        if not version:
            raise ModelNotReadyError("尚未上线模型")
        path = self.root / version / "explanations.json"
        if not path.is_file():
            raise ModelNotReadyError("当前模型缺少 SHAP 解释产物")
        return json.loads(path.read_text(encoding="utf-8"))

    def versions(self) -> list[dict]:
        """列出全部模型版本的元数据，并标注 active 字段，按创建时间倒序。"""
        active = self.active_version()
        records = []
        for path in sorted(self.root.glob("v*/metadata.json"), reverse=True):
            metadata = json.loads(path.read_text(encoding="utf-8"))
            metadata["active"] = metadata["version"] == active
            records.append(metadata)
        records.sort(key=lambda item: item["created_at"], reverse=True)
        return records
