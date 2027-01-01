<script setup>
import { computed, ref, watch, useId } from 'vue'
import { bridge } from './common'
import { draft } from './store'

const sessions = defineModel('sessions', { required: true })
const props = defineProps({
  label: { type: Function, required: true },
  groups: Boolean,
  field: { type: String, default: 'active_chats' },
  title: { type: String, default: '允许安安主动联系的会话' },
  empty: { type: String, default: '尚未选择会话。名单为空时，安安不会主动发消息。' },
})
const titleId = useId()
const chats = computed({
  get: () => draft[props.field],
  set: value => { draft[props.field] = value },
})
const dialog = ref()
const selected = ref([])
const query = ref('')
const loading = ref(false)
const error = ref('')
const limit = ref(50)
const matches = computed(() => {
  const q = query.value.trim().toLowerCase()
  return [...sessions.value.values()].filter(({ origin, name, alias }) =>
    [origin, name, alias].some(text => text.toLowerCase().includes(q)),
  )
})
watch(query, () => { limit.value = 50 })
async function refresh() {
  if (loading.value) return
  loading.value = true
  error.value = ''
  try {
    const data = await bridge.apiGet(props.groups ? 'st_sessions' : 'private_sessions')
    if (!Array.isArray(data?.sessions)) throw Error()
    sessions.value = new Map(data.sessions.map(item => [item.origin, item]))
  } catch {
    error.value = '暂时无法读取会话，请刷新重试。已选会话会保留。'
  } finally {
    loading.value = false
  }
}
function open() {
  selected.value = [...new Set(chats.value)]
  query.value = ''
  limit.value = 50
  dialog.value.showModal()
  refresh()
}
function confirm() {
  chats.value = [...selected.value]
  dialog.value.close()
}
if (chats.value.length) refresh()
</script>

<template>
  <div class="row wrap">
    <h3>{{ title }} <span class="tag">{{ chats.length }}</span></h3>
    <button aria-haspopup="dialog" @click="open"><Ico name="users" />选择会话</button>
  </div>
  <div class="dm-list" v-if="chats.length">
    <div v-for="(origin, i) in chats" :key="i" class="dm-item dm-target">
      <div class="row">
        <span class="flex">
          <strong>{{ label(origin) }}</strong>
          <small>{{ origin }}</small>
          <small v-if="!groups && !String(origin).includes(':FriendMessage:')" class="warning">非私聊，已忽略。请移除后再保存。</small>
        </span>
        <button class="plain" :aria-label="'移除 ' + origin"
          @click="chats = chats.filter((_, index) => index !== i)">
          <Ico name="close" />
        </button>
      </div>
      <slot :origin="origin" />
    </div>
  </div>
  <p v-else>{{ empty }}</p>
  <dialog ref="dialog" class="dm-picker" :aria-labelledby="titleId">
    <div class="pane-bar">
      <h2 :id="titleId">选择会话来源</h2>
      <span class="tag">{{ groups ? 'QQ 群聊与私聊' : 'QQ 私聊' }}</span>
      <button class="plain end" aria-label="关闭会话选择" @click="dialog.close()"><Ico name="close" /></button>
    </div>
    <div class="dm-columns">
      <section>
        <div class="row">
          <h3 aria-live="polite">已选择（{{ selected.length }}）</h3>
          <button class="link" v-if="selected.length" @click="selected = []">清空</button>
        </div>
        <div class="dm-list">
          <p v-if="!selected.length">暂未选择会话</p>
          <div v-for="origin in selected" :key="origin" class="dm-item">
            <span class="flex"><strong>{{ label(origin) }}</strong><small>{{ origin }}</small></span>
            <button class="plain" :aria-label="'取消选择 ' + origin"
              @click="selected = selected.filter(value => value !== origin)">
              <Ico name="close" />
            </button>
          </div>
        </div>
      </section>
      <section>
        <h3>已记录的会话来源</h3>
        <div class="line">
          <input v-model="query" type="search" autofocus :aria-label="groups ? '搜索会话' : '搜索私聊'"
            :placeholder="groups ? '搜索群号、QQ 号、别名或机器人' : '搜索昵称、别名、机器人或 QQ 号'" />
          <button class="plain" :aria-label="groups ? '刷新会话' : '刷新私聊'" :disabled="loading" @click="refresh">
            <Ico name="refresh" />
          </button>
        </div>
        <p v-if="error" role="alert" class="warning">{{ error }}</p>
        <div class="dm-list" :aria-busy="loading">
          <p v-if="loading" role="status">正在读取私聊…</p>
          <p v-else-if="!matches.length && !error">{{ query.trim() ? '没有匹配的会话。' : groups ? '还没有记录。可在目标聊天发送 /酒馆 常驻。' : '还没有记录。先和 QQ 机器人私聊一次，再刷新列表。' }}</p>
          <label class="dm-item" v-for="item in matches.slice(0, limit)" :key="item.origin">
            <input type="checkbox" v-model="selected" :value="item.origin" />
            <span class="flex">
              <strong>{{ label(item.origin) }}</strong>
              <span v-if="item.alias && item.name && item.alias !== item.name"> · {{ item.name }}</span>
              <small>{{ item.origin }}</small>
            </span>
          </label>
          <button class="link" v-if="matches.length > limit" @click="limit += 50">加载更多</button>
        </div>
      </section>
    </div>
    <div class="pane-foot">
      <p class="flex">确认后写入草稿，保存后生效。</p>
      <button @click="dialog.close()">取消</button>
      <button class="primary" @click="confirm">确认</button>
    </div>
  </dialog>
</template>
