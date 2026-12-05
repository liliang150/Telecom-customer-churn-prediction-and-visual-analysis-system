from typing import Any

from pydantic import BaseModel, Field


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=60)
    password: str = Field(min_length=1, max_length=128)


class PasswordChangeRequest(BaseModel):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=8, max_length=72)


class RegisterRequest(BaseModel):
    username: str = Field(min_length=3, max_length=60)
    password: str = Field(min_length=8, max_length=72)


class SinglePredictRequest(BaseModel):
    record: dict[str, Any]


class TrainRequest(BaseModel):
    quick: bool = False


class VersionRequest(BaseModel):
    version: str


class DataConfirmRequest(BaseModel):
    saved_name: str = Field(min_length=1, max_length=255)
    kind: str = Field(pattern="^(train|predict)$")


def success(data: Any) -> dict:
    return {"code": 200, "message": "success", "data": data}
