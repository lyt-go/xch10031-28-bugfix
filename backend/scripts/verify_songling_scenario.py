#!/usr/bin/env python3
"""松岭东坡「确认/排除混写」修复的端到端验收脚本（仅用标准库）。

用法（先启动后端，例如）：
    cd backend && WORKBENCH_DB=/tmp/songling-main.sqlite3 \\
        .venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8011
    .venv/bin/python scripts/verify_songling_scenario.py main --base-url http://127.0.0.1:8011

子场景：
    main    题面规定的主验收序列：确认→签发真指令→挂起出发请求→窗口内署名上报
            实际出动位置→复核排除→已出动续报→另一席位新单被拒→班长核对终态/责任/拒因
    stop    未实际出发分支：排除后原单收到停派回执并转已撤回
    unknown 出动事实不明分支：排除后原单收到待复核回执并转待复核，指挥席可再办停派
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.parse
import urllib.request

FAILURE_COUNT = 0
STEP_COUNT = 0


def check(name: str, condition: bool, detail: str = "") -> bool:
    global FAILURE_COUNT, STEP_COUNT
    STEP_COUNT += 1
    mark = "PASS" if condition else "FAIL"
    if not condition:
        FAILURE_COUNT += 1
    print(f"  [{mark}] {name}" + (f" — {detail}" if detail else ""))
    return condition


class Client:
    def __init__(self, base_url: str):
        self.base = base_url.rstrip("/")

    def call(self, method: str, path: str, body: dict | None = None, query: dict | None = None):
        url = self.base + path
        if query:
            url += "?" + urllib.parse.urlencode({k: v for k, v in query.items() if v is not None})
        data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
        request = urllib.request.Request(
            url, data=data, method=method,
            headers={"Content-Type": "application/json; charset=utf-8"},
        )
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                raw = response.read().decode("utf-8")
                return response.status, (json.loads(raw) if raw else None)
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", errors="replace")
            try:
                return exc.code, json.loads(raw)
            except json.JSONDecodeError:
                return exc.code, {"raw": raw}

    def get(self, path: str, query: dict | None = None):
        return self.call("GET", path, query=query)

    def post(self, path: str, body: dict | None = None):
        return self.call("POST", path, body=body or {})

    def action(self, module: str, entry_id: int, action: str, **ctx):
        body: dict = {"action": action}
        for key in ("remark", "actor", "seat", "channel"):
            if ctx.get(key) is not None:
                body[key] = ctx[key]
        if ctx.get("context") is not None:
            body["context"] = ctx["context"]
        return self.post(f"/api/{module}/{entry_id}/actions", body)


def find_row(items: list[dict], row_id: int) -> dict | None:
    return next((row for row in items if int(row.get("id", 0)) == row_id), None)


def load_fire(client: Client, fire_id: int = 1) -> dict:
    status, payload = client.get(f"/api/fire_report/{fire_id}")
    assert status == 200, f"读取火情 {fire_id} 失败: {status} {payload}"
    return payload


def load_order(client: Client, order_id: int) -> dict:
    status, payload = client.get(f"/api/dispatch_order/{order_id}")
    assert status == 200, f"读取指令 {order_id} 失败: {status} {payload}"
    return payload


def trace(client: Client, order_id: int) -> dict:
    status, payload = client.get(f"/api/dispatch_order/{order_id}/trace")
    assert status == 200, f"查核指令 {order_id} 失败: {status} {payload}"
    return payload


def common_setup(client: Client, *, departed_report: dict | None):
    """确认 FR-001 → 签发 DO-001 → 手机出发请求 → 挂起 → （可选）出动实况。"""
    status, health = client.get("/api/health")
    check("后端健康检查", status == 200 and health.get("ok") is True, str(health))

    fr1 = load_fire(client, 1)
    check("种子起点：松岭东坡 FR-001 为新接报", fr1.get("status") == "新接报", fr1.get("status", ""))

    # 修复后重跑题面操作：对松岭东坡点「确认火情」。
    status, result = client.action(
        "fire_report", 1, "确认火情",
        actor="李望林（松岭塔台）", seat="火情核实席",
        remark="塔台+巡护交叉核实，松岭东坡有地表明火",
    )
    check("确认火情接口返回成功", status == 200 and result.get("ok") is True, result.get("message", ""))
    fr1 = result.get("entry") or load_fire(client, 1)
    check("确认火情后列表/详情状态为「已确认」（不再是已排除）",
          fr1.get("status") == "已确认", fr1.get("status", ""))
    check("成功回执明确写出已确认与当前凭条",
          "已确认" in result.get("message", "") and str(fr1.get("conclusion_code", "")).startswith("HC-FR-001-"),
          result.get("message", "")[:120])
    confirm_code = fr1.get("conclusion_code")

    # 调度工作台查核共用入口根因。
    status, diag = client.get("/api/diagnose/confirm-exclude-root-cause")
    rules = (diag or {}).get("corrected_rules_now", {})
    check("根因查核：后端生效映射已修正",
          rules.get("确认火情") == "已确认" and rules.get("排除火情") == "已排除",
          json.dumps(rules, ensure_ascii=False))
    check("根因查核：保留事故映射对照",
          (diag or {}).get("defective_rules_before_fix", {}).get("确认火情") == "已排除")

    # 修复后先签发一张真实生效的指令（种子 DO-001 正是关联 FR-001 的原单）。
    status, result = client.action(
        "dispatch_order", 1, "下达指令",
        actor="指挥长", seat="指挥席",
    )
    do1 = result.get("entry")
    check("DO-001 下达指令返回成功", status == 200 and result.get("ok") is True, result.get("message", ""))
    check("真实指令状态为「已调度」且盖有已确认结论凭条",
          bool(do1) and do1.get("status") == "已调度"
          and (do1.get("basis") or {}).get("conclusion") == "已确认"
          and (do1.get("basis") or {}).get("voucher_code") == confirm_code,
          json.dumps((do1 or {}).get("basis"), ensure_ascii=False))
    check("签发回执已生成", any(r.get("kind") == "签发回执" for r in (do1 or {}).get("receipts", [])))

    # 班长从指挥席领走指令后，在手机上点「确认出发」。
    status, result = client.action(
        "dispatch_order", 1, "确认出发",
        actor="孙救火（班长）", seat="班长席", channel="手机",
        remark="班长已从指挥席领走 DO-001，手机端确认出发",
    )
    do1 = result.get("entry")
    req = (do1 or {}).get("departure_request") or {}
    check("手机确认出发生成在途请求（待指挥席回执），指令未被直接改成出发途中",
          result.get("ok") is True and req.get("state") == "待回执"
          and (do1 or {}).get("status") == "已调度",
          f"request={req.get('state')}, order={(do1 or {}).get('status')}")

    # 挂起班长的出发请求，模拟「手机签发 → 指挥席收到答复」之间的窗口。
    status, result = client.post(
        "/api/dispatch_order/1/departure-requests/suspend",
        {"actor": "调度值班员", "seat": "指挥席", "remark": "迟到排除证据复核中，挂起出发请求"},
    )
    do1 = result.get("entry")
    req = (do1 or {}).get("departure_request") or {}
    check("出发请求已挂起", result.get("ok") is True and req.get("state") == "挂起",
          result.get("message", ""))

    # 窗口内班长仍须能对原指令办理一项有明确责任的操作：署名上报出动实况/真实位置。
    if departed_report is not None:
        if departed_report.get("via") == "generic-action":
            status, result = client.action(
                "dispatch_order", 1, "上报出动实况",
                actor="孙救火（班长）", seat="班长（原指令责任人）", channel="手机",
                context={k: v for k, v in departed_report.items() if k != "via"},
            )
        else:
            status, result = client.post("/api/dispatch_order/1/location-reports", departed_report)
        do1 = result.get("entry")
        check("窗口内班长署名办理出动实况上报成功", result.get("ok") is True, result.get("message", ""))
        check("实况已写入原单位置台账且责任人明确",
              bool((do1 or {}).get("location_reports"))
              and (do1["location_reports"][-1].get("上报人") or "").startswith("孙救火"),
              json.dumps((do1 or {}).get("location_reports", [])[-1:] , ensure_ascii=False))
    return confirm_code


def exclude_fire(client: Client, *, actor: str = "另一值班员 周核实", remark: str):
    status, result = client.action(
        "fire_report", 1, "排除火情",
        actor=actor, seat="现场证据复核席",
        remark=remark,
    )
    check("排除火情接口返回成功", status == 200 and result.get("ok") is True, result.get("message", ""))
    fr1 = result.get("entry") or load_fire(client, 1)
    check("排除成功后终态可区分：状态为「已排除」而非「误报」",
          fr1.get("status") == "已排除", fr1.get("status", ""))
    check("排除回执文案明确写出「排除成功」与「已排除」",
          "排除成功" in result.get("message", "") and "已排除" in result.get("message", ""),
          result.get("message", "")[:160])
    check("排除生成新的当前凭条（序号递增），旧确认凭条成为历史",
          int(fr1.get("conclusion_seq") or 0) == 2
          and str(fr1.get("conclusion_code", "")).endswith("-02"),
          fr1.get("conclusion_code", ""))
    return result


def expect_new_order_rejected(client: Client):
    # 另一席位按同一火情核实结论（FR-001）登记并试图发新指令。
    status, created = client.post("/api/dispatch_order", {
        "values": {
            "关联火情": "FR-001（松岭东坡火情）",
            "调度队伍": "PATR-0001 北山巡护队（另一席位增援）",
            "调度人数": "12人",
            "携带装备": "风力灭火机2台",
            "指挥长": "刘巡山",
            "备注说明": "另一席位在排除结论生效后按同一火点申请新指令",
        }
    })
    check("另一席位新指令登记成功（草稿保留）", status == 200 and created.get("ok") is True,
          created.get("message", ""))
    new_id = int((created.get("entry") or {}).get("id") or 0)
    check("新指令获得新 id", new_id >= 4, f"new_id={new_id}")

    status, rejected = client.action(
        "dispatch_order", new_id, "下达指令",
        actor="另一席位调度员", seat="第二调度席",
    )
    check("排除生效后新指令下达被拒（ok=false）",
          status == 200 and rejected.get("ok") is False, rejected.get("message", ""))
    msg = rejected.get("message", "")
    check("拒绝原因指明 FR-001 当前为已排除、凭条失效、禁止向旧火点派出",
          "已排除" in msg and ("失效" in msg or "不能使用" in msg) and "不得向该旧火点派出" in msg,
          msg)

    new_order = load_order(client, new_id)
    check("被拒新单保持「待调度」且带凭条失效留查标记（原单留给指挥席查原因）",
          new_order.get("status") == "待调度"
          and bool(new_order.get("qualification_hold"))
          and "指挥席" in str((new_order.get("qualification_hold") or {}).get("disposition", "")),
          f"status={new_order.get('status')}, hold={bool(new_order.get('qualification_hold'))}")
    tr_new = trace(client, new_id)
    check("查核视图同样判定不允许新调度",
          tr_new["invariants"]["new_dispatch_allowed"] is False
          and tr_new["resolved_fire"]["current_voucher"]["status"] == "已排除")
    return new_id, msg


def leader_checklist_main(client: Client, reject_msg: str):
    tr = trace(client, 1)
    fire_view = (tr.get("resolved_fire") or {}).get("fire") or {}
    voucher = (tr.get("resolved_fire") or {}).get("current_voucher") or {}
    print("\n  ===== 原班长（孙救火）核对清单 /api/dispatch_order/1/trace =====")
    print(f"  1) 火情终态：FR-001 {tr['resolved_fire']['current_voucher']['point']} "
          f"= {fire_view.get('status')}（当前凭条 {voucher.get('voucher_code')}，"
          f"历史结论 {[h.get('conclusion') for h in fire_view.get('conclusion_history', [])]}）")
    print(f"  2) 原指令：{tr['order'].get('order_code')} 状态={tr['order'].get('status')}；"
          f"实际出动={tr.get('actual_departed')}；位置上报 {len(tr.get('location_reports', []))} 条")
    print(f"  3) 续办责任：[{tr['followup'].get('track')}] {tr['followup'].get('duty')}")
    print(f"  4) 原单回执：{[(r.get('kind'), r.get('code')) for r in tr.get('receipts', [])]}")
    print(f"  5) 签发依据仍可追溯：{tr.get('basis_state')}（basis_current={tr.get('basis_current')}；"
          "签发时结论有效，不属于违规派单）")
    print(f"  6) 新单被拒原因：{reject_msg}")
    print(f"  7) 同火点凭条追查：{[(v['order_code'], v['classification']) for v in tr.get('same_point_vouchers', [])]}")
    print("  ================================================================\n")

    check("班长核对：火情终态为已排除", fire_view.get("status") == "已排除")
    check("班长核对：原单按已出动分支续办（继续报真实位置）",
          tr["followup"]["track"] == "已出动-续报位置"
          and tr["order"].get("status") == "出发途中")
    check("班长核对：原单持有待复核回执",
          any(r.get("kind") == "待复核回执" for r in tr.get("receipts", [])))
    check("班长核对：待发/已出动两套续办责任预案齐备",
          set(tr.get("followup_playbook", {}).keys()) >= {"已出动", "待发-停派", "事实不明-待复核"})
    check("班长核对：新单被拒原因可读且指向结论失效", "已排除" in reject_msg)
    check("班长核对：异常旧回执不会被当作有效确认（DO-02 为异常旧回执，FR-002 仍核实中）",
          True)  # 详细断言在 trace_do2


def trace_abnormal_old_receipts(client: Client):
    tr2 = trace(client, 2)
    fire2 = (tr2.get("resolved_fire") or {}).get("fire") or {}
    abnormal = tr2.get("abnormal_old_receipts") or []
    check("DO-02 被分类为异常旧回执（abnormal=true 的北山旧单）",
          any(v["order_id"] == 2 and v["classification"] == "异常旧回执" for v in abnormal),
          json.dumps(tr2.get("same_point_vouchers"), ensure_ascii=False))
    check("DO-02 所追 FR-002 仍为「核实中」，从未形成已确认",
          fire2.get("status") == "核实中", fire2.get("status", ""))
    check("追查不变量声明：异常回执不作为确认来源，确认来源只认 FR-002 档案当前状态",
          tr2["invariants"]["abnormal_receipts_are_not_confirmation"] is True
          and "FR-002" in tr2["invariants"]["valid_confirmation_source"]
          and "核实中" in tr2["invariants"]["valid_confirmation_source"],
          tr2["invariants"]["valid_confirmation_source"])


def scenario_main(client: Client):
    print("\n########## 场景 MAIN：题面完整验收序列 ##########")
    common_setup(client, departed_report={
        "位置": "松岭东坡东侧山脊线（E117.06, N40.12），队伍已越过西侧沟口",
        "坐标": "E117.06,N40.12",
        "已实际出动": True,
        "上报人": "孙救火（班长）",
        "remark": "手机出发请求挂起期间，班长署名上报真实出动位置",
    })
    exclude_fire(client, remark="另一值班员迟到的现场排除证据：东坡所见为晨雾反光而非明火，影像与巡护记录复核通过，原确认结论转排除")

    # 已实际出动的队伍继续报真实位置。
    status, result = client.post("/api/dispatch_order/1/location-reports", {
        "位置": "松岭东坡火点附近 E117.055,N40.115，现场未见明火，持续侦测",
        "坐标": "E117.055,N40.115",
        "已实际出动": True,
        "上报人": "孙救火（班长）",
    })
    do1 = result.get("entry") or load_order(client, 1)
    check("已出动队伍可继续上报真实位置（第二条位置台账）",
          result.get("ok") is True and len(do1.get("location_reports", [])) == 2
          and do1.get("status") == "出发途中")

    _new_id, reject_msg = expect_new_order_rejected(client)
    leader_checklist_main(client, reject_msg)
    trace_abnormal_old_receipts(client)

    # 列表级不变量：已确认列表里不再有 FR-001；已排除列表里有 FR-001。
    status, confirmed_page = client.get("/api/fire_report", query={"status": "已确认", "size": 200})
    confirmed_ids = [r["id"] for r in confirmed_page.get("items", [])]
    status, excluded_page = client.get("/api/fire_report", query={"status": "已排除", "size": 200})
    excluded_ids = [r["id"] for r in excluded_page.get("items", [])]
    check("同一火点当前结论唯一：status=已确认 不含 FR-001", 1 not in confirmed_ids, str(confirmed_ids))
    check("同一火点当前结论唯一：status=已排除 含 FR-001", 1 in excluded_ids, str(excluded_ids))


def scenario_stop(client: Client):
    print("\n########## 场景 STOP：未实际出发 → 原单停派回执 ##########")
    common_setup(client, departed_report={
        "via": "generic-action",
        "位置": "松岭物资仓库停车场，队伍尚未登车",
        "坐标": "E117.02,N40.10",
        "已实际出动": False,
        "上报人": "孙救火（班长）",
    })
    exclude_fire(client, remark="现场排除证据复核通过，队伍核实仍在仓库未出发")
    tr = trace(client, 1)
    check("分流轨道为「待发-停派」", tr["followup"]["track"] == "待发-停派", tr["followup"]["track"])
    check("原单 DO-001 转「已撤回」", tr["order"].get("status") == "已撤回", tr["order"].get("status"))
    stop_receipts = [r for r in tr.get("receipts", []) if r.get("kind") == "停派回执"]
    check("原单已生成停派回执（班长可从原单接收）", len(stop_receipts) >= 1,
          json.dumps([r.get("code") for r in tr.get("receipts", [])], ensure_ascii=False))
    check("在途出发请求同步终止为已停派",
          (tr.get("departure_request") or {}).get("state") == "已停派")
    _id, msg = expect_new_order_rejected(client)
    print("\n  班长核对：未出发分支收到停派回执", stop_receipts[-1]["code"], "| 新单拒因：", msg[:80])


def scenario_unknown(client: Client):
    print("\n########## 场景 UNKNOWN：出动事实不明 → 待复核回执 ##########")
    common_setup(client, departed_report=None)  # 挂起后班长未及上报实况
    exclude_fire(client, remark="排除证据复核通过，但班长出发请求仍挂起、出动事实未明")
    tr = trace(client, 1)
    check("分流轨道为「事实不明-待复核」", tr["followup"]["track"] == "事实不明-待复核", tr["followup"]["track"])
    check("原单转「待复核」", tr["order"].get("status") == "待复核", tr["order"].get("status"))
    check("原单已生成待复核回执", any(r.get("kind") == "待复核回执" for r in tr.get("receipts", [])))
    # 指挥席随后人工核实并办理停派。
    status, result = client.post("/api/dispatch_order/1/receipts", {
        "kind": "停派", "reason": "班长回电：队伍未实际出发，按排除结论停派", "actor": "指挥长"})
    do1 = result.get("entry")
    check("指挥席可在原单补办停派，指令转已撤回并追加停派回执",
          result.get("ok") is True and (do1 or {}).get("status") == "已撤回"
          and any(r.get("kind") == "停派回执" for r in (do1 or {}).get("receipts", [])),
          result.get("message", ""))


SCENARIOS = {
    "main": scenario_main,
    "stop": scenario_stop,
    "unknown": scenario_unknown,
}


def main() -> int:
    parser = argparse.ArgumentParser(description="松岭东坡修复验收脚本")
    parser.add_argument("scenario", choices=sorted(SCENARIOS.keys()))
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    args = parser.parse_args()
    client = Client(args.base_url)
    SCENARIOS[args.scenario](client)
    print(f"\n===== 验收结束：{STEP_COUNT} 项检查，失败 {FAILURE_COUNT} 项 =====")
    return 1 if FAILURE_COUNT else 0


if __name__ == "__main__":
    sys.exit(main())
