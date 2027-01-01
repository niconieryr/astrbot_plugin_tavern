import { computed, reactive, shallowReactive, shallowRef, ref, watch, nextTick } from 'vue'
import { animate } from 'motion-v'
import { bridge } from './common'
import { parseGuide, catalogue, withLayout, guideDiff, place } from './guide'
export const snapshot = shallowRef(null)
// Replace list fields as a whole. AstrBot's postMessage bridge cannot clone Vue proxies.
export const draft = shallowReactive({})
export const ui = reactive({
  page: 'trace',
  traceTarget: null,
  module: 'message_habits',
  data: 'entries',
  policy: 'backend',
  busy: false,
  error: '',
  toast: '',
  confirm: null,
  review: false,
  look: 'auto',
  peek: false,
  oldPage: '',
  previewTab: 'summary',
})
export const pages = [
  ['trace', '上下文透视', '透视', 'orbit'],
  ['guide', '猫神引导', '引导', 'pen'],
  ['data', '资料注入', '资料', 'layers'],
  ['policy', '运行策略', '策略', 'tune'],
  ['proactive', '主动消息', '主动', 'timer'],
  ['lab', '组装预览', '预览', 'play'],
]
export const fields = {
  dialogue_chats: '传话筒 · 私聊名单',
  active_chats: '主动消息 · 私聊名单',
  active_min: '最短随机间隔（分钟）',
  active_max: '最长随机间隔（分钟）',
  active_quiet: '免打扰时段',
  active_limit: '连续未回复上限',
  active_boot: '无来信时自动计时',
  active_wait: '自动计时前等待（分钟）',
  active_prompt: '主动消息提示词',
  mode: '全局酒馆开关',
  prompt_backend: '提示词组装',
  st_port: '本机酒馆端口',
  st_character: '酒馆角色卡',
  st_extensions: '跟随酒馆启用的扩展',
  st_keep_chats: 'SillyTavern 常驻会话',
  routes: '指定会话',
  world: '常驻背景',
  group_backgrounds: '群聊背景',
  member_profiles: '群友资料',
  group_states: '动态状态',
  entries: '话题条目',
  scan: '关键词回看轮数',
  history_clean: '历史清洗',
  history_budget: '近期对话预算',
  tool_budget: '历史工具预算',
  memory_budget: '自动记忆预算',
  attribute_memory: '核对记忆归属',
  archive: '历史归档',
  structured: '结构化回复',
  intermediate_reply: '工具前接话',
  say_interval_ms: '最短间隔',
  force_reply: '工具选择',
  summaries: '小总结',
  chapters: '阶段总结',
  replay: '复用历史快照',
  ledger: '持久化账本',
  split_memory: '分离临时记忆',
  delta: '增量同步',
  director: '当轮指令',
  inspect_body: '记录详情',
  url_context_proxy_port: 'Google 跳转解析代理端口',
  extra: '末尾提醒',
  b_edits: '模块修改',
}
const key = 'tavern-ui:'
export function preference(name, fallback) {
  try {
    return localStorage.getItem(key + name) ?? fallback
  } catch {
    return fallback
  }
}
export function remember(name, value) {
  try {
    localStorage.setItem(key + name, String(value))
  } catch {}
}
ui.look = preference('look', 'auto')
watch(
  () => ui.look,
  (x) => {
    document.body.dataset.look = x
    remember('look', x)
  },
  { immediate: true },
)
const reduced = matchMedia('(prefers-reduced-motion: reduce)')
export function enter(node) {
  if (!node || reduced.matches) return
  animate(node, { opacity: [0.4, 1] }, { duration: 0.21, ease: [0.2, 0.68, 0.2, 1] })
}
export function go(page, id) {
  if (page === 'trace') ui.traceTarget = id || null
  if (ui.page !== page) {
    ui.oldPage = ui.page
    ui.page = page
    ui.peek = false
  }
  if (page === 'guide' && id) ui.module = id
  if (page === 'policy' && id) ui.policy = id
  if (page === 'data' && id) ui.data = id
  nextTick(() => enter(document.querySelector('[data-view="' + page + '"]')))
}
let dismiss
export function notify(t) {
  ui.toast = t
  clearTimeout(dismiss)
  dismiss = setTimeout(() => (ui.toast = ''), 3200)
}
export function ask(text, action) {
  ui.confirm = { text, action }
}
const builtins = computed(() => snapshot.value?.modules || [])
const savedGuide = computed(() => parseGuide(snapshot.value?.values.b_edits, builtins.value))
export const edits = computed(() => parseGuide(draft.b_edits, builtins.value))
export const mods = computed(() => catalogue(builtins.value, edits.value))
export const source = (m, k = 'text') => edits.value?.[m.id]?.[k] ?? m[k]
export function patch(m, k, v) {
  const obj = { ...edits.value },
    record = { ...obj[m.id], [k]: v }
  if (k === 'enabled' ? v === true : !m.custom && v === m[k]) delete record[k]
  if (Object.keys(record).length) obj[m.id] = record
  else delete obj[m.id]
  applyEdits(obj)
}
function diffGuide(obj) {
  return guideDiff(builtins.value, snapshot.value.slots, savedGuide.value, obj, applyEdits)
}
function applyEdits(obj) {
  draft.b_edits = diffGuide(obj).length ? JSON.stringify(obj) : snapshot.value.values.b_edits
}
export function addEntry(after) {
  const id = 'custom_' + crypto.getRandomValues(new Uint32Array(2)).join('_')
  let title = '新词条'
  for (let n = 2; mods.value.some((m) => m.title === title); n++) title = '新词条 ' + n
  const obj = { ...edits.value, [id]: { title, text: '' } }
  const i = mods.value.indexOf(after) + 1
  const list = place(mods.value, { id }, after.slot, mods.value[i]?.id)
  applyEdits(withLayout(builtins.value, obj, list))
  return id
}
export function moveEntry(m, slot, before) {
  const list = place(mods.value, m, slot, before)
  applyEdits(withLayout(builtins.value, edits.value, list))
}
export function removeEntry(m) {
  if (!m.custom) return
  const obj = { ...edits.value }
  delete obj[m.id]
  const list = mods.value.filter((v) => v.id !== m.id)
  applyEdits(withLayout(builtins.value, obj, list))
}
export function changed(key) {
  const saved = snapshot.value.values[key]
  if (Array.isArray(saved)) {
    const current = draft[key]
    return current.length !== saved.length || current.some((v, i) => v !== saved[i])
  }
  return draft[key] !== saved
}
export const changes = computed(() => {
  if (!snapshot.value) return []
  const old = snapshot.value.values
  const list = []
  for (const k of Object.keys(old)) {
    if (!changed(k)) continue
    if (k === 'b_edits' && edits.value && savedGuide.value) {
      list.push(...diffGuide(edits.value))
    } else
      list.push({
        name: fields[k] || k,
        before: old[k],
        after: draft[k],
        undo: () => (draft[k] = old[k]),
      })
  }
  return list
})
export async function sync(save = false, confirmed = false) {
  if (ui.busy) return
  if (!save && !confirmed && changes.value.length)
    return ask('重新载入会丢弃全部未保存的改动。继续吗？', () => sync(false, true))
  ui.busy = true
  ui.error = ''
  try {
    if (!bridge) throw Error('请从 AstrBot 的扩展功能打开安安酒馆。')
    await bridge.ready()
    const data = save
      ? await bridge.apiPost('save', { values: { ...draft }, revision: snapshot.value.revision })
      : await bridge.apiGet('settings')
    if (!data?.values || !data.modules?.length || !data.revision)
      throw Error('配置不完整，请刷新后重试。')
    snapshot.value = data
    Object.assign(draft, data.values)
    if (!mods.value.some((m) => m.id === ui.module)) ui.module = mods.value[0].id
    ui.review = false
    if (save) notify('已保存，下次请求生效。')
  } catch (e) {
    ui.error = e.message || '配置请求失败'
    ui.review = false
  } finally {
    ui.busy = false
  }
}
const initial = () => ({
  history: [['周六想去观星。', '去山顶怎么样？']],
  latest: '要带望远镜吗？',
  group_id: '',
  sender_id: '',
  demo: false,
  memory: '',
  repeat: false,
  output:
    '<game>带条毯子就好，山顶有风。</game>\n<summary>小雨准备周六观星。</summary>\n<options>准备出发</options>\n<comment>周末计划</comment>',
})
export const test = reactive(initial())
export const scenarios = ref([])
export const run = shallowRef(null)
export const baseline = shallowRef(null)
export const running = ref(false)
export const runError = ref('')
let request = 0
watch(
  [test, draft, snapshot],
  () => {
    request++
    run.value = null
    baseline.value = null
    running.value = false
    runError.value = ''
  },
  { flush: 'sync' },
)
export function saveScenario() {
  const title = test.latest.trim().slice(0, 18) || '新场景'
  scenarios.value.push({ title, fields: JSON.parse(JSON.stringify(test)) })
  notify('场景已保留在当前页面，刷新后清除。')
}
export function resetTest() {
  Object.assign(test, initial())
}
export async function simulate(compare = false) {
  const id = ++request
  running.value = true
  runError.value = ''
  const { history, latest, ...rest } = test
  const data = { ...rest, messages: [...history.flat(), latest] }
  const post = (values) => bridge.apiPost('preview', { ...data, values: { ...values } })
  try {
    const [next, prev] = await Promise.all([post(draft), compare ? post(snapshot.value.values) : null])
    if (id !== request) return
    run.value = next
    baseline.value = prev
    if (compare) ui.previewTab = 'compare'
    else if (ui.previewTab === 'compare') ui.previewTab = 'summary'
  } catch (e) {
    if (id === request) {
      run.value = null
      baseline.value = null
      runError.value = e.message || '预览失败'
    }
  } finally {
    if (id === request) running.value = false
  }
}
export function lab(tab = 'summary') {
  go('lab')
  ui.previewTab = tab
  ui.peek = true
  simulate()
}
