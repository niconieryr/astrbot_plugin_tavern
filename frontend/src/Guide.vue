<script setup>
import { computed, ref, watch, nextTick } from 'vue'
import { motion } from 'motion-v'
import Desk from './Desk.vue'
import ImageExample from './ImageExample.vue'
import {
  ui,
  go,
  lab,
  snapshot,
  draft,
  mods,
  edits,
  source,
  patch,
  ask,
  enter,
  addEntry,
  moveEntry,
  removeEntry,
} from './store'
import { boundaries, slots } from './guide'
const query = ref(''),
  part = ref('text'),
  view = ref('part'),
  sample = ref('图片')
const titleInput = ref(),
  editor = ref(),
  book = ref(),
  catalogue = ref(),
  cursor = ref(-1)
const current = computed(() => mods.value.find((m) => m.id === ui.module) || mods.value[0])
const media = computed(() => current.value.id === 'media_guide')
const demo = computed(() => {
  if (current.value.id === 'image_lookup') return '找图示例'
  if (media.value) return '摘要示例'
  return current.value.before_tool ? '分条示例' : ''
})
const field = computed(() => (current.value.before_tool ? part.value : 'text'))
const text = computed({
  get: () => source(current.value, field.value),
  set: (v) => patch(current.value, field.value, v),
})
const on = (m) => edits.value[m.id]?.enabled !== false
const reason = computed(() => {
  const skip = {}
  for (const m of [...snapshot.value.modules].reverse()) {
    if (!on(m)) skip[m.id] = '已关闭'
    else if (['structured', 'summary', 'chapter'].includes(m.need) && !draft.structured)
      skip[m.id] = '需开启结构化回复'
    else if (m.need === 'summary' && draft.summaries === '关闭') skip[m.id] = '小总结已关闭'
    else if (m.need === 'chapter' && (!draft.chapters || draft.archive === '关闭'))
      skip[m.id] = '需开启阶段总结和归档'
    else if (m.children?.every((k) => skip[k])) skip[m.id] = '组内无生效内容'
  }
  for (const m of mods.value) if (m.custom && !on(m)) skip[m.id] = '已关闭'
  return skip
})
const active = computed(() => mods.value.filter((m) => !reason.value[m.id]))
const groups = computed(() => {
  const term = query.value.trim().toLowerCase()
  return slots
    .map((slot) => ({
      slot,
      items: mods.value.filter(
        (m) =>
          m.slot === slot &&
          (!term ||
            [m.title, m.group, snapshot.value.slots[slot], source(m), source(m, 'before_tool')]
              .join(' ')
              .toLowerCase()
              .includes(term)),
      ),
    }))
    .filter((g) => !term || g.items.length)
})
const siblings = computed(() => mods.value.filter((m) => m.slot === current.value.slot))
const position = computed(() => siblings.value.indexOf(current.value))
const title = computed({
  get: () => current.value.title,
  set: (v) => patch(current.value, 'title', v),
})
const titleError = computed(() => {
  if (!current.value.custom) return ''
  const name = title.value
  if (!name.trim()) return '请填写词条标题。'
  if (name !== name.trim() || /[【】{}\x00-\x1f\x7f]/.test(name))
    return '标题不能包含首尾空格、【】或花括号。'
  return mods.value.some((m) => m !== current.value && m.title === name)
    ? '已有同名词条，请换一个标题。'
    : ''
})
async function add() {
  select(addEntry(current.value))
  await nextTick()
  titleInput.value?.select()
}
function remove() {
  const m = current.value
  const i = mods.value.indexOf(m)
  ask('删除「' + (m.title || '未命名') + '」？保存前可以在变更中撤销。', () => {
    removeEntry(m)
    select(mods.value[Math.min(i, mods.value.length - 1)].id)
  })
}
function move(m, slot, before) {
  moveEntry(m, slot, before)
  query.value = ''
  select(m.id)
  nextTick(reveal)
}
function reorder(i) {
  const others = siblings.value.filter((m) => m !== current.value)
  move(current.value, current.value.slot, others[i]?.id)
}
const dragging = ref(null),
  marker = ref('')
function dragStart(e, m) {
  dragging.value = m.id
  e.dataTransfer.effectAllowed = 'move'
  e.dataTransfer.setData('application/x-tavern-entry', m.id)
}
function dragEnd() {
  dragging.value = null
  marker.value = ''
}
function dragOver(e, slot, target) {
  if (!dragging.value) return
  e.preventDefault()
  e.dataTransfer.dropEffect = 'move'
  const box = e.currentTarget.getBoundingClientRect()
  const after = target && e.clientY > box.top + box.height / 2
  marker.value = target ? target.id + (after ? '-after' : '-before') : slot
  if (e.type !== 'drop') return
  const m = mods.value.find((m) => m.id === dragging.value)
  const anchor = after ? mods.value[mods.value.indexOf(target) + 1] : target
  if (m && m !== target) move(m, slot, anchor?.id)
  dragEnd()
}
const sampleData = {
  图片: [
    '看我新拍的猫！',
    '等下，窗户上那两只耳朵是谁的？',
    '橘猫趴在窗台上，玻璃里映着一对黑色猫耳。',
    '看到倒影时有点惊喜。',
  ],
  视频: [
    '这段你看完没',
    '它是不是把自己吓到了啊。',
    '猫跳到琴键上，响了一声，随后停住不动。',
    '它愣住的那一下比琴声好笑。',
  ],
  音频: [
    '听听最后那几秒',
    '刚想说雨停了，结果又来一下。',
    '雨声渐弱，静了两秒，最后响起一声闷雷。',
    '最后那声雷吓了吾辈一跳。',
  ],
}
function dialogue(v) {
  const msgs = []
  let offset = 0
  for (const line of v.split('\n')) {
    const m = line.match(/^\s*\|([^|]+)\|(.*)$/)
    if (m || (!msgs.length && line.trim()))
      msgs.push({ who: m?.[1] || '引导', body: m?.[2] ?? line, offset })
    else if (msgs.length) msgs.at(-1).body += '\n' + line
    offset += line.length + 1
  }
  return msgs
}
const lines = computed(() => dialogue(text.value))
const full = (m) =>
  dialogue(
    source(m) +
      (m.before_tool && draft.intermediate_reply ? '\n\n' + source(m, 'before_tool') : ''),
  )
function select(id) {
  ui.module = id
  ui.peek = false
  view.value = 'part'
}
function reveal() {
  const target = catalogue.value?.querySelector('[aria-current]')
  target?.scrollIntoView({ block: 'nearest' })
}
watch(
  () => ui.module,
  () => {
    part.value = 'text'
    view.value = 'part'
    query.value = ''
    nextTick(reveal)
  },
)
watch(
  () => ui.page,
  (p) => {
    if (p !== 'guide') return
    if (!groups.value.some(({ items }) => items.includes(current.value))) query.value = ''
    nextTick(() => requestAnimationFrame(reveal))
  },
)
watch(
  () => current.value.id,
  (id) => {
    ui.module = id
  },
)
watch([() => current.value.id, field, view], async () => {
  cursor.value = -1
  await nextTick()
  if (book.value) {
    book.value.scrollTop = 0
    enter(book.value)
  }
  if (editor.value) editor.value.scrollTop = 0
})
function locate(i, focus) {
  cursor.value = i
  if (focus) {
    editor.value.focus()
    const pos = lines.value[i].offset
    editor.value.setSelectionRange(pos, pos)
    editor.value.scrollTop = Math.max(
      0,
      (editor.value.scrollHeight * pos) / Math.max(1, text.value.length) - 100,
    )
  } else
    book.value?.querySelector('[data-speech="' + i + '"]')?.scrollIntoView({ block: 'nearest' })
}
function follow() {
  if (view.value === 'part')
    locate(
      lines.value.findLastIndex((m) => m.offset <= editor.value.selectionStart),
      false,
    )
}
function reset() {
  const m = current.value,
    k = field.value
  ask('恢复「' + m.title + '」当前这段的默认对白？开关和其他段落将保留。', () => patch(m, k, m[k]))
}
</script>
<template>
  <div v-if="!edits" class="empty">
    模块修改记录无法解析，请修复插件配置中的 b_edits。原记录已保留。
  </div>
  <Desk v-else name="guide" left="编辑" right="预览">
    <template #compact>
      <select aria-label="选择引导模块" :value="ui.module" @change="select($event.target.value)">
        <optgroup v-for="{ slot, items } in groups" :key="slot" :label="snapshot.slots[slot]">
          <option v-for="m in items" :value="m.id" :key="m.id">{{ m.title || '未命名' }}</option>
        </optgroup>
      </select>
      <label class="inline"
        >全局<input
          type="checkbox"
          role="switch"
          v-model="draft.mode"
          true-value="开启"
          false-value="关闭"
      /></label>
    </template>
    <template #rail>
      <div class="rail-top stack">
        <div class="row">
          <h2>引导词条</h2>
          <span class="tag">{{ active.length }} / {{ mods.length }}</span>
        </div>
        <input
          aria-label="搜索引导模块"
          type="search"
          v-model="query"
          placeholder="搜索标题、分组或对白"
        />
      </div>
      <div ref="catalogue" class="rail-list">
        <div v-for="{ slot, items } in groups" :key="slot">
          <div
            class="cap slot-cap"
            :class="{ dropping: marker === slot }"
            @dragover="dragOver($event, slot)"
            @drop="dragOver($event, slot)"
          >
            {{ snapshot.slots[slot] }}
            <span v-if="!items.length">空</span>
          </div>
          <div
            v-for="m in items"
            :key="m.id"
            class="module-row"
            :class="{
              dragging: dragging === m.id,
              'drop-before': marker === m.id + '-before',
              'drop-after': marker === m.id + '-after',
            }"
            :draggable="!query.trim()"
            @dragstart="dragStart($event, m)"
            @dragend="dragEnd"
            @dragover="dragOver($event, slot, m)"
            @drop="dragOver($event, slot, m)"
            :aria-current="m === current ? 'true' : null"
          >
            <span v-if="!query.trim()" class="grip" title="拖动排序，放到位置标题可移到该区末尾"
              ><Ico name="grip"
            /></span>
            <button
              @click="select(m.id)"
              :title="reason[m.id] || m.group + ' · ' + m.title"
              :class="{ muted: reason[m.id] }"
            >
              <span class="number">{{ String(mods.indexOf(m) + 1).padStart(2, '0') }}</span
              ><span class="entry-name">{{ m.title || '未命名' }}</span>
              <Ico v-if="m.custom" name="pen" /><i
                class="changed"
                v-else-if="
                  edits[m.id]?.text !== undefined || edits[m.id]?.before_tool !== undefined
                "
              ></i>
            </button>
            <input
              type="checkbox"
              role="switch"
              :checked="on(m)"
              :aria-label="'启用' + m.title"
              @change="patch(m, 'enabled', $event.target.checked)"
            />
          </div>
        </div>
        <div class="empty" v-if="!groups.length">未找到匹配的词条</div>
      </div>
      <label class="rail-bottom row"
        >全局猫神引导<input
          type="checkbox"
          role="switch"
          v-model="draft.mode"
          true-value="开启"
          false-value="关闭"
      /></label>
    </template>
    <template #head>
      <input
        v-if="current.custom"
        class="entry-title"
        aria-label="词条标题"
        ref="titleInput"
        v-model="title"
        maxlength="40"
        placeholder="词条标题"
        :aria-invalid="!!titleError"
      />
      <h2 v-else>{{ current.title }}</h2>
      <button class="link add-entry" @click="add" title="在当前词条后新增">
        <Ico name="plus" />新增词条
      </button>
      <label class="inline end"
        >启用<input
          type="checkbox"
          role="switch"
          :checked="on(current)"
          @change="patch(current, 'enabled', $event.target.checked)"
      /></label>
    </template>
    <div class="editor">
      <p v-if="titleError" class="warning" role="alert">{{ titleError }}</p>
      <div class="entry-placement">
        <select
          :value="current.slot"
          aria-label="插入位置"
          @change="move(current, $event.target.value)"
        >
          <option v-for="slot in slots" :key="slot" :value="slot">
            {{ snapshot.slots[slot] }}
          </option>
        </select>
        <div class="entry-order">
          <button
            class="plain"
            title="上移"
            aria-label="上移"
            :disabled="!position"
            @click="reorder(position - 1)"
          >
            <Ico name="up" />
          </button>
          <select
            :value="position"
            aria-label="区内顺序"
            @change="reorder(Number($event.target.value))"
          >
            <option v-for="(m, i) in siblings" :key="m.id" :value="i">
              {{ i + 1 }} / {{ siblings.length }}
            </option>
          </select>
          <button
            class="plain"
            title="下移"
            aria-label="下移"
            :disabled="position === siblings.length - 1"
            @click="reorder(position + 1)"
          >
            <Ico name="down" />
          </button>
        </div>
      </div>
      <div class="row wrap">
        <span class="hint"
          >{{ current.group }} ·
          {{ current.slot === 'tail' ? '作为接话，仅发送正文' : '随正文发送标题' }}</span
        >
        <button v-if="current.custom" class="link delete-entry" @click="remove">
          <Ico name="trash" />删除词条
        </button>
        <button v-else class="link" @click="reset"><Ico name="undo" />恢复本段</button>
      </div>
      <div v-if="current.before_tool" class="row wrap">
        <div class="switches">
          <button
            v-for="[k, label] in [
              ['text', '日常分条'],
              ['before_tool', '工具前接话'],
            ]"
            :aria-pressed="part === k"
            @click="part = k"
            :key="k"
          >
            {{ label }}
          </button>
        </div>
        <button class="link" @click="go('policy', 'reply')">
          {{ draft.say_interval_ms }} ms ↗
        </button>
      </div>
      <p
        v-if="reason[current.id] || (field === 'before_tool' && !draft.intermediate_reply)"
        class="warning"
      >
        {{ reason[current.id] || '未允许工具前接话' }}，可继续编辑。
      </p>
      <textarea
        ref="editor"
        v-model="text"
        id="bText"
        aria-label="当前模块对白"
        placeholder="填写引导正文，或以 |小猫之神| 开始一段对白"
        maxlength="8000"
        spellcheck="false"
        @click="follow"
        @keyup="follow"
        @blur="cursor = -1"
      />
      <div class="row hint wrap">
        <span
          >{{ edits[current.id]?.[field] !== undefined ? '自定义' : '内置' }} ·
          {{ Array.from(text).length }} / 8,000 字</span
        ><span :class="{ warning: Array.from(draft.b_edits).length > 32000 }"
          >修改记录 {{ Array.from(draft.b_edits).length.toLocaleString() }} / 32,000</span
        >
      </div>
    </div>
    <template #result>
      <div class="pane-bar">
        <div class="switches">
          <button
            v-for="[k, name] in [
              ['part', '本段'],
              ['full', '完整预览'],
              ...(demo ? [['demo', demo]] : []),
            ]"
            :key="k"
            :aria-pressed="view === k"
            @click="view = k"
          >
            {{ name }}
          </button>
        </div>
        <button class="link end" @click="lab()"><Ico name="play" />查看组装</button>
      </div>
      <div ref="book" class="pad book">
        <template v-if="view === 'part'">
          <motion.button
            v-for="(line, i) in lines"
            :key="current.id + field + i"
            class="speech"
            :class="{ mine: line.who === '夏目安安', selected: i === cursor }"
            :data-speech="i"
            :initial="{ opacity: 0, x: line.who === '夏目安安' ? 12 : -12 }"
            :animate="{ opacity: 1, x: 0 }"
            :transition="{
              type: 'spring',
              stiffness: 390,
              damping: 27,
              delay: Math.min(i, 5) * 0.038,
            }"
            @click="locate(i, true)"
          >
            <small>{{ line.who }}</small
            ><span>{{ line.body.trim() || '…' }}</span>
          </motion.button>
          <p v-if="!lines.length">本段不能为空，暂时停用请关闭模块。</p>
        </template>
        <template v-else-if="view === 'full'">
          <p>按带示例的群聊展示。点击段名返回编辑。</p>
          <div v-for="(label, slot) in boundaries" :key="slot">
            <div v-for="m in active.filter((m) => m.slot === slot)" :key="m.id">
              <button class="link" @click="select(m.id)">{{ m.title }} ↗</button>
              <div
                v-for="(line, i) in full(m)"
                class="speech"
                :class="{ mine: line.who === '夏目安安' }"
                :key="i"
              >
                <small>{{ line.who }}</small
                ><span>{{ line.body.trim() }}</span>
              </div>
            </div>
            <div class="separator">{{ label }}</div>
          </div>
        </template>
        <ImageExample v-else-if="current.id === 'image_lookup'" />
        <div v-else class="stack">
          <p>固定示例 · 仅模拟开启后的呈现</p>
          <template v-if="media">
            <div class="switches">
              <button
                v-for="(_, k) in sampleData"
                :key="k"
                :aria-pressed="sample === k"
                @click="sample = k"
              >
                {{ k }}
              </button>
            </div>
            <div class="speech">
              <span>{{ sampleData[sample][0] }}</span>
            </div>
            <div class="speech mine">
              <span>{{ sampleData[sample][1] }}</span>
            </div>
            <h3>{{ sample }}描述</h3>
            <p>{{ sampleData[sample][2] }}</p>
            <h3>安安的感受</h3>
            <p>{{ sampleData[sample][3] }}</p>
            <p>描述进入原件索引，感受随工具摘要回放。QQ 只收到正文。</p>
          </template>
          <template v-else>
            <div class="speech">
              <span>{{ part === 'text' ? '我刚刚十连出了三个金。' : '今天几点开服？' }}</span>
            </div>
            <template v-if="part !== 'text'">
              <div v-if="draft.intermediate_reply" class="speech mine">
                <span>我翻一下公告。</span>
              </div>
              <div class="separator">
                {{ draft.intermediate_reply ? '同时查询公告' : '静默查询公告' }}
              </div>
            </template>
            <div
              v-for="(v, i) of part === 'text'
                ? ['？', '你再说一遍？', '滚出去']
                : ['九点', '补偿倒是比上回多了点']"
              :key="v"
            >
              <div v-if="i" class="separator">最短间隔 {{ draft.say_interval_ms }} ms</div>
              <div class="speech mine">
                <span>{{ v }}</span>
              </div>
            </div>
          </template>
        </div>
      </div>
    </template>
  </Desk>
</template>
