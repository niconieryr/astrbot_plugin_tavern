<script setup>
import { onMounted, watch, ref, nextTick } from 'vue'
import { motion, MotionConfig } from 'motion-v'
import { ui, go, pages, snapshot, sync, draft, changes, ask } from './store'
import Inspector from './Inspector.vue'
import Guide from './Guide.vue'
import Library from './Library.vue'
import Policy from './Policy.vue'
import Proactive from './Proactive.vue'
import Lab from './Lab.vue'

const review = ref(),
  prompt = ref(),
  appearance = ['auto', 'light', 'dark']
const display = (v) => (Array.isArray(v) ? v.join('\n') : typeof v === 'boolean' ? (v ? '开启' : '关闭') : String(v)) || '（空）'
function save() {
  if (changes.value.length && !ui.confirm) sync(true)
}
function close() {
  ui.review = false
  ui.confirm = null
}
function confirm() {
  const action = ui.confirm.action
  ui.confirm = null
  action()
}
watch(
  () => ui.confirm,
  (b) => (b ? prompt.value.showModal() : prompt.value.close()),
)
watch(
  () => ui.review,
  (b) => (b ? review.value.showModal() : review.value.close()),
)
onMounted(() => {
  sync()
  window.addEventListener('keydown', (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 's') {
      e.preventDefault()
      if (!document.querySelector('main dialog[open]')) save()
    }
  })
  window.addEventListener('beforeunload', (e) => {
    if (changes.value.length) {
      e.preventDefault()
      e.returnValue = true
    }
  })
})
</script>
<template>
  <MotionConfig reduced-motion="user">
    <div class="shell" :inert="ui.busy">
      <header class="topbar">
        <div class="wordmark">
          <svg viewBox="0 0 40 40" aria-hidden="true">
            <rect width="40" height="40" rx="12" fill="var(--solid)" />
            <path
              d="M8 20V9l8 5q4-1 8 0l8-5v11q2 11-12 11T8 20"
              fill="#fff6e7"
              stroke="#fff6e7"
              stroke-width="2"
              stroke-linejoin="round"
            />
            <path
              stroke="#453462"
              stroke-linecap="round"
              stroke-width="2"
              fill="none"
              d="M14 21v1m12-1v1m-9 3q1.5 2.5 3 0 1.5 2.5 3 0"
            />
            <path d="m20 3 1.5 3L25 7.5 21.5 9 20 12l-1.5-3L15 7.5 18.5 6Z" fill="#ffdf7f" />
          </svg>
          <strong>安安酒馆</strong>
        </div>
        <nav aria-label="主导航">
          <button
            v-for="[id, name, short, icon] of pages"
            :key="id"
            :aria-label="name"
            :aria-current="id === ui.page ? 'page' : null"
            @click="go(id)"
          >
            <Ico :name="icon" /><span class="long">{{ name }}</span
            ><span class="short">{{ short }}</span>
            <motion.span
              v-if="id === ui.page"
              layout-id="currentPage"
              class="underline"
              :transition="{ type: 'spring', stiffness: 420, damping: 34 }"
            />
          </button>
        </nav>
        <div class="tools">
          <button class="plain" aria-label="重新载入" title="重新载入已保存配置" @click="sync()">
            <Ico name="refresh" />
          </button>
          <button
            class="plain"
            :title="'外观 · ' + { auto: '跟随 AstrBot', light: '浅色', dark: '深色' }[ui.look]"
            aria-label="切换外观"
            @click="ui.look = appearance[(appearance.indexOf(ui.look) + 1) % 3]"
          >
            <Ico :name="{ auto: 'monitor', light: 'sun', dark: 'moon' }[ui.look]" />
          </button>
          <button :disabled="!snapshot" @click="ui.review = true" class="review-btn">
            变更 <b>{{ changes.length }}</b>
          </button>
          <button class="primary" :disabled="!changes.length" @click="save" title="Ctrl / ⌘ + S">
            <Ico name="save" />保存
          </button>
        </div>
      </header>
      <main v-if="snapshot">
        <div data-view="trace" v-show="ui.page === 'trace'">
          <Inspector>
            <label class="row"
              >记录详情<input type="checkbox" role="switch" v-model="draft.inspect_body" id="inspectBody"
            /></label>
            <small>{{
              draft.inspect_body !== snapshot.values.inspect_body
                ? '待保存 · 尚未生效'
                : draft.inspect_body
                  ? '含输入、输出、think_nya 与图片'
                  : '暂停记录 · 已有记录保留'
            }}</small>
          </Inspector>
        </div>
        <div data-view="guide" v-show="ui.page === 'guide'"><Guide /></div>
        <div data-view="data" v-show="ui.page === 'data'"><Library /></div>
        <div data-view="policy" v-show="ui.page === 'policy'"><Policy /></div>
        <div data-view="proactive" v-if="ui.page === 'proactive'"><Proactive /></div>
        <div data-view="lab" v-show="ui.page === 'lab'"><Lab /></div>
      </main>
      <div v-else class="empty">
        {{ ui.busy ? '正在连接安安酒馆…' : '暂时无法打开面板'
        }}<button v-if="!ui.busy" @click="sync()">重新连接</button>
      </div>
      <div v-if="ui.error" class="alert" role="alert">
        {{ ui.error
        }}<button class="plain" @click="ui.error = ''" aria-label="关闭提示"><Ico name="close" /></button>
      </div>
      <Transition
        ><div class="toast" v-if="ui.toast" role="status">{{ ui.toast }}</div></Transition
      >
    </div>
    <dialog class="review" ref="review" @cancel.prevent="close" :inert="ui.busy">
      <div class="pane-bar">
        <h2>检查变更 · {{ changes.length }}</h2>
        <button @click="close" class="plain" aria-label="关闭"><Ico name="close" /></button>
      </div>
      <div class="pad" v-if="snapshot">
        <p>
          已保存 · 全局{{ snapshot.values.mode }} ·
          {{
            snapshot.values.structured
              ? snapshot.values.force_reply
                ? '强制调用'
                : '自动选择'
              : '普通回复'
          }}
          · 小总结{{ snapshot.values.summaries }}
        </p>
        <p v-if="!changes.length">所有更改已保存。</p>
        <div v-for="c in changes" :key="c.key || c.name" class="diff">
          <div class="row">
            <h3>{{ c.name }}</h3>
            <button class="link" @click="c.undo"><Ico name="undo" />撤销此项</button>
          </div>
          <div class="pair">
            <div>
              <small>原配置</small>
              <pre>{{ display(c.before) }}</pre>
            </div>
            <div>
              <small>当前草稿</small>
              <pre>{{ display(c.after) }}</pre>
            </div>
          </div>
        </div>
      </div>
      <div class="pane-foot">
        <button
          class="link"
          v-if="changes.length"
          @click="ask('放弃全部未保存的修改？', () => Object.assign(draft, snapshot.values))"
        >
          放弃全部</button
        ><button class="primary end" @click="save" :disabled="!changes.length || ui.busy">
          保存全部更改
        </button>
      </div>
    </dialog>
    <dialog ref="prompt" @cancel.prevent="ui.confirm = null" class="prompt">
      <h2>确认操作</h2>
      <p>{{ ui.confirm?.text }}</p>
      <div class="tools">
        <button @click="ui.confirm = null">取消</button
        ><button @click="confirm" class="primary">确定</button>
      </div>
    </dialog>
  </MotionConfig>
</template>
