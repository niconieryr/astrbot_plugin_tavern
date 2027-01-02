<script setup>
import { computed, ref, watch, nextTick } from 'vue'
import { motion } from 'motion-v'
import Desk from './Desk.vue'
import GuideProfiles from './GuideProfiles.vue'
import {
  ui,
  go,
  lab,
  snapshot,
  draft,
  mods,
  guideParts,
  edits,
  guides,
  editingProfile,
  activeProfile,
  compareId,
  simulate,
  patch,
  patchBase,
  ask,
  enter,
  addEntry,
  moveEntry,
  removeEntry,
} from './store'
import { slots, afterChat, available, injectionsAfter, single } from './guide'

const query = ref(''),
  view = ref('full')
const titleInput = ref(),
  editor = ref(),
  book = ref(),
  catalogue = ref(),
  cursor = ref(-1)
const current = computed(() => mods.value.find((m) =>
  single(ui.module) ? m.slot === ui.module : m.id === ui.module,
))
const section = computed(
  () => current.value?.slot || (slots.includes(ui.module) ? ui.module : slots[0]),
)
const on = (m) => m.enabled !== false
const boundaries = (slot) => injectionsAfter(snapshot.value.injections, slot)
const active = computed(() => guideParts.value.filter(on))
const base = computed(() => edits.value?._bases?.[section.value])
const baseText = computed({
  get: () => base.value?.text || '',
  set: (text) => patchBase(section.value, { text }),
})
const groups = computed(() => {
  const term = query.value.trim().toLowerCase()
  return slots
    .map((slot) => ({
      slot,
      items: mods.value.filter(
        (m) =>
          m.slot === slot &&
          (!term ||
            [m.title, m.text, snapshot.value.slots[slot]].join(' ').toLowerCase().includes(term)),
      ),
    }))
    .filter(({ slot, items }) => !term || items.length || snapshot.value.slots[slot].includes(term)
      || edits.value?._bases?.[slot]?.text.toLowerCase().includes(term))
})
const siblings = computed(() => mods.value.filter((m) => m.slot === section.value))
const position = computed(() => siblings.value.indexOf(current.value))
const title = computed({
  get: () => current.value?.title || '',
  set: (v) => patch(current.value, 'title', v),
})
const text = computed({
  get: () => current.value?.text || '',
  set: (v) => {
    if (current.value) patch(current.value, 'text', v)
    else if (single(section.value) && v) addEntry(section.value, null, v)
  },
})
const titleError = computed(() => {
  if (!current.value) return ''
  const name = title.value
  if (!name.trim()) return '请填写词条标题。'
  if (name !== name.trim() || /[【】{}\x00-\x1f\x7f]/.test(name))
    return '标题不能包含首尾空格、【】或花括号。'
  return mods.value.some((m) => m !== current.value && m.title === name)
    ? '已有同名词条，请换一个标题。'
    : ''
})
async function add(slot, after) {
  select(addEntry(slot, after))
  await nextTick()
  titleInput.value?.select()
}
function remove() {
  const m = current.value
  const i = position.value
  ask('删除「' + (m.title || '未命名') + '」？保存前可以在变更中撤销。', () => {
    removeEntry(m)
    const remaining = mods.value.filter((v) => v.slot === m.slot)
    select(remaining[Math.min(i, remaining.length - 1)]?.id || m.slot)
  })
}
function move(m, slot, before) {
  if (!available(mods.value, slot, m.id)) return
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
  if (!dragging.value || !available(mods.value, slot, dragging.value)) return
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
function select(id) {
  ui.module = id
  ui.peek = false
  view.value = slots.includes(id) ? 'full' : 'part'
  query.value = ''
}
function compareProfiles() {
  const other = activeProfile.value.id !== editingProfile.value.id
    ? activeProfile.value
    : guides.value.profiles.find((p) => p.id !== editingProfile.value.id)
  compareId.value = other.id
  go('lab')
  ui.peek = true
  simulate(true)
}
watch(() => editingProfile.value?.id, () => {
  dragEnd()
  query.value = ''
  if (catalogue.value) catalogue.value.scrollTop = 0
})
function reveal() {
  catalogue.value?.querySelector('[aria-current]')?.scrollIntoView({ block: 'nearest' })
}
watch(
  () => ui.page,
  (page) => {
    if (page === 'guide') {
      query.value = ''
      nextTick(() => requestAnimationFrame(reveal))
    }
  },
)
watch(
  () => ui.module,
  (id) => {
    if (slots.includes(id)) view.value = 'full'
    query.value = ''
    nextTick(reveal)
  },
)
watch(
  () => current.value?.id,
  (id, old) => {
    if (!id) {
      view.value = 'full'
      if (old && ui.module === old) ui.module = slots[0]
    }
  },
)
watch([() => ui.module, () => editingProfile.value?.id, view], async () => {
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
</script>
<template>
  <div v-if="!edits" class="empty">
    词条记录无法解析，请修复插件配置中的 guide_entries。原记录已保留。
  </div>
  <GuideProfiles v-else />
  <Desk v-if="edits" name="guide" left="编辑" right="预览">
    <template #compact>
      <select aria-label="选择分类或词条" :value="single(section) ? section : ui.module" @change="select($event.target.value)">
        <template v-for="{ slot, items } in groups" :key="slot">
          <option v-if="single(slot)" :value="slot">{{ snapshot.slots[slot] }}{{ items.length ? '' : ' · 未填写' }}</option>
          <optgroup v-else :label="snapshot.slots[slot]">
            <option :value="slot">{{ snapshot.slots[slot] }} · 基础正文与补充词条</option>
            <option v-for="m in items" :value="m.id" :key="m.id">{{ m.title || '未命名' }}</option>
          </optgroup>
        </template>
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
          <span class="tag">{{ active.length }} / {{ guideParts.length }} 段</span>
        </div>
        <button
          v-if="draft.prompt_backend === 'SillyTavern'"
          class="link"
          @click="go('policy', 'backend')"
        >
          当前使用 SillyTavern，以下词条暂停注入 ↗
        </button>
        <input
          aria-label="搜索引导词条"
          type="search"
          v-model="query"
          placeholder="搜索标题、分类或正文"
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
            <button
              class="plain section-title"
              :aria-current="ui.module === slot || (single(slot) && section === slot) ? 'true' : null"
              @click="select(slot)"
            >
              {{ snapshot.slots[slot] }}
              <template v-if="!single(slot)">
                <span class="number">{{ items.length }}</span>
                <Ico
                  v-if="edits._bases?.[slot]?.text.trim()"
                  name="pen"
                  :class="on(edits._bases[slot]) ? 'base-on' : 'muted'"
                  :title="on(edits._bases[slot]) ? '已填写基础正文' : '基础正文已关闭'"
                />
              </template>
              <span v-else-if="!items.length" class="number">未填写</span>
              <span v-else-if="items[0].title !== snapshot.slots[slot]" class="number entry-name">{{ items[0].title }}</span>
            </button>
            <input
              v-if="single(slot) && items.length"
              type="checkbox"
              role="switch"
              :checked="on(items[0])"
              :aria-label="'启用' + snapshot.slots[slot]"
              @change="patch(items[0], 'enabled', $event.target.checked)"
            />
            <button
              v-if="!single(slot)"
              class="plain"
              :aria-label="'在' + snapshot.slots[slot] + '新增词条'"
              title="新增词条"
              @click="add(slot)"
            >
              <Ico name="plus" />
            </button>
          </div>
          <div
            v-for="m in single(slot) ? [] : items"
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
            <button @click="select(m.id)" :title="m.title" :class="{ muted: !on(m) }">
              <span class="number">{{ String(mods.indexOf(m) + 1).padStart(2, '0') }}</span><span
                class="entry-name"
                >{{ m.title || '未命名' }}</span
              >
            </button>
            <input
              type="checkbox"
              role="switch"
              :checked="on(m)"
              :aria-label="'启用' + m.title"
              @change="patch(m, 'enabled', $event.target.checked)"
            />
          </div>
          <button
            v-for="injection in query.trim() ? [] : boundaries(slot)"
            :key="injection.title"
            class="plain guide-boundary"
            @click="select(slot)"
            :title="injection.items.join('、')"
          >
            <Ico name="down" />{{ injection.title }}
          </button>
        </div>
        <div class="empty" v-if="!groups.length">未找到匹配的词条</div>
      </div>
      <label class="rail-bottom row"
        >全局酒馆开关<input
          type="checkbox"
          role="switch"
          v-model="draft.mode"
          true-value="开启"
          false-value="关闭"
      /></label>
    </template>
    <template #head>
      <input
        v-if="current"
        class="entry-title"
        aria-label="词条标题"
        ref="titleInput"
        v-model="title"
        maxlength="40"
        placeholder="词条标题"
        :aria-invalid="!!titleError"
      />
      <h2 v-else>{{ snapshot.slots[section] }}</h2>
      <button v-if="!single(section)" class="link add-entry" @click="add(section, current)">
        <Ico name="plus" />新增词条
      </button>
      <label v-if="current" class="inline end"
        >启用<input
          type="checkbox"
          role="switch"
          :checked="on(current)"
          @change="patch(current, 'enabled', $event.target.checked)"
      /></label>
    </template>
    <div v-if="!current && !single(section)" :key="section" class="pad guide-start">
      <button
        v-if="draft.prompt_backend === 'SillyTavern'"
        class="link"
        @click="go('policy', 'backend')"
      >
        当前使用 SillyTavern，词条暂停注入 ↗
      </button>
      <div class="row">
        <label for="guide-base">基础正文</label>
        <label class="inline">
          启用基础正文
          <input
            type="checkbox"
            role="switch"
            :disabled="!baseText.trim()"
            :checked="base?.enabled !== false"
            @change="patchBase(section, { enabled: $event.target.checked })"
          />
        </label>
      </div>
      <textarea
        id="guide-base"
        v-model="baseText"
        :placeholder="'填写「' + snapshot.slots[section] + '」的基础正文，可留空'"
        rows="6"
        spellcheck="false"
      />
      <div class="row hint wrap">
        <span>{{ base?.enabled === false ? '基础正文已关闭，补充词条仍按各自开关注入。' : '先注入基础正文，再按顺序追加已选内容。清空后只用补充词条。' }}</span>
        <span class="end">{{ Array.from(baseText).length.toLocaleString() }} 字</span>
      </div>
      <div class="row guide-options">
        <h3>补充词条</h3>
        <span class="hint">可多选 · 已选 {{ siblings.filter(on).length }} / {{ siblings.length }}</span>
      </div>
      <div class="row guide-option" v-for="m in siblings" :key="m.id">
        <button class="jump-link" :class="{ muted: !on(m) }" @click="select(m.id)">
          {{ m.title || '未命名' }}<Ico name="next" />
        </button>
        <input
          type="checkbox"
          role="switch"
          :checked="on(m)"
          :aria-label="'选用补充词条' + m.title"
          @change="patch(m, 'enabled', $event.target.checked)"
        />
      </div>
      <button class="guide-create" @click="add(section)">
        <Ico name="plus" />添加补充词条
      </button>
      <p class="hint">聊天记录之后依次注入{{ afterChat.map((slot) => snapshot.slots[slot]).join('、') }}。只发送正文。</p>
    </div>
    <div v-else class="editor">
      <p v-if="titleError" class="warning" role="alert">{{ titleError }}</p>
      <div v-if="current" class="entry-placement">
        <select
          :value="current.slot"
          aria-label="插入位置"
          @change="move(current, $event.target.value)"
        >
          <option v-for="slot in slots" :key="slot" :value="slot" :disabled="!available(mods, slot, current.id)">
            {{ snapshot.slots[slot] }}
          </option>
        </select>
        <div v-if="!single(section)" class="entry-order">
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
        <span class="hint" v-if="!current">本区仅一条，直接填写正文，留空不注入</span>
        <span class="hint" v-else>{{ single(section) ? '本区仅一条，' : '' }}仅注入正文，标题只供编辑时辨认</span>
        <button v-if="current" class="link delete-entry" @click="remove"><Ico name="trash" />删除词条</button>
      </div>
      <div v-if="single(section)" class="guide-inject">
        <p v-for="injection in boundaries(section)" :key="injection.title">
          ↓ {{ injection.title }} · {{ injection.items.join('、') }}
        </p>
        <p v-if="section === 'bridge' && !draft.split_memory" class="warning">
          已关闭记忆分离，自动召回内容保留在原消息中。
        </p>
      </div>
      <button v-else class="link" @click="select(section)">
        编辑「{{ snapshot.slots[section] }}」基础正文与补充选项 <Ico name="next" />
      </button>
      <p v-if="current && !on(current)" class="warning">已停用，保存后不参与组装。</p>
      <textarea
        ref="editor"
        v-model="text"
        id="bText"
        aria-label="词条正文"
        :placeholder="single(section) ? '填写' + snapshot.slots[section] + '正文' : '填写词条正文'"
        spellcheck="false"
        @click="follow"
        @keyup="follow"
        @blur="cursor = -1"
      />
      <div class="row hint wrap">
        <span>
          {{ snapshot.slots[section] }} · {{ Array.from(text).length.toLocaleString() }} 字
        </span>
      </div>
    </div>
    <template #result>
      <div class="pane-bar">
        <div class="switches">
          <button v-if="current" :aria-pressed="view === 'part'" @click="view = 'part'">
            本段
          </button>
          <button :aria-pressed="view === 'full'" @click="view = 'full'">完整预览</button>
        </div>
        <button v-if="guides.profiles.length > 1 && draft.prompt_backend !== 'SillyTavern'"
          class="link end" @click="compareProfiles">对比配置</button>
        <button class="link" @click="lab()"><Ico name="play" />查看组装</button>
      </div>
      <div ref="book" class="pad book">
        <template v-if="current && view === 'part'">
          <motion.button
            v-for="(line, i) in lines"
            :key="current.id + i"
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
            <small>{{ line.who }}</small><span>{{ line.body.trim() || '…' }}</span>
          </motion.button>
          <p v-if="!lines.length">填写正文后可预览。</p>
        </template>
        <template v-else>
          <p class="hint">按发送顺序显示正文。分类和词条标题仅供定位，自动注入内容以当轮资料为准。</p>
          <div class="guide-step" v-for="(slot, i) in slots" :key="slot">
            <button class="plain guide-step-name" @click="select(slot)">
              <span class="number">0{{ i + 1 }}</span
              >{{ snapshot.slots[slot] }}
              <span class="hint end">{{ active.filter((m) => m.slot === slot).length }} 段</span>
            </button>
            <div v-for="m in active.filter((m) => m.slot === slot)" :key="m.id">
              <button class="link" @click="select(m.id)">{{ m.title }} ↗</button>
              <div
                v-for="(line, i) in dialogue(m.text)"
                class="speech"
                :class="{ mine: line.who === '夏目安安' }"
                :key="i"
              >
                <small>{{ line.who }}</small><span>{{ line.body.trim() }}</span>
              </div>
            </div>
            <div v-for="injection in boundaries(slot)" :key="injection.title" class="guide-inject">
              <div class="row">
                <Ico name="down" /><strong>{{ injection.title }}</strong>
              </div>
              <p>{{ injection.items.join(' · ') }}</p>
              <p v-if="injection === snapshot.injections.memory && !draft.split_memory" class="warning">
                已关闭自动召回记忆分离
              </p>
            </div>
          </div>
        </template>
      </div>
    </template>
  </Desk>
</template>
