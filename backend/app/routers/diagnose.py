"""共用动作入口的根因查核接口：把「确认/排除混写」的配置根因与实时链路状态
放在一起，供调度工作台与验收脚本核对，而不必翻遍前后端代码。"""
from __future__ import annotations

from fastapi import APIRouter

from app.services import service_for
from app.services import fire_conclusion as fc
from app.store import store

router = APIRouter(prefix="/api/diagnose", tags=["根因查核"])

# 修复前线上配置（事故现场），保留用于根因对照；当前生效规则以服务实例为准。
DEFECTIVE_FIRE_RULES = {
    "接报登记": "核实中",
    "派员核实": "已确认",
    "确认火情": "已排除",  # 错误：确认被写成排除
    "排除火情": "误报",    # 错误：排除被写成误报
}
CORRECTED_FIRE_RULES = {
    "接报登记": "核实中",
    "派员核实": "已确认",
    "确认火情": "已确认",
    "排除火情": "已排除",
    "判定误报": "误报",
}


@router.get("/confirm-exclude-root-cause")
def confirm_exclude_root_cause() -> dict:
    """返回松岭东坡「点确认却变已排除、提交成功」的共用入口根因与实时校验。"""
    fire_service = service_for("fire_report")
    dispatch_service = service_for("dispatch_order")
    fire_rules = dict(getattr(fire_service, "ACTION_RULES", {})) if fire_service else {}

    fr1 = store.find("fire_report", 1)
    do1 = store.find("dispatch_order", 1)
    voucher = fc.conclusion_voucher(fr1) if fr1 else None
    basis_check = fc.issue_basis_check(do1) if do1 else (None, "dispatch_order 1 缺失")

    fr1_view = None
    if fr1:
        fr1_view = {
            "id": fr1["id"],
            "point": fc.point_name(fr1),
            "status": fr1.get("status"),
            "conclusion_code": fr1.get("conclusion_code"),
            "conclusion_seq": fr1.get("conclusion_seq"),
            "stage": fr1.get("stage"),
            "current_voucher": voucher,
            "conclusion_history": fr1.get("conclusion_history") or [],
        }

    do1_view = None
    if do1:
        do1_view = {
            "id": do1["id"],
            "order_code": do1.get("order_code"),
            "status": do1.get("status"),
            "related_fire_text": do1.get("关联火情"),
            "basis": do1.get("basis"),
            "qualification_hold": do1.get("qualification_hold"),
            "departure_request": do1.get("departure_request"),
            "receipt_kinds": [r.get("kind") for r in do1.get("receipts") or []],
        }

    return {
        "incident": "松岭东坡（FR-001）在火情报告列表对新接报记录点击「确认火情」，列表却显示「已排除」，动作接口仍返回成功。",
        "shared_entry": {
            "frontend_button": "WorkbenchView 行内动作按钮 → runAction(action, row)",
            "frontend_api": "POST /api/{module}/{id}/actions（src/api/backend-service.ts）",
            "backend_route": "app/routers/resource.py::run_action → service_for(module).run_action",
            "shared_skeleton": "app/services/base.py::BaseModuleService._run_action：按 ACTION_RULES[action] 无条件覆写 entry['status']",
            "success_judgement": "路由以 entry is not None 判定 ok；映射目标错误时仍返回 ok=true",
            "frontend_mirror": "frontend/src/data/modules.ts 的 fire_report.actionTargets 曾有同样的混写",
        },
        "root_cause": (
            "火情报告服务的 ACTION_RULES 把「确认火情」的目标状态混写成「已排除」、"
            "把「排除火情」混写成「误报」；共用骨架不校验动作与结论的语义、不校验状态流转，"
            "于是错误终态被持久化且回执成功。下游扑救调度的「下达指令」当时又不读取火点"
            "核实结论，错误结论直接进入调度资格链路。"
        ),
        "defective_rules_before_fix": DEFECTIVE_FIRE_RULES,
        "corrected_rules_now": CORRECTED_FIRE_RULES,
        "live_service_rules": fire_rules,
        "fix_points": [
            "fire_report.ACTION_RULES：确认火情→已确认，排除火情→已排除，误报由判定误报产生；前端 modules.ts 同步修正。",
            "火情结论台账：每次结论递增 seq、生成唯一当前凭条与 history，同火点同阶段只保留一份当前有效结论。",
            "dispatch_order.下达指令 增加 fire_conclusion.issue_basis_check：仅当前「已确认」凭条可签发；凭条失效拒发并保留原指令+留查标记。",
            "确认出发改为手机在途出发请求，可挂起；窗口内班长可上报出动实况（署名责任）。",
            "结论变更联动原单：已出动续报真实位置+待复核回执；未出发收停派回执；事实不明收待复核回执。",
            "凭条追查按 FR/火点解析，abnormal 旧回执只作异常追查，不作为新的有效确认；新增 /api/dispatch_order/{id}/trace。",
        ],
        "live": {"fire_report_1": fr1_view, "dispatch_order_1": do1_view,
                 "dispatch_issue_check_on_do1": {
                     "voucher": basis_check[0],
                     "error": basis_check[1],
                     "would_allow_issue": basis_check[1] is None,
                 }},
    }
