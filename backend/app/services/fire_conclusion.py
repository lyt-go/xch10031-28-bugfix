"""火情核实结论与扑救调度资格的共享领域规则。

本模块是「确认 / 排除混写」事故后的统一资格入口，集中保证四条不变量：

1. 同一火点在同一个核实阶段只有一份当前有效的火情结论（``fire_report`` 行的
   ``status`` + ``conclusion_code``）；确认与排除各自写入明确终态，不再互相覆盖。
2. 扑救调度「下达指令」必须使用该火点当前唯一的「已确认」结论凭条；凭条已失效
   （转已排除 / 误报 / 仍在新接报、核实中）时拒发，原指令保留并打留查标记，
   交指挥席追查共用入口与凭条流转原因。
3. 已有现场出动凭条按原始 ``FR`` 引用与火点地名追查；``abnormal`` 旧回执只做
   异常追查，绝不能被当成另一次有效火情确认。
4. 结论变更后，同火点原指令按「是否已实际出动」分流：已出动继续报真实位置并
   收待复核回执；未出发者从原单接收停派回执；事实不明者收待复核回执。

注意：本模块只依赖 ``store``，对领域服务的调用一律惰性导入，避免与
``dispatch_order`` 服务形成循环导入。
"""
from __future__ import annotations

import re
from typing import Any

from app.services.base import now_text
from app.store import store

# ---- 火情结论终态 ---------------------------------------------------------
FIRE_NEW = "新接报"
FIRE_VERIFYING = "核实中"
FIRE_CONFIRMED = "已确认"
FIRE_EXCLUDED = "已排除"
FIRE_FALSE_REPORT = "误报"
CONCLUSION_STATUSES = {FIRE_CONFIRMED, FIRE_EXCLUDED, FIRE_FALSE_REPORT}

# ---- 调度指令状态 ---------------------------------------------------------
ORDER_PENDING = "待调度"
ORDER_ISSUED = "已调度"
ORDER_EN_ROUTE = "出发途中"
ORDER_ARRIVED = "已到达"
ORDER_REVIEW = "待复核"
ORDER_WITHDRAWN = "已撤回"
ORDER_STOP = "停派"

ACTIVE_ORDER_STATUSES = {ORDER_PENDING, ORDER_ISSUED, ORDER_EN_ROUTE, ORDER_REVIEW}
DEPARTED_ORDER_STATUSES = {ORDER_EN_ROUTE, ORDER_ARRIVED}
STOPPED_ORDER_STATUSES = {ORDER_WITHDRAWN, ORDER_STOP}

FR_CODE_RE = re.compile(r"FR-?0*(\d+)", re.IGNORECASE)
PLACE_SPLIT_RE = re.compile(r"[（(）()\s]+")


def fr_code(fire_id: int) -> str:
    return f"FR-{int(fire_id):03d}"


def order_code(order_id: int) -> str:
    return f"DD-{int(order_id):03d}"


def point_name(fire: dict[str, Any]) -> str:
    """取火点位置的地名主体，如「松岭东坡（E117.05, N40.11）」→「松岭东坡」。"""
    location = str(fire.get("火点位置") or "").strip()
    head = re.split(r"[（(]", location, maxsplit=1)[0].strip()
    return head or location


def voucher_code(fire: dict[str, Any]) -> str:
    """当前结论凭条编号；历史数据没有编号时按结论序号补一个稳定编号。"""
    code = fire.get("conclusion_code")
    if code:
        return str(code)
    seq = int(fire.get("conclusion_seq") or len(fire.get("conclusion_history") or []) or 1)
    return f"HC-{fr_code(fire['id'])}-{seq:02d}"


def conclusion_voucher(fire: dict[str, Any]) -> dict[str, Any]:
    """返回该火点当前唯一有效的结论凭条视图。

    ``usable_for_dispatch`` 只有在当前结论明确为「已确认」时才为真；
    已排除 / 误报 / 未核实都不能作为下达新指令的依据。
    """
    status = fire.get("status")
    history = fire.get("conclusion_history") or []
    latest = history[-1] if history else {}
    seq = int(fire.get("conclusion_seq") or latest.get("seq") or 0)
    stage = fire.get("stage") or latest.get("stage") or (
        "初次核实" if status in CONCLUSION_STATUSES else "接报阶段"
    )
    if status == FIRE_CONFIRMED:
        reason = "当前结论为已确认，凭条有效，可作为调度下达依据"
    elif status == FIRE_EXCLUDED:
        reason = "当前结论为已排除，确认凭条已失效，禁止向该火点新派指令"
    elif status == FIRE_FALSE_REPORT:
        reason = "当前结论为误报，确认凭条已失效，禁止向该火点新派指令"
    elif status == FIRE_VERIFYING:
        reason = "火情仍在核实中，尚无已确认结论，不能作为下达依据"
    else:
        reason = "火情仅新接报，尚未形成核实结论，不能作为下达依据"
    return {
        "fire_id": fire["id"],
        "fire_code": fr_code(fire["id"]),
        "point": point_name(fire),
        "status": status,
        "conclusion": status if status in CONCLUSION_STATUSES else None,
        "stage": stage,
        "seq": seq,
        "voucher_code": voucher_code(fire),
        "usable_for_dispatch": status == FIRE_CONFIRMED,
        "reason": reason,
        "history_count": len(history),
    }


# ---- 指令 → 火点解析 ------------------------------------------------------
def extract_fire_ids(order: dict[str, Any]) -> list[int]:
    """从 _cross_refs 与「关联火情」文本中提取 FR 编号，去重保序。"""
    ids: list[int] = []
    refs = (order.get("_cross_refs") or {}).get("fire_report") or []
    for ref in refs:
        try:
            ids.append(int(ref))
        except (TypeError, ValueError):
            continue
    text = " ".join(
        str(order.get(field) or "")
        for field in ("关联火情", "备注说明")
    )
    for match in FR_CODE_RE.finditer(text):
        ids.append(int(match.group(1)))
    seen: set[int] = set()
    result = []
    for fid in ids:
        if fid not in seen:
            seen.add(fid)
            result.append(fid)
    return result


def order_place_tokens(order: dict[str, Any]) -> list[str]:
    text = " ".join(str(order.get(field) or "") for field in ("关联火情", "备注说明", "火点位置"))
    tokens = [token for token in PLACE_SPLIT_RE.split(text) if len(token) >= 3]
    # 去掉纯编号/队伍类噪声，保留中文地名片段。
    return [token for token in tokens if re.search(r"[一-龥]", token)]


def resolve_fire_row(order: dict[str, Any]) -> tuple[dict[str, Any] | None, str | None]:
    """把一张调度指令解析到唯一火情档案。

    优先 ``_cross_refs.fire_report`` 与 ``FR-xxx`` 编号（按原确认和火点追查），
    编号缺失时退化为火点地名匹配；都失败返回 ``(None, None)``。
    """
    for fid in extract_fire_ids(order):
        fire = store.find("fire_report", fid)
        if fire is not None:
            return fire, "fr-reference"
    tokens = order_place_tokens(order)
    for fire in store.rows("fire_report"):
        name = point_name(fire)
        if name and any(name in token or token in name for token in tokens):
            return fire, "place-match"
    return None, None


def issue_basis_check(order: dict[str, Any]) -> tuple[dict[str, Any] | None, str | None]:
    """下达指令前的调度资格校验。

    成功返回 ``(voucher, None)``；失败返回 ``(voucher_or_None, 拒绝原因)``。
    调用方必须保证失败时不改写指令状态，并把原指令留给指挥席查因。
    """
    fire, match = resolve_fire_row(order)
    if fire is None:
        return None, (
            "扑救调度资格校验未通过：该指令的「关联火情」无法对应到任何火情核实档案"
            "（FR 编号与火点地名均查无此点）。所选凭条缺失或已被拆改，"
            "原指令保持原样，留指挥席追查共用入口与凭条来源。"
        )
    voucher = conclusion_voucher(fire)
    voucher["match"] = match
    if voucher["usable_for_dispatch"]:
        return voucher, None
    if voucher["status"] in (FIRE_EXCLUDED, FIRE_FALSE_REPORT):
        # 找出被新结论取代的最后一份「已确认」凭条，便于指挥席追查原确认链路。
        old_confirm = next(
            (h for h in reversed(fire.get("conclusion_history") or [])
             if h.get("conclusion") == FIRE_CONFIRMED),
            None,
        )
        old_code = f"，原确认凭条 {old_confirm['code']} 已被复核结论取代" if old_confirm else ""
        return voucher, (
            f"扑救调度资格校验未通过：{voucher['fire_code']}（{voucher['point']}）"
            f"当前核实结论为「{voucher['status']}」（当前凭条 {voucher['voucher_code']}）{old_code}，"
            "确认依据已不能使用；新指令不得向该旧火点派出。原指令未作状态改写，"
            "连同本拒绝记录留指挥席查明确认/排除混写与凭条失效原因。"
        )
    return voucher, (
        f"扑救调度资格校验未通过：{voucher['fire_code']}（{voucher['point']}）"
        f"当前状态为「{voucher['status']}」，尚无一份当前有效的「已确认」火情结论凭条；"
        "不能凭未核实结论下达扑救指令。原指令保留，待火情核实结论生效后再办。"
    )


# ---- 出动事实与续办分流 ---------------------------------------------------
def order_actual_departed(order: dict[str, Any]) -> bool | None:
    """判断原指令对应的队伍是否已实际出动。

    返回 True（有实际出动证据）/ False（班长明确报未出发）/ None（事实不明）。
    """
    if order.get("actual_departed") is True:
        return True
    if order.get("actual_departed") is False:
        return False
    reports = order.get("location_reports") or []
    if any(report.get("departed") is True for report in reports):
        return True
    request = order.get("departure_request") or {}
    if request.get("state") == "已受理":
        return True
    if order.get("status") in DEPARTED_ORDER_STATUSES:
        return True
    return None


def followup_decision(order: dict[str, Any], fire: dict[str, Any]) -> dict[str, Any]:
    """结论变更后，为原指令计算「待发 / 已出动 / 待复核」续办责任。"""
    status = fire.get("status")
    point = point_name(fire)
    if status == FIRE_CONFIRMED:
        return {
            "track": "已确认-正常调度",
            "receipt_kind": None,
            "order_status": None,
            "duty": f"{point} 结论为已确认，原指令按调度流程继续办理确认出发与到达。",
        }
    if status in (FIRE_EXCLUDED, FIRE_FALSE_REPORT):
        departed = order_actual_departed(order)
        if departed is True:
            return {
                "track": "已出动-续报位置",
                "receipt_kind": "待复核回执",
                "order_status": None,
                "duty": (
                    f"队伍已实际出动至{point}：不得按未出发处理；班长继续通过原单上报真实位置，"
                    "保持现场并等待排除/复核结论的后续指令，回执为待复核回执。"
                ),
            }
        if departed is False:
            return {
                "track": "待发-停派",
                "receipt_kind": "停派回执",
                "order_status": ORDER_WITHDRAWN,
                "duty": (
                    f"队伍未实际出发：指挥席凭新结论对原单办理停派，向班长送达停派回执，"
                    "停止向旧火点派出，队伍归建待命。"
                ),
            }
        return {
            "track": "事实不明-待复核",
            "receipt_kind": "待复核回执",
            "order_status": ORDER_REVIEW,
            "duty": (
                f"出发请求在途且出动事实未明：先冻结该原单派出，向班长送达待复核回执，"
                "由班长核对队伍真实位置/是否登车后再定停派或续办。"
            ),
        }
    return {
        "track": "结论未终态",
        "receipt_kind": None,
        "order_status": None,
        "duty": f"{point} 尚处「{status}」，原指令维持现状并等待核实结论。",
    }


# ---- 凭条追查与查核视图 ---------------------------------------------------
def classify_order_voucher(order: dict[str, Any], fire: dict[str, Any] | None) -> dict[str, Any]:
    """把一张调度凭条按「原确认 + 火点」分类，识别异常旧回执。"""
    basis = order.get("basis") or {}
    receipt_kinds = [r.get("kind") for r in (order.get("receipts") or [])]
    abnormal_receipt = bool(order.get("abnormal")) or "异常旧回执" in receipt_kinds
    if basis:
        classification = "有效出动凭条"
    elif abnormal_receipt:
        classification = "异常旧回执"
    elif order.get("status") == ORDER_PENDING:
        classification = "待签发指令"
    else:
        classification = "未留结论凭条的旧指令"
    return {
        "order_id": order.get("id"),
        "order_code": order.get("order_code") or order_code(order.get("id", 0)),
        "status": order.get("status"),
        "team": order.get("调度队伍"),
        "commander": order.get("指挥长"),
        "abnormal": bool(order.get("abnormal")),
        "classification": classification,
        "basis_voucher_code": basis.get("voucher_code"),
        "basis_conclusion": basis.get("conclusion"),
        "basis_fire_id": basis.get("fire_id"),
        "issued_at": basis.get("issued_at"),
        "fire_id": fire.get("id") if fire else None,
        "fire_code": fr_code(fire["id"]) if fire else None,
        "point": point_name(fire) if fire else None,
        "note": (
            "异常旧回执只按原 FR 引用与火点追查，不得当作另一次有效火情确认"
            if abnormal_receipt
            else "按原确认结论与火点登记的出动凭条"
        ),
    }


def same_point_vouchers(fire: dict[str, Any]) -> list[dict[str, Any]]:
    """列出同一火点的全部调度凭条（含异常旧回执），供班长/指挥席追查。"""
    result = []
    for order in store.rows("dispatch_order"):
        linked, _how = resolve_fire_row(order)
        if linked is not None and linked.get("id") == fire.get("id"):
            result.append(classify_order_voucher(order, fire))
    return result


def build_trace(order: dict[str, Any]) -> dict[str, Any]:
    """组装一张原指令的完整查核视图：终态结论、凭条有效性、回执、续办责任。"""
    fire, match = resolve_fire_row(order)
    voucher = conclusion_voucher(fire) if fire else None
    basis = order.get("basis") or {}
    basis_current = False
    basis_state = "无签发依据快照"
    if basis and voucher:
        if basis.get("voucher_code") == voucher["voucher_code"] and voucher["usable_for_dispatch"]:
            basis_current = True
            basis_state = "签发凭条仍是该火点当前唯一有效结论"
        elif basis.get("voucher_code") == voucher["voucher_code"]:
            basis_state = "签发凭条编号与当前结论一致，但结论状态已变化"
        else:
            basis_state = (
                f"签发时依据 {basis.get('voucher_code')}（{basis.get('conclusion')}），"
                f"当前有效凭条为 {voucher['voucher_code']}（{voucher['status']}）：原凭条已被新结论取代"
            )
    decision = followup_decision(order, fire) if fire else None
    vouchers = same_point_vouchers(fire) if fire else []
    abnormal_old = [v for v in vouchers if v["classification"] == "异常旧回执"]
    return {
        "order": order,
        "resolved_fire": {
            "matched_by": match,
            "fire": fire,
            "current_voucher": voucher,
        } if fire else None,
        "basis": basis or None,
        "basis_current": basis_current,
        "basis_state": basis_state,
        "departure_request": order.get("departure_request"),
        "actual_departed": order_actual_departed(order),
        "location_reports": order.get("location_reports") or [],
        "receipts": order.get("receipts") or [],
        "events": order.get("events") or [],
        "qualification_hold": order.get("qualification_hold"),
        "followup": order.get("followup") or decision,
        "followup_playbook": {
            "已出动": "队伍已实际出动：继续经原单上报真实位置，收待复核回执，不盲目撤回。",
            "待发-停派": "队伍未实际出发：从原单接收停派回执，指令转已撤回，停止派出。",
            "事实不明-待复核": "出动事实不清：原单接收待复核回执并冻结派出，班长核对位置后续办。",
        },
        "same_point_vouchers": vouchers,
        "abnormal_old_receipts": abnormal_old,
        "invariants": {
            "single_current_conclusion": bool(voucher),
            "new_dispatch_allowed": bool(voucher and voucher["usable_for_dispatch"]),
            "valid_confirmation_source": (
                f"仅 {fr_code(fire['id'])}（{point_name(fire)}）火情档案的当前状态「{fire.get('status')}」"
                if fire else "无火情档案"
            ),
            "abnormal_receipts_are_not_confirmation": True,
        },
        "traced_at": now_text(),
    }


def cascade_after_conclusion(fire_entry: dict[str, Any], ctx: dict[str, Any]) -> dict[str, Any]:
    """火情结论提交后（事务外）联动同火点全部原指令，生成停派/待复核回执。

    在 ``FireReportService.run_action`` 提交火情事务之后调用；这里通过调度服务
    各自的写事务落库，避免跨模块嵌套写事务导致 SQLite 写锁等待。
    """
    from app.services import service_for  # 惰性导入，避免循环依赖

    dispatch = service_for("dispatch_order")
    if dispatch is None:
        return {"orders": [], "receipt_count": 0, "error": "dispatch_order 服务未注册"}
    affected: list[dict[str, Any]] = []
    receipt_count = 0
    for order in store.rows("dispatch_order"):
        linked, _how = resolve_fire_row(order)
        if linked is None or linked.get("id") != fire_entry.get("id"):
            continue
        summary = dispatch.apply_fire_conclusion_change(order["id"], fire_entry, ctx)
        affected.append(summary)
        receipt_count += int(summary.get("receipt_count") or 0)
    return {
        "fire_id": fire_entry.get("id"),
        "fire_code": fr_code(fire_entry["id"]),
        "conclusion": fire_entry.get("status"),
        "affected_orders": affected,
        "receipt_count": receipt_count,
    }
