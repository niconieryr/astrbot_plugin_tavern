<script setup>
import { ref } from 'vue'

const examples = [
  {
    source: '关键词搜图',
    question: '安安，你也觉得琴吹紬的眉毛像腌萝卜吗？',
    tool: 'image_search',
    target: '轻音少女 琴吹紬 立绘',
    grid: '9 张候选中有其他角色，挑出穿校服的琴吹紬。',
    action: 'image_view',
    choice: '放大第 3 格，看清眉毛的形状。',
    reply: '……完了，吾辈现在也看成两片腌萝卜了',
  },
  {
    source: '网页取图',
    question: '安安，把这个角色页上芙莉莲拿法杖的立绘发给我。',
    tool: 'image_extract',
    target: '芙莉莲角色页链接',
    grid: '5 张配图中，第 2 格能看清法杖和完整立绘。',
    action: 'image_send',
    choice: '按本组组号和格号直接发送第 2 格，省去放大。',
    image: '芙莉莲持杖立绘',
    reply: '这张吧，连杖尖都没裁掉',
  },
]
const example = ref(examples[0])
</script>

<template>
  <div class="stack">
    <div class="switches" role="group" aria-label="找图方式">
      <button
        v-for="item in examples"
        :key="item.tool"
        :aria-pressed="example.tool === item.tool"
        @click="example = item"
      >
        {{ item.source }}
      </button>
    </div>
    <p class="hint">固定示例 · 不联网、不发消息。模块开关只控制对白，工具权限由搜图插件管理。</p>
    <div class="speech"><span>{{ example.question }}</span></div>
    <div class="result-box stack" aria-live="polite">
      <div class="row wrap">
        <h3>安安看到的拼图</h3>
        <span class="tag end">仅本轮可见</span>
      </div>
      <div>
        <code>{{ example.tool }}</code>
        <p>{{ example.target }} · {{ example.grid }}</p>
      </div>
      <div>
        <code>{{ example.action }}</code>
        <p>{{ example.choice }}</p>
      </div>
    </div>
    <div class="speech mine">
      <small>QQ 收到{{ example.image ? '一张图和正文' : '正文，未发图' }}</small>
      <span v-if="example.image"><Ico name="photo" /> {{ example.image }}</span>
      <span>{{ example.reply }}</span>
    </div>
  </div>
</template>
