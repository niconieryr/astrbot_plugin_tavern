import { requestGroups, orderedRows, resultSummary, pairLatest, toolTitle, replyFields } from './request-groups.mjs'
import { icon, el, bridge, budgetReport, chart } from './common'
import { afterChat, catalogue, profileById } from './guide'

const guideFields = new Set(['instructions', 'guide_rules', 'guide_history', ...afterChat.map((slot) => 'guide_' + slot)])

// Keep the incremental log viewer mounted. Histories can be long and contain
// decoded images, native selections, and partially streamed tool deliveries.
export function attachInspector(go, guides, selectProfile) {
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
    if (historical) {
      liveStatus('历史记录')
      return
    }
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
    focusId = '',
    historical = false,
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
    $('#turnSearch').value = ''
    $('#turnHits').hidden = $('#requestReport').hidden = true
    $('#drawerBody').hidden = false
    for (const selector of [
      '#turnStats',
      '#detailView',
      '#report',
      '#requestRail',
      '#turnCount',
      '#turnHits',
    ])
      $(selector).replaceChildren()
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
    focusId = ''
    historical = false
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
    const resume = historical
    resetChat()
    selectedRoom = room
    drawRooms()
    if (resume) updateWatch()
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
    if (historical) {
      resetChat()
      updateWatch()
      loadTraces()
      return
    }
    pinned = false
    scrollLatest()
    const last = [...feed.values()].filter((t) => t.latest).sort((a, b) => b.seq - a.seq)[0]
    if (last) selectPeek(last)
  }
  scroller.onscroll = () => {
    $('#jump').hidden = !historical && nearBottom()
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
  function inputContent(host, row, compact = false) {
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
    let photos = row.images || []
    if (compact) {
      const quotes = host.querySelectorAll('blockquote')
      const quoted = photos.filter((p) => p.kind === 'quote' && quotes.length === 1)
      if (quoted.length) {
        const text = quotes[0].querySelector('div')
        text.textContent = text.textContent.replace(/\[Image\]/gi, '').trim()
        quotes[0].prepend(photoStrip(quoted, true))
        photos = photos.filter((p) => !quoted.includes(p))
      }
      for (const quote of quotes) host.append(quote)
    }
    if (photos.length) host.append(photoStrip(photos, compact))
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
    $('#jump').hidden = !historical && nearBottom()
  }
  async function loadTraces(prepend = false) {
    if (!watching() || (historical && !prepend)) return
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
        ...(focusId ? { focus: focusId } : {}),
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
      if (!prepend) {
        historical = !!data.historical
        if (historical) stopWatch()
      }
      activeChat = historical ? [] : data.active || []
      for (const t of data.turns) {
        if (feed.get(t.turn_id)?.revision === t.revision) continue
        changed = true
        feed.set(t.turn_id, t)
      }
      if (!prepend && revision && data.more) queued = true
      if (prepend || !revision) older = !!data.more
      if (!prepend) revision = data.revision || 0
      const target = focusId
      focusId = ''
      if (target && feed.has(target)) {
        pinned = true
        peekId = target
      }
      const state = data.disabled ? '已暂停' : historical ? '历史记录' : online ? '实时更新中' : '手动刷新'
      liveStatus(state, online && !data.disabled && !historical)
      if (changed) drawChat(data.disabled, prepend)
      if (target) {
        const node = all('.chat-pair').find(n => n.dataset.turn === target)
        if (node) {
          const reply = node.querySelector('.from-bot') || node
          reply.scrollIntoView({ block: 'center' })
          reply.querySelector('button')?.focus({ preventScroll: true })
        } else if (!data.disabled) liveStatus('找不到这轮联系记录')
      }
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
  $('#refreshTraces').onclick = () => {
    if (historical) $('#jump').click()
    else loadTraces()
  }
  function openTurn(id, row = null) {
    closeDetail()
    selectedId = id
    detailState = {
      mode: 'input',
      ordered: false,
      stepId: row?.detail_id || null,
      questions: new Map(),
    }
    $('#detailView').replaceChildren(el('p', '正在读取本轮请求…'))
    drawer.showModal()
    $('#requestMain').scrollTop = 0
    readDetail(detailState.stepId || feed.get(id).latest)
  }
  async function readDetail(key) {
    const lastId = detailId
    const token = ++readId,
      uid = selectedId
    try {
      $('#drawerBody').setAttribute('aria-busy', 'true')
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
      $('#drawerBody').removeAttribute('aria-busy')
      renderDetail(d, turn, detailState)
      if (lastId !== key) $('#requestMain').scrollTop = 0
    } catch (e) {
      if (token !== readId) return
      $('#drawerBody').removeAttribute('aria-busy')
      $('#requestReport').hidden = true
      $('#detailView').replaceChildren(el('p', e.message || '请求读取失败，请重新打开。'))
      $('#report').replaceChildren()
      $('#turnStats').replaceChildren()
    }
  }
  function parsePart(v) {
    if (typeof v === 'string' && /^\s*[\[{"]/.test(v)) {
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
  function segments(body = {}, images = [], inputCount = 1, stats = {}) {
    const profileId = stats?.guide_profile_id ?? 'profile_default'
    const sections = stats?.guide_sections ?? []
    const rows = []
    const labels = {
      system_extra: '系统补充',
      startup: '启动消息',
      opening: '开场引导',
      summon: '召唤术',
      bridge: '衔接',
      first_input: '初始行动',
      continuation: '继续对话引导',
      init_end: '初始收尾',
      before_sync: '末尾引导',
      sync_end: '当轮补充',
      guide_history: '聊天记录之前',
      guide_role: '角色控制',
      guide_intimacy: '涩涩要求',
      guide_style: '文风要求',
      guide_extra: '额外设定',
      guide_format: '格式要求',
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
      chapter_request: '阶段总结要求（旧）',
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
      image_selection: '图片选择',
    })
    const add = (title, value, kind = 'guide', msg = 0) =>
      rows.push({ title, kind, msg, fields: [['', asText(value)]] })
    function system(p) {
      const text = p?.text ?? p
      const match =
        typeof text === 'string' && text.match(/\n<style_examples>\n(.*?)\n<\/style_examples>$/s)
      add('系统指令', match ? text.slice(0, match.index) : text)
      if (match) add('人设示例 · 仅供模仿语气', parsePart(match[1]))
    }
    const sys = body.systemInstruction ?? body.system_instruction
    if (sys) for (const p of sys.parts || [sys]) system(p)
    const inputs = []
    const messages = body.contents || body.contexts || body.messages || []
    const lastModel = messages.findLastIndex((msg) => msg.role === 'model' || msg.role === 'assistant')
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
          card = { title: num + role, fields: [], msg: i + 1, kind: 'history' }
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
        let inputCard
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
          inputCard = card
          inputs.push(card)
          card.actor = sender.name
          card.stamp = v.time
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
          if (
            inputCard &&
            [
              'mentions',
              'bot_mentions',
              'quoted_mentions',
              'quoted_sender_ids',
              'image_sources',
            ].includes(key)
          ) {
            inputCard.fields.push([labels[key], asText(value)])
            continue
          }
          const prefix =
            v.context === 'sync' ? '末尾同步 · ' : v.context === 'init_world' ? '初始设定 · ' : ''
          if (key === 'guide_sections' && Array.isArray(value)) {
            value.forEach((text, i) =>
              extras.push([num + prefix + (sections[i] || '引导 ' + (i + 1)), text, 'inject']),
            )
            continue
          }
          if (
            ['init_world', 'sync'].includes(v.context) &&
            guideFields.has(key) &&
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
                'module',
              ])
            }
            continue
          }
          extras.push([
            num + prefix + (key === 'instructions' ? '人设与引导' : labels[key] || key),
            Array.isArray(value) && value.every((x) => typeof x === 'string')
              ? value.join('\n\n')
              : value,
            v.context === 'sync' ? 'inject' : v.context === 'init_world' ? 'guide' : 'history',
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
        card = undefined
        if (name === 'soliumbra_reply' || name === 'say') answer(args)
        else if (name === 'soliumbra_say') field('安安', args?.text || '空白或重复，已略过', '发言')
        else if (name === 'context' && ['call_init_context_00', 'call_sync_final'].includes(id)) {
          field(name, args?.query ?? args, '上下文回放')
          card.kind = id === 'call_sync_final' ? 'inject' : 'guide'
        } else {
          field(name, args, '工具调用')
          card.kind = 'call'
          card.toolName = name
          card.callKey = id || name
          card.lastBatch = i === lastModel
        }
      }
      function returned(name, value, id) {
        card = undefined
        if (
          (name === 'soliumbra_reply' || name === 'say') &&
          (value?.user_input !== undefined || Array.isArray(value?.messages))
        )
          payload(value)
        else if (name === 'soliumbra_say' || name === 'say') field('发送结果', value, '消息记录')
        else if (name === 'context' && ['call_init_context_00', 'call_sync_final'].includes(id))
          payload(value)
        else {
          field(name, value, '工具返回')
          card.kind = 'return'
          card.toolName = name
          card.callKey = id || name
          card.lastBatch = i > lastModel
          Object.assign(card, resultSummary(name, value))
        }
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
            for (const photo of images.filter(
              (a) => a.msg === i && a.part < 0 && Math.floor((-a.part - 1) / 65536) === j,
            )) {
              card.fields.push([photoTitle(photo), '', photo])
            }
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
          if (guide) add(num + guide, value, guide === '开场引导' ? 'guide' : 'inject', i + 1)
          else if (value === CONTEXT_START) add(num + '预设开场', value, 'guide', i + 1)
          else if (value?.say || value?.soliumbra_reply) answer(value.say || value.soliumbra_reply)
          else if (
            value?.user_input !== undefined ||
            Array.isArray(value?.messages) ||
            value?.context === 'sync' ||
            value?.depth_injections
          )
            payload(value)
          else if (card?.kind === 'return' && value !== '' && value != null)
            add(num + '工具返回后的附加内容', value, i > lastModel ? 'inject' : 'history', i + 1)
          else if (value !== '' && value != null)
            field('', value, msg.role === 'user' ? '用户消息' : '模型消息')
        }
      for (const call of msg.tool_calls || [])
        invoke(call.function.name, parsePart(call.function.arguments), call.id)
      for (const [title, value, kind] of extras) add(title, value, kind, i + 1)
    })
    for (const latest of inputs.slice(-Math.max(1, inputCount))) {
      latest.title = latest.title.replace('用户消息', '本轮用户消息')
      latest.kind = 'current'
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
        add('参数 · ' + key, val, 'param')
    }
    for (const t of body.tools || []) {
      for (const f of t.functionDeclarations ?? t.function_declarations ?? [t])
        add('工具定义 · ' + (f.name || f.function?.name || Object.keys(f)[0]), f, 'tool')
    }
    for (const row of rows) row.profileId = profileId
    return rows
  }
  const nativeTool = (name) => name === 'google_search_native' || name === 'google_url_context'
  const isRedirect = (url) =>
    url.startsWith('https://vertexaisearch.cloud.google.com/grounding-api-redirect/')
  const resolutions = new WeakMap()
  function resolveTargets(step) {
    if (!resolutions.has(step)) {
      const targets = bridge
        .apiPost('detail', { id: step.detail_id, room: selectedRoom, url_targets_only: true })
        .catch(() => ({}))
      resolutions.set(step, targets)
    }
    return resolutions.get(step)
  }
  function urlText(url) {
    try {
      return decodeURI(url)
    } catch {
      return url
    }
  }
  function urlLink(url) {
    const link = el('a', urlText(url), 'native-url')
    try {
      const parsed = new URL(url)
      if (['http:', 'https:'].includes(parsed.protocol) && !parsed.username && !parsed.password &&
          !url.includes('〔已隐藏〕')) {
        link.href = parsed.href
        link.target = '_blank'
        link.rel = 'noopener noreferrer'
      }
    } catch {
      // Keep malformed or redacted values visible as plain text.
    }
    return link
  }
  function urlRow(step, call, index) {
    const pages = call.result
    const labels = {
      SUCCESS: '访问成功',
      ERROR: '访问失败',
      PAYWALL: '需要付费',
      UNSAFE: '安全限制',
      UNSPECIFIED: '状态未知',
    }
    const codes = pages.map(({ status }) => String(status || '').replace(/^URL_RETRIEVAL_STATUS_/, ''))
    const ok = codes.filter((code) => code === 'SUCCESS').length
    const describe = (code) => labels[code] || code || '未返回状态'
    const status = new Set(codes).size === 1 && ok === 0
      ? describe(codes[0])
      : pages.length === 1 ? describe(codes[0]) : ok + '/' + pages.length + ' 成功'
    const args = pages.map(({ url }) => (isRedirect(url) ? 'Google 跳转链接' : urlText(url))).join(' · ')
    return {
      title: '工具 ' + index + ' · ' + toolTitle(call.name),
      tool: true,
      toolName: call.name,
      status,
      warning: ok !== pages.length,
      args,
      preview: args + ' · ' + status,
      pages,
      step,
      fields: [
        ...pages.map(({ url, status }, i) => [
          '网页 ' + (i + 1) + ' · ' + describe(codes[i]),
          url,
          null,
          status,
        ]),
        ['Google 原生网页访问', (call.reconstructed ? '从下一步请求还原。' :
          call.status === 'metadata' ? '仅收到网址元数据。' : '') + '不占用外部 WebSearch 次数。'],
      ],
    }
  }
  function showUrl(group, row, url, status) {
    const target = el('div')
    group.append(target)
    if (isRedirect(url)) {
      target.textContent = '正在解析跳转地址…'
      const original = el('details', '', 'native-original')
      original.append(el('summary', 'Google 原始链接'), urlLink(url))
      group.append(original)
      resolveTargets(row.step).then((targets) => {
        if (targets?.[url]) target.replaceChildren(urlLink(targets[url]))
        else target.textContent = '暂时无法解析跳转地址'
      })
    } else target.append(urlLink(url))
    if (status) group.append(el('small', String(status), 'native-code'))
  }
  function outputRows(step) {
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
    if (o.error_type) add('请求失败', ['错误类型', o.error_type])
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
        o.calls?.some((c) => c.reply && c.name === 'soliumbra_say') ? '发言 · soliumbra_say' : '发言',
        ['正文', o.visible],
      )
      rows.at(-1).open = true
    }
    if (o.text) add('模型返回文本', ['', o.text])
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
        if (call.name === 'soliumbra_reply')
          add('回复参数 · ' + call.name, ...replyFields(call.args))
        else if (!(call.name === 'soliumbra_say' && call.args?.text === o.visible))
          add('回复参数 · ' + call.name, ['', asText(call.args)])
        continue
      }
      if (call.source === 'google_native') {
        if (call.name === 'google_url_context') {
          rows.push(urlRow(step, call, ++index))
          continue
        }
        const queries = call.args.queries
        const [status, note] = {
          returned: ['已返回', 'Gemini 已在本次请求内返回搜索响应。'],
          observed: ['已调用', '已收到搜索调用，未见可配对的返回。'],
          grounding: ['查询记录', 'Gemini 仅提供查询词，本次请求合并展示为一组，实际调用次数未知。'],
        }[call.status]
        const preview = queries.join(' · ') || '未提供查询词'
        rows.push({
          title: '工具 ' + ++index + ' · ' + toolTitle(call.name),
          tool: true,
          toolName: call.name,
          status,
          args: preview,
          preview: preview + ' · ' + status,
          fields: [
            ['查询词' + (queries.length ? ' · ' + queries.length + ' 条' : ''), queries.join('\n') || preview],
            ['Google 原生搜索 · ' + status, note + ' 不占用外部 WebSearch 次数。'],
          ],
        })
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
      row.toolName = call.name
      row.toolMode = call.args?.mode
      row.status = label
      row.args = call.args?.query ?? call.args?.keyword ?? asText(call.args)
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
  function stepTitle(step) {
    const native = step.tools?.filter(nativeTool) || []
    const title = replyTitle(step)
    if (!native.length || (step.transport === '工具调用' && !step.interrupted)) return title
    return [...new Set(native)].map((name) => {
      const count = native.filter((n) => n === name).length
      return toolTitle(name) + (count > 1 ? ' × ' + count : '')
    }).join('、') + ' → ' + title
  }
  function replyTitle(step) {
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
  function matchingRows(rows, query) {
    return !query
      ? rows
      : rows.filter((row) =>
          [
            row.title,
            row.meta,
            row.preview,
            row.toolName && toolTitle(row.toolName),
            ...row.fields.flat(),
          ]
            .join(' ')
            .toLowerCase()
            .includes(query),
        )
  }
  function highlight(list, query) {
    const walker = document.createTreeWalker(list, NodeFilter.SHOW_TEXT)
    const nodes = []
    while (walker.nextNode()) nodes.push(walker.currentNode)
    // Avoid creating thousands of new nodes for e.g. a single JSON quote.
    let budget = 500
    for (const node of nodes) {
      if (!budget) break
      const text = node.data,
        lower = text.toLowerCase()
      let pos = lower.indexOf(query),
        from = 0
      if (pos < 0) continue
      const fragment = document.createDocumentFragment()
      while (pos >= 0 && budget) {
        budget--
        fragment.append(text.slice(from, pos), el('mark', text.slice(pos, pos + query.length)))
        from = pos + query.length
        pos = lower.indexOf(query, from)
      }
      fragment.append(text.slice(from))
      node.replaceWith(fragment)
    }
  }
  function drawRows(list, rows, query, mode = 'input') {
    const matches = matchingRows(rows, query)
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
        (mode === 'output' && !row.tool && !row.title.startsWith('回复参数'))
      if (row.tool) box.classList.add('tool-card')
      if (row.meta) heading.append(el('span', row.meta, 'msg-meta'))
      if (row.preview) heading.append(el('span', row.preview.slice(0, 160), 'msg-preview'))
      box.append(heading)
      for (const [label, value, photo, status] of row.fields) {
        const group = el('div', '', label.startsWith('引用') ? 'part quote' : 'part')
        if (label) group.append(el('div', label, 'part-label'))
        if (row.pages && photo === null) showUrl(group, row, value, status)
        else if (photo) group.append(photoStrip([photo]))
        else {
          const field = el('pre', value, mode === 'json' ? 'json' : '')
          if (mode === 'input' && typeof value === 'string' && value.includes('【猫神 · ')) {
            // Only link explicit module markers. Never infer why a model replied.
            const profile = profileById(guides.value, row.profileId)
            const modules = catalogue(profile?.entries)
            const parts = value.split(/(【猫神 · [^】\n]+】)/g)
            const fragment = document.createDocumentFragment()
            for (const [index, text] of parts.entries()) {
              const m = index % 2 ? modules.find((m) => '【猫神 · ' + m.title + '】' === text) : null
              if (!m) {
                fragment.append(text)
                continue
              }
              const jump = el('button', text + ' ↗', 'link marker')
              jump.title = '打开「' + profile.name + '」中的词条'
              jump.onclick = () => {
                if (!profileById(guides.value, profile.id)?.entries[m.id]) return
                if (drawer.open) closeDetail()
                selectProfile(profile.id)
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
    else if (query) highlight(list, query)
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
  function previewText(row) {
    return (row.preview || row.fields.find(([, value]) => value)?.[1] || '').slice(0, 100)
  }
  function sectionHead(title, hint) {
    const head = el('div', '', 'rq-caption')
    head.append(el('b', title))
    if (hint) head.append(el('span', hint))
    return head
  }
  function fold(title, hint, count, symbol, render) {
    const box = el('details', '', 'rq-fold')
    const head = el('summary')
    if (symbol) head.append(icon(symbol))
    head.append(el('b', title), el('span', hint, 'rq-hint'), el('small', count), icon('next'))
    box.append(head)
    box.ontoggle = () => {
      if (box.open && !box.querySelector('.rq-inner')) {
        const body = el('div', '', 'rq-inner')
        box.append(body)
        render(body)
      }
    }
    return box
  }
  const shortLabel = (row) =>
    row.title.replace(/^\d+ · /, '').replace(/^(初始设定|末尾同步|工具定义|参数) · /, '')
  function drawSubrows(body, rows) {
    drawRows(
      body,
      rows.map((row) => ({
        ...row,
        title: row.actor || shortLabel(row),
        open: false,
        preview: previewText(row),
      })),
      '',
      'input',
    )
  }
  function drawGuide(body, rows) {
    const chunks = rows.filter((r) => r.kind === 'module')
    drawSubrows(
      body,
      rows.filter((r) => r.kind !== 'module'),
    )
    if (!chunks.length) return
    const shortcuts = el('div', '', 'rq-modules')
    const text = el('div')
    for (const row of chunks) {
      const btn = el('button', shortLabel(row).replace(/^(猫神|B) · /, ''))
      btn.setAttribute('aria-pressed', 'false')
      btn.onclick = () => {
        for (const b of shortcuts.children) b.setAttribute('aria-pressed', String(b === btn))
        drawRows(text, [{ ...row, title: shortLabel(row), open: true }], '', 'input')
      }
      shortcuts.append(btn)
    }
    body.append(shortcuts, text)
  }
  function drawHistory(body, rows) {
    for (const row of rows) {
      const author = row.actor || (shortLabel(row) === '安安的回复' ? '安安' : shortLabel(row))
      const box = fold(author, previewText(row), row.stamp || '', '', (part) =>
        drawRows(part, [{ ...row, open: true }], '', 'input'),
      )
      box.classList.add('rq-history')
      body.append(box)
    }
  }
  function drawInput(host, rows, step, data, ordered, showCurrent = true) {
    const block = el('div', '', 'rq-groups')
    host.append(block)
    if (!rows.length) {
      block.append(el('p', '这次请求没有可读的输入记录。'))
      return
    }
    if (ordered) {
      block.append(sectionHead('按发送顺序', '同一条消息的字段合并展示'))
      for (const group of orderedRows(rows)) {
        const first = group.rows[0]
        const section = group.rows.find((row) => /^\d+ · (初始设定|末尾同步) · /.test(row.title))
        const name = section
          ? section.title.split(' · ').slice(0, 2).join(' · ')
          : { guide: '系统指令', tool: '工具定义', param: '参数' }[group.key]
        const title = name || first.title
        const hint = first.actor || previewText(first)
        block.append(
          fold(title, hint, group.rows.length > 1 ? group.rows.length + ' 项' : '', '', (body) =>
            drawSubrows(body, group.rows),
          ),
        )
      }
      return
    }
    const previous = data.timeline.find((t) => t.step === step.step - 1)
    const g = requestGroups(rows, {
      ...step,
      previousCalls: previous?.output?.calls,
      source: data.source,
    })
    const pairs = pairLatest(g.tools, g.returns)
    if (g.returns.length) {
      const head = sectionHead('上一步返回', '新增 ' + g.returns.length + ' 条')
      head.classList.add('rq-new')
      const results = el('div', '', 'rq-results')
      for (const row of g.returns) {
        const name = row.toolName || '工具返回'
        const card = fold(
          toolTitle(name).replace(/^查询/, ''),
          previewText(row),
          row.resultCount || '',
          'undo',
          (body) => {
            const call = pairs.get(row)
            const fields = []
            if (call) fields.push(['调用参数', call.fields[0][1]], ...call.fields.slice(1))
            fields.push(['工具返回', row.fields[0][1]], ...row.fields.slice(1))
            drawRows(body, [{ title: name, fields, open: true }], '', 'input')
          },
        )
        card.title = name
        results.append(card)
      }
      block.append(head, results)
    }
    block.append(sectionHead(g.returns.length ? '其余上下文' : '本次输入', g.note))
    function group(values, name, symbol, hint, count, render = drawSubrows, open = false) {
      if (!values.length) return
      const box = fold(name, hint, count || values.length + ' 项', symbol, (body) =>
        render(body, values),
      )
      block.append(box)
      box.open = open
    }
    if (showCurrent)
      group(g.current, '本轮消息', 'users', g.current[0]?.preview, '', (body, rows) =>
        drawRows(body, rows, '', 'input'),
      )
    const injections = g.inject.filter((r) => !/ · (末尾引导|上下文回放)$/.test(r.title))
    group(
      g.inject,
      '本轮注入',
      'layers',
      (injections.length ? injections : g.inject).slice(0, 3).map(shortLabel).join('、'),
      injections.length ? injections.length + ' 项' : '',
      drawSubrows,
      step.step === 1 && !showCurrent,
    )
    const paired = new Set(pairs.values())
    const earlier = g.tools.filter((row) => !paired.has(row))
    const tools = [...new Set(earlier.map((row) => row.toolName).filter(Boolean))]
    const count = earlier.filter((r) => r.kind === 'call').length
    group(
      earlier,
      g.returns.length ? '此前工具' : '工具调用与返回',
      'refresh',
      tools.map(toolTitle).join('、'),
      count ? count + ' 次调用' : '',
    )
    const chat = g.history.filter((row) => row.preview)
    group(
      g.history,
      '聊天历史',
      'chat',
      chat
        .slice(-2)
        .map((row) => (row.actor || shortLabel(row)) + '　' + previewText(row))
        .join('　·　'),
      chat.length ? chat.length + ' 条消息' : '',
      drawHistory,
    )
    const n = g.guide.filter((row) => row.kind === 'module' && / · (猫神|B) · /.test(row.title)).length
    group(
      g.guide,
      '系统与角色引导',
      'book',
      '系统指令、角色设定、引导对白',
      n ? n + ' 个模块' : '',
      drawGuide,
    )
    const defs = g.params.filter((r) => r.kind === 'tool').length
    group(
      g.params,
      '工具与参数',
      'tools',
      '工具定义和模型设置',
      [defs && defs + ' 个工具', g.params.length > defs && g.params.length - defs + ' 组参数']
        .filter(Boolean)
        .join(' · '),
    )
  }

  function drawOutput(pane, trace) {
    const rows = outputRows(trace)
    const messages = rows.filter((row) => row.delivery)
    const calls = rows.filter((row) => row.tool)
    if (messages.length) {
      const sent = messages.filter((row) => row.delivery.status === 'sent').length
      const head = sectionHead('夏目安安', '已发送 ' + sent + ' / ' + messages.length + ' 条')
      head.prepend(avatar(botId(), '夏目安安', 'bot'))
      const list = el('div')
      drawRows(list, messages, '', 'output')
      pane.append(head, list)
    }
    if (calls.length) {
      const list = el('div', '', 'rq-groups')
      const results = el('div', '', 'rq-results')
      for (const row of calls) {
        const card = fold(toolTitle(row.toolName, row.toolMode), row.args, row.status, 'tools', (body) =>
          drawRows(body, [{ ...row, open: true }], '', 'output'),
        )
        if (row.pages) card.classList.add('native-access')
        if (row.warning) card.classList.add('native-warning')
        if (row.pages?.some((page) => isRedirect(page.url))) {
          resolveTargets(row.step).then((targets) => {
            const hint = card.querySelector('.rq-hint')
            hint.textContent = row.pages.map(({ url }) =>
              isRedirect(url) && !targets?.[url] ? 'Google 跳转链接' : urlText(targets?.[url] || url)
            ).join(' · ')
            hint.title = hint.textContent
          })
        }
        results.append(card)
      }
      list.append(sectionHead('调用与返回', '展开查看参数和结果'), results)
      pane.append(list)
    }
    const rest = rows.filter((row) => !row.tool && !row.delivery)
    if (rest.length || !rows.length) {
      const other = el('div')
      drawRows(other, rest, '', 'output')
      pane.append(other)
    }
  }
  function stepSource(data) {
    return (
      {
        gemini: 'Gemini 实际请求',
        openai: '兼容接口实际请求',
        projected: '发送前组装副本',
        limited: '请求体超限',
      }[data.source] || '来源未记录'
    )
  }
  function hero(row, current, isFollowUp) {
    const wrap = el('section', '', 'rq-hero')
    const name = row.sender || '发言人未确认'
    wrap.append(avatar(row.sender_id, name, 'user'))
    const main = el('div', '', 'rq-message')
    const info = el('div', '', 'rq-info')
    info.append(el('b', name), el('small', messageStamp(row)))
    if (isFollowUp || row.steer) info.append(el('small', '补充发言'))
    else if (selectedRoom.startsWith('group:')) info.append(el('small', '群聊', 'rq-type'))
    else if (selectedRoom.startsWith('private:')) info.append(el('small', '私聊', 'rq-type'))
    const btn = el('button', '消息详情', 'rq-metadata')
    btn.append(icon('next'))
    const facts = el('div', '', 'rq-facts')
    facts.hidden = true
    btn.setAttribute('aria-expanded', 'false')
    btn.onclick = () => {
      if (!facts.childElementCount) {
        facts.append(el('b', authorLabel(row)), timingStrip(row))
        const ids = new Set(row.images?.map((p) => p.id))
        const visible = current.map((r) => ({
          ...r,
          fields: r.fields.filter(([, , photo]) => !photo || !ids.has(photo.id)),
        }))
        if (visible.length) drawRows(facts, visible, '', 'input')
      }
      facts.hidden = !facts.hidden
      btn.setAttribute('aria-expanded', String(!facts.hidden))
    }
    info.append(btn)
    main.append(info)
    inputContent(main, row, true)
    main.append(facts)
    wrap.append(main)
    return wrap
  }

  function railTitle(step) {
    const names = [...new Set(step.tools || [])]
    if (names.some(nativeTool)) return stepTitle(step)
    if (step.error_type || step.interrupted) return stepTitle(step)
    if (step.transport === '结构化回复') return '生成回复'
    if (step.transport !== '工具调用' || !names.length) return stepTitle(step)
    const short = new Map([
      ['get_group_message_history', '群聊'],
      ['recall_long_term_memory', '记忆'],
    ])
    if (names.every((n) => short.has(n))) return '查' + names.map((n) => short.get(n)).join('和')
    return names.map(toolTitle).join('、')
  }

  function drawRail(turn, step, state) {
    const rail = $('#requestRail')
    const seconds = turn.last.at - turn.steps[0].request_at
    const head = sectionHead(
      '请求过程',
      seconds >= 0 && !turn.partial ? '共 ' + elapsed(seconds * 1000) : '',
    )
    const nav = el('nav', '', 'rq-steps')
    nav.setAttribute('aria-label', '切换模型请求')
    let selected
    for (const s of turn.steps) {
      const button = el('button', '', 'rq-step')
      const title = stepTitle(s)
      const label = el('span')
      const length = !Number.isFinite(s.duration_ms)
        ? ''
        : s.duration_ms >= 1000 && s.duration_ms < 60000
          ? (s.duration_ms / 1000).toFixed(1) + ' 秒'
          : elapsed(s.duration_ms)
      const count = [
        s.say_count ? s.say_count + ' 条消息' : '',
        s.tools?.length ? s.tools.length + ' 次工具' : '',
        length,
      ].filter(Boolean)
      label.append(el('strong', railTitle(s)), el('small', count.join(' · ')))
      button.title = '第 ' + s.step + ' 次请求 · ' + title
      button.dataset.step = s.step
      button.setAttribute('aria-pressed', String(step === s))
      button.append(el('span', String(s.step), 'rq-n'), label)
      button.onclick = () => {
        if (s === step) return
        state.stepId = s.detail_id
        readDetail(s.detail_id)
      }
      nav.append(button)
      if (s === step) selected = button
    }
    const stats = el('div', '', 'rq-stats')
    stats.append(
      el('strong', (step.fallback ? '备用 · ' : '') + (step.model || '模型未记录')),
      el('small', '第 ' + step.step + ' 次请求 · Tokens'),
    )
    for (const [k, name] of [
      ['input', '输入'],
      ['cached', '命中缓存'],
      ['output', '输出'],
    ]) {
      const row = el('div')
      row.append(el('span', name), el('span', amount(step[k])))
      stats.append(row)
    }
    rail.replaceChildren(head, nav, stats)
    if (selected) {
      nav.scrollTop = selected.offsetTop - (nav.clientHeight - selected.offsetHeight) / 2
      nav.scrollLeft = selected.offsetLeft - (nav.clientWidth - selected.offsetWidth) / 2
    }
  }
  const search = $('#turnSearch')
  function searchTurn() {
    const q = search.value.trim().toLowerCase()
    const out = $('#turnHits')
    out.hidden = !q
    $('#drawerBody').hidden = !!q
    out.replaceChildren()
    if (!q || !detailState?.data) return
    const { data, step, rows } = detailState
    const hits = []
    function match(label, list, mode) {
      const results = matchingRows(list, q)
      if (results.length) hits.push({ label, results, mode })
    }
    match('第 ' + step.step + ' 次输入', rows, 'input')
    for (const trace of data.timeline) {
      match('第 ' + trace.step + ' 次输出', outputRows(trace), 'output')
    }
    const count = hits.reduce((n, h) => n + h.results.length, 0)
    out.append(sectionHead(count + ' 个匹配结果', '当前输入和本轮全部输出 · Esc 返回'))
    for (const { label, results, mode } of hits) {
      const list = el('div')
      drawRows(list, results, q, mode)
      out.append(sectionHead(label, results.length + ' 项'), list)
    }
  }
  search.oninput = searchTurn
  drawer.onkeydown = (e) => {
    if (e.key === '/' && document.activeElement !== search) {
      e.preventDefault()
      search.focus()
    } else if (e.key === 'Escape' && search.value) {
      e.preventDefault()
      search.value = ''
      searchTurn()
    }
  }

  function renderDetail(d, turn, state) {
    const step = turn.steps.find((s) => s.detail_id === detailId)
    if (!step) throw new Error('请求记录已更新，请重新打开。')
    const trace = d.timeline.find((t) => t.step === step.step)
    const rows = segments(d.request || {}, trace?.images, d.inputs?.length, step.stats)
    Object.assign(state, { data: d, step, rows, cacheStep: step.step })
    $('#turnCount').textContent = turn.steps.length + ' 次请求 · ' + turn.tools.length + ' 次工具' +
      (step.stats?.guide_profile ? ' · 引导「' + step.stats.guide_profile + '」' : '')
    drawRail(turn, step, state)
    const host = $('#detailView')
    const current = rows.filter((r) => r.kind === 'current')
    const speakers = [...state.questions]
      .filter(([n]) => n <= step.step)
      .flatMap(([, row]) => [row, ...(row.more_inputs || [])])
    if (!speakers.length && feed.get(turn.id)) speakers.push(feed.get(turn.id))
    const tabs = el('div', '', 'rq-tabs')
    const pane = el('div', '', 'rq-pane')
    host.replaceChildren(
      ...speakers.map((r, i) => {
        const details =
          current.length === speakers.length ? [current[i]] : i === speakers.length - 1 ? current : []
        return hero(r, details, i > 0)
      }),
      tabs,
      pane,
    )
    const labels = { input: '输入', output: '输出', json: 'JSON', cache: '缓存', media: '媒体' }
    function show() {
      const mode = state.mode
      $('#requestReport').hidden = mode !== 'cache'
      for (const button of tabs.querySelectorAll('[data-mode]'))
        button.setAttribute('aria-pressed', String(button.dataset.mode === mode))
      order.hidden = mode !== 'input'
      order.replaceChildren(
        icon(state.ordered ? 'layers' : 'menu'),
        state.ordered ? '返回概览' : '按发送顺序',
      )
      pane.replaceChildren()
      if (mode === 'cache') {
        showTrace(turn, (s) => {
          if (s !== step) {
            state.stepId = s.detail_id
            readDetail(s.detail_id)
          }
        })
      } else if (mode === 'media') {
        pane.append(
          turnMedia(d.media, host, d.visuals, d.timeline),
          turnGallery(d.gallery, host, d.visuals),
        )
        if (!pane.childElementCount) pane.append(el('p', '本轮没有媒体记录。'))
      } else if (mode === 'json') {
        drawRows(
          pane,
          [
            {
              title: '已过滤的请求与输出',
              fields: [
                ['', asText({ source: d.source, model: d.model, request: d.request, output: d.output })],
              ],
            },
          ],
          '',
          'json',
        )
      } else if (mode === 'output') {
        drawOutput(pane, trace || step)
      } else {
        if (step.error_type || step.interrupted || d.source !== 'gemini')
          pane.append(
            el(
              'div',
              stepSource(d) + (step.error_type || step.interrupted ? ' · ' + stepTitle(step) : ''),
              'rq-notice',
            ),
          )
        drawInput(pane, rows, step, d, state.ordered, !speakers.length)
      }
      const meta = el('details', '', 'rq-times')
      const when =
        (step.request_at ? eventClock(step.request_at, step.at) + ' → ' : '') + clockText(step.at)
      const summary = el('summary', stepSource(d) + ' · ' + when)
      meta.append(summary)
      const extra = [
        step.model,
        step.fallback ? '备用模型' : '',
        Number.isFinite(step.duration_ms) ? '耗时 ' + elapsed(step.duration_ms) : '',
        Number.isFinite(step.stream_ms) ? '收流 ' + elapsed(step.stream_ms) : '',
        step.sse_comments ? '已过滤 ' + step.sse_comments + ' 条流注释' : '',
        step.searches
          ? '外部网页搜索累计 ' + step.searches + ' 次' + (step.search_reminder ? ' · 已提醒停止搜索' : '')
          : '',
        '输入 ' + amount(step.input),
        '缓存 ' + amount(step.cached),
        '输出 ' + amount(step.output),
      ]
      meta.append(
        el('p', extra.filter(Boolean).join(' · ')),
        el('p', '图片为静态预览，JSON 已过滤媒体原文、签名和常见凭据。'),
      )
      if (mode !== 'cache') pane.append(meta)
      discardOldPhotos()
    }
    for (const [key, label] of Object.entries(labels)) {
      const b = el('button', label)
      b.dataset.mode = key
      b.onclick = () => {
        state.mode = key
        show()
        $('#requestMain').scrollTop = 0
      }
      tabs.append(b)
    }
    const order = el('button', '', 'rq-order')
    order.onclick = () => {
      state.ordered = !state.ordered
      show()
      $('#requestMain').scrollTop = 0
    }
    tabs.append(order)
    show()
    searchTurn()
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
  function showTrace(turn, onPick) {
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
    top.append(cachePanel(turn, detailState, onPick))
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
      ...(r.stats.archive_excerpts != null ? { archive_excerpts: '逐轮摘录' } : {}),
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
  const isGrid = (p) => p.kind === 'search_grid' || p.kind === 'search_web_grid'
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
      search_grid: '搜狗搜图',
      search_web_grid: '网页配图',
      search_view: '放大查看',
      search_sent: '选图发送',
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
    if (isGrid(p)) labels.push('仅本轮，不回放')
    if (p.age) labels.push(retention(p))
    if (p.summary) labels.push(p.summary)
    if (p.steps?.length) labels.push(photoSteps(p.steps))
    if (p.sent_steps?.length) labels.push(photoSteps(p.sent_steps) + '已发给 QQ')
    return labels.join(' · ')
  }
  function turnGallery(gallery, host, visuals = []) {
    const fragment = document.createDocumentFragment()
    const notes = new Map(
      visuals.filter((v) => v.digest && v.status === 'original').map((v) => [v.digest, v]),
    )
    for (const [key, title] of [
      ['grids', '候选拼图 · 仅本轮'],
      ['selected', '选中的图片'],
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
      if (p.kind?.startsWith('search_')) button.classList.add('search-photo')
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
      if (p.kind?.startsWith('search_')) {
        const label = isGrid(p)
          ? photoTitle(p) + (p.steps?.length ? ' · 第 ' + p.steps[0] + ' 步' : '')
          : p.sent_steps?.length ? '已发 QQ' : photoTitle(p)
        button.append(el('span', label, 'photo-caption'))
      } else if (small || p.kind === 'quote') button.append(el('span', photoTitle(p), 'photo-caption'))
      if (p.age) button.append(el('span', p.age + '/3', 'photo-age'))
      if (p.steps && images.length > 1 && !isGrid(p))
        button.append(el('span', String(index + 1), 'photo-num'))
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
      if (bot && turn.proactive) who.append(el('span', '主动消息', 'chat-tag proactive-tag'))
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
    const profile = steps.at(-1).stats?.guide_profile
    if (profile) model.append(el('small', '引导「' + profile + '」'))
    heading.append(lensLabel('sparkle', ''), model)
    const chip = el('span', steps.at(-1).transport, 'status-chip')
    heading.append(chip)
    const totals = el('div', '', 'peek-totals')
    for (const [k, l] of [
      ['input', '输入'],
      ['output', '输出'],
      ['cached', '缓存命中'],
    ]) {
      const total = steps.every((s) => Number.isFinite(s[k]))
        ? steps.reduce((a, s) => a + s[k], 0)
        : null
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
        s.transport !== '工具调用' && !s.tools?.some(nativeTool)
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
    let picked = steps.find((v) => v.step === stepNumber) || steps.at(-1)
    const modeButtons = []
    const external = picked?.stats?.st_prompts != null
    const jump = el('button', external ? 'SillyTavern' : '猫神引导', 'link')
    const guideId = picked?.stats?.guide_profile_id || 'profile_default'
    if (!external && !profileById(guides.value, guideId)) {
      jump.disabled = true
      jump.title = '该引导配置已删除或不可用'
    }
    jump.onclick = () => {
      if (external) return go('policy', 'backend')
      if (!profileById(guides.value, guideId)) return
      selectProfile(guideId)
      go('guide')
    }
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
        const label = stepSource(current)
        content.replaceChildren(el('div', '第 ' + step.step + ' 次 · ' + label, 'hint'))
        const rows =
          mode === 'input'
            ? segments(current.request || {}, trace?.images, current.inputs?.length, step.stats)
            : mode === 'output'
              ? trace
                ? outputRows(trace)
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
        if (mode === 'input') {
          const field = el('input')
          field.type = 'search'
          field.placeholder = '搜索这次输入'
          field.setAttribute('aria-label', field.placeholder)
          const controls = el('div', '', 'inspect-tabs')
          const toggle = el('button', '按发送顺序')
          const list = el('div')
          let ordered = false
          function display() {
            const q = field.value.trim().toLowerCase()
            toggle.disabled = !!q
            toggle.textContent = ordered ? '返回概览' : '按发送顺序'
            list.replaceChildren()
            if (q) drawRows(list, rows, q, 'input')
            else drawInput(list, rows, step, current, ordered)
          }
          toggle.onclick = () => {
            ordered = !ordered
            display()
          }
          field.oninput = display
          controls.append(field, toggle)
          content.append(controls, list)
          display()
        } else rowBrowser(content, rows, mode)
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
    more.onclick = () => openTurn(turn.turn_id, picked)
    host.append(more)
    host.scrollTop = position
  }

  let viewMode = 'cache',
    stepNumber = 0,
    pinned = false
  let savedScroll = 0
  return {
    activate(show, target) {
      if (!show) savedScroll = scroller.scrollTop
      lens.hidden = !show
      if (show && target) {
        resetChat()
        selectedRoom = target.room
        focusId = target.turn_id
        $('#roomSearch').value = ''
        $('.lens-filters [data-kind=""]').click()
        loadTraces()
      } else if (show) scroller.scrollTop = savedScroll
      updateWatch()
    },
    reload(reset) {
      if (reset) {
        const resume = historical
        resetChat()
        rooms = []
        selectedRoom = ''
        drawRooms()
        if (resume) updateWatch()
      }
      if (watching()) loadTraces()
    },
  }
}
