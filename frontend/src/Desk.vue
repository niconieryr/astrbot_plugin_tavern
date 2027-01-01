<script setup>
import { ref, computed, watch, onMounted, onBeforeUnmount } from 'vue'
import { ui, preference, remember } from './store'
const props = defineProps({ name: String, left: String, right: String, wide: Boolean })
const area = ref(),
  hidden = ref(false),
  focus = ref(false),
  width = ref(Number(preference(props.name, props.name === 'guide' ? 44 : 49)))
const percent = computed(() => Math.min(60, Math.max(32, width.value || 45)))
const size = ref(1280)
let ro
onMounted(() => {
  ro = new ResizeObserver(([e]) => {
    if (e.contentRect.width) size.value = e.contentRect.width
  })
  ro.observe(area.value)
})
onBeforeUnmount(() => ro.disconnect())
const slim = computed(() => size.value < 960)
const mobile = computed(() => size.value < 735)
defineExpose({
  showResult() {
    focus.value = false
    if (mobile.value) ui.peek = true
  },
})
function resize(e) {
  if (!e.currentTarget.hasPointerCapture(e.pointerId)) return
  const end = area.value.getBoundingClientRect().right
  width.value = Math.round(
    ((end - e.clientX) * 100) / (size.value - area.value.querySelector('.rail').offsetWidth),
  )
  width.value = percent.value
}
watch(width, () => remember(props.name, percent.value))
watch(
  () => ui.page,
  () => (focus.value = false),
)
</script>
<template>
  <div
    class="desk"
    ref="area"
    :class="{
      slim,
      mobile,
      previewing: ui.peek,
      fold: !mobile && (hidden || focus),
      focus: !mobile && focus,
    }"
    :style="{ '--portion': percent + 'fr', '--rest': 100 - percent + 'fr' }"
  >
    <div class="compact-nav">
      <slot name="compact" />
      <div v-if="mobile" class="switches">
        <button :aria-pressed="!ui.peek" @click="ui.peek = false">{{ left }}</button
        ><button :aria-pressed="ui.peek" @click="ui.peek = true">{{ right }}</button>
      </div>
    </div>
    <div class="rail"><slot name="rail" /></div>
    <section class="work">
      <div class="pane-bar">
        <button
          class="plain fold-nav"
          @click="hidden = !hidden"
          title="收起或展开目录"
          aria-label="切换目录"
        >
          <Ico name="panel" />
        </button>
        <slot name="head" />
        <button
          class="plain fold-side"
          @click="focus = !focus"
          :title="focus ? '恢复分栏' : '专注编辑'"
          aria-label="切换专注编辑"
        >
          <Ico :name="focus ? 'back' : 'next'" />
        </button>
      </div>
      <slot />
    </section>
    <div
      class="handle"
      role="separator"
      tabindex="0"
      aria-label="调整右栏宽度"
      aria-orientation="vertical"
      :aria-valuenow="percent"
      aria-valuemin="32"
      aria-valuemax="60"
      @pointerdown="(e) => e.currentTarget.setPointerCapture(e.pointerId)"
      @pointermove="resize"
      @dblclick="width = 45"
      @keydown.left.prevent="width = Math.min(60, percent + 2)"
      @keydown.right.prevent="width = Math.max(32, percent - 2)"
    ></div>
    <section class="side"><slot name="result" /></section>
  </div>
</template>
