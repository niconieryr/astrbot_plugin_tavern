<script setup>
import { onMounted, watch, ref } from 'vue'
import { remember, preference } from './store'
import { attachInspector } from './inspector'
import { ui, snapshot, go, guides, selectProfile } from './store'
let view
onMounted(() => {
  view = attachInspector(go, guides, selectProfile)
  view.activate(ui.page === 'trace')
})
watch(
  () => ui.page,
  (p) => {
    view.activate(p === 'trace', ui.traceTarget)
    ui.traceTarget = null
  },
)
watch(
  () => snapshot.value,
  (next, prev) => view.reload(next.values.inspect_body !== prev.values.inspect_body),
)
const width = ref(Math.max(28, Math.min(50, Number(preference('inspector', 35)) || 35)))
function resize(v) {
  width.value = Math.round(Math.max(28, Math.min(50, v)))
  remember('inspector', width.value)
}
function drag(e) {
  if (e.currentTarget.hasPointerCapture(e.pointerId)) resize((1 - e.clientX / window.innerWidth) * 100)
}
</script>
<template>
  <div class="trace-host" :style="{ '--trace-width': width + 'vw' }">
    <section id="inspector" hidden aria-label="上下文透视" tabindex="-1">
      <article class="room-index">
        <div class="row">
          <h2>会话<span id="roomCount"></span></h2>
          <button
            class="lens-icon"
            id="refreshTraces"
            data-icon="refresh"
            title="刷新会话"
            aria-label="刷新会话"
          ></button>
        </div>
        <label class="lens-search" data-icon="search"
          ><input
            id="roomSearch"
            type="search"
            placeholder="搜索名称或号码"
            aria-label="搜索会话名称或号码"
        /></label>
        <div class="lens-filters">
          <button data-kind="" aria-pressed="true">全部</button
          ><button data-kind="group" aria-pressed="false">群聊</button
          ><button data-kind="private" aria-pressed="false">私聊</button>
        </div>
        <div id="roomList" role="group" aria-label="会话列表"></div>
        <div class="account"></div>
        <div class="record-slot"><slot /></div>
      </article>
      <article class="chat-window">
        <div class="row chat-head">
          <button id="roomBack" class="lens-icon" data-icon="back" aria-label="选择会话"></button>
          <div class="chat-heading">
            <h2><span id="roomTitle">对话记录</span><span id="roomType"></span></h2>
            <p id="roomMeta"></p>
          </div>
          <div class="actions">
            <span id="liveChat" role="status">正在同步</span>
            <button
              class="lens-icon"
              id="findInChat"
              data-icon="search"
              title="搜索已加载的消息"
              aria-label="搜索消息"
            ></button>
            <button
              class="lens-icon"
              id="lensInfo"
              data-icon="panel"
              title="本轮透视"
              aria-label="显示或隐藏本轮透视"
            ></button>
          </div>
        </div>
        <div id="chatFind" hidden>
          <input
            placeholder="搜索已加载的昵称、正文、摘要…"
            type="search"
            aria-label="搜索已加载的消息"
          /><span></span><button class="lens-icon" data-icon="close" aria-label="关闭搜索"></button>
        </div>
        <div id="chatScroll" tabindex="0" aria-label="对话记录">
          <button id="older" hidden>加载更早的对话</button>
          <div id="chatFeed"></div>
        </div>
        <button id="jump" hidden>回到最新 ↓</button>
        <div class="chat-foot">
          <span data-icon="pointer">点击安安的回复查看当轮请求</span
          ><button id="showNotes" aria-pressed="true" data-icon="note">小总结与留言</button>
        </div>
      </article>
      <article id="peek">
        <div
          class="handle inspector-handle"
          role="separator"
          aria-orientation="vertical"
          aria-label="调整请求检查器宽度"
          :aria-valuenow="width"
          aria-valuemin="28"
          aria-valuemax="50"
          tabindex="0"
          @pointerdown="(e) => e.currentTarget.setPointerCapture(e.pointerId)"
          @pointermove="drag"
          @dblclick="resize(35)"
          @keydown.left.prevent="resize(width + 2)"
          @keydown.right.prevent="resize(width - 2)"
        ></div>
        <div class="row peek-head">
          <h2 data-icon="orbit">请求检查器</h2>
          <button id="closePeek" data-icon="close" class="lens-icon" aria-label="收起透视"></button>
        </div>
        <div id="peekContent"></div>
      </article>
    </section>
    <dialog id="turnDialog" aria-labelledby="turnTitle">
      <div class="drawer-head">
        <h2 id="turnTitle"><Ico name="orbit" />本轮透视</h2>
        <span id="turnCount"></span>
        <label class="request-search">
          <Ico name="search" />
          <input
            id="turnSearch"
            type="search"
            placeholder="搜索消息、引导、工具"
            aria-label="搜索本轮"
          />
          <kbd>/</kbd>
        </label>
        <button id="closeTurn" aria-label="关闭本轮请求" autofocus><Ico name="close" /></button>
      </div>
      <div id="drawerBody">
        <aside id="requestRail"></aside>
        <section id="requestMain">
          <div id="detailView" class="trace-content"></div>
          <div id="requestReport" hidden>
            <div id="turnStats"></div>
            <div id="report"></div>
          </div>
        </section>
      </div>
      <section id="turnHits" class="trace-content" hidden></section>
    </dialog>
    <dialog id="photoDialog" aria-labelledby="photoLabel">
      <div class="row">
        <strong id="photoLabel"></strong
        ><button id="photoClose" data-icon="close" aria-label="关闭图片"></button>
      </div>
      <div id="photoFrame"><img alt="" /><span role="status"></span></div>
      <div class="photo-actions">
        <button data-icon="back" id="photoPrev" aria-label="上一张"></button><span></span
        ><button data-icon="next" id="photoNext" aria-label="下一张"></button>
      </div>
    </dialog>
  </div>
</template>
