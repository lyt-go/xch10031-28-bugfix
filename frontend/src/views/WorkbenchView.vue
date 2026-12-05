<template>
  <section class="page" :data-module="meta.key">
    <header class="page-head">
      <div>
        <h2>{{ meta.name }}</h2>
        <p class="page-desc">{{ meta.desc }}</p>
      </div>
      <div class="page-actions">
        <button
          v-if="meta.diagnosePath"
          class="btn"
          data-testid="open-diagnose"
          type="button"
          @click="openDiagnose"
        >
          共用入口根因查核
        </button>
        <button class="btn primary" data-testid="open-create" type="button" @click="openCreate">
          登记{{ meta.entity }}
        </button>
        <button class="btn" data-testid="export" type="button" @click="exportRows">
          导出{{ meta.name }}清单
        </button>
      </div>
    </header>

    <div class="stat-row">
      <article v-for="item in stats" :key="item.label" class="stat-card">
        <span class="stat-label">{{ item.label }}</span>
        <strong class="stat-value">{{ item.value }}</strong>
      </article>
    </div>

    <p class="status-legend">
      <span v-for="item in statusSummary" :key="item.status" class="legend-item">
        {{ item.status }}：{{ item.count }}
      </span>
    </p>

    <div v-if="noticeMessage" class="notice-banner" role="status" data-testid="action-notice">
      <span>{{ noticeMessage }}</span>
      <button class="link notice-close" type="button" aria-label="关闭提示" @click="noticeMessage = ''">×</button>
    </div>
    <p v-if="errorMessage" class="error-banner" role="alert" data-testid="action-error">{{ errorMessage }}</p>

    <form class="filter-bar" @submit.prevent="reload">
      <label v-for="field in filterFields" :key="field" class="filter-item">
        <span>{{ field }}</span>
        <input v-model="filters[field]" :data-testid="`filter-${field}`" :placeholder="`按${field}检索`" />
      </label>
      <button class="btn" data-testid="query" type="submit">查询</button>
      <button class="btn ghost" data-testid="reset" type="button" @click="resetFilters">重置条件</button>
    </form>

    <div class="table-scroll"><table class="data-table">
      <thead>
        <tr>
          <th v-for="column in meta.fields" :key="column">{{ column }}</th>
          <th>当前状态</th>
          <th>可执行动作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in rows" :key="String(row.id)" :data-testid="`row-${row.id}`" :data-status="String(row.status)">
          <td v-for="column in meta.fields" :key="column">{{ row[column] ?? '—' }}</td>
          <td>{{ row.status }}</td>
          <td class="row-actions">
            <button
              v-for="action in meta.actions"
              :key="action"
              class="link"
              type="button"
              :data-testid="`action-${row.id}-${action}`"
              @click="runAction(action, row)"
            >
              {{ action }}
            </button>
            <button
              v-if="meta.tracePath"
              class="link trace-link"
              type="button"
              :data-testid="`trace-${row.id}`"
              @click="openTrace(row)"
            >
              查核链路/回执
            </button>
          </td>
        </tr>
        <tr v-if="!rows.length">
          <td :colspan="meta.fields.length + 2" class="empty-state">
            暂无{{ meta.name }}数据，可先登记{{ meta.entity }}
          </td>
        </tr>
      </tbody>
    </table></div>

    <div v-if="showCreate" class="modal-backdrop" data-testid="create-modal">
      <form class="modal" @submit.prevent="submitCreate">
        <h3>登记{{ meta.entity }}</h3>
        <label v-for="field in meta.fields" :key="field" class="create-field">
          <span>{{ field }}</span>
          <input v-model="createValues[field]" :data-testid="`create-${field}`" :required="meta.fields.slice(0, 3).includes(field)" />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="showCreate = false">取消</button>
          <button class="btn primary" data-testid="submit-create" type="submit" :disabled="creating">
            {{ creating ? '提交中…' : '确认登记' }}
          </button>
        </div>
      </form>
    </div>

    <!-- 调度指令查核面板：火情终态、结论凭条、出发请求、位置、回执与续办责任 -->
    <div v-if="traceVisible" class="modal-backdrop" data-testid="trace-modal" @click.self="closeTrace">
      <div class="modal trace-modal" role="dialog" aria-label="调度指令查核">
        <div class="trace-head">
          <h3>调度指令查核 · #{{ traceRowId }}</h3>
          <button class="btn ghost" type="button" data-testid="trace-close" @click="closeTrace">关闭</button>
        </div>

        <p v-if="traceLoading" class="trace-muted">正在加载查核视图…</p>
        <p v-else-if="traceError" class="error-banner" role="alert">{{ traceError }}</p>

        <template v-else-if="traceData">
          <section class="trace-section">
            <h4>火情核实终态与当前结论凭条</h4>
            <dl class="kv-grid">
              <dt>火点</dt>
              <dd>{{ traceData.resolved_fire?.current_voucher?.point ?? '—' }}</dd>
              <dt>火情档案</dt>
              <dd>{{ traceData.resolved_fire?.current_voucher?.fire_code ?? '—' }}（匹配方式：{{ traceData.resolved_fire?.matched_by ?? '—' }}）</dd>
              <dt>当前结论</dt>
              <dd>
                <span class="conclusion-tag" :data-conclusion="traceData.resolved_fire?.current_voucher?.status">
                  {{ traceData.resolved_fire?.current_voucher?.status ?? '—' }}
                </span>
                <span class="trace-muted">凭条 {{ traceData.resolved_fire?.current_voucher?.voucher_code ?? '—' }} / 序号 {{ traceData.resolved_fire?.current_voucher?.seq ?? 0 }}</span>
              </dd>
              <dt>调度资格</dt>
              <dd :class="traceData.invariants?.new_dispatch_allowed ? 'ok-text' : 'bad-text'">
                {{ traceData.invariants?.new_dispatch_allowed ? '当前「已确认」凭条有效，允许下达' : '当前结论不可用于新指令派出' }}
              </dd>
              <dt>结论依据</dt>
              <dd>{{ traceData.resolved_fire?.current_voucher?.reason ?? '—' }}</dd>
            </dl>
          </section>

          <section class="trace-section">
            <h4>原指令与签发依据</h4>
            <dl class="kv-grid">
              <dt>指令状态</dt>
              <dd><strong>{{ traceData.order?.status ?? '—' }}</strong>（{{ traceData.order?.order_code ?? `DD-${String(traceRowId).padStart(3, '0')}` }}）</dd>
              <dt>签发依据</dt>
              <dd>{{ traceData.basis_state ?? '无签发依据快照' }}</dd>
              <dt>实际出动</dt>
              <dd>{{ departedText }}</dd>
              <dt>出发请求</dt>
              <dd>{{ requestText }}</dd>
              <dt>留查标记</dt>
              <dd v-if="traceData.qualification_hold" class="bad-text">
                {{ traceData.qualification_hold.reason }}
                <div class="trace-muted">处置：{{ traceData.qualification_hold.disposition }}</div>
              </dd>
              <dd v-else>无</dd>
            </dl>
          </section>

          <section class="trace-section">
            <h4>续办责任（班长核对）</h4>
            <p class="followup-track">轨道：{{ traceData.followup?.track ?? '—' }}</p>
            <p class="followup-duty">{{ traceData.followup?.duty ?? '—' }}</p>
            <ul class="playbook">
              <li v-for="(duty, track) in traceData.followup_playbook ?? {}" :key="String(track)">
                <strong>{{ track }}</strong>：{{ duty }}
              </li>
            </ul>
          </section>

          <section class="trace-section">
            <h4>原单回执台账（{{ traceData.receipts?.length ?? 0 }}）</h4>
            <ul v-if="traceData.receipts?.length" class="receipt-list">
              <li v-for="receipt in traceData.receipts" :key="String(receipt.code ?? receipt.at)">
                <span class="receipt-kind" :data-kind="receipt.kind">{{ receipt.kind }}</span>
                <span class="receipt-code">{{ receipt.code }}</span>
                <span class="receipt-title">{{ receipt.title }}</span>
                <span class="trace-muted">{{ receipt.at }} · {{ receipt.actor }}（{{ receipt.seat }}）</span>
                <p class="receipt-detail">{{ receipt.detail }}</p>
              </li>
            </ul>
            <p v-else class="trace-muted">暂无回执。</p>
          </section>

          <section class="trace-section">
            <h4>真实位置上报（{{ traceData.location_reports?.length ?? 0 }}）</h4>
            <ul v-if="traceData.location_reports?.length" class="report-list">
              <li v-for="report in traceData.location_reports" :key="String(report.id ?? report.at)">
                <strong>{{ report.上报人 }}</strong> · {{ report.at }} ·
                {{ report.位置 || report.坐标 || '—' }} · 已实际出动：{{ report.departed === null || report.departed === undefined ? '未声明' : String(report.departed) }}
              </li>
            </ul>
            <p v-else class="trace-muted">暂无位置上报。</p>

            <form class="location-form" data-testid="location-form" @submit.prevent="submitLocation">
              <label>
                <span>真实位置/坐标（班长署名）</span>
                <input v-model="locForm.位置" data-testid="trace-location" placeholder="如：松岭东坡东侧 E117.06,N40.12" />
              </label>
              <label>
                <span>是否已实际出动</span>
                <select v-model="locForm.departed" data-testid="trace-departed">
                  <option value="true">已实际出动（继续报位置）</option>
                  <option value="false">未实际出发（等停派）</option>
                  <option value="unknown">事实不明（待复核）</option>
                </select>
              </label>
              <label>
                <span>上报人</span>
                <input v-model="locForm.上报人" data-testid="trace-reporter" />
              </label>
              <button class="btn primary" type="submit" data-testid="trace-submit-location" :disabled="traceBusy">
                {{ traceBusy ? '提交中…' : '上报出动实况' }}
              </button>
            </form>
          </section>

          <section class="trace-section">
            <h4>指挥席办理（对原指令的明确责任操作）</h4>
            <div class="trace-actions">
              <button class="btn" type="button" data-testid="trace-suspend" :disabled="traceBusy" @click="runTraceAction('挂起出发请求')">挂起出发请求</button>
              <button class="btn" type="button" data-testid="trace-accept" :disabled="traceBusy" @click="runTraceAction('受理出发')">受理出发</button>
              <button class="btn" type="button" data-testid="trace-review" :disabled="traceBusy" @click="runTraceAction('登记待复核')">登记待复核回执</button>
              <button class="btn danger" type="button" data-testid="trace-stop" :disabled="traceBusy" @click="runTraceAction('办理停派')">办理停派回执</button>
            </div>
            <p v-if="traceError" class="error-banner" role="alert">{{ traceError }}</p>
          </section>

          <section class="trace-section">
            <h4>同火点凭条追查（异常旧回执不得充当新确认）</h4>
            <table class="mini-table">
              <thead>
                <tr><th>指令</th><th>状态</th><th>分类</th><th>依据凭条</th><th>说明</th></tr>
              </thead>
              <tbody>
                <tr v-for="voucher in traceData.same_point_vouchers ?? []" :key="String(voucher.order_id)">
                  <td>{{ voucher.order_code }} #{{ voucher.order_id }}</td>
                  <td>{{ voucher.status }}</td>
                  <td><span class="voucher-class" :data-class="voucher.classification">{{ voucher.classification }}</span></td>
                  <td>{{ voucher.basis_voucher_code ?? '—' }}</td>
                  <td>{{ voucher.note }}</td>
                </tr>
              </tbody>
            </table>
            <p class="trace-muted">{{ traceData.invariants?.valid_confirmation_source }}</p>
          </section>
        </template>
      </div>
    </div>

    <!-- 共用动作入口根因查核（松岭东坡确认/排除混写） -->
    <div v-if="diagnoseVisible" class="modal-backdrop" data-testid="diagnose-modal" @click.self="closeDiagnose">
      <div class="modal trace-modal" role="dialog" aria-label="共用入口根因查核">
        <div class="trace-head">
          <h3>共用入口根因查核 · 确认/排除混写</h3>
          <button class="btn ghost" type="button" data-testid="diagnose-close" @click="closeDiagnose">关闭</button>
        </div>
        <p v-if="diagnoseLoading" class="trace-muted">正在读取根因与实时链路…</p>
        <p v-else-if="diagnoseError" class="error-banner" role="alert">{{ diagnoseError }}</p>
        <template v-else-if="diagnoseData">
          <section class="trace-section">
            <h4>事故现象</h4>
            <p class="followup-duty">{{ diagnoseData.incident }}</p>
            <h4>共用入口链路</h4>
            <ul class="playbook">
              <li v-for="(value, key) in diagnoseData.shared_entry" :key="String(key)">
                <strong>{{ entryLabel(String(key)) }}</strong>：{{ value }}
              </li>
            </ul>
            <h4>根因</h4>
            <p class="followup-duty bad-text">{{ diagnoseData.root_cause }}</p>
          </section>
          <section class="trace-section">
            <h4>动作映射对照</h4>
            <div class="rules-compare">
              <div>
                <p class="trace-muted">修复前（混写）</p>
                <pre class="rules-pre defective">{{ formatRules(diagnoseData.defective_rules_before_fix) }}</pre>
              </div>
              <div>
                <p class="trace-muted">修复后（当前生效）</p>
                <pre class="rules-pre corrected">{{ formatRules(diagnoseData.corrected_rules_now) }}</pre>
              </div>
            </div>
            <ul class="playbook">
              <li v-for="(point, index) in diagnoseData.fix_points" :key="index">{{ point }}</li>
            </ul>
          </section>
          <section class="trace-section">
            <h4>实时链路状态</h4>
            <p>FR-001 松岭东坡当前状态：
              <span class="conclusion-tag" :data-conclusion="diagnoseLiveFireStatus">
                {{ diagnoseLiveFireStatus ?? '—' }}
              </span>
              凭条 {{ diagnoseData.live?.fire_report_1?.conclusion_code ?? '—' }}
            </p>
            <p>DO-001 调度指令状态：{{ diagnoseData.live?.dispatch_order_1?.status ?? '—' }}；
              回执：{{ (diagnoseData.live?.dispatch_order_1?.receipt_kinds ?? []).join('、') || '无' }}
            </p>
            <p :class="diagnoseData.live?.dispatch_issue_check_on_do1?.would_allow_issue ? 'ok-text' : 'bad-text'">
              DO-001 下达资格实时校验：{{ diagnoseData.live?.dispatch_issue_check_on_do1?.error ?? '通过（当前已确认凭条有效）' }}
            </p>
          </section>
        </template>
      </div>
    </div>

    <footer class="page-foot">
      <span>共 {{ total }} 条{{ meta.name }}记录</span>
      <span v-if="errorMessage" class="error-text">{{ errorMessage }}</span>
    </footer>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import {
  createEntry,
  downloadEntries,
  fetchTrace,
  listEntries,
  moduleMeta,
  postWorkflow,
  runAction as applyAction,
} from '@/api/backend-service'
import type { ActionResult, EntryRow } from '@/data/types'

const props = defineProps<{ moduleKey: string }>()
const meta = moduleMeta(props.moduleKey)
const rows = ref<EntryRow[]>([])
const total = ref(0)
const errorMessage = ref('')
const noticeMessage = ref('')
const filters = ref<Record<string, string>>({})
const filterFields = meta.fields.slice(0, 3)
const showCreate = ref(false)
const creating = ref(false)
const createValues = ref<Record<string, string>>({})
const stats = computed(() => [
  { label: meta.metrics[0], value: total.value },
  { label: meta.metrics[1], value: rows.value.filter((row) => row.status === meta.statuses[1]).length },
  {
    label: meta.metrics[2],
    value: rows.value.filter((row) => row.status === (meta.statuses.includes('已确认') ? '已确认' : meta.statuses[meta.statuses.length - 1])).length,
  },
])
const statusSummary = computed(() =>
  meta.statuses.map((status) => ({
    status,
    count: rows.value.filter((row) => String(row.status) === status).length,
  })),
)

function resetFilters() {
  filters.value = {}
  void reload()
}

async function exportRows() {
  errorMessage.value = ''
  try {
    await downloadEntries(meta.key, filters.value)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '导出失败'
  }
}

function openCreate() {
  createValues.value = Object.fromEntries(meta.fields.map((field) => [field, '']))
  errorMessage.value = ''
  showCreate.value = true
}

async function submitCreate() {
  creating.value = true
  errorMessage.value = ''
  try {
    const result = await createEntry(meta.key, createValues.value)
    if (!result.ok) throw new Error(result.message)
    showCreate.value = false
    noticeMessage.value = `登记成功：${result.message}`
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '登记失败'
  } finally {
    creating.value = false
  }
}

async function runAction(action: string, row: EntryRow) {
  errorMessage.value = ''
  try {
    const result: ActionResult = await applyAction(meta.key, Number(row.id), action)
    if (!result.ok) {
      errorMessage.value = result.message
      return
    }
    noticeMessage.value = result.message || `动作「${action}」已完成`
    await reload()
    if (traceVisible.value && traceRowId.value === Number(row.id)) {
      await loadTrace()
    }
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '操作失败'
  }
}

let requestNumber = 0
async function reload() {
  const current = ++requestNumber
  errorMessage.value = ''
  try {
    const payload = await listEntries(meta.key, filters.value)
    if (current !== requestNumber) return
    rows.value = payload.items
    total.value = payload.total
  } catch (error) {
    if (current === requestNumber) errorMessage.value = error instanceof Error ? error.message : '业务列表读取失败'
  }
}

// ---- 调度指令查核面板 -----------------------------------------------------
type Receipt = {
  code?: string
  kind?: string
  title?: string
  detail?: string
  at?: string
  actor?: string
  seat?: string
}
type LocationReport = {
  id?: string
  at?: string
  上报人?: string
  位置?: string
  坐标?: string
  departed?: boolean | null
}
type TraceData = {
  order?: EntryRow & { order_code?: string; receipts?: Receipt[]; location_reports?: LocationReport[] }
  resolved_fire?: {
    matched_by?: string
    current_voucher?: {
      fire_code?: string
      point?: string
      status?: string
      voucher_code?: string
      seq?: number
      reason?: string
    }
  } | null
  basis_state?: string
  actual_departed?: boolean | null
  departure_request?: { state?: string; id?: string; actor?: string; channel?: string } | null
  receipts?: Receipt[]
  location_reports?: LocationReport[]
  followup?: { track?: string; duty?: string } | null
  followup_playbook?: Record<string, string>
  qualification_hold?: { reason?: string; disposition?: string } | null
  same_point_vouchers?: Array<{
    order_id?: number
    order_code?: string
    status?: string
    classification?: string
    basis_voucher_code?: string | null
    note?: string
  }>
  invariants?: { new_dispatch_allowed?: boolean; valid_confirmation_source?: string }
}

const traceVisible = ref(false)
const traceLoading = ref(false)
const traceBusy = ref(false)
const traceError = ref('')
const traceData = ref<TraceData | null>(null)
const traceRowId = ref(0)
const locForm = ref({ 位置: '', departed: 'true', 上报人: '' })

const departedText = computed(() => {
  const value = traceData.value?.actual_departed
  if (value === true) return '已实际出动（有位置/状态证据）'
  if (value === false) return '班长明确报未实际出发'
  return '事实不明（待复核）'
})
const requestText = computed(() => {
  const request = traceData.value?.departure_request
  if (!request) return '无出发请求'
  return `${request.id ?? ''} 状态「${request.state ?? '—'}」（${request.actor ?? '—'} / ${request.channel ?? '—'}）`
})

async function openTrace(row: EntryRow) {
  traceRowId.value = Number(row.id)
  traceVisible.value = true
  traceData.value = null
  traceError.value = ''
  locForm.value = { 位置: '', departed: 'true', 上报人: String(row['指挥长'] ?? '') }
  await loadTrace()
}

async function loadTrace() {
  if (!meta.tracePath) return
  traceLoading.value = true
  traceError.value = ''
  try {
    const path = meta.tracePath.replace('{id}', String(traceRowId.value))
    traceData.value = (await fetchTrace(path)) as TraceData
    const commander = traceData.value.order?.['指挥长']
    if (commander && !locForm.value.上报人) locForm.value.上报人 = String(commander)
  } catch (error) {
    traceError.value = error instanceof Error ? error.message : '查核视图读取失败'
  } finally {
    traceLoading.value = false
  }
}

function closeTrace() {
  traceVisible.value = false
  traceData.value = null
  traceError.value = ''
}

async function submitLocation() {
  traceBusy.value = true
  traceError.value = ''
  try {
    const body: Record<string, unknown> = {
      位置: locForm.value.位置,
      上报人: locForm.value.上报人 || undefined,
    }
    if (locForm.value.departed !== 'unknown') {
      body['已实际出动'] = locForm.value.departed === 'true'
    }
    const result = await postWorkflow(`/api/dispatch_order/${traceRowId.value}/location-reports`, body)
    if (!result.ok) {
      traceError.value = result.message
      errorMessage.value = result.message
      return
    }
    noticeMessage.value = result.message
    locForm.value.位置 = ''
    await loadTrace()
    await reload()
  } catch (error) {
    traceError.value = error instanceof Error ? error.message : '位置上报失败'
  } finally {
    traceBusy.value = false
  }
}

async function runTraceAction(action: string) {
  traceBusy.value = true
  traceError.value = ''
  try {
    const result: ActionResult = await applyAction(meta.key, traceRowId.value, action)
    if (!result.ok) {
      traceError.value = result.message
      errorMessage.value = result.message
      return
    }
    noticeMessage.value = result.message
    await loadTrace()
    await reload()
  } catch (error) {
    traceError.value = error instanceof Error ? error.message : '操作失败'
  } finally {
    traceBusy.value = false
  }
}

// ---- 共用入口根因查核面板 -------------------------------------------------
type DiagnoseData = {
  incident?: string
  shared_entry?: Record<string, string>
  root_cause?: string
  defective_rules_before_fix?: Record<string, string>
  corrected_rules_now?: Record<string, string>
  fix_points?: string[]
  live?: {
    fire_report_1?: { status?: string; conclusion_code?: string | null }
    dispatch_order_1?: { status?: string; receipt_kinds?: string[] }
    dispatch_issue_check_on_do1?: { would_allow_issue?: boolean; error?: string | null }
  }
}

const ENTRY_LABELS: Record<string, string> = {
  frontend_button: '前端按钮',
  frontend_api: '前端请求',
  backend_route: '后端路由',
  shared_skeleton: '共用骨架',
  success_judgement: '成功判定',
  frontend_mirror: '前端镜像配置',
}

const diagnoseVisible = ref(false)
const diagnoseLoading = ref(false)
const diagnoseError = ref('')
const diagnoseData = ref<DiagnoseData | null>(null)

const diagnoseLiveFireStatus = computed(() => diagnoseData.value?.live?.fire_report_1?.status ?? '')

function entryLabel(key: string): string {
  return ENTRY_LABELS[key] ?? key
}

function formatRules(rules: Record<string, string> | undefined): string {
  if (!rules) return '—'
  return Object.entries(rules).map(([action, target]) => `${action} → ${target}`).join('\n')
}

async function openDiagnose() {
  if (!meta.diagnosePath) return
  diagnoseVisible.value = true
  diagnoseLoading.value = true
  diagnoseError.value = ''
  diagnoseData.value = null
  try {
    diagnoseData.value = (await fetchTrace(meta.diagnosePath)) as DiagnoseData
  } catch (error) {
    diagnoseError.value = error instanceof Error ? error.message : '根因查核读取失败'
  } finally {
    diagnoseLoading.value = false
  }
}

function closeDiagnose() {
  diagnoseVisible.value = false
  diagnoseData.value = null
  diagnoseError.value = ''
}

onMounted(reload)
</script>

<style scoped>
.notice-banner {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  background: #e9f7ef;
  border: 1px solid #9ed8b4;
  color: #14532d;
  border-radius: 8px;
  padding: 10px 12px;
  font-size: 13px;
  line-height: 1.6;
  margin-bottom: 10px;
  white-space: pre-wrap;
}
.notice-close {
  margin-left: auto;
  font-size: 18px;
  line-height: 1;
  color: #14532d;
}
.error-banner {
  background: #fef3f2;
  border: 1px solid #fecdca;
  color: #b42318;
  border-radius: 8px;
  padding: 10px 12px;
  font-size: 13px;
  line-height: 1.6;
  margin: 8px 0;
}
.trace-link {
  font-weight: 600;
}
.trace-modal {
  width: min(920px, 100%);
}
.trace-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 12px;
}
.trace-head h3 {
  margin: 0;
  font-size: 18px;
}
.trace-section {
  border-top: 1px solid var(--border);
  padding: 14px 0;
}
.trace-section h4 {
  margin: 0 0 10px;
  font-size: 14px;
  color: #192e27;
}
.trace-muted {
  color: var(--muted);
  font-size: 12px;
}
.kv-grid {
  display: grid;
  grid-template-columns: 110px 1fr;
  gap: 6px 12px;
  margin: 0;
  font-size: 13px;
}
.kv-grid dt {
  color: var(--muted);
}
.kv-grid dd {
  margin: 0;
  line-height: 1.6;
}
.ok-text { color: #15803d; font-weight: 600; }
.bad-text { color: #b42318; font-weight: 600; }
.conclusion-tag {
  display: inline-block;
  padding: 1px 8px;
  border-radius: 999px;
  font-size: 12px;
  font-weight: 700;
  margin-right: 8px;
  background: #e6ede7;
  color: #344e40;
}
.conclusion-tag[data-conclusion='已确认'] { background: #dcfce7; color: #166534; }
.conclusion-tag[data-conclusion='已排除'] { background: #fee2e2; color: #991b1b; }
.conclusion-tag[data-conclusion='误报'] { background: #ffedd5; color: #9a3412; }
.followup-track {
  font-weight: 700;
  margin: 0 0 4px;
}
.followup-duty {
  margin: 0 0 8px;
  line-height: 1.7;
  font-size: 13px;
}
.playbook {
  margin: 0;
  padding-left: 18px;
  font-size: 12px;
  color: var(--muted);
  line-height: 1.8;
}
.receipt-list,
.report-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.receipt-list li {
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 8px 10px;
  background: #fafdfb;
  font-size: 12px;
  line-height: 1.6;
}
.receipt-kind {
  display: inline-block;
  border-radius: 4px;
  padding: 0 6px;
  font-weight: 700;
  margin-right: 8px;
  background: #e6ede7;
  color: #344e40;
}
.receipt-kind[data-kind='停派回执'] { background: #fee2e2; color: #991b1b; }
.receipt-kind[data-kind='待复核回执'] { background: #fef3c7; color: #92400e; }
.receipt-kind[data-kind='签发回执'] { background: #dbeafe; color: #1e40af; }
.receipt-code {
  font-family: 'IBM Plex Mono', monospace;
  margin-right: 8px;
}
.receipt-title { font-weight: 600; }
.receipt-detail { margin: 4px 0 0; color: #374151; }
.report-list li {
  border-left: 3px solid #708c70;
  padding: 4px 10px;
  font-size: 12px;
  line-height: 1.7;
  background: #fafdfb;
}
.location-form {
  display: grid;
  grid-template-columns: 2fr 1fr 1fr auto;
  gap: 10px;
  align-items: end;
  margin-top: 12px;
}
.location-form label span {
  display: block;
  font-size: 12px;
  color: var(--muted);
  margin-bottom: 4px;
}
.location-form input,
.location-form select {
  width: 100%;
  border: 1px solid #9eafa4;
  border-radius: 6px;
  padding: 8px;
  font: inherit;
}
.trace-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.btn.danger {
  border-color: #fecdca;
  color: #b42318;
  background: #fff;
}
.mini-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 12px;
}
.mini-table th,
.mini-table td {
  border-bottom: 1px solid var(--border);
  padding: 6px 8px;
  text-align: left;
  vertical-align: top;
}
.voucher-class {
  padding: 1px 6px;
  border-radius: 4px;
  background: #e6ede7;
}
.voucher-class[data-class='异常旧回执'] {
  background: #fee2e2;
  color: #991b1b;
  font-weight: 700;
}
.voucher-class[data-class='有效出动凭条'] {
  background: #dcfce7;
  color: #166534;
}
.rules-compare {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 12px;
  margin-bottom: 10px;
}
.rules-pre {
  margin: 4px 0 0;
  padding: 10px;
  border-radius: 8px;
  font-size: 12px;
  line-height: 1.8;
  white-space: pre-wrap;
  word-break: break-all;
}
.rules-pre.defective {
  background: #fef3f2;
  border: 1px solid #fecdca;
  color: #991b1b;
}
.rules-pre.corrected {
  background: #ecfdf3;
  border: 1px solid #abefc6;
  color: #14532d;
}
@media (max-width: 720px) {
  .location-form {
    grid-template-columns: 1fr;
  }
  .kv-grid {
    grid-template-columns: 90px 1fr;
  }
  .rules-compare {
    grid-template-columns: 1fr;
  }
}
</style>
