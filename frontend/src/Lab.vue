<script setup>
import { computed, watch, ref } from 'vue'
import Desk from './Desk.vue'
import Report from './Report.vue'
import {
  ui,
  go,
  guideParts,
  guideLabels,
  draft,
  guides,
  editingProfile,
  selectProfile,
  compareId,
  run,
  baseline,
  runError,
  running,
  test,
  scenarios,
  saveScenario,
  simulate,
  ask,
  resetTest,
} from './store'
const result = ref()
const compareProfiles = computed(() => draft.prompt_backend !== 'SillyTavern' && guides.value?.profiles.length > 1)
const leftLabel = computed(() => compareProfiles.value && compareId.value
  ? baseline.value?.stats.guide_profile
  : '已保存' + (baseline.value?.stats.guide_profile ? ' · ' + baseline.value.stats.guide_profile : ''))
const rightLabel = computed(() => compareProfiles.value && compareId.value
  ? run.value?.stats.guide_profile
  : '草稿' + (run.value?.stats.guide_profile ? ' · ' + run.value.stats.guide_profile : ''))
const stringify = (v) => (typeof v === 'string' ? v : JSON.stringify(v, null, 2))
function parse(value) {
  try {
    return JSON.parse(value)
  } catch {
    return value
  }
}
const omitted = computed(() => guideParts.value.filter((m) => run.value?.stats.b_skipped?.[m.id]))
const tabs = computed(() => [
  ['summary', '概览'],
  ['parts', '分段'],
  ['tools', '工具'],
  ['budget', '预算'],
  ...(baseline.value ? [['compare', '对比']] : []),
])
function parts(r) {
  const rows = []
  const put = (name, body) => rows.push({ name, text: stringify(body) })
  r.messages.forEach((m, i) => {
    const next = r.messages[i + 1]?.tool_calls?.[0]?.id
    if (m.tool_calls?.length) {
      for (const { function: fn } of m.tool_calls) {
        const params = parse(fn.arguments)
        put(fn.name === 'context' ? '读取上下文 · ' + params.query : '历史回复 · ' + fn.name, params)
      }
    } else if (m.role === 'tool') {
      const label =
        m.name === 'context'
          ? m.tool_call_id === 'call_sync_final'
            ? '末尾同步'
            : '初始设定'
          : (m.name === 'say' || m.name === 'soliumbra_reply') && !m.tool_call_id?.startsWith('call_hist_')
            ? '消息记录'
            : '下一条用户消息'
      put(label + ' · ' + m.name, parse(m.content))
    } else {
      const text = Array.isArray(m.content)
        ? m.content.map((p) => stringify(parse(p.text ?? p))).join('\n\n')
        : stringify(parse(m.content))
      const label =
        m.role === 'system'
          ? '系统指令与开场'
          : m.role === 'assistant'
            ? { call_init_context_00: '开场引导', call_sync_final: '末尾引导' }[next] || '安安的回复'
            : i === r.messages.length - 1
              ? '当前消息与末尾注入'
              : m.content?.startsWith?.('{"depth_injections"')
                ? '深度注入'
                : '用户发言'
      put(label, text)
    }
  })
  return rows
}
const delta = computed(() => {
  if (!baseline.value || !run.value) return []
  const data = (r) => [
    { name: '历史回放', text: stringify(r.replay) },
    { name: '命中条目', text: r.active.join('、') },
    { name: '回复工具', text: stringify(r.schema) },
    { name: '引导跳过', text: stringify(r.stats.b_skipped) },
    ...parts(r),
  ]
  const a = data(baseline.value),
    b = data(run.value)
  return Array.from({ length: Math.max(a.length, b.length) }, (_, i) => ({ i, a: a[i], b: b[i] })).filter(
    ({ a, b }) => a?.text !== b?.text || a?.name !== b?.name,
  )
})
function launch(compare) {
  ui.peek = true
  simulate(compare)
}
function choose(i) {
  if (i === '') return
  if (i === 'default') resetTest()
  else Object.assign(test, JSON.parse(JSON.stringify(scenarios.value[i].fields)))
  ui.peek = false
}
watch([run, () => ui.previewTab], () => {
  if (result.value) result.value.scrollTop = 0
})
</script>
<template>
  <Desk name="lab" left="输入" right="结果">
    <template #compact>
      <select
        aria-label="模拟场景"
        @change="event => { choose(event.target.value); event.target.value = '' }"
      >
        <option value="">选择场景</option>
        <option value="default">默认示例</option>
        <option v-for="(scenario, i) of scenarios" :key="i" :value="i">{{ scenario.title }}</option>
      </select>
    </template>
    <template #rail>
      <div class="rail-top"><h2>模拟场景</h2></div>
      <div class="rail-list">
        <button class="item" @click="choose('default')"><Ico name="refresh" />默认示例</button>
        <div class="cap">本页暂存 · {{ scenarios.length }}</div>
        <div class="line" v-for="(scenario, i) in scenarios" :key="i">
          <button class="item" @click="choose(i)">{{ scenario.title }}</button
          ><button class="plain" aria-label="移除场景" @click="scenarios.splice(i, 1)">
            <Ico name="close" />
          </button>
        </div>
        <p class="inset">切换场景只替换模拟输入，不影响配置草稿。刷新页面后暂存清除。</p>
      </div>
    </template>
    <template #head
      ><h2>模拟输入</h2>
      <button class="link end" @click="saveScenario"><Ico name="plus" />暂存场景</button></template
    >
    <div class="pad stack">
      <p>使用虚构数据检查组装与清洗。不读取真实对话，不调用模型或发送消息。</p>
      <div class="pair" v-if="compareProfiles">
        <label>预览引导
          <select :value="editingProfile.id" @change="selectProfile($event.target.value)">
            <option v-for="p in guides.profiles" :key="p.id" :value="p.id">{{ p.name }}</option>
          </select>
        </label>
        <label>对比对象
          <select v-model="compareId">
            <option value="">已保存的全部设置</option>
            <option v-for="p in guides.profiles.filter(p => p.id !== editingProfile.id)"
              :key="p.id" :value="p.id">{{ p.name }}</option>
          </select>
        </label>
        <span class="hint whole" v-if="compareId">两版使用相同的模拟输入和其他设置，只比较引导词条。预览不会切换聊天配置。</span>
      </div>
      <label class="row"
        >示例、引用及历史工具数据<input type="checkbox" role="switch" v-model="test.demo"
      /></label>
      <div class="pair">
        <label
          >模拟群号<input
            v-model="test.group_id"
            placeholder="留空跳过群资料"
            maxlength="20"
            inputmode="numeric" /></label
        ><label
          >小雨的 QQ 号<input
            maxlength="20"
            v-model="test.sender_id"
            placeholder="123"
            inputmode="numeric"
        /></label>
      </div>
      <div v-for="(pair, i) in test.history" :key="i" class="entry stack">
        <div class="row">
          <h3>历史 {{ i + 1 }}</h3>
          <button class="plain" @click="test.history.splice(i, 1)" aria-label="删除历史">
            <Ico name="trash" />
          </button>
        </div>
        <div class="pair">
          <textarea
            v-model="pair[0]"
            maxlength="2000"
            placeholder="小雨的发言"
            aria-label="小雨的发言"
          /><textarea
            v-model="pair[1]"
            maxlength="2000"
            placeholder="安安的回复"
            aria-label="安安的回复"
          />
        </div>
      </div>
      <button class="link" :disabled="test.history.length >= 32" @click="test.history.push(['', ''])">
        <Ico name="plus" />添加一轮历史
      </button>
      <label>小雨的最新消息<textarea v-model="test.latest" maxlength="2000" /></label>
      <details>
        <summary>模拟 LivingMemory 注入</summary>
        <textarea v-model="test.memory" maxlength="4000" aria-label="模拟记忆" /><label class="row"
          >重复注入一次，测试去重<input type="checkbox" role="switch" v-model="test.repeat"
        /></label>
      </details>
      <label>模拟模型输出<textarea class="sample" v-model="test.output" maxlength="4000" /></label>
    </div>
    <div class="pane-foot">
      <button @click="launch(true)" :disabled="running">{{ compareProfiles && compareId ? '对比引导配置' : '对比已保存配置' }}</button
      ><button class="primary" @click="launch(false)" :disabled="running">
        <Ico name="play" />运行预览
      </button>
    </div>
    <template #result>
      <div class="pane-bar">
        <div class="switches flex">
          <button
            v-for="[k, label] in tabs"
            :key="k"
            :aria-pressed="ui.previewTab === k"
            @click="ui.previewTab = k"
          >
            {{ label }}
          </button>
        </div>
      </div>
      <div class="pad stack" ref="result">
        <p v-if="run?.stats.st_prompts != null" class="result-box">
          SillyTavern · {{ run.stats.st_character }} · {{ run.stats.st_preset || '当前预设' }} · {{ run.stats.st_prompts }} 段
          · {{ run.stats.st_reused ? '复用页面' : '新建页面' }} {{ run.stats.st_ms }} ms
          <template v-if="run.stats.st_extensions">
            <br />已加载第三方脚本 · {{ run.stats.st_extensions.join('、') || '无' }}
            <span v-if="run.stats.st_missing?.length" class="warning"><br />未加载 · {{ run.stats.st_missing.join('、') }}</span>
          </template>
        </p>
        <div v-if="running" class="empty">正在组装…</div>
        <div v-else-if="runError" class="warning">{{ runError }}</div>
        <div v-else-if="!run" class="empty stack">
          <Ico name="layers" />
          <h2>检查本次组装</h2>
          <p>使用左侧消息与当前草稿生成请求分段。更改输入或配置后需要重新运行。</p>
          <button @click="launch(false)">运行预览</button>
        </div>
        <template v-else-if="ui.previewTab === 'summary'">
          <div class="row">
            <h2>组装结果</h2>
            <span class="tag">{{ run.structured ? '结构化回复' : '普通回复' }}</span>
          </div>
          <div class="chips">
            <span>原文 {{ run.stats.recent }} 轮</span><span>归档 {{ run.stats.archived }} 轮</span
            ><span>注入 {{ run.stats.active }} 条</span><span>移除重复 {{ run.stats.duplicates }} 条</span
            ><span>临时资料 {{ run.stats.temporary }} 条</span
            ><span>清洗 {{ run.stats.cleaned }} 轮</span>
          </div>
          <p>命中条目 · {{ run.active.join('、') || '无' }}</p>
          <p v-if="test.group_id">
            群背景{{ run.stats.group_background ? '已注入' : '未填写' }} · 群友
            {{ run.stats.member_profiles }} 人 · 动态状态 {{ run.stats.group_states }} 条
          </p>
          <h3 v-if="run.stats.st_prompts == null">{{ run.stats.guide_profile || '引导词条' }} · {{ guideParts.length - omitted.length }} / {{ guideParts.length }} 段</h3>
          <details v-if="omitted.length">
            <summary>跳过 {{ omitted.length }} 段引导</summary>
            <button class="jump-link" v-for="m in omitted" :key="m.id" @click="go('guide', m.id)">
              {{ m.base ? guideLabels[m.slot] : m.title }}<small>{{ run.stats.b_skipped[m.id] }} ↗</small>
            </button>
          </details>
          <h3>QQ 公开气泡（{{ (run.bubbles || []).length }} 条）</h3>
          <template v-if="run.bubbles?.length">
            <pre v-for="b in run.bubbles" :key="b.index">#{{ b.index + 1 }}{{ b.emotion ? ' [' + b.emotion + ']' : '' }} {{ b.text }}</pre>
          </template>
          <pre v-else>{{ run.text || '（空）' }}</pre>
          <p class="hint" v-if="run.structured">
            收尾配对：{{ run.has_closing_pair ? '完整（summary + comment）' : '未闭合' }}
            <template v-if="run.stubbed?.length"> · 预览解析替身：{{ run.stubbed.join('、') }}</template>
          </p>
          <details v-if="run.issues?.length">
            <summary>解析提示（{{ run.issues.length }}）</summary>
            <pre>{{ stringify(run.issues) }}</pre>
          </details>
          <h3>清洗后历史（{{ run.stats.history_clean }}）</h3>
          <pre>{{ run.cleaned_history || '（空）' }}</pre>
          <h3>模型历史回放 · {{ run.stats.history_clean }}</h3>
          <pre>{{ run.replay }}</pre>
          <template v-if="run.summary"
            ><h3>提取的小总结（{{ Array.from(run.summary).length }} 字 / 上限 300）</h3>
            <pre>{{ run.summary }}</pre>
          </template>
          <template v-if="run.media_notes?.length"
            ><h3>媒体记录（{{ run.media_notes.length }} 条）</h3>
            <pre>{{ stringify(run.media_notes) }}</pre>
          </template>
          <button class="link" @click="go('policy', 'budget')">调整清洗与预算 →</button>
        </template>
        <template v-else-if="ui.previewTab === 'parts'">
          <h2>请求分段（01～15 位置与来源）</h2>
          <template v-if="run.positions?.length">
            <details v-for="pos in run.positions" :key="pos.index">
              <summary>{{ pos.step }}　{{ pos.label }} <small class="hint">· {{ pos.source }}</small></summary>
              <pre>{{ stringify(pos.text) }}</pre>
            </details>
          </template>
          <template v-else>
            <details v-for="(row, i) in parts(run)" :key="i">
              <summary>{{ i + 1 }}　{{ row.name }}</summary>
              <pre>{{ row.text }}</pre>
            </details>
          </template>
        </template>
        <template v-else-if="ui.previewTab === 'tools'">
          <h3>上下文工具 · context</h3>
          <pre>{{ run.context_schema || '本次未启用' }}</pre>
          <h3>回复工具 · {{ run.schema ? 'soliumbra_reply' : '未启用' }} · {{ run.choice }}</h3>
          <pre>{{ run.schema || '本次未启用' }}</pre>
        </template>
        <Report v-else-if="ui.previewTab === 'budget'" :result="run" />
        <template v-else-if="baseline">
          <h2>同一模拟输入 · {{ leftLabel }} → {{ rightLabel }}</h2>
          <p>按分段顺序对照。仅显示不同的段落，新增或移除后序号可能错开。</p>
          <p v-if="!delta.length">这些组装分段、工具和历史回放没有差异。</p>
          <details v-for="item in delta" :key="item.i">
            <summary>{{ item.b?.name || item.a?.name }}</summary>
            <small>{{ leftLabel }} · {{ item.a?.name || '无' }}</small>
            <pre>{{ item.a?.text || '—' }}</pre>
            <small>{{ rightLabel }} · {{ item.b?.name || '无' }}</small>
            <pre>{{ item.b?.text || '—' }}</pre>
          </details>
        </template>
      </div>
    </template>
  </Desk>
</template>
