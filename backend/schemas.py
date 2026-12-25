"""接口数据模型与统一响应信封。

所有业务接口都返回 {"code": 200, "message": "success", "data": ...} 结构，
前端 axios 拦截器据此统一拆包；错误则使用 FastAPI 默认的 {"detail": "..."}，
前端 getErrorMessage() 兼容两种形态。
"""
from typing import Any

from pydantic import BaseModel, Field


class LoginRequest(BaseModel):
    """登录请求：用户名 1–60 字符，密码 1–128 字符。"""

    username: str = Field(min_length=1, max_length=60)
    password: str = Field(min_length=1, max_length=128)


class PasswordChangeRequest(BaseModel):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=8, max_length=72)


class RegisterRequest(BaseModel):
    """注册请求：用户名至少 3 字符；密码至少 8 位（bcrypt 上限 72 字节）。"""

    username: str = Field(min_length=3, max_length=60)
    password: str = Field(min_length=8, max_length=72)


class SinglePredictRequest(BaseModel):
    """单客户预测请求：record 为原始字段字典（键为中文列名）。"""

    record: dict[str, Any]


class TrainRequest(BaseModel):
    """训练/实验请求：quick=True 时用小参数快速跑通流程（演示与测试用）。"""

    quick: bool = False


class VersionRequest(BaseModel):
    """版本切换/恢复请求：version 为模型版本号或数据版本号。"""

    version: str


class DataConfirmRequest(BaseModel):
    """数据确认请求：saved_name 为暂存文件名，kind 区分训练数据与预测数据。"""

    saved_name: str = Field(min_length=1, max_length=255)
    kind: str = Field(pattern="^(train|predict)$")


def success(data: Any) -> dict:
    """包装成功响应信封。"""
    return {"code": 200, "message": "success", "data": data}
