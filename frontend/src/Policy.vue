<script setup>
import { ref, computed, shallowRef, watch } from 'vue'
import SessionPicker from './SessionPicker.vue'
import PresetList from './PresetList.vue'
import { bridge } from './common'
import Desk from './Desk.vue'
import Rows from './Rows.vue'
import Report from './Report.vue'
import {
  go,
  lab,
  ui,
  draft,
  fields,
  snapshot,
  edits,
  run,
  runError,
  running,
  test,
  simulate,
} from './store'
const pages = { backend: '提示词组装', preset: '酒馆预设', reply: '回复与工具', dialogue: '传话筒', history: '历史与记忆', budget: '清洗与预算', sessions: '会话开关' }
const desk = ref()
const presetPage = computed(() => ui.policy === 'preset')
const entry = shallowRef(null)
watch(presetPage, () => { ui.peek = false })
const sessions = shallowRef(new Map())
const stSessions = shallowRef(new Map())
function stLabel(origin) {
  const item = stSessions.value.get(origin)
  const kind = String(origin).includes(':GroupMessage:') ? '群聊' : '私聊'
  return kind + ' · ' + (item?.alias || item?.name || String(origin).split(':').at(-1))
}
function label(origin) {
  const item = sessions.value.get(origin)
  return item?.alias || item?.name || String(origin).split(':').at(-1)
}
const sample = ref('你回来啦？窗边的位置给你留着呢，快过来坐。')
const emotion = ref('neutral')
const image = ref('')
const notice = ref('')
const drawing = ref(false)
async function previewCard() {
  if (drawing.value) return
  drawing.value = true
  notice.value = image.value = ''
  try {
    const data = await bridge.apiPost('dialogue', { text: sample.value, emotion: emotion.value })
    if (data.image) image.value = 'data:image/jpeg;base64,' + data.image
    else notice.value = '这段内容会保留为文字。试试较短的对白，去掉网址、代码块或特殊表情。'
  } catch {
    notice.value = '预览失败，请检查中文字体和立绘素材后重试。'
  } finally {
    drawing.value = false
  }
}
const info = {
  structured: '启用后由 say 逐条发言，只有正文会发到 QQ。关闭后允许纯文本回复。',
  force_reply: '强制模式要求 Gemini 每步选择工具，允许先执行搜索等操作。',
  intermediate_reply: '等待耗时工具时可以先发一句，最终回复仍按顺序发送。',
  say_interval_ms: '每个会话独立排队，取值 500–60000 毫秒。',
  url_context_proxy_port: '仅供回放页向 Google 查询跳转地址。0 为直连，也可填本机 HTTP 代理端口。',
  summaries: '最终回复可附留言。小总结参与归档，工具调用单独记摘要。',
  chapters: '优先随回复生成。开启持久化账本后，缺失的批次由当前会话模型在后台补生成，会增加模型用量。',
  replay: '保留消息首次入账时的时间和群名。',
  ledger: '普通快照每会话最多 128 条，保留 30 天。阶段总结独立保存至手动清除。关闭后暂停读写和后台补生成。',
  split_memory: '将临时记忆和规则分开，重复内容只保留一份。',
  delta: '仅同步背景与规则变化。关闭后在末尾再次附上全部生效内容。',
  director: '放在同步区，不进入历史快照。',
}
const quotas = ['history_budget', 'tool_budget', 'memory_budget']
const archiveInfo = computed(() => {
  const sizes = { 短: [2, 4], 标准: [4, 8], 高: [8, 12], 超高: [12, 16] }[draft.archive]
  return sizes
    ? '归档时保留最近 ' + sizes[0] + ' 轮，更早的对话每 ' + sizes[1] + ' 轮归档一次。'
    : '不额外归档，仍按近期对话预算取舍。'
})
const target = ref('群'),
  number = ref(''),
  override = ref('跟随')
const route = computed(() => {
  const key = target.value + ':' + number.value
  for (const l of draft.routes.split('\n')) {
    const [name, mode] = l.replace('：', ':').split('=')
    if (number.value && name?.trim() === key) return mode?.trim()
  }
  return '跟随'
})
const order = computed(() => [
  ['管理员命令', override.value],
  ['会话指定', route.value],
  ['全局开关', draft.mode],
])
const toggles = computed(() =>
  ui.policy === 'history'
    ? ['archive', 'ledger', 'split_memory', 'delta', 'director']
    : draft.structured
      ? [
          'structured',
          'force_reply',
          'intermediate_reply',
          'say_interval_ms',
          'summaries',
          'chapters',
          'replay',
          'url_context_proxy_port',
        ]
      : ['structured', 'url_context_proxy_port'],
)
const commands = {
  ST: '当前聊天使用 SillyTavern',
  常驻: '保留当前聊天的酒馆页面',
  取消常驻: '恢复普通回收规则',
  状态: '查看开关和最近统计',
  开启: '当前聊天开启',
  关闭: '当前聊天关闭',
  跟随: '恢复后台设置',
  重建账本: '刷新设定与时间快照',
  清除归档: '清除酒馆摘要、话题快照和回放缓存',
}
function budget() {
  test.demo = true
  simulate()
}
</script>
<template>
  <Desk ref="desk" name="policy" :left="presetPage ? '条目' : '配置'" :right="presetPage ? '详情' : '检查'">
    <template #compact
      ><select aria-label="策略" v-model="ui.policy">
        <option v-for="(n, k) of pages" :key="k" :value="k">{{ n }}</option>
      </select></template
    >
    <template #rail>
      <div class="rail-top"><h2>运行策略</h2></div>
      <div class="rail-list">
        <button
          class="item"
          v-for="(name, k) in pages"
          :key="k"
          :aria-current="ui.policy === k ? 'page' : null"
          @click="ui.policy = k"
        >
          <Ico :name="{ backend: 'sparkle', preset: 'layers', reply: 'chat', dialogue: 'photo', history: 'book', budget: 'chart', sessions: 'users' }[k]" />{{
            name
          }}
        </button>
      </div>
      <div class="rail-bottom stack">
        <h3>当前已保存</h3>
        <p>
          全局{{ snapshot.values.mode }} · {{ snapshot.values.prompt_backend }} · {{ snapshot.values.structured ? '结构化回复' : '普通回复' }}
        </p>
      </div>
    </template>
    <template #head
      ><h2>{{ pages[ui.policy] }} <span v-if="presetPage" class="tag">只读</span></h2></template
    >
    <PresetList v-if="presetPage" v-model="entry" @open="desk.showResult()" />
    <div v-else class="pad stack" :key="ui.policy">
      <template v-if="ui.policy === 'backend'">
        <h3>已开启酒馆的会话默认使用</h3>
        <div class="switches">
          <button v-for="v in ['SillyTavern', '猫神引导']" :key="v"
            :aria-pressed="draft.prompt_backend === v" @click="draft.prompt_backend = v">{{ v }}</button>
        </div>
        <template v-if="draft.prompt_backend !== 'SillyTavern'">
          <p>默认使用 AstrBot 人设和内置引导。下面的设置仍适用于单独开启 SillyTavern 的会话。</p>
          <button class="jump-link" @click="go('guide')">编辑猫神引导<Ico name="next" /></button>
        </template>
        <h3>本机 SillyTavern</h3>
        <label class="row">本机端口<input type="number" v-model="draft.st_port" min="1" max="65535" /></label>
        <label>角色卡<input v-model="draft.st_character" maxlength="255" placeholder="留空跟随当前角色，或填角色名、文件名" /></label>
        <p>在酒馆网页选好对话补全预设和世界书，保存后下轮生效。角色卡留空时跟随当前角色，重名时请填完整的 .png 文件名。</p>
        <label class="row">跟随酒馆启用的扩展<input type="checkbox" role="switch" v-model="draft.st_extensions" /></label>
        <p>在酒馆网页安装和管理扩展。扩展可以读取对话正文、修改提示词，请只启用可信扩展。需要联网、读写存档或实际生成的功能受限。</p>
        <button class="jump-link" @click="ui.policy = 'preset'">查看当前预设条目<Ico name="next" /></button>
        <button v-if="draft.prompt_backend === 'SillyTavern'" class="primary" @click="lab('parts')">连接并预览</button>
        <SessionPicker v-model:sessions="stSessions" :label="stLabel" field="st_keep_chats" groups
          title="常驻会话" empty="未选择常驻会话。普通页面空闲 15 分钟后回收。" />
        <p>保存后会预加载已使用 SillyTavern 的当前对话。每个会话常驻一个页面，额外占用内存。切换对话后旧页面恢复普通回收规则。名单不改变会话开关或组装方式。</p>
      </template>
      <template v-else-if="ui.policy === 'dialogue'">
        <p>将安安的回复显示成立绘对话图。仅对已开启酒馆的 QQ 私聊生效，群聊和主动消息名单不变。</p>
        <SessionPicker v-model:sessions="sessions" :label="label" field="dialogue_chats"
          title="使用传话筒的私聊" empty="还没有选择私聊。名单为空时，回复保留为文字。" />
        <div class="result-box stack">
          <h3>引用与记忆</h3>
          <p>只有发到 QQ 的副本会变成图片。引用时按发送回执还原原文，真实照片照常识别。</p>
          <p>服务器最多保存 4000 条回执及对应原文，有效期 30 天。移除私聊后，已有回执仍可用于还原。</p>
        </div>
      </template>
      <template v-else-if="ui.policy === 'sessions'">
        <label class="row"
          >全局开启酒馆<input
            type="checkbox"
            role="switch"
            v-model="draft.mode"
            true-value="开启"
            false-value="关闭"
        /></label>
        <p>命令优先，其次使用指定规则。其他会话跟随全局。</p>
        <Rows name="routes" />
      </template>
      <template v-else-if="ui.policy === 'budget'">
        <h3>历史清洗</h3>
        <div class="switches">
          <button
            v-for="v in ['轻度', '标准', '深度']"
            :key="v"
            @click="draft.history_clean = v"
            :aria-pressed="draft.history_clean === v"
          >
            {{ v }}
          </button>
        </div>
        <p>
          {{
            { 轻度: '保留小总结、选项与留言。', 标准: '附注只保留留言。', 深度: '移除全部附注。' }[
              draft.history_clean
            ]
          }}各档均保留近期发言人、引用、图片归属和预算内的工具摘要。
        </p>
        <div class="row">
          <h3>分段额度 · tokens</h3>
          <button class="link" @click="quotas.forEach((k) => (draft[k] = snapshot.defaults[k]))">
            恢复默认
          </button>
        </div>
        <label v-for="k of quotas" class="row" :key="k"
          >{{ fields[k]
          }}<input
            type="number"
            min="0"
            max="131072"
            :disabled="k === 'memory_budget' && !draft.split_memory"
            v-model="draft[k]"
        /></label>
        <p>
          按完整条目从近到远保留。0 表示该段不限额。当轮工具、当前消息、固定设定和归档独立保留。每 3
          字节约 1 token。
        </p>
        <button v-if="!draft.split_memory" class="link" @click="ui.policy = 'history'">
          记忆分离已关，前往历史与记忆 ↗
        </button>
        <label class="row"
          >核对共享记忆中的人物<input type="checkbox" role="switch" v-model="draft.attribute_memory"
        /></label>
        <p>按账号和昵称优先保留相关条目，不修改记忆插件的共享范围。</p>
      </template>
      <template v-else>
        <div class="setting" v-for="k in toggles" :key="k">
          <label class="row"
            >{{ fields[k] }}
            <select v-if="k === 'archive' || k === 'summaries'" v-model="draft[k]">
              <option
                v-for="v in k === 'archive'
                  ? ['关闭', '短', '标准', '高', '超高']
                  : ['关闭', '可选', '必填']"
                :key="v"
              >
                {{ v }}
              </option>
            </select>
            <select v-else-if="k === 'force_reply'" v-model="draft[k]">
              <option :value="false">自动选择</option>
              <option :value="true">强制调用</option>
            </select>
            <input
              v-else-if="k === 'say_interval_ms' || k === 'url_context_proxy_port'"
              v-model="draft[k]"
              type="number"
              :min="k === 'say_interval_ms' ? 500 : 0"
              :max="k === 'say_interval_ms' ? 60000 : 65535"
            />
            <input v-else-if="k !== 'director'" type="checkbox" role="switch" v-model="draft[k]" />
          </label>
          <p>{{ k === 'archive' ? archiveInfo : info[k] }}</p>
          <textarea v-if="k === 'director'" v-model="draft.director" aria-label="当轮指令" />
        </div>
      </template>
    </div>
    <template #result>
      <div class="pane-bar">
        <h2>
          {{
            { backend: '职责分工', preset: '条目详情', sessions: '开关优先级', dialogue: '立绘预览', reply: '回复行为', history: '记忆与归档', budget: '预算试算' }[
              ui.policy
            ]
          }}
        </h2>
        <button v-if="presetPage" class="link end" @click="ui.policy = 'backend'">提示词组装 ↗</button>
        <button v-else-if="!['sessions', 'dialogue'].includes(ui.policy)" @click="lab()" class="link end">组装预览 ↗</button>
      </div>
      <div v-if="presetPage" class="pad stack" :key="entry?.identifier">
        <template v-if="entry">
          <div class="chips">
            <span>{{ entry.position ? '第 ' + entry.position + ' 项' : '未编排' }}</span>
            <span v-if="entry.position">{{ entry.enabled ? '已启用' : '已停用' }}</span>
            <span v-if="entry.marker">动态占位</span>
            <span v-if="entry.role">{{ entry.role }}</span>
          </div>
          <div>
            <h2>{{ entry.name }}</h2>
            <small v-if="entry.name !== entry.identifier">{{ entry.identifier }}</small>
          </div>
          <p v-if="entry.depth != null">插入历史 · 深度 {{ entry.depth }} · 顺序 {{ entry.order }}</p>
          <p v-if="entry.triggers.length">触发条件 · {{ entry.triggers.join('、') }}</p>
          <p v-if="entry.missing" class="warning">顺序中引用了这个标识，但已保存的条目中没有对应定义。</p>
          <p v-else-if="entry.marker">酒馆会在组装时填入对应的角色、世界书或对话等内容。</p>
          <template v-if="entry.content">
            <h3>提示词原文 <small>{{ entry.content.length.toLocaleString() }} 字符</small></h3>
            <pre>{{ entry.content }}</pre>
          </template>
          <p v-else-if="!entry.marker && !entry.missing">此条目没有填写正文。</p>
          <p>这里只展示酒馆保存的条目。宏、世界书和扩展的实际组装结果可在「组装预览」中查看。</p>
        </template>
        <p v-else>选择预设条目查看原文。</p>
      </div>
      <div v-else class="pad stack" :key="ui.policy">
        <template v-if="ui.policy === 'backend'">
          <h3>{{ draft.prompt_backend }}</h3>
          <p v-if="draft.prompt_backend === 'SillyTavern'">只连接 AstrBot 所在机器的 127.0.0.1。角色卡替代 AstrBot 人设和猫神引导。{{ draft.st_extensions ? '跟随酒馆启用的扩展。' : '跳过扩展脚本。' }}</p>
          <p v-else>使用插件内置组装，无需连接其他服务。</p>
          <h3>单独试用</h3>
          <p>管理员在目标聊天发送 /酒馆 ST 即可单独启用 SillyTavern。发送 /酒馆 跟随 恢复后台规则。</p>
          <h3>页面管理</h3>
          <p>常驻页面不参与空闲和满额回收。普通页面最多保留 4 个，含独立的预览页面，空闲 15 分钟后释放。</p>
          <p>管理员也可用 /酒馆 常驻 和 /酒馆 取消常驻 修改名单。重载插件或更换角色、预设后会重新加载页面。</p>
          <h3>AstrBot</h3>
          <p>继续管理历史、记忆、图片、工具权限、模型调用与消息发送。资料注入和会话开关仍然有效。</p>
          <button class="jump-link" @click="ui.policy = 'sessions'">查看会话开关<Ico name="next" /></button>
        </template>
        <template v-else-if="ui.policy === 'dialogue'">
          <p>预览时手选表情，不调用模型，也不会发送消息。实际聊天时由模型为每条 say 选择表情，未指定时用平静立绘。</p>
          <textarea v-model="sample" aria-label="示例对白" maxlength="800" rows="4" />
          <div class="row wrap">
            <select v-model="emotion" aria-label="预览表情">
              <option v-for="(name, key) in { neutral: '平静', happy: '开心', sad: '低落', shy: '害羞', surprise: '惊讶', angry: '生气' }" :value="key" :key="key">{{ name }}</option>
            </select>
            <button class="primary" :disabled="drawing || !sample.trim()" @click="previewCard">
              {{ drawing ? '渲染中…' : '生成预览' }}
            </button>
          </div>
          <p v-if="notice" role="status">{{ notice }}</p>
          <img v-if="image" :src="image" alt="传话筒对话图预览" style="width:100%;border-radius:10px" />
        </template>
        <template v-else-if="ui.policy === 'sessions'">
          <p>模拟指定聊天的生效规则。管理员命令为手动假设，不读取或执行真实命令。</p>
          <div class="line">
            <select v-model="target" aria-label="模拟对象">
              <option>群</option>
              <option>私</option></select
            ><input v-model="number" aria-label="模拟号码" placeholder="测试号码" inputmode="numeric" />
          </div>
          <label class="row"
            >模拟命令<select v-model="override">
              <option>跟随</option>
              <option>开启</option>
              <option>关闭</option>
            </select></label
          >
          <div class="result-box stack">
            <div v-for="([label, value], i) in order" :key="label" class="row">
              {{ label
              }}<span :class="{ tag: i === order.findIndex((x) => x[1] !== '跟随') }"
                >{{ i === order.findIndex((x) => x[1] !== '跟随') ? '生效 · ' : '' }}{{ value }}</span
              >
            </div>
          </div>
          <h3>管理员命令</h3>
          <div v-for="(name, k) of commands" :key="k" class="row wrap">
            <code>/酒馆 {{ k }}</code
            ><small>{{ name }}</small>
          </div>
        </template>
        <template v-else-if="ui.policy === 'budget'">
          <p>使用组装预览里的模拟消息，并加入引用、示例和历史工具测试数据。</p>
          <button class="primary" @click="budget" :disabled="running">试算草稿</button>
          <p v-if="runError" class="warning">{{ runError }}</p>
          <template v-if="run"
            ><h3>QQ 显示</h3>
            <pre>{{ run.text }}</pre>
            <h3>模型回放</h3>
            <pre>{{ run.replay }}</pre>
            <Report :result="run"
          /></template>
        </template>
        <template v-else-if="ui.policy === 'reply'">
          <div class="result-box stack">
            <h3>{{ draft.structured ? '结构化回复' : '普通回复' }}</h3>
            <p>
              {{
                draft.structured
                  ? (draft.intermediate_reply ? '允许先接话，再等待工具。' : '工具结束后再回复。') +
                    '连续发送至少间隔 ' +
                    draft.say_interval_ms +
                    ' ms。'
                  : '分条、工具前接话及结构化提交说明将跳过。'
              }}
            </p>
          </div>
          <button v-if="draft.prompt_backend === 'SillyTavern'" class="jump-link" @click="ui.policy = 'backend'">SillyTavern 组装设置<Ico name="next" /></button>
          <template v-else>
          <h3>关联的猫神引导</h3>
          <button
            v-for="[id, name] of [
              ['message_habits', '发消息的习惯'],
              ['image_lookup', '寻找与分享图片'],
              ['media_guide', '安安的眼睛和耳朵'],
              ['summary', '小总结'],
              ['tool_note', '工具调用摘要'],
            ]"
            :key="id"
            class="jump-link"
            @click="go('guide', id)"
          >
            {{ name
            }}<span class="end hint">{{ edits?.[id]?.enabled === false ? '模块已关' : '编辑引导' }}</span
            ><Ico name="next" />
          </button>
          <p>引导影响模型看到的提示。工具权限与发言队列仍由运行策略控制。</p>
          </template>
        </template>
        <template v-else>
          <div class="result-box stack">
            <h3>历史快照</h3>
            <p>{{ archiveInfo }}</p>
            <p>
              {{
                draft.ledger
                  ? '账本已启用，设定和引导改变后会重新建立基线。'
                  : '保存后不再读写持久化账本。'
              }}
            </p>
          </div>
          <button class="jump-link" @click="ui.policy = 'budget'">清洗与预算<Ico name="next" /></button>
          <button class="jump-link" @click="go('data', 'world')">
            常驻背景与注入<Ico name="next" />
          </button>
          <button class="jump-link" @click="go('guide', 'chapter')">
            阶段总结引导<Ico name="next" />
          </button>
          <button class="jump-link" @click="lab('parts')">检查组装后的同步区<Ico name="next" /></button>
        </template>
      </div>
    </template>
  </Desk>
</template>
