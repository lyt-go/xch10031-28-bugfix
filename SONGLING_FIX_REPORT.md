# 松岭东坡「确认火情写成已排除」修复与验收报告

## 一、问题复现（修复前，原始代码 + 全新种子库）

对 `fire_report` id=1（松岭东坡 FR-001，种子状态 `新接报`）直接调用共用动作入口
`POST /api/fire_report/1/actions {"action":"确认火情"}`：

```text
BEFORE FR-001: 1 新接报 松岭东坡（E117.05, N40.11）
ACTION 确认火情 -> ok_entry: True
MESSAGE: 火情档案已确认火情
AFTER  FR-001 status: 已排除 | pending: True | abnormal: False
LIST: 1 已排除 松岭东坡（E117.05, N40.11）
ACTION 排除火情 on FR-002 -> status: 误报 | msg: 火情档案已排除火情
DO-001: 待调度 FR-001（松岭东坡火情） cross: {'fire_report': [1], ...}
DO 下达指令 -> 已调度 | 调度指令已下达指令      # 调度侧完全不校验火情结论
```

即题面现象：**点「确认火情」后列表变成「已排除」，接口仍返回成功**；「排除火情」
则被写成「误报」。

## 二、共用入口根因

所有模块的动作都走同一条共用链路：

```text
前端 WorkbenchView 行内按钮 → runAction → POST /api/{module}/{id}/actions
  → app/routers/resource.py::run_action
  → BaseModuleService.run_action / _run_action
  → 按各服务 ACTION_RULES[action] 无条件覆写 entry["status"]
  → 路由以 entry is not None 判定 ok=True
```

根因有三层：

1. **确认/排除目标状态混写**：`backend/app/services/fire_report.py` 旧配置
   `{"确认火情": "已排除", "排除火情": "误报"}`；前端镜像配置
   `frontend/src/data/modules.ts` 的 `actionTargets` 同样混写。
2. **共用骨架只做盲写**：`BaseModuleService._run_action` 不校验动作语义、不维护
   结论台账，映射错了也照常落库；路由只看是否返回记录，错误终态照样 `ok=true`。
3. **调度资格缺位**：`DispatchOrderService.下达指令` 原来直接把指令改成「已调度」，
   从不读取关联火点的核实结论，于是被混写出来的错误「已排除」/任何状态都能作为
   派单依据，形成调度资格错误。

调度工作台可用 `GET /api/diagnose/confirm-exclude-root-cause` 查看上述根因与
实时链路对照；前端「扑救调度」页头新增 **共用入口根因查核** 按钮展示同一内容。

## 三、修复内容

### 后端

| 文件 | 改动 |
| --- | --- |
| `app/services/fire_report.py` | 映射更正为 `确认火情→已确认`、`排除火情→已排除`，新增 `判定误报→误报`；每次结论递增 `conclusion_seq`、生成唯一当前凭条 `HC-FR-001-01/02…` 与 `conclusion_history`/`evidence_reviews`；成功回执明确写出「已确认」/「排除成功…已排除（实际排除结果）」；结论提交后事务外联动调度原单 |
| `app/services/fire_conclusion.py`（新增） | 统一资格领域层：按 `_cross_refs.fire_report`/`FR-xxx` 编号/火点地名解析唯一火点；`conclusion_voucher` 给出当前唯一有效结论（仅「已确认」可派单）；`issue_basis_check` 凭条失效即拒发；`followup_decision` 按是否实际出动分流停派/待复核；`build_trace` 追溯回执台账、续办责任与同火点凭条；`cascade_after_conclusion` 联动原单 |
| `app/services/dispatch_order.py` | `下达指令` 增加火情结论资格校验：通过则盖 `basis` 结论快照与签发回执；失败则**不改原单状态**、写 `qualification_hold`（凭条失效-留指挥席查因）并返回 `ok=false`。新增手机 `确认出发`→在途出发请求（待回执，可 `挂起出发请求`）；窗口内班长可 `上报出动实况`（位置/坐标/是否出动/署名）；`受理出发`、`办理停派`（停派回执+已撤回）、`登记待复核`（待复核回执+待复核）、到达/撤回留痕；`apply_fire_conclusion_change` 结论联动（幂等） |
| `app/routers/dispatch_workflow.py`（新增） | `GET /api/dispatch_order/{id}/trace` 查核视图；`POST .../location-reports`、`.../departure-requests`、`.../departure-requests/suspend`、`.../receipts` |
| `app/routers/diagnose.py`（新增） | `GET /api/diagnose/confirm-exclude-root-cause` 根因对照与实时校验 |
| `app/schemas.py` | `ActionPayload` 增加 `actor/seat/channel/context`；新增位置上报、出发请求、回执 payload；`ActionResult` 增加可选 `receipt/trace`（老调用兼容） |
| `app/services/base.py`、`app/routers/resource.py`、`app/routers/__init__.py` | 动作上下文贯通；注册新路由（通用资源路由仍在最后，契约不变） |
| `scripts/verify_songling_scenario.py`（新增） | 仅标准库的端到端验收脚本，含 `main/stop/unknown` 三个场景 |

### 前端

- `src/data/modules.ts`：同步更正火情 `actionTargets`；扑救调度状态增加「待复核」，
  动作增加 `挂起出发请求/上报出动实况/受理出发/办理停派/登记待复核`，配置
  `tracePath` 与 `diagnosePath`。
- `src/views/WorkbenchView.vue`：动作成功后展示后端明确回执（`data-testid="action-notice"`），
  失败展示拒绝原因；调度行新增 **查核链路/回执** 面板（终态结论、凭条有效性、
  出发请求、位置台账、回执、待发/已出动续办责任预案、同火点凭条追查、位置上报
  表单与指挥席办理按钮）；页头新增 **共用入口根因查核** 面板。
- `src/api/backend-service.ts`、`src/data/types.ts`：上下文参数与查核/工作流调用。
- `npm run typecheck`（vue-tsc）与 `npm run build` 均通过；dev server 转换与
  `/api` 代理实测正常。

## 四、按题面序列执行的验收结果

验收脚本对**全新种子库 + 真实 HTTP 服务**执行，共 84 项断言全部通过：

- `main`（36/36）：修复后对松岭东坡点确认 → 详情/列表为 **已确认**（凭条
  HC-FR-001-01）→ 指挥席对 DO-001 `下达指令` 签发**真实生效指令**（状态已调度、
  盖已确认凭条、签发回执 RC-DD-001-01）→ 班长孙救火手机 `确认出发` 生成在途
  请求 DR-DD-001-01（待回执，指令仍为已调度）→ `挂起出发请求`（挂起）→
  **窗口内班长署名办理「上报出动实况」**（真实坐标、已实际出动，DO-001 转出发
  途中）→ 另一值班员凭迟到排除证据 `排除火情` → FR-001 终态 **已排除**
  （凭条 HC-FR-001-02，历史 `[已确认, 已排除]`，回执文案区分排除而非误报），
  联动原单生成 **待复核回执 RC-DD-001-04**，已出动队伍第二次上报真实位置成功 →
  另一席位登记新单 DO-004 并 `下达指令` 被拒（`ok=false`，原因含「已排除」
  「原确认凭条 HC-FR-001-01 已被复核结论取代」「不得向该旧火点派出」），
  DO-004 保持待调度并带 `qualification_hold` 留查标记 → 班长 trace 核对：
  终态已排除、原单「已出动-续报位置」责任、待发/已出动/不明三套预案、新单拒因、
  同火点凭条分类；DO-02 被正确分类为**异常旧回执**，其 FR-002 仍为核实中，
  不构成另一次有效确认；`status=已确认` 列表仅 FR-003，`status=已排除` 含 FR-001。
- `stop`（28/28）：挂起窗口内班长明确报**未实际出发**（队伍在物资仓库）→
  排除后 DO-001 自动转 **已撤回** 并收到 **停派回执 RC-DD-001-04**，出发请求
  同步「已停派」；新单同样被拒。
- `unknown`（20/20）：挂起后未报实况 → 排除后 DO-001 转 **待复核** 并收到
  **待复核回执**；指挥席随后可在原单补办停派。
- 另以 `./run.sh`（Makefile 入口，默认 `runtime/workbench.sqlite3`）全新启动，
  健康检查、种子 FR-001=新接报、DO-001=待调度、生效映射 `确认火情→已确认 /
  排除火情→已排除` 均通过。

关键不变量均有断言覆盖：同一火点当前只有一份有效结论；排除后不允许新指令派出；
已出动续报位置、未出发收停派回执、事实不明收待复核回执；拒发不改原单并留查；
异常旧回执不被当作确认。

## 五、复跑方式

```bash
cd /workspace/backend
./run.sh                      # 或 make backend；默认 127.0.0.1:8000

# 另开终端，对运行中的服务跑三个场景（脚本仅用标准库）：
.venv/bin/python scripts/verify_songling_scenario.py main    --base-url http://127.0.0.1:8000
.venv/bin/python scripts/verify_songling_scenario.py stop    --base-url http://127.0.0.1:8000
.venv/bin/python scripts/verify_songling_scenario.py unknown --base-url http://127.0.0.1:8000
```

需要互不污染的分支证据时，用 `WORKBENCH_DB=/tmp/xxx.sqlite3` 在 8011/8012/8013
分别起服务再跑对应场景（本次验收即如此执行）。前端：`cd frontend && npm run dev`
后访问 `http://127.0.0.1:5173/dispatch_order`，可用行内「查核链路/回执」与页头
「共用入口根因查核」完成人工核对。

## 六、交付时状态

- 所有验收服务器与前端 dev server 已停止；
- 验收产生的 `backend/runtime/workbench.sqlite3` 已删除，下次启动由种子数据重建
  （FR-001 回到 `新接报`、DO-001 回到 `待调度`）；
- 依赖未新增第三方包（后端仅用既有 FastAPI/Pydantic，验收脚本仅标准库）；
- 前端 `node_modules` 已就绪，`npm run typecheck`、`npm run build` 通过。
