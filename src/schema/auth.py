from datetime import datetime

from pydantic import BaseModel, Field


class RegisterRequest(BaseModel):
    """注册入参：用户名 3–50 字符，密码至少 6 位。"""

    username: str = Field(min_length=3, max_length=50)
    password: str = Field(min_length=6)
    display_name: str = ""


class LoginRequest(BaseModel):
    """登录入参。"""

    username: str
    password: str


class UserResponse(BaseModel):
    """对外暴露的用户信息（不含密码哈希）。"""

    id: int
    username: str
    display_name: str
    role: str
    created_at: datetime | None = None


class TokenResponse(BaseModel):
    """登录 / 注册成功后的令牌与用户信息。"""

    access_token: str
    token_type: str = "bearer"
    user: UserResponse
