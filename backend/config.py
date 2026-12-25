"""配置层：集中管理系统运行时的全部文件路径。

每个路径都可以用环境变量覆盖（CHURN_DB_PATH、CHURN_ARTIFACT_DIR、CHURN_UPLOAD_DIR、
CHURN_TRAIN_PATH、CHURN_TEST_PATH、CHURN_FRONTEND_DIST），默认值相对仓库根目录计算。
这样答辩演示、单元测试和部署时只需改环境变量即可切换数据与模型产物位置，无需改动代码。
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

# 仓库根目录：backend/config.py 向上两级，所有默认路径都以它为基准
ROOT_DIR = Path(__file__).resolve().parents[1]


def _path(env_name: str, default: Path) -> Path:
    """读取环境变量并转为 Path；未设置时退回默认路径。"""
    value = os.getenv(env_name)
    return Path(value) if value else default


@dataclass(frozen=True)
class Settings:
    """运行时配置快照（不可变）。

    字段含义：
    - database_path：SQLite 数据库文件，存放用户、预测批次与逐条预测结果；
    - artifact_dir：模型版本目录，每个版本一个子目录（含 model.joblib 等产物）；
    - upload_dir：上传文件的暂存目录，确认后才写入正式数据版本；
    - train_path / test_path：当前生效的训练集（含标签）与待预测集（无标签）；
    - frontend_dist：前端构建产物目录，存在时由后端直接托管单页应用。
    """

    database_path: Path
    artifact_dir: Path
    upload_dir: Path
    train_path: Path
    test_path: Path
    frontend_dist: Path

    @classmethod
    def from_env(cls) -> "Settings":
        """按“环境变量优先、默认路径兜底”的规则构造配置对象。"""
        return cls(
            database_path=_path("CHURN_DB_PATH", ROOT_DIR / "data" / "churn.db"),
            artifact_dir=_path("CHURN_ARTIFACT_DIR", ROOT_DIR / "artifacts"),
            upload_dir=_path("CHURN_UPLOAD_DIR", ROOT_DIR / "data" / "uploads"),
            train_path=_path("CHURN_TRAIN_PATH", ROOT_DIR / "数据集" / "train.csv"),
            test_path=_path("CHURN_TEST_PATH", ROOT_DIR / "数据集" / "test.csv"),
            frontend_dist=_path("CHURN_FRONTEND_DIST", ROOT_DIR / "frontend" / "dist"),
        )
