"""数据库层：SQLite 三张表的 ORM 定义与连接工厂。

表职责：
- users：系统账户与角色（admin 可训练/切换模型、替换数据，viewer 只读）；
- prediction_batches：一次批量预测任务的汇总（总数与低/中/高风险计数）；
- predictions：逐条客户预测结果，含概率、风险等级、Top SHAP 归因和挽留建议，
  单客户预测的 batch_id 为空，批量预测按 batch_id 关联批次。
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import DateTime, Float, ForeignKey, Integer, String, Text, create_engine, select
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

from backend.security import hash_password


class Base(DeclarativeBase):
    pass


class User(Base):
    """系统账户。password_hash 存放 PBKDF2 摘要（含盐与迭代次数），不保存明文。"""

    __tablename__ = "users"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    username: Mapped[str] = mapped_column(String(60), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(300))
    role: Mapped[str] = mapped_column(String(20), default="viewer")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc))


class PredictionBatch(Base):
    """批量预测批次汇总。low/medium/high 为三个风险等级的客户数，用于总览页直接读取。"""

    __tablename__ = "prediction_batches"
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    filename: Mapped[str] = mapped_column(String(255))
    total: Mapped[int] = mapped_column(Integer)
    low: Mapped[int] = mapped_column(Integer)
    medium: Mapped[int] = mapped_column(Integer)
    high: Mapped[int] = mapped_column(Integer)
    model_version: Mapped[str] = mapped_column(String(40))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc), index=True)


class Prediction(Base):
    """逐条预测记录。

    - probability：校准后的流失概率；risk_level 由 0.4/0.7 两个阈值归档；
    - region / monthly_fee：从原始记录抽取，作为筛选与散点图字段冗余存储；
    - shap_json：批量预测存 Top12 归因列表，单客户预测存完整结果（含 base_value）；
    - advice：生成时固化的中文挽留建议，避免读取时依赖模型版本变化。
    """

    __tablename__ = "predictions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    batch_id: Mapped[str | None] = mapped_column(ForeignKey("prediction_batches.id"), nullable=True, index=True)
    customer_id: Mapped[str] = mapped_column(String(80), index=True)
    probability: Mapped[float] = mapped_column(Float)
    risk_level: Mapped[str] = mapped_column(String(10), index=True)
    region: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)
    monthly_fee: Mapped[float | None] = mapped_column(Float, nullable=True)
    model_version: Mapped[str] = mapped_column(String(40))
    payload_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    shap_json: Mapped[str] = mapped_column(Text)
    advice: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc), index=True)


def create_session_factory(database_path: Path):
    """创建 SQLite 引擎与会话工厂，并完成建表与默认管理员初始化。

    参数 database_path：数据库文件路径，父目录不存在时自动创建。
    返回 (engine, sessionmaker)：
    - check_same_thread=False 允许 FastAPI 线程池中复用连接；
    - pool_pre_ping 在取用连接前探活，规避 SQLite 空闲断连；
    - 首次启动若不存在 admin 账户，则写入默认账号 admin / admin123（仅演示用途）。
    """
    database_path.parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(
        f"sqlite:///{database_path.as_posix()}",
        connect_args={"check_same_thread": False},
        pool_pre_ping=True,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    with factory() as session:
        if session.scalar(select(User).where(User.username == "admin")) is None:
            session.add(User(username="admin", password_hash=hash_password("admin123"), role="admin"))
            session.commit()
    return engine, factory
