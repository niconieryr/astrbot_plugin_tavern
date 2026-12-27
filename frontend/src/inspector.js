import { icon, el, bridge, budgetReport, chart } from './common'

// Keep the incremental log viewer mounted. Histories can be long and contain
// decoded images, native selections, and partially streamed tool deliveries.
export function attachInspector(go, modules) {
  const host = document.querySelector('.trace-host')
  const $ = (selector) => host.querySelector(selector)
  const all = (selector) => [...host.querySelectorAll(selector)]
  all('[data-icon]').forEach((el) => el.prepend(icon(el.dataset.icon)))
  function clipNotes(card, summary, reaction) {
    if (summary) card.append(el('p', summary))
    if (!reaction) return
    const note = el('p', '', 'clip-reaction')
    note.append(el('b', '安安当时的感受'), el('span', reaction))
    card.append(note)
  }
  let watchId = 0,
    subscription = '',
    retryTimer,
    retryDelay = 1000,
    online = false,
    queued = false,
    initialTimer
  const watching = () => !$('#inspector').hidden && !document.hidden
  const unsubscribe = (id) => {
    if (id) bridge.unsubscribeSSE(id).catch(() => {})
  }
  function liveStatus(text, live = false) {
    const badge = $('#liveChat')
    badge.classList.toggle('connected', live)
    if (badge.textContent !== text) badge.textContent = badge.title = text
  }
  function stopWatch() {
    watchId++
    clearTimeout(retryTimer)
    clearTimeout(initialTimer)
    unsubscribe(subscription)
    subscription = ''
    online = false
  }
  async function watchUpdates() {
    if (!watching()) return
    const id = ++watchId
    if (!bridge?.subscribeSSE) {
      loadTraces()
      return
    }
    const disconnected = () => {
      if (id !== watchId) return
      stopWatch()
      liveStatus('连接中断，正在重连')
      if (!$('#chatFeed').children.length && retryDelay === 1000) loadTraces()
      if (watching()) retryTimer = setTimeout(watchUpdates, retryDelay)
      retryDelay = Math.min(30000, retryDelay * 2)
    }
    try {
      const key = await bridge.subscribeSSE('events', {
        onMessage({ raw }) {
          if (id !== watchId || !watching() || (raw !== 'ready' && raw !== 'changed')) return
          clearTimeout(initialTimer)
          online = true
          retryDelay = 1000
          // The stream sends one ready event and then only database changes.
          loadTraces()
        },
        onClose: disconnected,
        onError: disconnected,
      })
      if (id === watchId) subscription = key
      else unsubscribe(key)
    } catch {
      disconnected()
    }
  }
  function updateWatch() {
    stopWatch()
    if (!watching()) return
    retryDelay = 1000
    liveStatus('正在连接')
    // A buffering proxy must not leave the very first screen blank.
    if (bridge?.subscribeSSE && !$('#chatFeed').children.length) {
      initialTimer = setTimeout(() => {
        if (!online) loadTraces()
      }, 4000)
    }
    watchUpdates()
  }
  document.addEventListener('visibilitychange', updateWatch)
  window.addEventListener('pagehide', stopWatch)
  window.addEventListener('pageshow', (e) => {
    if (e.persisted) updateWatch()
  })
  const feed = new Map()
  let selectedRoom = '',
    rooms = []
  let revision = 0,
    older = false,
    activeChat = [],
    selectedId = null,
    readId = 0,
    traceId = 0,
    detailId = null,
    detailState = null
  const scroller = $('#chatScroll'),
    drawer = $('#turnDialog')
  function closeDetail() {
    readId++
    selectedId = detailId = detailState = null
    if (drawer.open) drawer.close()
    for (const selector of ['#turnStats', '#detailView', '#report']) $(selector).replaceChildren()
  }
  $('#closeTurn').onclick = closeDetail
  drawer.oncancel = closeDetail
  drawer.onclick = (e) => {
    if (e.target === drawer) closeDetail()
  }
  function resetChat() {
    resetLens()
    queued = false
    closeDetail()
    feed.clear()
    revision = 0
    older = false
    activeChat = []
    traceId++
    $('#chatFeed').replaceChildren()
    $('#older').hidden = $('#jump').hidden = true
    $('#refreshTraces').disabled = $('#older').disabled = false
    liveStatus('正在同步')
  }
  function roomInfo(r, bots) {
    const [kind, bot, target] = r.id.split(':')
    const legacy = kind === 'legacy',
      type = legacy ? '旧会话' : kind === 'group' ? '群聊' : '私聊'
    const number = legacy ? bot.slice(0, 8) : target
    const title = r.name || number
    const separate = !legacy && bots.size > 1
    const label =
      type +
      ' · ' +
      title +
      (r.name && title !== number ? ' (' + number + ')' : '') +
      (separate ? ' · 机器人 ' + bot : '')
    return { kind, type, number, title, label, bot: separate ? bot : '' }
  }
  function drawRooms() {
    const list = $('#roomList'),
      query = $('#roomSearch').value.trim().toLowerCase()
    const bots = new Set(rooms.filter((r) => !r.id.startsWith('legacy:')).map((r) => r.id.split(':')[1]))
    const picked = rooms.find((r) => r.id === selectedRoom)
    roomHead(picked, bots)
    $('#roomCount').textContent = rooms.length
    list.replaceChildren()
    for (const r of rooms) {
      const info = roomInfo(r, bots)
      if (!info.label.toLowerCase().includes(query) || (roomKind && info.kind !== roomKind)) continue
      const item = el('button', '', 'room-item')
      item.title = info.label
      item.setAttribute('aria-label', info.label)
      if (r === picked) item.setAttribute('aria-current', 'true')
      const copy = el('span', '', 'room-copy'),
        sub = el('span', '', 'room-sub')
      sub.append(
        el(
          'span',
          info.bot ? '机器人 ' + info.bot : info.number === info.title ? info.type : info.number,
        ),
      )
      sub.append(r.active ? el('strong', '回复中') : el('span', r.turns + ' 轮'))
      const name = el('span', '', 'room-name')
      name.append(el('b', info.title))
      if (r.at) {
        const sameDay = dateText(r.at) === dateText(Date.now() / 1000)
        name.append(
          el(
            'time',
            sameDay
              ? clockText(r.at).slice(0, 5)
              : new Date(r.at * 1000).toLocaleDateString('zh-CN', { month: 'numeric', day: 'numeric' }),
          ),
        )
      }
      copy.append(name, sub)
      item.append(avatar(info.number, info.title, info.kind), copy)
      item.onclick = () => {
        hideRooms()
        chooseRoom(r.id)
      }
      list.append(item)
    }
    if (!list.children.length)
      list.append(el('div', rooms.length ? '没有匹配的会话' : '暂无会话', 'empty'))
  }
  function chooseRoom(room) {
    if (selectedRoom === room) return
    resetChat()
    selectedRoom = room
    drawRooms()
    loadTraces()
  }
  $('#roomSearch').oninput = drawRooms
  function scrollLatest() {
    scroller.scrollTop = scroller.scrollHeight
    $('#jump').hidden = true
  }
  function nearBottom() {
    return scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight < 60
  }
  $('#jump').onclick = () => {
    pinned = false
    scrollLatest()
    const last = [...feed.values()].filter((t) => t.latest).sort((a, b) => b.seq - a.seq)[0]
    if (last) selectPeek(last)
  }
  scroller.onscroll = () => {
    $('#jump').hidden = nearBottom()
  }
  function dateText(at) {
    return new Date(at * 1000).toLocaleDateString('zh-CN', {
      month: 'long',
      day: 'numeric',
      year: 'numeric',
    })
  }
  function eventClock(at, origin) {
    if (!origin || dateText(at) === dateText(origin)) return clockText(at)
    const next = new Date(origin * 1000)
    next.setDate(next.getDate() + 1)
    const day = dateText(at) === dateText(next.getTime() / 1000) ? '次日' : dateText(at)
    return day + ' ' + clockText(at)
  }
  function elapsed(ms) {
    if (ms < 1000) return Math.round(ms) + ' 毫秒'
    const sec = Math.round(ms / 1000)
    return sec < 60
      ? sec + ' 秒'
      : Math.floor(sec / 60) + ' 分' + (sec % 60 ? ' ' + (sec % 60) + ' 秒' : '')
  }
  function messageStamp(row) {
    if (row.sent_at) return clockText(row.sent_at)
    if (row.received_at) return '收到 ' + clockText(row.received_at)
    if (row.processing_at || row.steer || !row.at) return '发言时间未知'
    return '旧记录 · 请求返回 ' + clockText(row.at)
  }
  function processingDelay(row) {
    const delay = row.processing_at - row.received_at
    return delay >= 2 ? '处理前等待 ' + elapsed(delay * 1000) : ''
  }
  function timingStrip(row) {
    const strip = el('div', '', 'timing-strip')
    for (const [key, label] of [
      ['sent_at', 'QQ 发言'],
      ['received_at', '收到'],
      ['processing_at', '酒馆开始处理'],
    ]) {
      if (!row[key]) continue
      const item = el('span', label + ' ')
      item.append(el('b', eventClock(row[key], row.sent_at || row.received_at)))
      item.title = dateText(row[key]) + ' · 浏览器本地时间'
      strip.append(item)
    }
    if (!row.sent_at && !row.received_at) strip.prepend(el('span', '未记录原消息时间'))
    if (processingDelay(row)) strip.append(el('span', processingDelay(row), 'wait-time'))
    return strip
  }
  function authorLabel(row) {
    const name = row.sender || (row.steer ? '发言人未确认' : '用户')
    return (row.steer ? '补充发言 · ' : '') + name + (row.sender_id ? ' #' + row.sender_id : '')
  }
  function inputContent(host, row, gallery = null) {
    for (const quote of row.quotes || []) {
      const card = el('blockquote', '', 'quoted-message')
      card.append(el('b', quote.name ? '引用 · ' + quote.name : '引用消息'), el('div', quote.text))
      host.append(card)
    }
    const question = displayQuestion(row)
    if (question) {
      const body = el('div', '', 'user-copy')
      const bot = '@夏目安安'
      if (question.startsWith(bot)) {
        body.append(el('span', bot, 'bot-mention'), question.slice(bot.length))
      } else body.textContent = question
      host.append(body)
    }
    if (row.images?.length)
      host.append(gallery ? photoLinks(row.images, gallery) : photoStrip(row.images))
    const hidden = (row.media || 0) - (row.images?.length || 0)
    if (hidden > 0) host.append(el('span', hidden + ' 个附件暂无预览', 'msg-meta'))
    if (!row.question && !row.media && !row.quotes?.length && !row.images?.length)
      host.append(el('span', '未提取到文字', 'msg-meta'))
  }
  function drawChat(disabled, prepend) {
    const follow = nearBottom(),
      height = scroller.scrollHeight,
      top = scroller.scrollTop
    const live = new Map(activeChat.map((row) => [row.turn_id, row.live_say]))
    const items = [...feed.values()]
      .map((t) =>
        live.get(t.turn_id)?.length
          ? { ...t, live_say: live.get(t.turn_id).filter((r) => r.step > t.steps) }
          : t,
      )
      .sort((a, b) => a.seq - b.seq)
    const running = new Set(activeChat.map((t) => t.turn_id))
    items.push(...activeChat.filter((t) => !feed.has(t.turn_id)))
    // Preserve live DOM, image elements, text selection and focus across updates.
    const host = $('#chatFeed'),
      previous = new Map([...host.children].map((n) => [n.rowKey, n]))
    let cursor = host.firstElementChild
    function place(key, version, make) {
      const old = previous.get(key)
      const node = old?.rowVersion === version ? old : make()
      node.rowKey = key
      node.rowVersion = version
      if (old && old !== node) {
        if (old === cursor) cursor = node
        old.replaceWith(node)
      }
      if (node !== cursor) host.insertBefore(node, cursor)
      cursor = node.nextElementSibling
      previous.delete(key)
    }
    let day = ''
    for (const t of items) {
      const date = t.at ? dateText(t.at) : ''
      if (date && date !== day) {
        place('day:' + t.turn_id, date, () => el('div', date, 'day'))
        day = date
      }
      const active = running.has(t.turn_id)
      const version = t.revision
        ? t.revision + ':' + active + JSON.stringify(t.live_say || [])
        : JSON.stringify(t)
      place('turn:' + t.turn_id, version, () => chatTurn(t, active))
    }
    if (!items.length)
      place('empty', !!disabled, () => {
        const empty = el('div', '', 'empty start-here')
        empty.append(icon('orbit'), el('h2', disabled ? '尚未开启请求记录' : '等待下一轮对话'))
        empty.append(
          el(
            'p',
            disabled
              ? '开启后会保留输入、输出和图片。请仅在可信后台启用，已有记录仍会保留。'
              : '记录出现后，选择安安的回复查看每次请求、工具调用和缓存。',
          ),
        )
        if (disabled) {
          const setting = el('button', '前往记录开关', 'primary')
          setting.onclick = () => {
            if (matchMedia('(max-width:768px)').matches) $('#roomBack').click()
            document.getElementById('inspectBody').focus()
          }
          empty.append(setting)
        }
        const preview = el('button', '先用模拟数据检查组装 →', 'link')
        preview.onclick = () => go('lab')
        empty.append(preview)
        return empty
      })
    previous.forEach((node) => node.remove())
    $('#older').hidden = !older
    updateLens(items, disabled, follow)
    if (prepend) scroller.scrollTop = top + scroller.scrollHeight - height
    else if (follow) scrollLatest()
    else scroller.scrollTop = top
    $('#jump').hidden = nearBottom()
  }
  async function loadTraces(prepend = false) {
    if (!watching()) return
    if ($('#refreshTraces').disabled) {
      queued = true
      return
    }
    const id = ++traceId
    $('#refreshTraces').disabled = $('#older').disabled = true
    try {
      const before = prepend ? Math.min(...[...feed.values()].map((t) => t.seq)) : 0
      const data = await bridge.apiPost('chat', {
        room: selectedRoom,
        ...(prepend ? { before } : { since: revision }),
      })
      if (id !== traceId) return
      if (!data.disabled && (!data.rooms || (selectedRoom && data.room !== selectedRoom)))
        throw new Error('会话不匹配')
      const choices = data.rooms || []
      if (data.disabled || !selectedRoom || JSON.stringify(rooms) !== JSON.stringify(choices)) {
        rooms = choices
        selectedRoom = data.room || ''
        if (selectedRoom && !rooms.some((r) => r.id === selectedRoom)) {
          chooseRoom('')
          return
        }
        drawRooms()
      }
      const previous = feed.get(selectedId)?.revision
      let changed =
        !$('#chatFeed').children.length ||
        JSON.stringify(activeChat) !== JSON.stringify(data.active || [])
      if (data.disabled) {
        feed.clear()
        revision = 0
        older = false
        closeDetail()
        changed = true
      }
      activeChat = data.active || []
      for (const t of data.turns) {
        if (feed.get(t.turn_id)?.revision === t.revision) continue
        changed = true
        feed.set(t.turn_id, t)
      }
      if (!prepend && revision && data.more) queued = true
      if (prepend || !revision) older = !!data.more
      if (!prepend) revision = data.revision || 0
      const state = data.disabled ? '已暂停' : online ? '实时更新中' : '手动刷新'
      liveStatus(state, online && !data.disabled)
      if (changed) drawChat(data.disabled, prepend)
      if (selectedId && previous !== feed.get(selectedId)?.revision)
        readDetail(detailState.stepId || feed.get(selectedId).latest)
    } catch (e) {
      if (id === traceId) liveStatus('同步失败，请刷新')
    } finally {
      if (id === traceId) {
        $('#refreshTraces').disabled = $('#older').disabled = false
        if (queued) {
          queued = false
          loadTraces()
        }
      }
    }
  }
  $('#older').onclick = () => loadTraces(true)
  $('#refreshTraces').onclick = () => loadTraces()
  function openTurn(id, row = null) {
    closeDetail()
    selectedId = id
    detailState = {
      mode: '',
      step: null,
      stepId: row?.detail_id || null,
      focus: row?.step,
      query: '',
      questions: new Map(),
    }
    $('#detailView').replaceChildren(el('p', '正在读取本轮请求…'))
    drawer.showModal()
    $('#drawerBody').scrollTop = 0
    readDetail(detailState.stepId || feed.get(id).latest)
  }
  async function readDetail(key) {
    const token = ++readId,
      uid = selectedId
    try {
      const d = await bridge.apiPost('detail', { id: key, room: selectedRoom })
      if (token !== readId || selectedId !== uid) return
      const turn = groupTurns(d.requests)[0]
      if (!turn || turn.id !== uid) throw new Error('请求与对话不匹配')
      detailId = key
      // A step also contains old context and outgoing images. Only attach the
      // current speaker's pictures to each input bubble, just like the chat.
      const feedTurn = feed.get(uid)
      const inputs = [feedTurn, ...(feedTurn?.followups || [])]
      let slot = 0
      function withUploads(row) {
        return { ...row, images: inputs[slot++]?.images || [] }
      }
      detailState.questions = new Map(
        d.timeline
          .filter((t) => Object.hasOwn(t, 'question'))
          .map((t) => [
            t.step,
            { ...withUploads(t), more_inputs: (t.more_inputs || []).map(withUploads) },
          ]),
      )
      $('#turnTitle').textContent = '本轮请求 · ' + turn.steps.length + ' 次'
      renderDetail(d, turn, detailState)
      showTrace(turn)
      if (detailState.focus) {
        const target = $('#detailView .focus-step')
        if (target) target.scrollIntoView({ block: 'start' })
        detailState.focus = null
      }
    } catch (e) {
      if (token !== readId) return
      $('#detailView').replaceChildren(el('p', e.message || '请求读取失败，请重新打开。'))
      $('#report').replaceChildren()
      $('#turnStats').replaceChildren()
    }
  }
  function parsePart(v) {
    if (typeof v === 'string' && /^[\s]*[\[{]/.test(v)) {
      try {
        return JSON.parse(v)
      } catch {}
    }
    return v
  }
  function asText(v) {
    return typeof v === 'string' ? v : JSON.stringify(v, null, 2)
  }
  const CONTEXT_START = '请读取 context 中的设定，并继续当前对话。'
  function segments(body, images = []) {
    const rows = []
    const labels = {
      guide_rules: '猫神引导对白',
      current_time: '本轮时间',
      bot_mentions: '对机器人的提及',
      memory_briefing: 'LivingMemory 记忆',
      recall_policy: '召回策略',
      plugin_context: '插件资料',
      guide_end: '引导结尾',
      live_d0_directives: '当轮提醒',
      director_note: '当轮指令',
      archived_chapters: '历史归档',
      activated_info: '新增背景',
      activated_rules: '新增规则',
      activated_d0: '新增提醒',
      deactivated_info: '失效背景',
      deactivated_rules: '失效规则',
      deactivated_d0: '失效提醒',
      depth_injections: '深度注入',
      memory_clues: '记忆中的发言人线索',
      live_rules: '当前规则',
      live_world_state: '当前背景',
      tool_summary_request: '本轮工具摘要要求',
      chapter_request: '阶段总结要求',
    }
    Object.assign(labels, {
      group_background: '群聊背景',
      member_profiles: '群友资料',
      d0_injections: '群状态变化',
      deactivated_d0: '失效群状态',
      live_group_state: '当前群状态',
      mentions: '提及账号',
      quoted_mentions: '引用中的提及',
      quoted_sender_ids: '引用作者账号',
      image_sources: '图片归属',
    })
    const add = (title, value) => rows.push({ title, fields: [['', asText(value)]] })
    function system(p) {
      const text = p?.text ?? p
      const match =
        typeof text === 'string' && text.match(/\n<style_examples>\n(.*?)\n<\/style_examples>$/s)
      add('系统指令', match ? text.slice(0, match.index) : text)
      if (match) add('人设示例 · 仅供模仿语气', parsePart(match[1]))
    }
    const sys = body.systemInstruction ?? body.system_instruction
    if (sys) for (const p of sys.parts || [sys]) system(p)
    let latest
    const messages = body.contents || body.contexts || body.messages || []
    messages.forEach((msg, i) => {
      const contextId =
        msg.parts?.find((p) => p?.functionCall)?.functionCall?.id ?? messages[i + 1]?.tool_calls?.[0]?.id
      const guide =
        (msg.role === 'assistant' || msg.role === 'model') &&
        { call_init_context_00: '开场引导', call_sync_final: '末尾引导' }[contextId]
      const parts = msg.parts ?? msg.content ?? []
      const num = i + 1 + ' · '
      const extras = []
      let card
      function field(label, value, role) {
        if (!card) {
          card = { title: num + role, fields: [] }
          rows.push(card)
        }
        card.fields.push([label, asText(value)])
      }
      function payload(v) {
        if (Array.isArray(v.messages)) {
          for (const item of v.messages) {
            if (!item || typeof item.user_input !== 'string') continue
            payload({ ...item, sender: item.sender || { name: '发言人未确认' } })
          }
          card = undefined
        }
        if (v.user_input !== undefined) {
          // Replayed input and a new steer can share one Gemini content.
          if (card) card = undefined
          const notes = Array.isArray(v.notices) ? v.notices : []
          const steer = notes.some((s) => String(s).startsWith('This is a steer for the current turn'))
          const sender = steer ? { name: '补充发言 · 发言人未确认' } : v.sender || {}
          const who = [sender.name, sender.id, sender.chat, v.group, v.time].filter(Boolean)
          let rawInput = asText(v.user_input)
          if (Array.isArray(v.prior_inputs)) {
            const chars = Array.from(rawInput)
            let offset = 0
            for (const prior of v.prior_inputs) {
              if (!Number.isInteger(prior?.chars) || prior.chars < 0) break
              const end = offset + prior.chars
              if (chars[end] !== '\n' || chars[end + 1] !== '\n') break
              field(
                [prior.sender?.name || '此前发言', prior.time].filter(Boolean).join(' · '),
                chars.slice(offset, end).join(''),
                '用户消息',
              )
              for (const q of prior.quoted_messages || [])
                field('引用' + (q.name ? ' · ' + q.name : ''), q.text ?? q)
              offset = end + 2
            }
            rawInput = chars.slice(offset).join('')
          }
          let input = rawInput.replace(
            /\[Image (\d+)( in quoted message)?: original path [^\]\r\n]+\]/g,
            (_, n, quoted) => '〔' + (quoted ? '引用图片' : '图片') + ' ' + n + '〕',
          )
          const quotes = Array.isArray(v.quoted_messages) ? [...v.quoted_messages] : []
          const embedded =
            steer && input.match(/\n\n<Quoted Message>\s*\(([^()\n]+)\): (.*?)\n<\/Quoted Message>\s*$/s)
          if (embedded) {
            quotes.push({ name: embedded[1], text: embedded[2] })
            input = input.slice(0, embedded.index)
          }
          const hasExtras =
            Array.isArray(parts) &&
            parts.some(
              (p) =>
                p?.inlineData ||
                p?.inline_data ||
                p?.fileData ||
                p?.file_data ||
                p?.text?.startsWith?.('@'),
            )
          if (quotes.length || hasExtras) input = input.replace(/^<attachment>(?:\n(?=@)|$)/, '')
          field('', input, '用户消息')
          if (!input && (quotes.length || hasExtras)) card.fields.pop()
          card.title = num + '用户消息'
          card.meta = who.join(' · ')
          card.preview = input
          latest = card
          for (const q of quotes) field('引用' + (q.name ? ' · ' + q.name : ''), q.text ?? q)
          for (const h of v.tool_history || []) field('历史工具摘录 · ' + h.tool, h.excerpt)
          if (notes.length) field('附加提醒', notes.join('\n'))
        }
        for (const [key, value] of Object.entries(v)) {
          if (
            [
              'context',
              'messages',
              'user_input',
              'prior_inputs',
              'quoted_messages',
              'time',
              'sender',
              'group',
              'notices',
              'tool_history',
            ].includes(key)
          )
            continue
          const prefix =
            v.context === 'sync' ? '末尾同步 · ' : v.context === 'init_world' ? '初始设定 · ' : ''
          if (
            v.context === 'init_world' &&
            ['instructions', 'guide_rules'].includes(key) &&
            typeof value === 'string' &&
            /【(?:猫神|B) · /.test(value)
          ) {
            for (const chunk of value.split(
              /\n\n(?=【(?:猫神|B) · |【当前角色设定】|【常驻背景】|以下示例只供模仿说话风格)/,
            )) {
              const start = chunk.match(/^【([^\n]+?)】\n/)
              extras.push([
                num +
                  prefix +
                  (start ? start[1] : chunk.startsWith('以下示例') ? '人设示例' : '人设与引导'),
                chunk,
              ])
            }
            continue
          }
          extras.push([
            num + prefix + (key === 'instructions' ? '人设与引导' : labels[key] || key),
            Array.isArray(value) && value.every((x) => typeof x === 'string')
              ? value.join('\n\n')
              : value,
          ])
        }
      }
      function answer(args) {
        field('', args?.text ?? args?.game_content ?? args, '安安的回复')
        card.preview = asText(args?.text ?? args?.game_content ?? args)
        if (args?.summary) field('小总结', args.summary)
        if (args?.options) field('选项 · 未发送', args.options)
        if (args?.comment) field('额外留言 · 未发送', args.comment)
        if (args?.tool_summary) field('历史工具摘要', args.tool_summary)
        if (args?.chapter) field('阶段总结', args.chapter)
      }
      function invoke(name, args, id) {
        if (name === 'soliumbra_reply' || name === 'say') answer(args)
        else if (name === 'soliumbra_say') field('安安', args?.text || '空白或重复，已略过', '发言')
        else if (name === 'context' && ['call_init_context_00', 'call_sync_final'].includes(id))
          field(name, args.query, '上下文回放')
        else field(name, args, '工具调用')
      }
      function returned(name, value, id) {
        if (
          (name === 'soliumbra_reply' || name === 'say') &&
          (value?.user_input !== undefined || Array.isArray(value?.messages))
        )
          payload(value)
        else if (name === 'soliumbra_say' || name === 'say') field('发送结果', value, '消息记录')
        else if (name === 'context' && ['call_init_context_00', 'call_sync_final'].includes(id))
          payload(value)
        else field(name, value, '工具返回')
      }
      if (msg.role === 'tool') returned(msg.name, parsePart(parts), msg.tool_call_id)
      else
        for (const [j, p] of (Array.isArray(parts) ? parts : [parts]).entries()) {
          if (msg.role === 'system') {
            system(p)
            continue
          }
          const call = p?.functionCall || p?.function_call
          const result = p?.functionResponse || p?.function_response
          if (call) {
            invoke(call.name, call.args ?? call, call.id)
            continue
          }
          if (result) {
            returned(result.name, parsePart(result.response?.content ?? result.response), result.id)
            continue
          }
          if (
            p?.inlineData ||
            p?.inline_data ||
            p?.fileData ||
            p?.file_data ||
            ['image_url', 'audio_url', 'video_url'].includes(p?.type)
          ) {
            const photo = images.find((a) => a.msg === i && a.part === j)
            if (photo) {
              field(photoTitle(photo), '', '媒体附件')
              card.fields.at(-1).push(photo)
            } else field('附件', '暂无预览', '媒体附件')
            continue
          }
          const value = parsePart(p?.text ?? p)
          if (guide) add(num + guide, value)
          else if (value === CONTEXT_START) field('', value, '预设开场')
          else if (value?.say || value?.soliumbra_reply) answer(value.say || value.soliumbra_reply)
          else if (
            value?.user_input !== undefined ||
            Array.isArray(value?.messages) ||
            value?.context === 'sync' ||
            value?.depth_injections
          )
            payload(value)
          else if (value !== '' && value != null)
            field('', value, msg.role === 'user' ? '用户消息' : '模型消息')
        }
      for (const call of msg.tool_calls || [])
        invoke(call.function.name, parsePart(call.function.arguments), call.id)
      for (const [title, value] of extras) add(title, value)
    })
    if (latest) {
      latest.title = latest.title.replace('用户消息', '本轮用户消息')
      latest.open = true
    }
    for (const [key, val] of Object.entries(body)) {
      if (
        ![
          'contents',
          'contexts',
          'messages',
          'systemInstruction',
          'system_instruction',
          'tools',
        ].includes(key)
      )
        add('参数 · ' + key, val)
    }
    for (const t of body.tools || []) {
      for (const f of t.functionDeclarations ?? t.function_declarations ?? [t])
        add('工具定义 · ' + (f.name || f.function?.name || Object.keys(f)[0]), f)
    }
    return rows
  }
  function outputRows(step, full) {
    const o = step.output,
      rows = []
    const add = (title, ...fields) => rows.push({ title, fields })
    if (!o) {
      add('详情不可用', ['', '该步未记录、已过期或被清除。'])
      return rows
    }
    if (o.blocked_chars !== undefined) {
      add(o.blocked_chars ? '已拦截非结构化文本' : '未收到有效正文', [
        '',
        (o.blocked_chars ? o.blocked_chars + ' 字符，未发送、未保存原文。' : '') +
          (step.transport === '格式重试'
            ? '已要求模型按格式重新提交。'
            : step.transport === '已拦截'
              ? '已停止发送。'
              : ''),
      ])
    }
    if (o.error_type && !full) add('请求失败', ['错误类型', o.error_type])
    const delivered = o.deliveries || []
    for (const r of delivered) {
      const state =
        { sent: '已发送', queued: '排队中', failed: '发送未确认', cancelled: '已取消' }[r.status] ||
        '未确认'
      const wait = Number.isFinite(r.start_ms) ? Math.max(0, r.start_ms - r.received_ms) : null
      const stamps = [sayClock(r.received_ms), wait === null ? '—' : wait + ' ms', sayClock(r.sent_ms)]
      rows.push({
        title: '消息 ' + r.number + ' · ' + state,
        delivery: r,
        state,
        stamps,
        fields: [
          ['正文', r.text],
          ['接收', stamps[0]],
          ['排队', stamps[1]],
          ['完成', stamps[2]],
        ],
      })
    }
    const spoken = step.transport === '工具调用' && o.visible
    if (spoken && !delivered.length) {
      add(
        !full && o.calls?.some((c) => c.reply && c.name === 'soliumbra_say')
          ? '发言 · soliumbra_say'
          : '发言',
        ['正文', o.visible],
      )
      rows.at(-1).open = true
    }
    if (o.text && (!full || (!spoken && o.text !== o.visible))) add('模型返回文本', ['', o.text])
    let index = 0
    for (const call of o.calls || []) {
      if (call.blocked) {
        add(
          '已拦截 · ' + call.name,
          ['调用参数', asText(call.args)],
          ['原因', '本轮已达到 5 次网页搜索上限，没有执行。'],
        )
        continue
      }
      if (call.reply) {
        if (!full && !(call.name === 'soliumbra_say' && call.args?.text === o.visible))
          add('回复参数 · ' + call.name, ['', asText(call.args)])
        continue
      }
      const source = {
        gemini: '回传 Gemini',
        openai: '回传模型',
        projected: '发送前副本',
        hook: '执行回调',
      }[call.source]
      const unavailable = {
        limited: '返回过大，未保留详情。',
        empty: '工具没有返回值，可能已直接发送消息。',
      }
      const value = Object.hasOwn(call, 'result')
        ? asText(parsePart(call.result)) || '（空字符串）'
        : unavailable[call.status] || '尚未收到返回，或未能匹配执行记录。'
      let label = call.status === 'error' ? '工具报错' : '工具返回'
      if (
        call.name === 'get_group_message_history' &&
        /^id,time,role,sender,text\r?\nhas_more=false/.test(value)
      )
        label += ' · 未匹配到群消息'
      if (call.name === 'recall_long_term_memory') {
        const hits = parsePart(call.result)?.results
        if (Array.isArray(hits)) label += ' · ' + hits.length + ' 条记忆'
      }
      add(
        '工具 ' + ++index + ' · ' + call.name,
        ['调用参数', asText(call.args)],
        [label + (source ? ' · ' + source : ''), value],
      )
      const row = rows.at(-1)
      row.preview = [
        call.args?.query ?? call.args?.keyword ?? asText(call.args),
        label,
        source || '未确认',
      ].join(' · ')
      row.tool = true
    }
    if (
      !spoken &&
      ((!delivered.length && o.visible) || o.summary || o.comment || o.chapter || o.tool_summary)
    ) {
      const fields = []
      if (!delivered.length && o.visible) fields.push(['正文', o.visible])
      if (o.summary) fields.push(['本轮小总结', o.summary])
      if (o.comment) fields.push(['额外留言 · 未发送', o.comment])
      if (Object.hasOwn(o, 'tool_summary'))
        fields.push(['本轮工具摘要', o.tool_summary || '未生成，历史不会截取工具原文。'])
      if (o.chapter) fields.push(['阶段总结', o.chapter])
      add(
        delivered.length
          ? '本轮归档 · 不发送到 QQ'
          : step.transport === '工具调用'
            ? '中间文本'
            : '最终回复',
        ...fields,
      )
      rows.at(-1).open = true
    }
    return rows
  }
  const clockText = (at) => new Date(at * 1000).toLocaleTimeString('zh-CN', { hour12: false })
  const amount = (n) => (Number.isFinite(n) ? n.toLocaleString() : '—')
  function groupTurns(requests) {
    const groups = new Map()
    for (const r of requests) {
      const id = r.turn_id || r.detail_id || 'single-' + groups.size
      if (!groups.has(id)) groups.set(id, { id, steps: [] })
      groups.get(id).steps.push(r)
    }
    return [...groups.values()].map((group) => {
      const steps = group.steps.sort((a, b) => a.step - b.step)
      const last = steps.at(-1)
      const tools = steps.flatMap((s) => s.tools.filter((name) => name !== 'soliumbra_reply'))
      return { ...group, last, tools, partial: steps.length !== last.step }
    })
  }
  function toolTitle(name) {
    if (name === 'native_media_review') return '重看音视频'
    const titles = {
      artroom_draw: '画图',
      artroom_selfie: '自拍',
      artroom_edit: '改图',
      web_search_deepseek: '网页搜索',
      recall_long_term_memory: '查询长期记忆',
      get_group_message_history: '查询群聊历史',
      bili_search: '搜索 B 站',
      bili_play: '点播',
      bili_understand: '理解视频',
      bili_subtitle: '提取字幕',
      bili_info: '查看视频信息',
    }
    return Object.hasOwn(titles, name) ? titles[name] : name
  }
  function stepTitle(step) {
    if (step.error_type) return '请求失败 · ' + step.error_type
    if (step.interrupted) return '流式中断 · 保留已发消息'
    if (step.transport === '格式重试') return '格式不符 · 重新请求'
    if (step.transport === '已拦截') return '格式不符 · 已停止发送'
    if (step.transport !== '工具调用')
      return step.say_count ? '流式回复 · ' + step.say_count + ' 条' : '生成回复'
    const names = (step.tools || []).filter((n) => n !== 'soliumbra_reply')
    if (!names.length && step.speech) return '发送消息'
    const kinds = [...new Set(names.map(toolTitle))]
    return (
      (step.speech ? (step.say_count ? step.say_count + ' 条消息 → ' : '发送消息 → ') : '') +
      (kinds.join('、') || '工具调用') +
      (names.length > 1
        ? kinds.length === 1
          ? ' × ' + names.length
          : ' · 共 ' + names.length + ' 次'
        : '')
    )
  }
  const sayClock = (ms) =>
    Number.isFinite(ms) ? clockText(ms / 1000) + '.' + String(ms % 1000).padStart(3, '0') : '—'
  function deliveryList() {
    const table = el('div', '', 'say-log'),
      head = el('div', '', 'say-grid say-head')
    for (const title of ['#', '消息', '接收', '排队', '发送完成', '状态']) head.append(el('span', title))
    table.append(head)
    return table
  }
  function deliveryRow({ delivery: r, state, stamps }) {
    const box = el('details'),
      summary = el('summary', '', 'say-grid')
    const body = el('span', r.text, 'say-copy'),
      status = el('span', state, 'say-state')
    box.dataset.state = r.status
    const num = el('span', String(r.number), 'say-num')
    const [received, wait, done] = stamps.map((text) => el('span', text, 'say-clock'))
    summary.append(num, body, received, wait, done, status)
    summary.setAttribute(
      'aria-label',
      '消息 ' +
        r.number +
        '，' +
        r.text +
        '，接收 ' +
        stamps[0] +
        '，排队 ' +
        stamps[1] +
        '，完成 ' +
        stamps[2] +
        '，' +
        state,
    )
    summary.title = '展开完整消息和发送时间'
    const more = el('div', '', 'say-more')
    const timings = ['接收 ' + stamps[0], '排队 ' + stamps[1]]
    if (Number.isFinite(r.offset_ms)) timings.push('请求后 ' + r.offset_ms + ' ms')
    if (r.start_ms) timings.push('开始发送 ' + sayClock(r.start_ms))
    if (r.sent_ms) timings.push('完成 ' + stamps[2])
    if (r.sent_ms && r.start_ms) timings.push('接口耗时 ' + Math.max(0, r.sent_ms - r.start_ms) + ' ms')
    more.textContent = timings.join('  ·  ')
    box.append(summary, more)
    return box
  }
  function drawRows(list, rows, query, mode = 'flow') {
    const matches = rows.filter(
      (row) =>
        !query ||
        [row.title, row.meta, row.preview, ...row.fields.flat()].join(' ').toLowerCase().includes(query),
    )
    list.replaceChildren()
    let deliveries
    for (const row of matches) {
      if (row.delivery) {
        if (!deliveries) {
          deliveries = deliveryList()
          list.append(deliveries)
        }
        const item = deliveryRow(row)
        item.open = !!query
        deliveries.append(item)
        continue
      }
      const box = el('details'),
        heading = el('summary', row.title)
      box.open =
        !!query ||
        !!row.open ||
        mode === 'json' ||
        (mode === 'output' && !row.title.startsWith('回复参数'))
      if (row.tool) box.classList.add('tool-card')
      if (row.meta) heading.append(el('span', row.meta, 'msg-meta'))
      if (row.preview) heading.append(el('span', row.preview.slice(0, 160), 'msg-preview'))
      box.append(heading)
      for (const [label, value, photo] of row.fields) {
        const group = el('div', '', label.startsWith('引用') ? 'part quote' : 'part')
        if (label) group.append(el('div', label, 'part-label'))
        if (photo) group.append(photoStrip([photo]))
        else {
          const field = el('pre', value, mode === 'json' ? 'json' : '')
          if (mode === 'input' && typeof value === 'string' && value.includes('【猫神 · ')) {
            // Only link explicit module markers. Never infer why a model replied.
            const parts = value.split(/(【猫神 · [^】\n]+】)/g)
            const fragment = document.createDocumentFragment()
            for (const [index, text] of parts.entries()) {
              const m = index % 2 ? modules.find((m) => '【猫神 · ' + m.title + '】' === text) : null
              if (!m) {
                fragment.append(text)
                continue
              }
              const jump = el('button', text + ' ↗', 'link marker')
              jump.title = '打开相应模块的当前草稿'
              jump.onclick = () => {
                if (drawer.open) closeDetail()
                go('guide', m.id)
              }
              fragment.append(jump)
            }
            field.replaceChildren(fragment)
          }
          group.append(field)
        }
        box.append(group)
      }
      list.append(box)
    }
    if (!matches.length) list.append(el('p', query ? '没有匹配的内容。' : '没有可显示的内容。'))
  }
  function rowBrowser(host, rows, mode) {
    const controls = el('div', '', 'inspect-tabs'),
      list = el('div'),
      search = el('input'),
      expand = el('button', '全部展开')
    search.type = 'search'
    search.placeholder = '搜索这次请求'
    search.setAttribute('aria-label', '搜索这次请求')
    function draw() {
      drawRows(list, rows, search.value.trim().toLowerCase(), mode)
      expand.textContent = list.querySelector('details:not([open])') ? '全部展开' : '全部折叠'
    }
    expand.onclick = () => {
      const open = !!list.querySelector('details:not([open])')
      list.querySelectorAll('details').forEach((n) => (n.open = open))
      expand.textContent = open ? '全部折叠' : '全部展开'
    }
    search.oninput = draw
    controls.append(search, expand)
    host.append(controls, list)
    draw()
  }
  function questionBox(row, label, gallery) {
    const box = el('div', '', 'question')
    box.append(el('strong', label))
    const who = row && authorLabel(row)
    if (who) box.append(el('span', who, 'msg-meta'))
    inputContent(box, row || {}, gallery)
    if (row?.steer) box.append(el('span', messageStamp(row), 'msg-meta'))
    return box
  }
  function renderDetail(d, turn, state) {
    const host = $('#detailView')
    const timeline = new Map(d.timeline.map((s) => [s.step, s]))
    const source = {
      gemini: 'Gemini 实际请求',
      openai: '兼容接口实际请求',
      projected: '发送前组装副本',
      limited: '请求体超限',
    }[d.source]
    const [start] = state.questions.keys()
    const initial = state.questions.get(start)
    const first = questionBox(initial, start === 1 ? '用户发言' : '最早可查看的输入', d.gallery)
    first.append(timingStrip(initial || {}))
    for (const more of initial?.more_inputs || []) first.append(questionBox(more, '补充输入', d.gallery))
    const controls = el('div', '', 'inspect-tabs'),
      search = el('input'),
      expand = el('button', '展开所有工具')
    search.type = 'search'
    search.placeholder = '搜索本轮工具、返回和回复'
    search.setAttribute('aria-label', search.placeholder)
    search.value = state.query
    controls.append(search, expand)
    const photos = turnGallery(d.gallery, host, d.visuals)
    host.replaceChildren(first, turnMedia(d.media, host, d.visuals, d.timeline), photos, controls)
    const cards = []
    for (const step of turn.steps) {
      const s = timeline.get(step.step)
      const node = el('div', '', 'flow-step'),
        heading = el('div', '', 'flow-head')
      if (state.stepId === step.detail_id) node.classList.add('focus-step')
      if (step.step !== start && state.questions.has(step.step)) {
        const row = state.questions.get(step.step)
        node.append(questionBox(row, '补充输入', d.gallery))
        for (const more of row.more_inputs || []) node.append(questionBox(more, '补充输入', d.gallery))
      }
      const title = el('strong', stepTitle(step))
      const when = step.request_at
        ? eventClock(step.request_at, initial?.sent_at || initial?.received_at) +
          ' → ' +
          eventClock(step.at, step.request_at)
        : '返回 ' + clockText(step.at)
      const time = el('span', when, 'step-time')
      time.title = step.request_at ? '模型请求开始 → 返回 · 浏览器本地时间' : '模型返回 · 浏览器本地时间'
      if (Number.isFinite(step.duration_ms)) time.append(el('b', elapsed(step.duration_ms)))
      if (Number.isFinite(step.stream_ms)) time.append(el('span', '收流 ' + elapsed(step.stream_ms)))
      heading.append(el('span', String(step.step), 'step-num'), title, time)
      node.append(heading)
      const meta = el(
        'div',
        (step.fallback ? '备用 · ' : '') +
          (step.model || d.model) +
          ' · 输入 ' +
          amount(step.input) +
          ' · 缓存 ' +
          amount(step.cached) +
          ' · 输出 ' +
          amount(step.output) +
          ' tokens',
        'step-meta',
      )
      node.append(meta)
      const actions = el('div', '', 'inspect-tabs step-actions'),
        extra = el('div', '', 'step-data'),
        list = el('div', '', 'step-results')
      if (step.sse_comments) meta.textContent += ' · 已过滤 ' + step.sse_comments + ' 条流注释'
      if (step.searches)
        meta.textContent +=
          ' · 网页搜索 ' +
          step.searches +
          ' 次' +
          (step.search_reminder ? ' · 已提醒停止搜索' : '') +
          (step.searches > 5 ? ' · 超出建议次数' : '')
      const rows = outputRows(s || step, !step.error_type)
      cards.push({ list, rows, node, step })
      node.append(actions, extra, list)
      if (s?.output && step.available) {
        for (const [key, label] of [
          ['input', '查看输入'],
          ['output', '查看输出'],
          ['json', 'JSON'],
        ]) {
          const button = el('button', label)
          button.setAttribute('aria-label', '第 ' + step.step + ' 次请求 · ' + label)
          const selected = state.step === step.step && state.mode === key
          button.setAttribute('aria-pressed', String(selected))
          button.onclick = () => {
            state.mode = selected ? '' : key
            state.step = selected ? null : step.step
            state.stepId = state.step ? step.detail_id : null
            if (!state.step || step.detail_id === detailId) {
              readId++
              renderDetail(d, turn, state)
            } else readDetail(step.detail_id)
          }
          actions.append(button)
        }
        if (state.step === step.step) {
          const mode = state.mode
          extra.append(
            el(
              'div',
              '第 ' +
                step.step +
                ' 次请求 · ' +
                { input: source, output: '模型输出与工具返回', json: '过滤后的输入与输出' }[mode],
              'info',
            ),
          )
          const rows =
            mode === 'input'
              ? segments(d.request, s.images)
              : mode === 'output'
                ? outputRows(s, false)
                : [
                    {
                      title: '请求与输出 JSON',
                      fields: [
                        [
                          '',
                          asText({
                            source: d.source,
                            model: d.model,
                            request: d.request,
                            output: d.output,
                          }),
                        ],
                      ],
                    },
                  ]
          rowBrowser(extra, rows, mode)
        }
      }
      host.append(node)
    }
    function drawFlow() {
      const q = state.query.trim().toLowerCase()
      for (const { list, rows, node, step } of cards) {
        if (step.error_type && !q) list.replaceChildren()
        else drawRows(list, rows, q)
        list.hidden = state.stepId === step.detail_id && state.mode === 'output' && !q
        node.hidden = !!q && !list.querySelector('details')
      }
      expand.textContent = q ? '收起所有工具' : '展开所有工具'
      expand.disabled = !turn.tools.length
      empty.hidden = cards.some((c) => !c.node.hidden)
    }
    const empty = el('p', '本轮没有匹配的工具或回复。')
    host.append(
      empty,
      el(
        'p',
        '接收、排队和发送完成按每条消息记录。图片为静态预览，JSON 已过滤媒体原文、签名和常见凭据。',
        'flow-note',
      ),
    )
    search.oninput = () => {
      state.query = search.value
      drawFlow()
    }
    expand.onclick = () => {
      const items = cards
        .filter((c) => !c.node.hidden)
        .flatMap((c) => [...c.list.querySelectorAll('.tool-card')])
      const open = items.some((n) => !n.open)
      items.forEach((n) => (n.open = open))
      expand.textContent = open ? '收起所有工具' : '展开所有工具'
    }
    drawFlow()
    discardOldPhotos()
  }
  function hitRate(rows) {
    if (!rows.length || rows.some((r) => !Number.isFinite(r.input) || !Number.isFinite(r.cached)))
      return null
    const total = rows.reduce((a, r) => a + r.input, 0)
    return total > 0 ? rows.reduce((a, r) => a + r.cached, 0) / total : null
  }
  const percentHit = (rate) => (rate == null ? '—' : (rate * 100).toFixed(1) + '%')
  function cachePanel(turn, state = detailState, onPick) {
    const box = el('section', '', 'cache-panel'),
      title = el('div', '', 'cache-title')
    const heading = el('strong', '缓存诊断')
    heading.prepend(icon('chart'))
    title.append(heading, el('span', '本轮命中 ' + percentHit(hitRate(turn.steps))))
    const rows = el('div', '', 'cache-bars'),
      detail = el('div', '', 'cache-detail')
    const pick = (step) => {
      state.cacheStep = step.step
      for (const row of rows.children)
        row.setAttribute('aria-pressed', String(+row.dataset.step === step.step))
      const c = step.comparison || {},
        s = step.stats || {}
      const label =
        step.step === 1
          ? c.previous_at
            ? '与上轮首个请求对比 · ' + dateText(c.previous_at) + ' ' + clockText(c.previous_at)
            : '跨轮对比'
          : '与第 ' + (step.step - 1) + ' 次请求对比'
      const pos = c.index ? '第 ' + c.index + ' 条消息 · ' : ''
      const reason = {
        missing: step.step === 1 ? '没有同会话的上轮首个请求' : '上一请求未记录',
        unavailable: '请求来源或记录不完整，无法比较',
        same: '可见请求内容一致',
        append: '原有消息一致，末尾追加了新内容',
        roll: '历史前缀一致，从上轮同步区开始追加对话',
        shorter: '消息减少，从第 ' + c.index + ' 条开始缺失',
        changed: '首次变化 · ' + pos + (c.first || '请求结构'),
      }
      const result = el('div', reason[c.status] || '没有可用的对比记录', 'cache-diff')
      if (['changed', 'shorter'].includes(c.status)) result.classList.add('different')
      detail.replaceChildren(
        el('small', label + (c.source === 'projected' ? ' · 发送前副本' : '')),
        result,
      )
      if (c.checks) {
        const chips = el('div', '', 'cache-checks')
        for (const [key, name] of Object.entries({
          model: '模型',
          tools: '工具定义',
          choice: '工具选择',
          system: '系统指令',
          base: '初始设定',
          archive: '归档',
          generation: '生成参数',
        })) {
          if (typeof c.checks[key] === 'boolean')
            chips.append(
              el('span', name + (c.checks[key] ? ' 一致' : ' 变化'), c.checks[key] ? '' : 'different'),
            )
        }
        for (const [key, name] of [
          ['replies', '历史回复'],
          ['briefs', '工具摘要'],
        ]) {
          const pair = c[key]
          if (pair?.[1])
            chips.append(
              el(
                'span',
                name + ' ' + pair[0] + '/' + pair[1] + ' 一致',
                pair[0] === pair[1] ? '' : 'different',
              ),
            )
        }
        detail.append(
          chips,
          el(
            'small',
            '上次请求开头连续相同的消息 ' +
              c.matched +
              ' / ' +
              c.total +
              ' 条。对比基于脱敏内容，签名和媒体原文未参与。',
          ),
        )
      }
      if (s.baseline) {
        const state = {
          new: '首次建立',
          reused: '沿用初始设定',
          restored: '已从账本恢复',
          changed: '设定变化后重建',
        }[s.baseline]
        detail.append(
          el(
            'small',
            '账本 · ' +
              state +
              ' · 复用 ' +
              (s.frozen || 0) +
              ' 轮历史快照 · 已归档 ' +
              s.archived +
              ' 轮',
          ),
        )
      }
    }
    box.append(title, el('small', '选择请求查看差异 · 右侧为命中量 / 输入量（token）'), rows, detail)
    for (const step of turn.steps) {
      const rate = hitRate([step]),
        bar = el('span', '', 'cache-track'),
        fill = el('i'),
        btn = el('button', '', 'cache-sample')
      btn.dataset.step = step.step
      fill.style.width = Math.min(100, 100 * (rate || 0)) + '%'
      bar.append(fill)
      btn.append(
        el('span', step.step === 1 ? '首个请求' : '第 ' + step.step + ' 次'),
        bar,
        el('b', percentHit(rate)),
        el('small', amount(step.cached) + ' / ' + amount(step.input)),
      )
      btn.setAttribute('aria-label', '查看第 ' + step.step + ' 次缓存诊断，命中 ' + percentHit(rate))
      btn.onclick = () => {
        pick(step)
        onPick?.(step)
      }
      rows.append(btn)
    }
    pick(
      turn.steps.find((r) => r.step === state.cacheStep) ||
        turn.steps.find((r) => r.comparison?.status === 'changed') ||
        turn.steps[0],
    )
    return box
  }
  function showTrace(turn) {
    const out = $('#report'),
      top = $('#turnStats'),
      r = turn.last
    top.replaceChildren()
    out.replaceChildren()
    const summary = el('div', '', 'totals')
    const { steps, partial } = turn
    for (const [label, key] of [
      ['累计输入', 'input'],
      ['其中命中缓存', 'cached'],
      ['累计输出', 'output'],
    ]) {
      const values = steps.map((s) => s[key])
      const complete = values.every(Number.isFinite)
      const total = complete ? values.reduce((a, b) => a + b, 0) : null
      const cell = el('div')
      cell.append(el('span', label), el('strong', amount(total)))
      summary.append(cell)
    }
    top.append(
      summary,
      el(
        'p',
        partial
          ? '仅统计仍保留的请求，较早的步骤已移出列表。'
          : '本轮 ' + steps.length + ' 次模型请求的 token 合计，缺少用量时显示 —。',
      ),
    )
    top.append(cachePanel(turn))
    if (!r.stats || !r.sizes) {
      out.append(el('p', '本轮未记录上下文统计。'))
      return
    }
    const group = el('div', '', 'columns report-grid'),
      right = el('div', '', 'facts')
    right.append(el('h3', '消息与记忆'), el('p', '第 ' + r.step + ' 次请求 · ' + r.transport))
    if (r.summary_chars != null) {
      const state =
        r.summary_mode === '关闭' ? '关闭' : r.summary_chars ? r.summary_chars + ' 字' : '未生成'
      const fields = [
        ['本轮小总结', state],
        ['会话快照', r.storage],
      ]
      if (r.tool_results)
        fields.splice(1, 0, [
          '工具摘要 · ' + r.tool_results + ' 次返回',
          r.tool_summary_chars ? r.tool_summary_chars + ' 字' : '未生成',
        ])
      for (const [label, value] of fields) {
        const row = el('div', '', 'row')
        row.append(el('span', label), el('strong', value))
        right.append(row)
      }
    }
    if (r.stats.history_clean)
      right.append(
        el(
          'p',
          '历史清洗 · ' +
            r.stats.history_clean +
            '　群友资料 ' +
            r.stats.member_profiles +
            ' 条　动态状态 ' +
            r.stats.group_states +
            ' 条',
        ),
      )
    for (const [k, title] of Object.entries({
      recent: '保留原文',
      archived: '归档轮次',
      chapters: '阶段总结',
      matched: '历史快照匹配',
      replayed: '账本回复回放',
      frozen: '复用历史快照',
      active: '话题及状态命中',
      memory_items: '自动记忆条目',
      recalled: '本轮主动查回',
      duplicates: '重复注入移除',
      aligned: '历史插入识别',
      cleaned: '历史正文清洗',
    })) {
      const row = el('div', '', 'row')
      row.append(el('span', title), el('strong', String(r.stats[k] ?? 0)))
      right.append(row)
    }
    group.append(chart(r.sizes), right)
    out.append(el('h3', '最近一次请求的上下文 · 第 ' + r.step + ' 次'), budgetReport(r.stats), group)
  }
  let roomKind = '',
    peekId = '',
    peekRevision = 0,
    peekToken = 0,
    filterText = ''
  const lens = $('#inspector'),
    photoDialog = $('#photoDialog'),
    wide = matchMedia('(min-width: 1130px)')
  const thumbs = new Map(),
    pendingPics = new Map()
  const peekVisible = () => lens.classList.contains('show-peek')
  const botId = () => (selectedRoom.startsWith('legacy:') ? '' : selectedRoom.split(':')[1])
  const byId = (value) => /^[1-9][0-9]{0,19}$/.test(value)
  const lensLabel = (name, label) => {
    const b = el('span', label, 'lens-label')
    b.prepend(icon(name))
    return b
  }
  function avatar(id, name, kind = 'person') {
    const node = el('span', Array.from(name || '?')[0], 'portrait ' + kind)
    node.title = name || ''
    if (!byId(id) || kind === 'legacy') return node
    const img = new Image()
    img.alt = ''
    img.referrerPolicy = 'no-referrer'
    img.loading = 'lazy'
    img.decoding = 'async'
    img.onerror = () => img.remove()
    img.src =
      kind === 'group'
        ? 'https://p.qlogo.cn/gh/' + id + '/' + id + '/100'
        : 'https://q1.qlogo.cn/g?b=qq&s=100&nk=' + id
    node.append(img)
    return node
  }
  function roomHead(room, bots) {
    const info = room ? roomInfo(room, bots) : null
    $('#roomTitle').textContent = info?.title || '对话记录'
    $('#roomTitle').title = info?.label || ''
    $('#roomType').textContent = info?.type || ''
    $('#roomMeta').textContent = info
      ? [info.number === info.title ? '' : info.number, room.turns + ' 轮对话']
          .filter(Boolean)
          .join('   ·   ')
      : ''
    const account = $('.account'),
      id = room ? botId() : ''
    if (account.dataset.bot === id) return
    account.dataset.bot = id
    const user = el('div')
    user.append(el('b', '夏目安安'), el('small', id ? 'QQ  ' + id : '安安酒馆'))
    account.replaceChildren(avatar(id, '夏目安安', 'bot'), user, icon('sparkle'))
  }
  function displayQuestion(row) {
    const text = (row.question || '')
      .replace(/\[Image (\d+)( in quoted message)?: original path [^\]\n]+\]/g, (_, n, quoted) =>
        row.images?.[Number(n) - 1] ? '' : '〔' + (quoted ? '引用图片' : '图片') + ' ' + n + '〕',
      )
      .trim()
    return text === '<attachment>' && row.images?.length ? '' : text
  }
  function hideRooms() {
    lens.classList.remove('show-rooms')
  }
  $('#roomBack').onclick = () => {
    togglePeek(false)
    lens.classList.add('show-rooms')
  }
  all('.lens-filters [data-kind]').forEach(
    (b, i) =>
      (b.onclick = () => {
        roomKind = b.dataset.kind
        $('.lens-filters').style.setProperty('--pos', i * 100 + '%')
        all('.lens-filters [data-kind]').forEach((n) => n.setAttribute('aria-pressed', String(n === b)))
        drawRooms()
      }),
  )
  $('#roomList').onkeydown = (e) => {
    if (['ArrowUp', 'ArrowDown'].includes(e.key)) {
      const next = e.key === 'ArrowUp' ? e.target.previousElementSibling : e.target.nextElementSibling
      if (next) {
        e.preventDefault()
        next.focus()
      }
    }
  }
  const photoTitle = (p) =>
    ({
      quote: '引用图片',
      history: '历史来图',
      history_quote: '历史引用',
      sent: '安安发送',
      artwork: '画室作品',
      input: '用户来图',
      context: '上下文图片',
      tool: '工具图片',
      review: '主动重看',
      video: '视频',
      audio: '音频',
    })[p.kind] || '上下文图片'
  const timedMedia = (r) => r.kind === 'video' || r.kind === 'audio'
  const missingCaption = (r) =>
    r.turn_summary
      ? '缺少单段描述，可参考该轮工具摘要。'
      : timedMedia(r)
        ? '暂无片段描述'
        : '暂无画面描述'
  function retention(p) {
    if (p.status === 'pending') return '尚未确认'
    if (p.status === 'unavailable') return '原件不可用'
    if (p.age > 3)
      return '第 ' + p.age + ' 轮 · ' + (p.summary ? '仅摘要' : p.turn_summary ? '整轮摘要' : '无摘要')
    return p.age ? p.age + '/3' + (p.age === 3 ? ' · 下轮转摘要' : '') : ''
  }
  function photoSteps(steps) {
    const ranges = []
    for (let i = 0; i < steps.length; i++) {
      const first = steps[i]
      while (steps[i + 1] === steps[i] + 1) i++
      ranges.push(first === steps[i] ? first : first + '–' + steps[i])
    }
    return '第 ' + ranges.join('、') + ' 步'
  }
  function photoInfo(p) {
    const labels = [photoTitle(p)]
    if (p.age) labels.push(retention(p))
    if (p.summary) labels.push(p.summary)
    if (p.steps?.length) labels.push(photoSteps(p.steps))
    if (p.sent_steps?.length) labels.push(photoSteps(p.sent_steps) + '已发给 QQ')
    return labels.join(' · ')
  }
  // Keep attribution beside the speaker, with one set of thumbnails per turn.
  function photoLinks(images, gallery) {
    const links = el('div', '', 'photo-links')
    for (const [id, p] of new Map(images.map((p) => [p.id, p]))) {
      const group = Object.values(gallery).find((list) => list.some((item) => item.id === id)) || images
      const index = group.findIndex((item) => item.id === id)
      const link = el('button', photoTitle(p) + (group.length > 1 ? ' · 图 ' + (index + 1) : ''))
      link.prepend(icon('photo'))
      link.onclick = () => {
        slides = group
        showPhoto(index)
      }
      links.append(link)
    }
    return links
  }
  function turnGallery(gallery, host, visuals = []) {
    const fragment = document.createDocumentFragment()
    const notes = new Map(
      visuals.filter((v) => v.digest && v.status === 'original').map((v) => [v.digest, v]),
    )
    for (const [key, title] of [
      ['viewed', '本轮新图'],
      ['review', '主动重看的图片'],
      ['history', '历史图片回放'],
      ['context', '来源未确认的图片'],
      ['projected', '仅在组装副本中出现'],
      ['sent', '安安发送的图片'],
    ]) {
      const items = gallery?.[key]?.map((p) => ({ ...p, summary: notes.get(p.id)?.summary }))
      if (!items?.length) continue
      const previous = host.querySelector('[data-gallery="' + key + '"]')
      const signature = JSON.stringify(items)
      if (previous?.galleryKey === signature) {
        fragment.append(previous)
        continue
      }
      const box = el('details', '', 'turn-gallery')
      box.galleryKey = signature
      box.dataset.gallery = key
      box.open = previous?.open ?? key !== 'context'
      const summary = el('summary')
      summary.append(icon('photo'), el('span', title), el('small', items.length + ' 张'), icon('next'))
      box.append(summary, photoStrip(items, true))
      fragment.append(box)
    }
    const groups = [
      [
        'video',
        '历史视频回放',
        visuals.filter((r) => r.kind === 'video' && r.age > 1 && r.status === 'original'),
      ],
      [
        'audio',
        '历史音频回放',
        visuals.filter((r) => r.kind === 'audio' && r.age > 1 && r.status === 'original'),
      ],
      ['images', '图片摘要', visuals.filter((r) => !timedMedia(r) && r.status === 'original')],
      [
        'expired',
        '已停止回放的附件',
        visuals.filter((r) => ['summary', 'legacy', 'unavailable'].includes(r.status)),
      ],
    ]
    for (const [key, title, rows] of groups) {
      if (!rows.length) continue
      const box = el('details', '', 'turn-gallery retention-list')
      box.dataset.gallery = key
      const timed = key === 'video' || key === 'audio'
      box.open = host.querySelector('[data-gallery="' + key + '"]')?.open ?? timed
      const head = el('summary')
      head.append(
        icon(timed ? 'play' : 'layers'),
        el('span', title),
        el('small', rows.length + ' 项'),
        icon('next'),
      )
      box.append(head)
      for (const r of rows.slice().reverse()) {
        const card = el('article', '', 'clip-card'),
          line = el('div', '', 'clip-title')
        const origin = r.age === 1 ? '本轮' : r.age === 2 ? '上一轮' : r.age - 1 + ' 轮前'
        const name = r.status === 'legacy' ? '旧版图片' : photoTitle(r)
        const chip = el('span', retention(r))
        chip.dataset.status = r.status === 'unavailable' ? 'missing' : r.status
        line.append(el('b', origin + ' · ' + name + (r.image ? ' ' + r.image : '')), chip)
        card.append(line)
        if (timedMedia(r) && r.label)
          card.append(
            el('small', r.label.replace(r.id, '').trim().replace('已载入', '片段').split('。')[0]),
          )
        clipNotes(
          card,
          (r.status === 'legacy' && r.summary ? '当轮小结 · ' : '') + (r.summary || missingCaption(r)),
          r.reaction,
        )
        if (r.id) card.append(el('code', r.id))
        box.append(card)
      }
      fragment.append(box)
    }
    return fragment
  }
  function turnMedia(rows, host, visuals = [], timeline = []) {
    rows = rows?.filter((r) => !r.id?.startsWith('image_'))
    if (!rows?.length) return document.createDocumentFragment()
    const box = el('details', '', 'turn-gallery turn-media')
    box.open = host.querySelector('.turn-media')?.open ?? true
    const head = el('summary')
    head.append(icon('play'), el('span', '本轮音视频'), el('small', rows.length + ' 段'), icon('next'))
    box.append(head)
    const states = {
      pending: '等待回复',
      off: '记录已关闭',
      saved: '已写入索引',
      kept: '保留原摘要',
      missing: '未提取到摘要',
      error: '写入失败',
      cancelled: '本轮未完成',
      expired: '媒体已清理',
    }
    const origins = { input: '直接载入', bili_understand: 'B 站', native_media_review: '重看' }
    const fallback = rows.some((r) => r.status === 'missing') && timeline.at(-1)?.output?.tool_summary
    for (const r of rows) {
      const card = el('article', '', 'clip-card')
      const title = el('div', '', 'clip-title')
      const label = r.label.split(' 已载入 ')[0]
      const source = Object.hasOwn(origins, r.source) ? origins[r.source] : '工具载入'
      title.append(el('b', '媒体 ' + r.number + ' · ' + source + ' ' + label))
      const badge = el('span', states[r.status] || '状态未知')
      badge.dataset.status = r.status
      title.append(badge)
      const range = r.label.slice(label.length).split('。')[0].trim()
      const clip = visuals.find((v) => v.age === 1 && v.media === r.number)
      card.append(
        title,
        el('small', '第 ' + r.step + ' 次请求 · ' + range + (clip ? ' · 原件 ' + retention(clip) : '')),
      )
      clipNotes(card, r.summary || clip?.summary, r.reaction || clip?.reaction)
      if (r.status === 'missing' && !fallback)
        card.append(el('p', '未提取到这段媒体的独立描述，原记录未改动。'))
      if (r.status === 'kept') card.append(el('small', '本次只看了片段，未覆盖已有摘要。'))
      const id = el('code', r.id)
      id.title = '媒体编号，双击可选中'
      card.append(id)
      box.append(card)
    }
    if (fallback) {
      const details = el('details', '', 'clip-card turn-summary-ref')
      details.open = host.querySelector('.turn-summary-ref')?.open ?? false
      details.append(el('summary', '参考整轮工具摘要'), el('p', fallback))
      box.append(details)
    }
    return box
  }
  let pictureNumber = 0,
    slide = 0,
    slides = []
  async function loadPhoto(p, full = false) {
    const room = selectedRoom,
      key = room + ':' + p.id + ':' + full
    if (!full && thumbs.has(key)) return thumbs.get(key)
    if (!pendingPics.has(key)) {
      const promise = bridge
        .apiPost('picture', { room, id: p.id, full })
        .then((data) => {
          const url = 'data:image/jpeg;base64,' + data.jpeg
          if (!full && room === selectedRoom && document.querySelector('#inspectBody').checked) {
            if (thumbs.size >= 100) thumbs.delete(thumbs.keys().next().value)
            thumbs.set(key, url)
          }
          return url
        })
        .finally(() => pendingPics.delete(key))
      pendingPics.set(key, promise)
    }
    return pendingPics.get(key)
  }
  const photoWatcher = new IntersectionObserver(
    (entries) => {
      for (const { isIntersecting, target } of entries) {
        if (!isIntersecting) continue
        photoWatcher.unobserve(target)
        if (target.isConnected) target.loadPicture()
      }
    },
    { rootMargin: '180px' },
  )
  function discardOldPhotos() {
    photoWatcher.disconnect()
    all('.photo-tile:not(.loaded,.failed)').forEach((n) => photoWatcher.observe(n))
  }
  function photoStrip(images, small = false) {
    const group = el('div', '', 'photo-strip' + (small ? ' compact' : ''))
    for (const [index, p] of images.entries()) {
      const button = el('button', '', 'photo-tile')
      button.title = '放大 · ' + photoInfo(p)
      button.setAttribute('aria-label', button.title)
      const ratio = Math.max(0.64, Math.min(2.1, p.width / p.height || 1))
      if (!small && images.length === 1) {
        button.style.aspectRatio = String(ratio)
        button.style.width = Math.min(328, 211 * ratio) + 'px'
      }
      button.append(icon('photo'))
      const img = new Image()
      img.alt = photoTitle(p)
      img.onload = () => button.classList.add('loaded')
      const failed = () => {
        button.classList.add('failed')
        button.replaceChildren(el('span', '暂无预览'))
      }
      img.onerror = failed
      button.loadPicture = () =>
        loadPhoto(p)
          .then((url) => {
            if (button.isConnected) img.src = url
          })
          .catch(failed)
      button.append(img)
      if (small || p.kind === 'quote') button.append(el('span', photoTitle(p), 'photo-caption'))
      if (p.age) button.append(el('span', p.age + '/3', 'photo-age'))
      if (p.steps && images.length > 1) button.append(el('span', String(index + 1), 'photo-num'))
      button.onclick = () => {
        slides = images
        showPhoto(index)
      }
      group.append(button)
      photoWatcher.observe(button)
    }
    return group
  }
  async function showPhoto(n) {
    slide = (n + slides.length) % slides.length
    const p = slides[slide],
      token = ++pictureNumber,
      viewer = $('#photoFrame img'),
      status = $('#photoFrame span')
    $('#photoLabel').textContent = photoInfo(p) + '  ·  ' + p.width + ' × ' + p.height
    $('.photo-actions span').textContent = slide + 1 + ' / ' + slides.length
    $('.photo-actions').hidden = slides.length < 2
    viewer.removeAttribute('src')
    status.textContent = '加载中…'
    if (!photoDialog.open) photoDialog.showModal()
    try {
      const url = await loadPhoto(p, true)
      if (token !== pictureNumber) return
      viewer.src = url
      status.textContent = ''
    } catch {
      if (token === pictureNumber) status.textContent = '图片不可用'
    }
  }
  $('#photoPrev').onclick = () => showPhoto(slide - 1)
  $('#photoNext').onclick = () => showPhoto(slide + 1)
  $('#photoClose').onclick = () => photoDialog.close()
  photoDialog.onclick = (e) => {
    if (e.target === photoDialog) photoDialog.close()
  }
  photoDialog.onclose = () => {
    pictureNumber++
    slides = []
    $('#photoFrame img').removeAttribute('src')
  }
  photoDialog.onkeydown = (e) => {
    if (e.key === 'ArrowLeft') showPhoto(slide - 1)
    if (e.key === 'ArrowRight') showPhoto(slide + 1)
  }

  function chatTurn(turn, running) {
    const block = el('div', '', 'chat-pair')
    block.dataset.turn = turn.turn_id
    function message(row, bot, tag = '') {
      const node = el('div', '', 'chat-message ' + (bot ? 'from-bot' : 'from-user'))
      const name = bot ? '夏目安安' : row.sender || (row.steer ? '发言人未确认' : '用户')
      const person = avatar(bot ? botId() : row.sender_id, name, bot ? 'bot' : 'user')
      const stamp = bot ? (row.at ? eventClock(row.at, turn.at) : '') : messageStamp(row)
      const who = el('div', '', 'who')
      const author = el('b', name)
      author.title = bot ? botId() : authorLabel(row)
      who.append(author)
      if (bot) who.append(el('span', 'BOT', 'bot-badge'))
      if (tag) who.append(el('span', tag, 'chat-tag'))
      who.append(el('time', stamp))
      if (!bot && processingDelay(row)) who.title = processingDelay(row)
      node.append(person, who)
      block.append(node)
      return node
    }
    const live = (turn.live_say || []).map((r) => ({
      ...r,
      at: (r.sent_ms || r.received_ms) / 1000,
      live: true,
    }))
    const messages = [
      ...live,
      ...(turn.followups || []),
      ...(turn.speech || []),
      ...(turn.sent_images || []),
    ].sort((a, b) => a.step - b.step || (a.at || 0) - (b.at || 0))
    function reply(node, text, row) {
      const card = el('button', '', 'bubble bot-card')
      card.append(el('span', text, 'bot-copy'))
      card.disabled = !turn.latest || !!row?.live
      card.onclick = () => {
        if (row) openTurn(turn.turn_id, row)
        else {
          pinned = true
          selectPeek(turn)
        }
      }
      node.append(card)
    }
    for (const row of [turn, ...messages]) {
      if (row.kind === 'sent') {
        const img = message(row, true, '')
        img.classList.add('sent-image')
        img.append(photoStrip([row]))
      } else if ((row.detail_id || row.live) && row.text) {
        const state = { queued: '排队中', failed: '发送未确认', cancelled: '已取消' }[row.status]
        const node = message(row, true, state || '')
        node.classList.toggle('waiting-say', row.status === 'queued')
        node.classList.toggle('failed-say', row.status === 'failed' || row.status === 'cancelled')
        reply(node, row.text, row)
      } else {
        const node = message(row, false, row.steer ? '补充发言' : '')
        const content = el('div', '', 'bubble user-card')
        inputContent(content, row)
        node.append(content)
      }
    }
    const bot = message({ at: turn.answer_at }, true)
    if (live.length && !turn.answer) {
      bot.remove()
      return block
    }
    if (messages.at(-1)?.kind === 'sent' && turn.answer) bot.classList.add('continuation')
    const pending = running
      ? turn.transport === '工具调用'
        ? '正在调用工具…'
        : '正在生成回复…'
      : turn.transport === '请求失败'
        ? '请求失败，点此查看详情'
        : turn.transport === '工具调用'
          ? '记录止于工具调用，未收录最终回复'
          : '没有可展示的最终正文'
    reply(bot, turn.answer || (turn.send_failed ? '发送未确认，队列已停止' : pending))
    if (turn.interrupted) bot.append(el('span', '流式接收中断，已发消息不会重发', 'guard-note'))
    if (turn.latest) {
      const details = el('button', '', 'bubble-action')
      details.append(
        icon('orbit'),
        el('span', turn.steps + ' 次请求  ·  ' + turn.tools + ' 次工具'),
        icon('next'),
      )
      details.onclick = () => openTurn(turn.turn_id)
      bot.append(details)
    }
    if (turn.blocked_chars)
      bot.append(el('span', '已拦截非结构化文本 · ' + turn.blocked_chars + ' 字符', 'guard-note'))
    if (turn.legacy_speech) bot.append(el('span', '旧版工具附带的文本已隐藏，原记录保留', 'guard-note'))
    if (turn.summary || turn.comment) {
      const notes = el('div', '', 'reply-notes')
      for (const [key, label] of [
        ['summary', '小总结'],
        ['comment', '留言'],
      ]) {
        if (!turn[key]) continue
        const note = el('div', '', 'reply-note ' + key)
        note.append(lensLabel(key === 'summary' ? 'note' : 'chat', label), el('span', turn[key]))
        notes.append(note)
      }
      bot.append(notes)
    }
    return block
  }
  $('#showNotes').onclick = () => {
    const follow = nearBottom()
    $('#showNotes').setAttribute('aria-pressed', String(!lens.classList.toggle('hide-notes')))
    if (follow) scrollLatest()
  }
  function filterChat(q) {
    filterText = q.trim().toLowerCase()
    let count = 0
    for (const node of all('.chat-pair')) {
      node.hidden = !!filterText && !node.textContent.toLowerCase().includes(filterText)
      if (!node.hidden) count++
    }
    for (const node of all('#chatFeed .day')) node.hidden = !!filterText
    $('#chatFind span').textContent = count + ' 轮'
  }
  function findMessages(show) {
    $('#chatFind').hidden = !show
    const input = $('#chatFind input')
    if (show) input.focus()
    else {
      input.value = ''
      filterChat('')
    }
  }
  $('#findInChat').onclick = () => findMessages($('#chatFind').hidden)
  $('#chatFind button').onclick = () => findMessages(false)
  $('#chatFind input').oninput = (e) => filterChat(e.target.value)
  $('#chatFind input').onkeydown = (e) => {
    if (e.key === 'Escape') findMessages(false)
  }

  function togglePeek(show) {
    lens.classList.toggle('show-peek', show)
    $('#lensInfo').setAttribute('aria-pressed', String(show))
    if (show) hideRooms()
  }
  function resetLens() {
    hideRooms()
    pinned = false
    peekToken++
    peekId = ''
    peekRevision = 0
    $('#peekContent').replaceChildren()
    if (photoDialog.open) photoDialog.close()
    thumbs.clear()
    photoWatcher.disconnect()
    findMessages(false)
    togglePeek(wide.matches)
  }
  $('#closePeek').onclick = () => togglePeek(false)
  $('#lensInfo').onclick = () => {
    if (peekVisible()) togglePeek(false)
    else {
      const turn = feed.get(peekId) || [...feed.values()].sort((a, b) => b.seq - a.seq)[0]
      if (turn) selectPeek(turn)
      else togglePeek(true)
    }
  }
  wide.onchange = () => {
    togglePeek(wide.matches)
    if (wide.matches && !lens.hidden)
      updateLens(
        [...feed.values()].sort((a, b) => a.seq - b.seq),
        false,
      )
  }
  togglePeek(wide.matches)
  function updateLens(items, disabled, follow = nearBottom()) {
    filterChat(filterText)
    discardOldPhotos()
    if (disabled) {
      resetLens()
      togglePeek(false)
      return
    }
    const last = items.filter((t) => t.latest).at(-1)
    if (!last) {
      $('#peekContent').replaceChildren(el('p', '等待下一轮对话…', 'empty'))
      return
    }
    for (const n of all('.chat-pair')) n.classList.toggle('inspected', n.dataset.turn === peekId)
    const current = feed.get(peekId)
    const turn = current && (!follow || pinned) ? current : last
    if (peekVisible() && (turn.turn_id !== peekId || turn.revision !== peekRevision)) selectPeek(turn)
  }
  async function selectPeek(turn) {
    const token = ++peekToken
    if (peekId !== turn.turn_id) {
      viewMode = 'cache'
      stepNumber = 0
    }
    const host = $('#peekContent')
    togglePeek(true)
    peekId = turn.turn_id
    peekRevision = turn.revision
    for (const n of all('.chat-pair')) n.classList.toggle('inspected', n.dataset.turn === peekId)
    if (host.dataset.turn !== turn.turn_id) host.replaceChildren(el('p', '正在读取…', 'empty'))
    host.dataset.turn = turn.turn_id
    try {
      const data = await bridge.apiPost('detail', { id: turn.latest, room: selectedRoom })
      if (token !== peekToken) return
      renderPeek(turn, data)
    } catch {
      if (token === peekToken) host.replaceChildren(el('p', '无法读取这轮请求。', 'empty'))
    }
  }
  function renderPeek(turn, data) {
    const host = $('#peekContent'),
      steps = data.requests
    const position = host.scrollTop
    const photos = turnGallery(data.gallery, host, data.visuals)
    const media = turnMedia(data.media, host, data.visuals, data.timeline)
    host.replaceChildren()
    const heading = el('div', '', 'peek-model'),
      model = el('div')
    model.append(
      el('b', steps.at(-1).model || data.model || '模型未记录'),
      el(
        'small',
        '第 ' + (turn.room_seq || turn.seq) + ' 轮  ·  ' + clockText(turn.answer_at || turn.at),
      ),
    )
    heading.append(lensLabel('sparkle', ''), model)
    const chip = el('span', steps.at(-1).transport, 'status-chip')
    heading.append(chip)
    const totals = el('div', '', 'peek-totals')
    for (const [k, l] of [
      ['input', '输入'],
      ['output', '输出'],
      ['cached', '缓存命中'],
    ]) {
      const total = steps.every((s) => Number.isFinite(s[k])) ? steps.reduce((a, s) => a + s[k], 0) : null
      const cell = el('div')
      cell.append(el('span', l), el('b', k === 'cached' ? percentHit(hitRate(steps)) : amount(total)))
      cell.title = l + '  ' + amount(total) + ' tokens'
      totals.append(cell)
    }
    const bar = el('div', '', 'peek-track'),
      fill = el('i')
    fill.style.width = 100 * (hitRate(steps) || 0) + '%'
    bar.append(fill)
    host.append(heading, totals, bar)
    const calls = el('div', '', 'peek-section')
    const title = el('h3', '请求过程')
    const seconds = steps.at(-1).at - steps[0].request_at
    title.append(el('small', seconds >= 0 ? '共 ' + elapsed(seconds * 1000) : steps.length + ' 次请求'))
    calls.append(title)
    for (const s of steps) {
      const row = el('button', '', 'peek-step')
      const label = el('span')
      const name = stepTitle(s)
      label.append(
        el('b', name),
        el(
          'small',
          (s.fallback ? '备用 · ' + s.model + ' · ' : '') +
            '第 ' +
            s.step +
            ' 次请求' +
            (Number.isFinite(s.duration_ms) ? ' · ' + (s.duration_ms / 1000).toFixed(1) + ' s' : ''),
        ),
      )
      const symbol =
        s.transport !== '工具调用'
          ? 'chat'
          : name.includes('图')
            ? 'photo'
            : name.includes('搜索')
              ? 'search'
              : name.includes('发言')
                ? 'chat'
                : 'tools'
      row.append(lensLabel(symbol, ''), label, icon('next'))
      row.dataset.step = s.step
      row.onclick = () => {
        pinned = true
        chooseStep(s)
      }
      calls.append(row)
    }
    host.append(calls)
    const tabBar = el('div', '', 'switches peek-tabs'),
      content = el('div', '', 'trace-content')
    const grouped = groupTurns(steps)[0]
    let picked =
      steps.find((v) => v.step === stepNumber) ||
      steps.find((v) => v.comparison?.status === 'changed') ||
      steps[0]
    const modeButtons = []
    const jump = el('button', '猫神引导', 'link')
    jump.onclick = () => go('guide')
    const shortcuts = el('div', '', 'inspect-tabs')
    const settings = el('button', '清洗与预算', 'link')
    settings.onclick = () => go('policy', 'budget')
    const library = el('button', '资料注入', 'link')
    library.onclick = () => go('data')
    shortcuts.append(jump, library, settings)
    function chooseStep(s) {
      picked = s
      stepNumber = s.step
      for (const row of calls.querySelectorAll('[data-step]'))
        row.setAttribute('aria-pressed', String(+row.dataset.step === stepNumber))
      if (viewMode !== 'cache') show()
      else {
        const match = content.querySelector('[data-step="' + stepNumber + '"]')
        if (match?.getAttribute('aria-pressed') !== 'true') match?.click()
      }
    }
    let pending = 0
    async function show() {
      const req = ++pending,
        step = picked,
        mode = viewMode
      for (const b of modeButtons) b.setAttribute('aria-pressed', String(b.dataset.kind === mode))
      content.replaceChildren()
      if (mode === 'cache') {
        content.append(cachePanel(grouped, { cacheStep: step.step }, chooseStep))
        return
      }
      if (mode === 'media') {
        content.append(mediaBlock)
        return
      }
      if (!step.available) {
        content.append(el('p', '本次请求未保留详情。'))
        return
      }
      content.append(el('p', '正在读取…'))
      try {
        const current =
          step.detail_id === turn.latest
            ? data
            : await bridge.apiPost('detail', { id: step.detail_id, room: selectedRoom })
        if (req !== pending || !content.isConnected || peekId !== turn.turn_id) return
        const trace = current.timeline.find((n) => n.step === step.step)
        const label =
          {
            gemini: 'Gemini 实际请求',
            openai: '兼容接口实际请求',
            projected: '发送前组装副本',
            limited: '请求体超限',
          }[current.source] || '来源未记录'
        content.replaceChildren(el('div', '第 ' + step.step + ' 次 · ' + label, 'hint'))
        const rows =
          mode === 'input'
            ? segments(current.request, trace?.images)
            : mode === 'output'
              ? trace
                ? outputRows(trace, false)
                : []
              : [
                  {
                    title: '已过滤的输入与输出',
                    fields: [
                      [
                        '',
                        asText({
                          model: current.model,
                          request: current.request,
                          output: current.output,
                        }),
                      ],
                    ],
                  },
                ]
        rowBrowser(content, rows, mode)
      } catch {
        if (req === pending) content.replaceChildren(el('p', '无法读取，点击标签重试。'))
      }
    }
    const mediaBlock = el('div')
    mediaBlock.append(media, photos)
    if (!mediaBlock.childElementCount) mediaBlock.append(el('p', '本轮没有媒体记录。'))
    for (const [mode, text] of Object.entries({
      input: '输入',
      output: '输出',
      cache: '缓存',
      media: '媒体',
      json: 'JSON',
    })) {
      const b = el('button', text)
      b.dataset.kind = mode
      b.onclick = () => {
        viewMode = mode
        pinned = true
        show()
      }
      modeButtons.push(b)
      tabBar.append(b)
    }
    host.append(tabBar, content, shortcuts)
    stepNumber = picked.step
    for (const row of calls.querySelectorAll('[data-step]'))
      row.setAttribute('aria-pressed', String(+row.dataset.step === stepNumber))
    show()
    const follow = el('button', '跟随最新', 'link')

    follow.onclick = () => $('#jump').click()
    heading.append(follow)
    const more = el('button', '完整请求与输出', 'peek-more')
    more.append(icon('next'))
    more.onclick = () => openTurn(turn.turn_id)
    host.append(more)
    host.scrollTop = position
  }

  let viewMode = 'cache',
    stepNumber = 0,
    pinned = false
  let savedScroll = 0
  return {
    activate(show) {
      if (!show) savedScroll = scroller.scrollTop
      lens.hidden = !show
      if (show) scroller.scrollTop = savedScroll
      updateWatch()
    },
    reload(reset) {
      if (reset) {
        resetChat()
        rooms = []
        selectedRoom = ''
        drawRooms()
      }
      if (watching()) loadTraces()
    },
  }
}
