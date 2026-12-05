"""火情报告领域服务：字段、状态和动作来自业务配置，状态流转在本模块落地。

事故根因：旧配置把「确认火情」目标写成 ``已排除``、把「排除火情」目标写成
``误报``，两个核实动作的终态在共用动作映射里混写；基类骨架又对映射目标做
无条件覆写，路由仅以是否返回记录判定成功，于是错误结论被提交且返回成功，
下游调度再拿这个错误结论做资格校验，造成调度资格错误。

本模块现在保证：
- 确认火情 → 明确写入「已确认」并生成当前有效结论凭条；
- 排除火情 → 明确写入「已排除」（迟到现场排除证据复核通过后的转结论），
  不再写成「误报」；「误报」只由独立的「判定误报」动作产生；
- 每次结论落库都追加 ``conclusion_history`` 并递增 ``conclusion_seq``，
  同一火点始终只有最后一份结论凭条是当前有效结论；
- 结论提交后联动调度原单（停派 / 待复核回执与续办责任）。
"""
from __future__ import annotations

from typing import Any

from app.services import fire_conclusion as fc
from app.services.base import BaseModuleService, now_text
from app.store import store


class FireReportService(BaseModuleService):
    MODULE = "fire_report"
    ENTITY = "火情档案"
    OPERATION_TERM = "接报登记"
    ACTION_HOLD = None
    LIST_FIELDS = ["发现时间", "火点位置", "火势描述", "过火面积", "蔓延方向", "报告人", "接报时间", "备注说明"]
    REQUIRED_FIELDS = ["发现时间", "火点位置", "火势描述"]
    STATUS_ORDER = ["新接报", "核实中", "已确认", "已排除", "误报"]
    # 修正后的共用动作映射：动作名 → 真实核实终态（确认/排除不得混写）。
    ACTION_RULES = {
        "接报登记": "核实中",
        "派员核实": "已确认",
        "确认火情": "已确认",
        "排除火情": "已排除",
        "判定误报": "误报",
    }
    # 会产生「火情核实结论」的动作；只有这些动作切换当前结论凭条。
    CONCLUSION_ACTIONS = {"派员核实", "确认火情", "排除火情", "判定误报"}
    CONCLUSION_LABEL = {
        "确认火情": "确认成立",
        "派员核实": "派员核实后确认",
        "排除火情": "排除成立",
        "判定误报": "判定为误报",
    }
    NEGATIVE_ACTIONS = []

    # ---- 登记时初始化结论台账 ---------------------------------------------
    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        entry, missing = super()._create_entry(values)
        if entry is not None:
            self._init_conclusion_ledger(entry)
        return entry, missing

    @staticmethod
    def _init_conclusion_ledger(entry: dict[str, Any]) -> None:
        entry.setdefault("conclusion_seq", 0)
        entry.setdefault("conclusion_code", None)
        entry.setdefault("stage", "接报阶段")
        entry.setdefault("conclusion_history", [])
        entry.setdefault("evidence_reviews", [])

    def run_action(
        self,
        entry_id: int,
        action: str,
        ctx: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        """先在火情事务内写结论，提交成功后再联动调度原单（独立事务）。"""
        entry, message = super().run_action(entry_id, action, ctx)
        if entry is not None and action in self.CONCLUSION_ACTIONS:
            summary = fc.cascade_after_conclusion(entry, ctx or {})
            entry["cascade_summary"] = summary
            kinds = sorted({
                str(receipt.get("kind"))
                for order in summary.get("affected_orders", [])
                for receipt in order.get("receipts", [])
                if isinstance(receipt, dict) and receipt.get("kind")
            })
            if kinds:
                message = f"{message} 已联动原调度单生成{'、'.join(kinds)}。"
        return entry, message

    # ---- 动作落地 ---------------------------------------------------------
    def _run_action(
        self,
        entry_id: int,
        action: str,
        ctx: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        ctx = ctx or {}
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        target = self.ACTION_RULES.get(action)
        if target is None:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"

        self._init_conclusion_ledger(entry)
        remark = str(ctx.get("remark") or "").strip()
        actor = str(ctx.get("actor") or entry.get("报告人") or "值班员").strip()
        seat = str(ctx.get("seat") or "火情核实席").strip()
        channel = str(ctx.get("channel") or "工作台").strip()

        if action == "接报登记":
            entry["status"] = target
            entry["pending"] = True
            entry["abnormal"] = False
            entry["stage"] = "核实中"
            entry["events"] = entry.get("events") or []
            entry["events"].append({
                "at": now_text(), "kind": "接报登记", "actor": actor, "seat": seat,
                "channel": channel, "detail": remark or "接报登记并转入核实",
            })
            return entry, f"接报登记成功：{fc.point_name(entry)} 已转入「核实中」。"

        if action not in self.CONCLUSION_ACTIONS:
            # 兜底：与基类一致的状态覆写。
            entry["status"] = target
            entry["pending"] = target not in ("已确认", self.STATUS_ORDER[-1])
            return entry, f"{self.ENTITY}已{action}"

        previous = entry.get("status")
        # 同一结论重复提交（如网络重试/重复点击）：不递增序号、不换凭条，
        # 保证同一核实阶段对外只有一份当前有效结论。
        if previous == target and entry.get("conclusion_code"):
            return entry, (
                f"{action}已受理：{fc.point_name(entry)} 当前核实结论已是「{target}」"
                f"（当前凭条 {entry['conclusion_code']}），无需重复写入。"
            )
        seq = int(entry.get("conclusion_seq") or 0) + 1
        code = f"HC-{fc.fr_code(entry['id'])}-{seq:02d}"
        stage = "初次核实" if seq == 1 else "复核阶段"
        evidence = {
            "at": now_text(),
            "action": action,
            "from_status": previous,
            "to_status": target,
            "actor": actor,
            "seat": seat,
            "channel": channel,
            "evidence": remark,
            "voucher_code": code,
            "stage": stage,
        }
        entry["status"] = target
        # 已确认 / 已排除 / 误报都是终态结论，不再计入待处理。
        entry["pending"] = False
        entry["abnormal"] = False
        entry["conclusion_seq"] = seq
        entry["conclusion_code"] = code
        entry["stage"] = stage
        history = entry.setdefault("conclusion_history", [])
        history.append({"seq": seq, "code": code, "conclusion": target, **evidence})
        if remark:
            reviews = entry.setdefault("evidence_reviews", [])
            reviews.append({"at": now_text(), "evidence": remark, "reviewed_by": actor,
                            "seat": seat, "result": target, "seq": seq})
        events = entry.setdefault("events", [])
        events.append({"at": now_text(), "kind": action, "actor": actor, "seat": seat,
                       "channel": channel, "detail": remark or self.CONCLUSION_LABEL.get(action, action),
                       "voucher_code": code})

        point = fc.point_name(entry)
        if target == fc.FIRE_CONFIRMED:
            return (
                entry,
                f"确认火情成功：{point} 的火情核实结论已明确写入「已确认」，"
                f"当前有效结论凭条为 {code}（{stage}，责任核实人：{actor}）。"
                "扑救调度办理下达指令时将以该结论为准。",
            )
        if target == fc.FIRE_EXCLUDED:
            return (
                entry,
                f"排除成功：{point} 的现场排除证据已复核通过，原结论已转为「已排除」"
                f"（实际排除结果，凭条 {code}，{stage}，复核人：{actor}）；"
                "系统将联动原调度单送达停派/待复核回执，且不允许再向该旧火点派出新指令。",
            )
        # 误报
        return (
            entry,
            f"判定成功：{point} 经核查判定为「误报」（凭条 {code}，判定人：{actor}），"
            "相关调度凭条按异常链路追查。",
        )
