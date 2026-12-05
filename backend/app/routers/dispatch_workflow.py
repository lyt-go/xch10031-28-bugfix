"""扑救调度工作流专用接口：原指令查核、手机出发请求、真实位置上报与回执办理。

通用动作入口 ``POST /api/dispatch_order/{id}/actions`` 已覆盖同样的动作名；
本路由为带结构化字段（位置/坐标/是否出动）的办理提供明确契约，并提供
``GET /api/dispatch_order/{id}/trace`` 一次返回终态结论、凭条有效性、
回执台账与待发/已出动续办责任，供班长与指挥席核对。
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException

from app.schemas import (
    ActionResult,
    DepartureRequestPayload,
    LocationReportPayload,
    ReceiptPayload,
)
from app.services import service_for

router = APIRouter(prefix="/api/dispatch_order", tags=["扑救调度工作流"])


def _service():
    service = service_for("dispatch_order")
    if service is None:  # pragma: no cover - 注册表固定包含该模块
        raise HTTPException(status_code=404, detail="未知业务模块：dispatch_order")
    return service


@router.get("/{order_id}/trace", response_model=dict)
def trace_order(order_id: int) -> dict:
    """查核一张原指令：火情终态、结论凭条、出发请求、位置、回执与续办责任。"""
    trace = _service().trace_view(order_id)
    if trace is None:
        raise HTTPException(status_code=404, detail=f"调度指令 {order_id} 不存在或已归档")
    return trace


@router.post("/{order_id}/location-reports", response_model=ActionResult)
def report_location(order_id: int, payload: LocationReportPayload) -> ActionResult:
    """班长在出发请求在途/挂起期间对原指令办理的出动实况与真实位置上报。"""
    data = payload.model_dump(exclude_none=True)
    entry, message, receipt = _service().report_location(order_id, data)
    return ActionResult(ok=entry is not None, message=message, entry=entry, receipt=receipt)


@router.post("/{order_id}/departure-requests", response_model=ActionResult)
def create_departure_request(order_id: int, payload: DepartureRequestPayload) -> ActionResult:
    """班长手机端签发确认出发请求（待指挥席回执）。"""
    entry, message = _service().create_departure_request(
        order_id, payload.model_dump(exclude_none=True)
    )
    return ActionResult(ok=entry is not None, message=message, entry=entry)


@router.post("/{order_id}/departure-requests/suspend", response_model=ActionResult)
def suspend_departure_request(order_id: int, payload: DepartureRequestPayload) -> ActionResult:
    """挂起在途的班长出发请求（结论复核窗口冻结）。"""
    data = payload.model_dump(exclude_none=True)
    entry, message = _service().suspend_departure_request(order_id, data)
    return ActionResult(ok=entry is not None, message=message, entry=entry)


@router.post("/{order_id}/receipts", response_model=ActionResult)
def issue_receipt(order_id: int, payload: ReceiptPayload) -> ActionResult:
    """指挥席对原指令人工办理停派 / 待复核 / 受理出发回执。"""
    entry, message = _service().record_manual_receipt(
        order_id, payload.model_dump(exclude_none=True)
    )
    return ActionResult(ok=entry is not None, message=message, entry=entry)
