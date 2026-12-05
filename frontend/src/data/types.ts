/** 工作台的记录、分页结果与操作回执。 */

export type EntryRow = {
  id: number
  status: string
  pending: boolean
  abnormal: boolean
  [field: string]: string | number | boolean
}

export type ModuleMeta = {
  key: string
  name: string
  entity: string
  desc: string
  fields: string[]
  statuses: string[]
  actions: string[]
  actionTargets: Record<string, string>
  hold?: { action: string; source: string; match_field: string; source_status: string; message: string } | null
  metrics: string[]
  /** 行内「查核」按钮对应的追溯接口模板，{id} 会替换为记录 id。 */
  tracePath?: string
  /** 页头「共用入口根因查核」按钮对应的诊断接口。 */
  diagnosePath?: string
}

export type ActionResult = {
  ok: boolean
  message: string
  entry?: EntryRow | null
  receipt?: Record<string, unknown> | null
  trace?: Record<string, unknown> | null
}

export type PageResult = {
  items: EntryRow[]
  total: number
  page: number
  size: number
}

export type OverviewResult = {
  cards: { label: string; value: number }[]
  modules: { name: string; created: number; pending: number; abnormal: number }[]
}
