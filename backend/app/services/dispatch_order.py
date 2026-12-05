"""扑救调度领域服务：下达指令必须校验火点当前有效核实结论。

除通用状态流转外，本模块落地松岭东坡场景的调度资格与续办责任：

- ``下达指令``：按 ``关联火情`` 解析火点与当前结论凭条，只有「已确认」可签发；
  凭条失效（确认后被复核转排除/误报，或火点尚未核实）时拒发，不改写原指令状态，
  写入 ``qualification_hold`` 留查标记，把原指令留给指挥席查因。
- ``确认出发``（班长手机端）：不直接把指令改成出发途中，而是生成在途的
  「出发请求」（待指挥席回执）；可被 ``挂起出发请求`` 冻结在结论复核窗口。
- 窗口内班长仍可对原单办理 ``上报出动实况``（真实位置 + 是否实际出动 + 责任人），
  这是一项有明确责任的操作。
- 结论变更联动：已实际出动者继续报真实位置并收「待复核回执」；未出发者从原单
  收「停派回执」并转已撤回；事实不明者收「待复核回执」并转待复核。
- 已有现场出动凭条按原 FR/火点追查；``abnormal`` 旧回执只作异常追查，
  不会被当成另一次有效确认（见 ``fire_conclusion`` 追溯视图）。
"""
from __future__ import annotations

from typing import Any

from app.services import fire_conclusion as fc
from app.services.base import BaseModuleService, now_text
from app.store import store


def _as_bool(value: Any) -> bool | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in ("true", "1", "yes", "y", "是", "已出动", "出动", "已实际出动"):
        return True
    if text in ("false", "0", "no", "n", "否", "未出发", "未出动", "未实际出发"):
        return False
    return None


class DispatchOrderService(BaseModuleService):
    MODULE = "dispatch_order"
    ENTITY = "调度指令"
    OPERATION_TERM = "下达指令"
    ACTION_HOLD = None
    LIST_FIELDS = ["关联火情", "调度队伍", "调度人数", "携带装备", "出发时间", "到达时间", "指挥长", "备注说明"]
    REQUIRED_FIELDS = ["关联火情", "调度队伍", "调度人数"]
    STATUS_ORDER = ["待调度", "已调度", "出发途中", "已到达", "待复核", "已撤回"]
    # 基础动作映射（元数据/兜底）；带资格校验与回执的完整逻辑在 _run_action 中。
    ACTION_RULES = {
        "下达指令": "已调度",
        "确认出发": "出发途中",
        "确认到达": "已到达",
        "撤回队伍": "已撤回",
    }
    NEGATIVE_ACTIONS = ["撤回队伍"]

    # 动作别名 → 内部处理方法名
    ACTION_HANDLERS = {
        "下达指令": "_handle_issue",
        "确认出发": "_handle_departure_request",
        "挂起出发请求": "_handle_suspend_request",
        "上报出动实况": "_handle_location_report",
        "上报位置": "_handle_location_report",
        "位置上报": "_handle_location_report",
        "报告位置": "_handle_location_report",
        "受理出发": "_handle_accept_request",
        "确认受理出发": "_handle_accept_request",
        "办理停派": "_handle_stop",
        "停派": "_handle_stop",
        "登记待复核": "_handle_review",
        "待复核": "_handle_review",
        "确认到达": "_handle_arrive",
        "撤回队伍": "_handle_withdraw",
    }

    # ---- 登记初始化 -------------------------------------------------------
    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        entry, missing = super()._create_entry(values)
        if entry is not None:
            self._ensure_workflow(entry)
        return entry, missing

    @staticmethod
    def _ensure_workflow(entry: dict[str, Any]) -> None:
        entry.setdefault("order_code", fc.order_code(int(entry.get("id", 0))))
        entry.setdefault("basis", None)
        entry.setdefault("qualification_hold", None)
        entry.setdefault("review_flag", None)
        entry.setdefault("departure_request", None)
        entry.setdefault("departure_request_state", None)
        entry.setdefault("actual_departed", None)
        entry.setdefault("location_reports", [])
        entry.setdefault("receipts", [])
        entry.setdefault("events", [])
        entry.setdefault("followup", None)
        entry.setdefault("conclusion_sync", {})
        entry.setdefault("stop_reason", None)

    @staticmethod
    def _actor(entry: dict[str, Any], ctx: dict[str, Any], default_seat: str = "指挥席") -> tuple[str, str, str]:
        actor = str(ctx.get("actor") or entry.get("指挥长") or "指挥长").strip()
        seat = str(ctx.get("seat") or default_seat).strip()
        channel = str(ctx.get("channel") or "工作台").strip()
        return actor, seat, channel

    @classmethod
    def _add_event(cls, entry: dict[str, Any], kind: str, detail: str, ctx: dict[str, Any]) -> dict[str, Any]:
        actor, seat, channel = cls._actor(entry, ctx)
        event = {"at": now_text(), "kind": kind, "actor": actor, "seat": seat,
                 "channel": channel, "detail": detail}
        entry.setdefault("events", []).append(event)
        return event

    @classmethod
    def _add_receipt(
        cls,
        entry: dict[str, Any],
        kind: str,
        title: str,
        detail: str,
        ctx: dict[str, Any],
        *,
        state: str | None = None,
    ) -> dict[str, Any]:
        receipts = entry.setdefault("receipts", [])
        code = f"RC-{entry.get('order_code') or fc.order_code(int(entry.get('id', 0)))}-{len(receipts) + 1:02d}"
        actor, seat, channel = cls._actor(entry, ctx)
        receipt = {
            "code": code,
            "kind": kind,
            "title": title,
            "detail": detail,
            "state": state or kind,
            "at": now_text(),
            "actor": actor,
            "seat": seat,
            "channel": channel,
        }
        receipts.append(receipt)
        return receipt

    # ---- 统一动作入口 -----------------------------------------------------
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
        self._ensure_workflow(entry)
        handler_name = self.ACTION_HANDLERS.get(action)
        if handler_name is None:
            return super()._run_action(entry_id, action, ctx)
        return getattr(self, handler_name)(entry, action, ctx)

    # ---- 下达指令：火情结论资格校验 --------------------------------------
    def _handle_issue(self, entry: dict[str, Any], action: str, ctx: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        # 已生效指令重复点击下达：幂等返回，不重复签发凭条。
        if entry.get("basis") and entry.get("status") in (fc.ORDER_ISSUED, fc.ORDER_EN_ROUTE, fc.ORDER_ARRIVED):
            return entry, (
                f"指令 {entry['order_code']} 已签发生效（依据 {entry['basis'].get('voucher_code')} "
                f"/{entry['basis'].get('conclusion')}），无需重复下达。"
            )
        voucher, error = fc.issue_basis_check(entry)
        if error is not None:
            # 关键：拒发但不改写原指令状态，落留查标记，把原指令留给指挥席查原因。
            entry["qualification_hold"] = {
                "reason": error,
                "checked_at": now_text(),
                "fire": voucher,
                "status_before": entry.get("status"),
                "disposition": "原指令保留，待指挥席核查共用动作入口与火情凭条失效原因",
                "checked_by": self._actor(entry, ctx)[0],
            }
            entry["review_flag"] = "凭条失效-留指挥席查因"
            self._add_event(entry, "下达被拒-凭条失效留查", error, ctx)
            return None, error

        assert voucher is not None
        entry["status"] = fc.ORDER_ISSUED
        entry["pending"] = True
        entry["abnormal"] = False
        entry["qualification_hold"] = None
        entry["review_flag"] = None
        actor, _seat, _channel = self._actor(entry, ctx, default_seat="指挥席")
        entry["basis"] = {
            "fire_id": voucher["fire_id"],
            "fire_code": voucher["fire_code"],
            "point": voucher["point"],
            "conclusion": voucher["conclusion"],
            "voucher_code": voucher["voucher_code"],
            "conclusion_seq": voucher["seq"],
            "stage": voucher["stage"],
            "issued_at": now_text(),
            "issued_by": actor,
            "rule": "下达指令使用该火点当前唯一有效的火情核实结论",
        }
        self._add_event(
            entry, "指令签发",
            f"依据 {voucher['fire_code']}（{voucher['point']}）当前有效结论「已确认」"
            f"凭条 {voucher['voucher_code']} 签发",
            ctx,
        )
        receipt = self._add_receipt(
            entry, "签发回执", "调度指令已签发并生效",
            f"指令 {entry['order_code']} 依据 {voucher['fire_code']}（{voucher['point']}）"
            f"有效确认凭条 {voucher['voucher_code']} 下达；队伍：{entry.get('调度队伍')}；"
            f"人数：{entry.get('调度人数')}；责任班长：{entry.get('指挥长')}。",
            ctx,
        )
        return entry, (
            f"指令签发成功并生效：{entry['order_code']} 已使用 {voucher['fire_code']}（{voucher['point']}）"
            f"当前唯一有效的火情核实结论「已确认」（凭条 {voucher['voucher_code']}），"
            f"调度 {entry.get('调度队伍')}（{entry.get('调度人数')}）；签发回执 {receipt['code']} 已生成，"
            f"班长 {entry.get('指挥长')} 可从指挥席领单并在手机端确认出发。"
        )

    # ---- 班长手机端：确认出发 → 在途出发请求 ------------------------------
    def _handle_departure_request(self, entry: dict[str, Any], action: str, ctx: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        if entry.get("status") == fc.ORDER_ARRIVED:
            return None, f"指令 {entry['order_code']} 队伍已到达，不能再确认出发。"
        existing = entry.get("departure_request")
        if existing and existing.get("state") in ("待回执", "挂起"):
            return entry, (
                f"班长的出发请求 {existing['id']} 已从{existing.get('channel', '手机')}签发，"
                f"当前状态「{existing['state']}」，尚未收到指挥席答复；"
                "答复到达前仍可对原指令办理「上报出动实况」。"
            )
        # 点击时刻若结论已失效，不再受理出发请求。
        voucher, error = fc.issue_basis_check(entry)
        if error is not None and not entry.get("basis"):
            self._add_event(entry, "出发请求被拒", error, ctx)
            return None, f"出发请求未受理：{error}"

        actor, seat, channel = self._actor(entry, ctx, default_seat="班长手机端")
        channel = ctx.get("channel") or "手机"
        seq = len([e for e in entry.get("events", []) if e.get("kind") == "出发请求签发"]) + 1
        request = {
            "id": f"DR-{entry['order_code']}-{seq:02d}",
            "state": "待回执",
            "channel": channel,
            "actor": actor,
            "seat": seat,
            "requested_at": now_text(),
            "remark": str(ctx.get("remark") or "").strip() or "班长手机端点击确认出发",
            "command_desk_reply": None,
        }
        entry["departure_request"] = request
        entry["departure_request_state"] = "待回执"
        self._add_event(
            entry, "出发请求签发",
            f"班长 {actor} 经{channel}确认出发，请求 {request['id']} 等待指挥席收到答复",
            ctx,
        )
        self._add_receipt(
            entry, "出发请求回执", "出发请求已签发，待指挥席答复",
            f"请求 {request['id']} 由班长 {actor} 于 {request['requested_at']} 经{channel}签发；"
            "在指挥席答复到达前，班长仍须对原指令的出动实况负责并可上报真实位置。",
            ctx, state="待回执",
        )
        return entry, (
            f"班长 {actor} 已在手机上确认出发：出发请求 {request['id']} 已签发（状态：待指挥席回执）。"
            "从手机签发到指挥席收到答复之间，您仍可对原指令办理「上报出动实况」"
            "（填报真实位置与是否已实际出动，操作由班长署名负责）。"
        )

    # ---- 挂起出发请求（冻结在途窗口） ------------------------------------
    def _handle_suspend_request(self, entry: dict[str, Any], action: str, ctx: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        request = entry.get("departure_request")
        if not request or request.get("state") not in ("待回执", "挂起"):
            return None, "没有处于签发在途状态的班长出发请求可挂起（请先由班长手机端确认出发）。"
        reason = str(ctx.get("remark") or ctx.get("reason") or "火情核实结论复核期间挂起出发请求").strip()
        request["state"] = "挂起"
        request["suspended_at"] = now_text()
        request["suspend_reason"] = reason
        entry["departure_request_state"] = "挂起"
        self._add_event(entry, "出发请求挂起", f"请求 {request['id']} 挂起：{reason}", ctx)
        return entry, (
            f"班长的出发请求 {request['id']} 已挂起（原因：{reason}）。"
            "挂起不等于停派：原指令仍在班长名下，窗口内可继续办理「上报出动实况」，"
            "指挥席可随时查核原单与共用结论入口。"
        )

    # ---- 窗口内有明确责任的操作：出动实况/真实位置上报 --------------------
    def _extract_location(self, data: dict[str, Any]) -> dict[str, Any]:
        location = data.get("位置") or data.get("location") or data.get("当前位置") or ""
        coords = data.get("坐标") or data.get("coords") or ""
        longitude = data.get("经度") or data.get("longitude") or ""
        latitude = data.get("纬度") or data.get("latitude") or ""
        if not coords and (longitude or latitude):
            coords = f"E{longitude}, N{latitude}"
        departed = _as_bool(data.get("已实际出动", data.get("departed")))
        reporter = data.get("上报人") or data.get("actor") or None
        return {
            "位置": str(location).strip(),
            "坐标": str(coords).strip(),
            "经度": str(longitude).strip(),
            "纬度": str(latitude).strip(),
            "departed": departed,
            "上报人": str(reporter).strip() if reporter else None,
            "remark": str(data.get("remark") or "").strip(),
        }

    def _handle_location_report(self, entry: dict[str, Any], action: str, ctx: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        data = self._extract_location(ctx)
        if not data["位置"] and not data["坐标"] and data["departed"] is None:
            return None, "出动实况上报缺少内容：请至少填写真实位置/坐标，或明确是否已实际出动。"
        actor = data["上报人"] or self._actor(entry, ctx, default_seat="班长手机端")[0]
        ctx = {**ctx, "actor": actor, "seat": ctx.get("seat") or "班长（原指令责任人）", "channel": ctx.get("channel") or "手机"}
        reports = entry.setdefault("location_reports", [])
        report = {
            "id": f"LR-{entry['order_code']}-{len(reports) + 1:02d}",
            "at": now_text(),
            "上报人": actor,
            "位置": data["位置"],
            "坐标": data["坐标"],
            "经度": data["经度"],
            "纬度": data["纬度"],
            "departed": data["departed"],
            "remark": data["remark"],
        }
        reports.append(report)
        if data["departed"] is True:
            entry["actual_departed"] = True
            if entry.get("status") in (fc.ORDER_PENDING, fc.ORDER_ISSUED, fc.ORDER_REVIEW):
                entry["status"] = fc.ORDER_EN_ROUTE
                entry["pending"] = False
            request = entry.get("departure_request")
            if request and request.get("state") in ("待回执", "挂起"):
                request["actual_report_id"] = report["id"]
        elif data["departed"] is False:
            entry["actual_departed"] = False
        self._add_event(
            entry, "出动实况上报",
            f"责任人 {actor} 上报真实位置：{data['位置'] or data['坐标'] or '（未填位置）'}"
            f"；是否已实际出动：{data['departed'] if data['departed'] is not None else '未声明'}",
            ctx,
        )
        receipt = self._add_receipt(
            entry, "位置上报回执", "出动实况/真实位置已登记",
            f"上报记录 {report['id']} 由 {actor} 署名负责，位置：{data['位置'] or data['坐标'] or '—'}；"
            f"已实际出动：{data['departed'] if data['departed'] is not None else '待核实'}。",
            ctx,
        )
        branch = "队伍已实际出动，后续继续经原单上报真实位置" if data["departed"] is True else (
            "已记录队伍未实际出发，结论变更后可从原单接收停派回执" if data["departed"] is False else "出动事实待复核"
        )
        return entry, f"出动实况已登记（{report['id']}，回执 {receipt['code']}）：{branch}。"

    # ---- 指挥席答复：受理出发请求 ----------------------------------------
    def _handle_accept_request(self, entry: dict[str, Any], action: str, ctx: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        request = entry.get("departure_request")
        if not request or request.get("state") not in ("待回执", "挂起"):
            return None, "没有待指挥席答复的出发请求。"
        actor, _seat, _channel = self._actor(entry, ctx, default_seat="指挥席")
        request["state"] = "已受理"
        request["command_desk_reply"] = {"at": now_text(), "by": actor, "decision": "同意出发"}
        entry["departure_request_state"] = "已受理"
        if entry.get("status") in (fc.ORDER_PENDING, fc.ORDER_ISSUED, fc.ORDER_REVIEW):
            entry["status"] = fc.ORDER_EN_ROUTE
            entry["pending"] = False
        if entry.get("actual_departed") is None:
            entry["actual_departed"] = True
        self._add_event(entry, "指挥席受理出发", f"指挥席 {actor} 答复受理请求 {request['id']}", ctx)
        receipt = self._add_receipt(
            entry, "出发受理回执", "指挥席已答复，指令进入出发途中",
            f"请求 {request['id']} 经指挥席 {actor} 受理，指令 {entry['order_code']} 状态转为「出发途中」。",
            ctx,
        )
        return entry, f"指挥席已受理出发请求 {request['id']}，指令转为「出发途中」（回执 {receipt['code']}）。"

    # ---- 指挥席对原单办理停派 / 待复核 ----------------------------------
    def _handle_stop(self, entry: dict[str, Any], action: str, ctx: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        if entry.get("status") in fc.STOPPED_ORDER_STATUSES:
            return entry, f"指令 {entry['order_code']} 已处于「{entry['status']}」，停派已办理。"
        reason = str(ctx.get("remark") or ctx.get("reason") or "火情核实结论变更，停止向旧火点派出").strip()
        entry["status"] = fc.ORDER_WITHDRAWN
        entry["pending"] = False
        entry["abnormal"] = False
        entry["stop_reason"] = reason
        request = entry.get("departure_request")
        if request and request.get("state") in ("待回执", "挂起"):
            request["state"] = "已停派"
            request["stopped_at"] = now_text()
        entry["departure_request_state"] = "已停派"
        decision = fc.followup_decision(entry, {"status": fc.FIRE_EXCLUDED, "id": (entry.get("basis") or {}).get("fire_id") or 1,
                                                "火点位置": entry.get("关联火情", "")})
        entry["followup"] = decision
        self._add_event(entry, "办理停派", f"原指令 {entry['order_code']} 停派：{reason}", ctx)
        receipt = self._add_receipt(
            entry, "停派回执", "停派回执：队伍未实际出发，停止派出",
            f"原指令 {entry['order_code']} 已办理停派并转「已撤回」；原因：{reason}。"
            "班长凭本回执归建待命，不得再向旧火点机动。",
            ctx,
        )
        return entry, f"已对原指令 {entry['order_code']} 办理停派，停派回执 {receipt['code']} 已从原单生成，班长端可查收。"

    def _handle_review(self, entry: dict[str, Any], action: str, ctx: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        reason = str(ctx.get("remark") or ctx.get("reason") or "火情结论复核中，出动事实待核对").strip()
        if entry.get("status") not in (fc.ORDER_ARRIVED, fc.ORDER_WITHDRAWN):
            entry["status"] = fc.ORDER_REVIEW
            entry["pending"] = True
        self._add_event(entry, "登记待复核", f"原指令 {entry['order_code']} 登记待复核：{reason}", ctx)
        receipt = self._add_receipt(
            entry, "待复核回执", "待复核回执：冻结续派，核对实际出动",
            f"原指令 {entry['order_code']} 已发待复核回执；原因：{reason}。"
            "已出动队伍继续上报真实位置，未出发队伍等待停派或恢复指令。",
            ctx,
        )
        return entry, f"原指令 {entry['order_code']} 已登记「待复核」并生成待复核回执 {receipt['code']}。"

    # ---- 原有到达 / 撤回动作（增强留痕） ---------------------------------
    def _handle_arrive(self, entry: dict[str, Any], action: str, ctx: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        entry["status"] = fc.ORDER_ARRIVED
        entry["pending"] = False
        entry["abnormal"] = False
        if not str(entry.get("到达时间") or "").strip():
            entry["到达时间"] = now_text()
        self._add_event(entry, "确认到达", f"队伍到达 {entry.get('关联火情')} 现场", ctx)
        receipt = self._add_receipt(
            entry, "到达回执", "队伍已确认到达",
            f"指令 {entry['order_code']} 队伍于 {entry['到达时间']} 到达现场。", ctx,
        )
        return entry, f"确认到达成功：指令 {entry['order_code']} 状态为「已到达」（回执 {receipt['code']}）。"

    def _handle_withdraw(self, entry: dict[str, Any], action: str, ctx: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        entry["status"] = fc.ORDER_WITHDRAWN
        entry["pending"] = False
        entry["abnormal"] = True
        reason = str(ctx.get("remark") or "指挥席下令撤回队伍").strip()
        entry["stop_reason"] = reason
        self._add_event(entry, "撤回队伍", reason, ctx)
        receipt = self._add_receipt(
            entry, "撤回回执", "队伍撤回指令已执行",
            f"指令 {entry['order_code']} 按「撤回队伍」动作撤回：{reason}", ctx,
        )
        return entry, f"撤回成功：指令 {entry['order_code']} 已转为「已撤回」（回执 {receipt['code']}）。"

    # ---- 供专用路由调用的工作流方法（各自开写事务） -----------------------
    def trace_view(self, entry_id: int) -> dict[str, Any] | None:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None
        self._ensure_workflow(entry)
        return fc.build_trace(entry)

    def report_location(self, entry_id: int, data: dict[str, Any]) -> tuple[dict[str, Any] | None, str, dict[str, Any] | None]:
        with store.edit(self.MODULE):
            entry = store.find(self.MODULE, entry_id)
            if entry is None:
                return None, f"{self.ENTITY} {entry_id} 不存在或已归档", None
            self._ensure_workflow(entry)
            extracted = self._extract_location(data)
            ctx = {k: data.get(k) for k in ("actor", "seat", "channel", "remark") if data.get(k) is not None}
            ctx.update({
                "位置": extracted["位置"], "坐标": extracted["坐标"],
                "经度": extracted["经度"], "纬度": extracted["纬度"],
                "已实际出动": extracted["departed"], "上报人": extracted["上报人"],
            })
            entry_out, message = self._handle_location_report(entry, "上报出动实况", ctx)
            receipt = (entry_out.get("receipts") or [])[-1] if entry_out is not None else None
            return entry_out, message, receipt

    def create_departure_request(self, entry_id: int, data: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        with store.edit(self.MODULE):
            entry = store.find(self.MODULE, entry_id)
            if entry is None:
                return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
            self._ensure_workflow(entry)
            ctx = {k: data.get(k) for k in ("actor", "seat", "channel", "remark") if data.get(k) is not None}
            return self._handle_departure_request(entry, "确认出发", ctx)

    def suspend_departure_request(self, entry_id: int, data: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        with store.edit(self.MODULE):
            entry = store.find(self.MODULE, entry_id)
            if entry is None:
                return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
            self._ensure_workflow(entry)
            ctx = {k: data.get(k) for k in ("actor", "seat", "channel", "remark", "reason") if data.get(k) is not None}
            return self._handle_suspend_request(entry, "挂起出发请求", ctx)

    def record_manual_receipt(self, entry_id: int, data: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        kind = str(data.get("kind") or "停派")
        with store.edit(self.MODULE):
            entry = store.find(self.MODULE, entry_id)
            if entry is None:
                return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
            self._ensure_workflow(entry)
            ctx = {k: data.get(k) for k in ("actor", "seat", "remark", "reason") if data.get(k) is not None}
            if "停派" in kind:
                return self._handle_stop(entry, "办理停派", ctx)
            if "复核" in kind:
                return self._handle_review(entry, "登记待复核", ctx)
            if "受理" in kind or "出发" in kind:
                return self._handle_accept_request(entry, "受理出发", ctx)
            return None, f"不支持的回执类型：{kind}"

    # ---- 火情结论变更联动（由 fire_conclusion.cascade_after_conclusion 调用）
    def apply_fire_conclusion_change(
        self,
        order_id: int,
        fire: dict[str, Any],
        ctx: dict[str, Any],
    ) -> dict[str, Any]:
        with store.edit(self.MODULE):
            entry = store.find(self.MODULE, order_id)
            if entry is None:
                return {"order_id": order_id, "skipped": "order-missing", "receipts": [], "receipt_count": 0}
            self._ensure_workflow(entry)
            seq = int(fire.get("conclusion_seq") or 0)
            sync_map = entry.setdefault("conclusion_sync", {})
            marker = sync_map.get(str(seq))
            if marker and marker.get("conclusion") == fire.get("status"):
                return {"order_id": order_id, "skipped": "already-synced", "receipts": [], "receipt_count": 0}

            decision = fc.followup_decision(entry, fire)
            actor = str(ctx.get("actor") or "火情联动")
            base_ctx = {**ctx, "actor": actor, "seat": ctx.get("seat") or "指挥席"}
            self._add_event(
                entry, "火情结论联动",
                f"关联火点 {fc.fr_code(fire['id'])}（{fc.point_name(fire)}）结论变更为「{fire.get('status')}」"
                f"（凭条 {fire.get('conclusion_code')}）；分流：{decision['track']}；责任：{decision['duty']}",
                base_ctx,
            )
            receipt_info: list[dict[str, Any]] = []
            if decision["receipt_kind"]:
                receipt = self._add_receipt(
                    entry,
                    decision["receipt_kind"],
                    f"火情结论变更回执：{decision['track']}",
                    decision["duty"],
                    base_ctx,
                    state=decision["receipt_kind"],
                )
                receipt_info.append({"code": receipt["code"], "kind": receipt["kind"]})
            if decision["order_status"]:
                entry["status"] = decision["order_status"]
                entry["pending"] = decision["order_status"] not in (fc.ORDER_WITHDRAWN,)
                if decision["order_status"] == fc.ORDER_WITHDRAWN:
                    entry["stop_reason"] = f"关联火情结论变更为「{fire.get('status')}」，按停派回执停止派出"
                    request = entry.get("departure_request")
                    if request and request.get("state") in ("待回执", "挂起"):
                        request["state"] = "已停派"
                        request["stopped_at"] = now_text()
                    entry["departure_request_state"] = "已停派"
            entry["followup"] = decision
            sync_map[str(seq)] = {
                "conclusion": fire.get("status"),
                "at": now_text(),
                "track": decision["track"],
                "receipts": receipt_info,
            }
            return {
                "order_id": order_id,
                "order_code": entry.get("order_code"),
                "track": decision["track"],
                "order_status": entry.get("status"),
                "receipts": receipt_info,
                "receipt_count": len(receipt_info),
            }
