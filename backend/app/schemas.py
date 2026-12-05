"""通用接口契约；模块字段由领域服务持有，不再为每个模块复制一份模型类。"""
from __future__ import annotations

from typing import Any, Generic, TypeVar

from pydantic import BaseModel, Field

T = TypeVar("T")


class PageResult(BaseModel, Generic[T]):
    items: list[T]
    total: int
    page: int = 1
    size: int = 20


class ActionResult(BaseModel):
    ok: bool
    message: str
    entry: dict[str, Any] | None = None
    # 调度/火情联动场景附带的回执或查核结果，老调用方不读取也不受影响。
    receipt: dict[str, Any] | None = None
    trace: dict[str, Any] | None = None


class EntryPayload(BaseModel):
    values: dict[str, Any] = Field(default_factory=dict)
    remark: str | None = None


class ActionPayload(BaseModel):
    action: str
    remark: str | None = None
    # 办理席位/角色/渠道：指挥席、班长手机端、另一值班员复核席等责任来源。
    actor: str | None = None
    seat: str | None = None
    channel: str | None = None
    context: dict[str, Any] | None = None


class LocationReportPayload(BaseModel):
    """班长在出发请求在途期间对原指令办理的出动实况/真实位置上报。"""

    位置: str | None = None
    location: str | None = None
    坐标: str | None = None
    coords: str | None = None
    经度: str | None = None
    longitude: str | None = None
    纬度: str | None = None
    latitude: str | None = None
    已实际出动: bool | str | None = None
    departed: bool | str | None = None
    上报人: str | None = None
    actor: str | None = None
    remark: str | None = None


class DepartureRequestPayload(BaseModel):
    actor: str | None = None
    seat: str | None = None
    channel: str | None = "手机"
    remark: str | None = None


class ReceiptPayload(BaseModel):
    kind: str = "停派"
    reason: str | None = None
    actor: str | None = None
    seat: str | None = None
    remark: str | None = None
