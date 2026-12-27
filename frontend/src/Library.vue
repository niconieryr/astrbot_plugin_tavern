<script setup>
import Desk from './Desk.vue'
import Rows from './Rows.vue'
import { computed } from 'vue'
import { fields, draft, ui, test, simulate, lab, run, runError, running } from './store'
const tabs = ['entries', 'world', 'extra', 'group_backgrounds', 'member_profiles', 'group_states']
const tips = {
  entries:
    '命中任一关键词即可注入。优先级 0–999，越大越靠前。持续 1–32 轮。深度 0 为默认位置，1–32 向前插入历史。',
  world: '紧接系统人设，适合稳定的世界设定。',
  extra: '附在当前消息末尾，适合本轮需要强调的提醒。',
  group_backgrounds: '每群一条，随初始设定一起发送。请只填写群内公开信息。',
  member_profiles: '按群号和 QQ 号区分成员。同群的所有资料都会进入初始设定。',
  group_states: '按关键词回看范围匹配。使用 * 保持生效，状态变化在同步区记录。',
}
const matches = computed(() => {
  const t = test.latest.toLowerCase()
  const words = []
  for (const line of draft[ui.data].split('\n')) {
    if (!line.trim() || line.trimStart().startsWith('#')) continue
    const [scope, name, keys] = line.split('|')
    if (ui.data === 'group_states' && scope !== test.group_id) continue
    const hit = keys
      ?.split(/[,，]/)
      .map((k) => k.trim())
      .filter((k) => k && (k === '*' || t.includes(k.toLowerCase())))
    if (hit?.length) words.push(name + ' · ' + hit.join('、'))
  }
  return words
})
</script>
<template>
  <Desk name="data" left="编辑" right="验证">
    <template #compact
      ><select v-model="ui.data" aria-label="资料类型">
        <option v-for="k in tabs" :key="k" :value="k">{{ fields[k] }}</option>
      </select></template
    >
    <template #rail>
      <div class="rail-top"><h2>资料注入</h2></div>
      <div class="rail-list">
        <template v-for="(k, i) in tabs" :key="k">
          <div class="cap" v-if="i === 0 || i === 3">{{ i ? '按群生效' : '全局资料' }}</div>
          <button class="item" @click="ui.data = k" :aria-current="ui.data === k ? 'page' : null">
            <Ico :name="i < 3 ? 'tag' : 'users'" />{{ fields[k] }}
          </button>
        </template>
      </div>
    </template>
    <template #head
      ><h2>{{ fields[ui.data] }}</h2></template
    >
    <div class="pad stack" :key="ui.data">
      <p>{{ tips[ui.data] }}</p>
      <label class="row" v-if="['entries', 'group_states'].includes(ui.data)"
        >关键词回看轮数<input type="number" min="1" max="12" v-model="draft.scan"
      /></label>
      <textarea
        v-if="['world', 'extra'].includes(ui.data)"
        v-model="draft[ui.data]"
        :aria-label="fields[ui.data]"
        class="raw"
        maxlength="32000"
      />
      <Rows v-else :name="ui.data" />
    </div>
    <template #result>
      <div class="pane-bar">
        <h2>注入验证</h2>
        <button class="link end" @click="lab('parts')">查看完整分段 ↗</button>
      </div>
      <div class="pad stack">
        <p>与组装预览共用模拟输入，仅使用虚构消息。</p>
        <div class="pair">
          <label
            >模拟群号<input v-model="test.group_id" placeholder="留空跳过群资料" maxlength="20"
          /></label>
          <label>小雨的 QQ 号<input v-model="test.sender_id" placeholder="123" maxlength="20" /></label>
        </div>
        <label>最新发言<textarea v-model="test.latest" maxlength="2000" /></label>
        <div v-if="['entries', 'group_states'].includes(ui.data)" class="stack">
          <h3>本句匹配</h3>
          <p>{{ matches.join('、') || '当前消息未命中关键词。' }}</p>
        </div>
        <button class="primary" :disabled="running" @click="simulate()">
          <Ico name="play" />使用草稿验证
        </button>
        <p v-if="runError" class="warning">{{ runError }}</p>
        <div v-if="run" class="stack result-box">
          <h3>含模拟历史的组装结果</h3>
          <p>命中条目 · {{ run.active.join('、') || '无' }}</p>
          <p>
            群背景{{ run.stats.group_background ? '已注入' : '未注入' }} · 群友
            {{ run.stats.member_profiles || 0 }} 人 · 动态状态 {{ run.stats.group_states || 0 }} 条
          </p>
          <button class="link" @click="lab('parts')">检查设定、历史与末尾同步 →</button>
        </div>
      </div>
    </template>
  </Desk>
</template>
