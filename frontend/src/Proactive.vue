<script setup>
import { computed, ref, shallowRef, watch, onUnmounted } from 'vue'
import { draft, snapshot, ask, changed, notify, go } from './store'
import { bridge } from './common'
import { toolTitle } from './request-groups.mjs'
import Desk from './Desk.vue'
import SessionPicker from './SessionPicker.vue'

const sections = [
  ['chats', '私聊名单', 'users'],
  ['time', '时间与频率', 'timer'],
  ['prompt', '主动提示词', 'pen'],
]
const section = ref('chats')
const rows = ref([])
const contacts = shallowRef([])
const shown = ref(5)
const error = ref('')
const loading = ref(false)
const query = ref('')
const current = computed(() => sections.find(([key]) => key === section.value))
const sessions = shallowRef(new Map())
const tasks = computed(() => new Map(rows.value.map(row => [row.origin, row])))
function label(origin) {
  const item = sessions.value.get(origin)
  return item?.alias || item?.name || String(origin).split(':').at(-1)
}
function contactName(row) {
  if (row.origin && sessions.value.has(row.origin)) return label(row.origin)
  return row.name || label(row.origin || row.room)
}
const filtered = computed(() => rows.value.filter(({ origin }) => {
  const item = sessions.value.get(origin)
  return [origin, item?.alias, item?.name].some(v => v?.toLowerCase().includes(query.value.trim().toLowerCase()))
}))
const dirty = computed(() => Object.keys(draft).some(k =>
  (k.startsWith('active_') || k === 'routes' || k === 'mode') && changed(k)))
const when = new Intl.DateTimeFormat('zh-CN', {
  month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false,
})
const now = ref(Date.now())
function blocked(row) {
  if (dirty.value) return '请先保存或撤销更改'
  if (!row?.plan_id) return '等待载入已保存的私聊'
  if (row.kind === '生成中') return '生成中'
  if (row.paused) return '已暂停'
  if (row.limited) return '达到未回复上限'
  if (row.quiet) return '免打扰中'
  return ''
}
function manualStatus(row) {
  if (!row?.manual) return ''
  return '手动触发 · ' + when.format(row.manual.at * 1000) + ' · ' + row.manual.result
}
function triggerHint(row) {
  const reason = blocked(row)
  if (!row?.manual) return reason || '确认后会发送到 QQ 私聊'
  return [manualStatus(row), reason !== '生成中' && reason].filter(Boolean).join(' · ')
}
function countdown(due) {
  const seconds = Math.ceil(due - now.value / 1000)
  if (seconds <= 0) return '正在处理'
  if (seconds < 60) return seconds + ' 秒后'
  const minutes = Math.ceil(seconds / 60)
  if (minutes < 60) return minutes + ' 分钟后'
  const rest = minutes % 60
  return Math.floor(minutes / 60) + ' 小时' + (rest ? ' ' + rest + ' 分钟' : '') + '后'
}
let serial = 0
let timer
async function refresh({ origin, action, planId, silent = false } = {}) {
  if (action && dirty.value) return
  clearTimeout(timer)
  const id = ++serial
  // A background read must not toggle every button's disabled state.
  loading.value = !silent
  try {
    const data = action
      ? await bridge.apiPost('control', { origin, action, plan_id: planId, revision: snapshot.value.revision })
      : await bridge.apiGet('proactive')
    if (id !== serial) return
    if (!Array.isArray(data?.tasks)) throw Error('未能读取任务，请刷新后重试。')
    now.value = Date.now()
    rows.value = [...data.tasks]
    contacts.value = data.contacts || []
    if (rows.value.length <= 3) query.value = ''
    error.value = ''
    if (action) notify(action === 'send' ? '已提交一次主动消息请求。' : '已更新任务。')
  } catch (e) {
    if (id === serial) {
      error.value = e.message || '操作失败，请重新载入。'
      if (action) notify(error.value)
    }
  } finally {
    if (id === serial) {
      loading.value = false
      const running = rows.value.some(r => r.kind === '生成中')
      timer = setTimeout(() => refresh({ silent: true }), running || action === 'send' ? 1500 : 10000)
    }
  }
}
function control(origin, action) {
  if (action === 'send') {
    const row = tasks.value.get(origin)
    if (blocked(row)) return
    const hint = row.kind === '预约' ? '本次会提前执行已有预约。' : ''
    ask('立即为「' + label(origin) + '」生成一次主动消息并发到 QQ 私聊（' + origin +
      '）？' + hint + '发送后按原规则重新计时或等待对方回复。', () => refresh({ origin, action, planId: row.plan_id }))
  } else if (action === 'reset') {
    ask('清零未回复次数并重新随机计时？当前预约会取消。', () => refresh({ origin, action }))
  } else refresh({ origin, action })
}
watch(snapshot, () => {
  if (!snapshot.value.values.inspect_body) contacts.value = []
  refresh()
}, { immediate: true })
const clock = setInterval(() => now.value = Date.now(), 1000)
onUnmounted(() => { serial++; clearTimeout(timer); clearInterval(clock) })
</script>
<template>
  <Desk name="proactive" left="设置" right="任务">
    <template #compact>
      <select v-model="section" aria-label="主动消息设置">
        <option v-for="[key, title] in sections" :key="key" :value="key">{{ title }}</option>
      </select>
    </template>
    <template #rail>
      <div class="rail-top"><h2>主动消息</h2></div>
      <div class="rail-list">
        <button v-for="[key, title, icon] in sections" class="item" :key="key"
          :aria-current="section === key ? 'page' : null" @click="section = key">
          <Ico :name="icon"/>{{ title }}
        </button>
      </div>
      <div class="rail-bottom stack">
        <h3>已保存的私聊</h3>
        <p>{{ rows.length }} 个会话 · {{ rows.filter(r => r.paused).length }} 个已暂停</p>
      </div>
    </template>
    <template #head><h2>{{ current[1] }}</h2><span class="tag">仅私聊</span></template>
    <div class="pad stack" :key="section">
      <template v-if="section === 'chats'">
        <SessionPicker v-model:sessions="sessions" :label="label" v-slot="{ origin }">
          <div class="actions wrap">
            <button :disabled="loading || !!blocked(tasks.get(origin))" @click="control(origin, 'send')">
              <Ico name="play" />立即生成一次
            </button>
            <small role="status">{{ triggerHint(tasks.get(origin)) }}</small>
          </div>
        </SessionPicker>
        <p class="warning dm-error" role="alert" v-if="error">{{ error }}</p>
        <section class="contact-log" aria-labelledby="contact-title">
          <div class="row wrap">
            <h3 id="contact-title"><Ico name="timer"/>联系记录 <span class="tag">{{ contacts.length }}</span></h3>
            <small>最近 100 次 · 本地时间</small>
          </div>
          <p v-if="!snapshot.values.inspect_body">已关闭透视记录，仅显示联系时间、触发方式和发送状态。</p>
          <p v-if="!contacts.length && !loading && !error">还没有联系记录。自动联系和手动触发都会显示在这里。</p>
          <div v-if="contacts.length" class="contact-list">
            <component v-for="r in contacts.slice(0, shown)" :key="r.turn_id || r.origin + r.at"
              :is="r.turn_id ? 'button' : 'div'" class="contact-entry"
              :title="r.turn_id ? '在上下文透视中查看这一轮' : undefined"
              @click="r.turn_id && go('trace', { room: r.room, turn_id: r.turn_id })">
              <span class="contact-body">
                <span class="actions wrap">
                  <strong>{{ contactName(r) }}</strong>
                  <span class="tag">{{ r.trigger }}</span>
                  <time>{{ when.format(r.at * 1000) }}</time>
                </span>
                <span v-if="r.topic" class="contact-text">预约跟进 · {{ r.topic }}</span>
                <span v-if="r.actions?.length" class="contact-text">模型决策 · {{ r.actions.map(toolTitle).join(' → ') }}</span>
                <span v-if="r.summary || r.excerpt" class="contact-text">{{ r.summary ? '模型小总结' : '回复摘录' }} · {{ r.summary || r.excerpt }}</span>
                <span class="actions wrap">
                  <small>{{ r.origin || r.room?.split(':').at(-1) }}</small>
                  <small :class="{ 'contact-sent': r.result === '已发送' }">{{ r.result }}{{ r.sent ? (r.result === '已发送' ? ' ' + r.sent + ' 条' : '（已发 ' + r.sent + ' 条）') : '' }}</small>
                  <small v-if="r.turn_id" class="contact-link">查看透视</small>
                  <small v-else-if="snapshot.values.inspect_body && r.result !== '生成中'">无透视详情</small>
                </span>
              </span>
              <Ico v-if="r.turn_id" name="next"/>
            </component>
          </div>
          <button class="link" v-if="shown < contacts.length" @click="shown += 10">加载更多记录</button>
        </section>
        <div class="result-box stack">
          <h3><Ico name="chat"/>接着上次的话题聊</h3>
          <p>安安可以在回复时约好下次联系的时间。没有预约时按随机间隔计时。对方发来消息后，取消旧计划并重新计时。</p>
          <p>名单中的私聊也要开启酒馆。手动触发无需等待新消息，生成时沿用当前对话、人设和记忆。</p>
          <button class="jump-link" @click="go('policy','sessions')">检查酒馆开关<Ico name="next"/></button>
        </div>
      </template>
      <template v-else-if="section === 'time'">
        <h3>随机间隔 · 分钟</h3>
        <label class="row">最短<input type="number" min="1" max="2880" v-model.number="draft.active_min"/></label>
        <label class="row">最长<input type="number" min="1" max="2880" v-model.number="draft.active_max"/></label>
        <label class="row">连续未回复上限<input type="number" min="0" max="20" v-model.number="draft.active_limit"/></label>
        <p>连续主动联系达到上限后，等待对方回复。多条气泡算一次，填 0 不限制。</p>
        <label for="active-quiet"><h3>免打扰时段</h3></label>
        <input id="active-quiet" type="text" v-model="draft.active_quiet" placeholder="23-7,12-14"/>
        <p>按 AstrBot 时区填写整点，可跨午夜。留空关闭。预约和随机联系都遵守免打扰。</p>
        <label class="row">无新消息时自动开始计时<input type="checkbox" role="switch" v-model="draft.active_boot"/></label>
        <label v-if="draft.active_boot" class="row">启动后等待（分钟）<input type="number" min="1" max="2880" v-model.number="draft.active_wait"/></label>
        <p>重载时优先恢复有效计划。开启后，等待期内没有收到消息的空闲会话会补排一次随机联系。</p>
      </template>
      <template v-else>
        <p>仅在主动联系时附加。沿用当前私聊的人设、记忆、工具和分段规则，预约话题和未回复次数由系统提供。</p>
        <textarea aria-label="主动消息提示词" rows="10" v-model="draft.active_prompt"></textarea>
        <button class="link end" @click="draft.active_prompt = snapshot.defaults.active_prompt">恢复默认提示词</button>
      </template>
    </div>
    <template #result>
      <div class="pane-bar">
        <h2>联系计划</h2><span class="tag">{{ rows.length }}</span>
        <button class="plain end" :disabled="loading" aria-label="刷新任务" @click="refresh()"><Ico name="refresh"/></button>
      </div>
      <div class="pad stack">
        <p class="warning" role="alert" v-if="error">{{ error }}</p>
        <p v-if="dirty" class="warning">当前显示已保存的任务。保存或撤销草稿后可操作。</p>
        <input v-if="rows.length > 3" type="search" v-model="query" placeholder="搜索昵称、别名、机器人或 QQ 号" aria-label="搜索任务"/>
        <div class="result-box stack" v-if="!rows.length && !error">
          <h3><Ico name="timer"/>{{ loading ? '正在读取任务' : '暂时没有联系计划' }}</h3>
          <p>保存私聊名单后，这里会显示每个会话的下次联系时间、未回复次数和暂停原因。</p>
        </div>
        <p v-else-if="!filtered.length && !error">没有符合条件的会话。</p>
        <article v-for="r in filtered" :key="r.origin" class="result-box stack">
          <div class="row wrap">
            <h3>{{ label(r.origin) }}</h3>
            <span class="tag">{{ r.paused || r.limited ? '已暂停' : r.kind || '待启动' }}</span>
          </div>
          <p>{{ r.origin }} · 连续未回复 {{ r.count }} 次</p>
          <div v-if="r.due">
            <h3>{{ countdown(r.due) }}{{ r.kind === '等待' ? '检查排期' : '联系' }}</h3>
            <small>本地时间 {{ when.format(r.due * 1000) }}</small>
          </div>
          <p v-if="r.quiet || r.note">{{ [r.quiet ? '免打扰中' : '', r.note].filter(Boolean).join(' · ') }}</p>
          <small v-if="r.manual" role="status">{{ manualStatus(r) }}</small>
          <div class="actions wrap">
            <button :disabled="loading || dirty" @click="control(r.origin, r.paused ? 'resume' : 'pause')">{{ r.paused ? '恢复' : '暂停' }}</button>
            <button :disabled="loading || dirty || r.paused || r.kind === '生成中'" @click="control(r.origin, 'reset')">重置计时</button>
            <button :disabled="loading || !!blocked(r)" @click="control(r.origin, 'send')"><Ico name="play"/>立即生成一次</button>
          </div>
        </article>
      </div>
    </template>
  </Desk>
</template>
