<script setup>
import { computed, ref, shallowRef, watch } from 'vue'
import { bridge } from './common'
import { snapshot, ui } from './store'

const current = defineModel()
const emit = defineEmits(['open'])
const preset = shallowRef(null)
const error = ref('')
const loading = ref(false)
const query = ref('')
const filter = ref('全部')
const reload = ref(0)
const port = computed(() => snapshot.value.values.st_port)
const rows = computed(() => preset.value?.entries || [])
const state = (e) => e.position == null ? '未编排' : e.enabled ? '已启用' : '已停用'
const counts = computed(() => {
  const result = { 全部: rows.value.length, 已启用: 0, 已停用: 0, 未编排: 0 }
  for (const row of rows.value) result[state(row)]++
  return result
})
const matches = computed(() => {
  const q = query.value.trim().toLowerCase()
  return rows.value.filter(row =>
    (filter.value === '全部' || state(row) === filter.value) &&
    (!q || [row.name, row.identifier, row.content].some(s => s.toLowerCase().includes(q))),
  )
})
watch(matches, items => {
  if (!items.includes(current.value)) current.value = items[0] || null
})

// Policy stays mounted on other tabs. Discard a late response after leaving.
watch([() => ui.page, port, reload], async ([page], _, onCleanup) => {
  let cancelled = false
  onCleanup(() => { cancelled = true })
  preset.value = current.value = null
  if (page !== 'policy') return
  loading.value = true
  error.value = query.value = ''
  filter.value = '全部'
  try {
    const data = await bridge.apiGet('st_preset')
    if (cancelled) return
    if (!Array.isArray(data?.entries)) throw Error(data?.message || '未返回预设条目。')
    preset.value = data
  } catch (e) {
    if (!cancelled) error.value = e.message || '无法读取预设，请检查酒馆连接。'
  } finally {
    if (!cancelled) loading.value = false
  }
}, { immediate: true })
</script>

<template>
  <div class="preset-tools">
    <div class="row">
      <div>
        <h3>{{ preset?.name || (loading ? '正在读取预设…' : '聊天补全预设') }}</h3>
        <small>本机端口 {{ port }} · 酒馆已保存的设置</small>
      </div>
      <button :disabled="loading" @click="reload++"><Ico name="refresh" />刷新预设</button>
    </div>
    <p v-if="error" role="alert" class="warning">{{ error }}</p>
    <template v-if="preset">
      <input type="search" v-model="query" aria-label="搜索预设条目" placeholder="搜索名称、标识或正文" />
      <div class="switches">
        <button v-for="(count, label) in counts" :key="label" :aria-pressed="filter === label"
          @click="filter = label">{{ label }} {{ count }}</button>
      </div>
      <small v-if="query.trim()" role="status">找到 {{ matches.length }} 个条目</small>
      <p v-if="rows.length && !rows[0].position">未找到已保存的全局顺序，下方按条目定义列出。</p>
    </template>
  </div>
  <div v-if="preset" class="pad preset-rows" :key="filter + ':' + query">
    <p v-if="!matches.length">没有匹配的条目，请调整筛选或搜索内容。</p>
    <template v-for="(row, i) in matches" :key="row.position ?? row.identifier">
      <h3 v-if="!row.position && (!i || matches[i - 1].position)">未编排</h3>
      <button :aria-current="current === row ? 'true' : null"
        @click="current = row; emit('open')">
        <span class="number">{{ row.position ?? '–' }}</span>
        <span class="flex">{{ row.name }}</span>
        <small :class="{ warning: row.missing, enabled: !row.missing && row.enabled }">
          {{ row.missing ? '缺少定义' : state(row) }}
        </small>
        <Ico name="next" />
      </button>
    </template>
  </div>
</template>
