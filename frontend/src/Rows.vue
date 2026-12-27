<script setup>
import { computed, ref, nextTick, watch } from 'vue'
import { draft, ask, fields, test } from './store'
const props = defineProps({ name: String })
const schema = {
  entries: ['类型', '名称', '关键词', '内容', '优先级', '持续轮数', '注入深度'],
  group_backgrounds: ['群号', '群聊背景'],
  member_profiles: ['群号', 'QQ 号', '公开资料'],
  group_states: ['群号', '状态名', '关键词', '状态内容'],
  routes: ['对象', 'QQ 号码', '引导'],
}
const host = ref(),
  raw = ref(false)
watch(
  () => props.name,
  () => (raw.value = false),
)
const lines = computed(() => draft[props.name].split(/\r?\n/))
const rows = computed(() =>
  lines.value
    .map((line, i) => {
      const key = props.name
      if (!line.trim() || (key !== 'routes' && line.trimStart().startsWith('#'))) return
      if (key === 'routes')
        return {
          i,
          parts: line
            .trim()
            .match(/^(群|私)[:：](\d*)\s*=\s*(开启|关闭)$/)
            ?.slice(1),
        }
      const n = key === 'entries' ? 4 : schema[key].length
      const parts = line.split('|')
      if (parts.length < n) return { i }
      parts.splice(n - 1, Infinity, parts.slice(n - 1).join('|'))
      if (key === 'entries') {
        const type = parts[0].trim().match(/^(背景|规则|提醒)(?:@(\d{0,3},\d{0,2},\d{0,2}))?$/)
        if (!type) return { i }
        parts[0] = type[1]
        parts.push(...(type[2] || '0,1,0').split(','))
      }
      return { i, parts }
    })
    .filter(Boolean),
)
function update(row, j, value) {
  const p = [...row.parts],
    key = props.name
  if (['群号', 'QQ 号', 'QQ 号码'].includes(schema[key][j])) value = value.replace(/\D/g, '').slice(0, 20)
  if (j >= 4) value = value.replace(/\D/g, '').slice(0, j === 4 ? 3 : 2)
  p[j] = value.replaceAll('|', '｜')
  let text
  if (key === 'entries') {
    const params = p.slice(4).join(',')
    text = p[0] + (params !== '0,1,0' ? '@' + params : '') + '|' + p.slice(1, 4).join('|')
  } else text = key === 'routes' ? p[0] + ':' + p[1] + '=' + p[2] : p.join('|')
  const a = [...lines.value]
  a[row.i] = text
  draft[key] = a.join('\n')
  return p[j]
}
function change(row, j, e) {
  e.target.value = update(row, j, e.target.value)
}
function add() {
  const key = props.name
  const line =
    { entries: '背景|||', routes: '群:=开启', group_states: '||*|' }[key] ||
    '|'.repeat(schema[key].length - 1)
  raw.value = false
  draft[key] += (draft[key] && !draft[key].endsWith('\n') ? '\n' : '') + line
  nextTick(() => host.value.querySelector('.entry:last-child input')?.focus())
}
function remove(i) {
  const key = props.name
  ask('从草稿移除这一条？保存后才会生效。', () => {
    const list = [...lines.value]
    list.splice(i, 1)
    draft[key] = list.join('\n')
  })
}
</script>
<template>
  <div class="stack">
    <div class="row wrap">
      <div class="switches">
        <button :aria-pressed="!raw" @click="raw = false">条目 {{ rows.length }}</button
        ><button :aria-pressed="raw" @click="raw = true">批量原文</button>
      </div>
      <button class="link" @click="add"><Ico name="plus" />添加条目</button>
    </div>
    <template v-if="raw">
      <textarea
        class="raw"
        :aria-label="fields[name] + '原文'"
        v-model="draft[name]"
        spellcheck="false"
      />
      <p>
        每行一条 ·
        {{ name === 'routes' ? '群:123=开启 或 私:456=关闭' : schema[name].slice(0, 4).join(' | ') }}
      </p>
    </template>
    <div ref="host" v-else>
      <div class="empty" v-if="!rows.length">尚无{{ fields[name] }}。点击「添加条目」开始填写。</div>
      <div class="entry stack" v-for="row in rows" :key="name + row.i">
        <div class="row">
          <strong>第 {{ row.i + 1 }} 行</strong>
          <button
            v-if="row.parts && row.parts[0] && name !== 'routes' && name !== 'entries'"
            class="link"
            @click="() => {
              test.group_id = row.parts[0]
              if (name === 'member_profiles') test.sender_id = row.parts[1]
            }"
          >
            用于模拟
          </button>
          <button class="plain" aria-label="删除条目" @click="remove(row.i)"><Ico name="trash" /></button>
        </div>
        <p v-if="!row.parts" class="warning">格式无法识别，请在批量原文中修正。</p>
        <div v-else class="row-fields" :class="name">
          <label
            v-for="(label, j) in schema[name]"
            :key="j"
            :class="{ whole: ['状态内容', '群聊背景', '公开资料', '内容', '关键词'].includes(label) }"
          >
            {{ label }}
            <select
              v-if="label === '类型' || label === '对象' || label === '引导'"
              :value="row.parts[j]"
              @change="change(row, j, $event)"
            >
              <option
                v-for="opt in label === '类型'
                  ? ['背景', '规则', '提醒']
                  : label === '对象'
                    ? ['群', '私']
                    : ['开启', '关闭']"
                :key="opt"
              >
                {{ opt }}
              </option>
            </select>
            <input
              v-else
              :aria-label="label"
              :value="row.parts[j]"
              :inputmode="j >= 4 || label.includes('号') ? 'numeric' : 'text'"
              @input="change(row, j, $event)"
            />
          </label>
        </div>
      </div>
    </div>
  </div>
</template>
