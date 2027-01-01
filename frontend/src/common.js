const bridge = window.AstrBotPluginView || window.AstrBotPluginPage
const icons = {
  users:
    'M15 20v-2a4 4 0 0 0-4-4H7a4 4 0 0 0-4 4v2M9 10a3.5 3.5 0 1 0 0-7 3.5 3.5 0 1 0 0 7Zm7-6a3.5 3.5 0 0 1 0 6.5M17 14a4.5 4.5 0 0 1 4 4v2',
  tag: 'M3 3h8l10 10-8 8L3 11ZM8 7a1 1 0 1 0 .01 0',
  orbit:
    'M12 2a10 10 0 1 0 10 10M12 6a6 6 0 1 0 6 6M12 12l4-4m3-7 1.1 2.9L23 5l-2.9 1.1L19 9l-1.1-2.9L15 5l2.9-1.1z',
  panel: 'M5 4h14q2 0 2 2v12q0 2-2 2H5q-2 0-2-2V6q0-2 2-2ZM15 4v16',
  search: 'M10 3a7 7 0 1 0 0 14 7 7 0 1 0 0-14M15 15l6 6',
  close: 'm6 6 12 12M18 6 6 18',
  back: 'm15 5-7 7 7 7',
  next: 'm9 5 7 7-7 7',
  note: 'M5 3h14v13l-5 5H5zM9 8h6m-6 4h4m1 9v-5h5',
  photo: 'M5 3h14q2 0 2 2v14q0 2-2 2H5q-2 0-2-2V5q0-2 2-2Zm-2 14 5-5 4 4 5-6 4 5M8 7a1.2 1.2 0 1 0 .1 0Z',
  pointer: 'M6 11V9a6 6 0 0 1 12 0v6a6 6 0 0 1-12 0zM12 7v3',
  sparkle: 'M11 3q1 8 9 9-8 1-9 9-1-8-9-9 8-1 9-9Zm8-2v6m-3-3h6',
  timer: 'M12 5a8 8 0 1 0 0 16 8 8 0 1 0 0-16Zm0 4v4l3 2M10 2h4',
  tools: 'M14 6a5 5 0 0 0-6 6L3 17a2.8 2.8 0 0 0 4 4l5-5a6 6 0 0 0 7-8l-4 4-3-3 4-4z',
  menu: 'M3 6h18M3 12h18M3 18h18',
  monitor: 'M3 4h18v13H3zM12 17v4M7 21h10',
  sun: 'M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.4 1.4M17.6 17.6 19 19M5 19l1.4-1.4M17.6 6.4 19 5M17 12a5 5 0 1 1-10 0 5 5 0 1 1 10 0',
  moon: 'M20 15A9 9 0 0 1 9 4a9 9 0 1 0 11 11Z',
  chart: 'M3 3v18h18M8 16v-4m5 4V6m5 10V9',
  save: 'M5 4h12l3 3v13H4V4h1Zm3 0v6h8V4M8 20v-6h8v6',
  refresh: 'M20 11a8 8 0 1 0-2 6m2-13v7h-7',
  undo: 'M4 5v6h6M4 11a8 8 0 1 1 2 7',
  chat: 'M5 4h14a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2h-9l-6 3v-3H3V6a2 2 0 0 1 2-2Zm3 6h8m-8 4h4',
  pen: 'm4 16 12-12q1-1 2 0l2 2q1 1 0 2L8 20l-5 1zM14 6l4 4M13 20h8',
  book: 'M12 6Q8 3 2 5v14q5-2 10 1 5-3 10-1V5q-6-2-10 1v14',
  layers: 'M2 7l10-5 10 5-10 5zM2 12l10 5 10-5M2 17l10 5 10-5',
  tune: 'M3 6h4m4 0h10M3 12h10m4 0h4M3 18h4m4 0h10M7 4h4v4H7zm6 6h4v4h-4zm-6 6h4v4H7z',
  play: 'M5 4a1 1 0 0 1 2-1l14 8q1 1 0 2L7 21a1 1 0 0 1-2-1Z',
  plus: 'M5 12h14M12 5v14',
  up: 'M12 20V4m-7 7 7-7 7 7',
  down: 'M12 4v16m-7-7 7 7 7-7',
  grip: 'M9 6h.1M15 6h.1M9 12h.1M15 12h.1M9 18h.1M15 18h.1',
  trash: 'M4 6h16M9 6V3h6v3M6 6l1 15h10l1-15m-8 4v7m4-7v7',
}
function icon(name) {
  const ns = 'http://www.w3.org/2000/svg'
  const svg = document.createElementNS(ns, 'svg')
  const path = document.createElementNS(ns, 'path')
  svg.setAttribute('viewBox', '0 0 24 24')
  svg.setAttribute('aria-hidden', 'true')
  for (const [k, v] of Object.entries({
    d: icons[name],
    stroke: 'currentColor',
    'stroke-width': 1.8,
    'stroke-linecap': 'round',
    'stroke-linejoin': 'round',
    fill: 'none',
  }))
    path.setAttribute(k, v)
  svg.append(path)
  return svg
}
function el(tag, text = '', cls = '') {
  const node = document.createElement(tag)
  node.textContent = text
  node.className = cls
  return node
}
function budgetReport(s) {
  const box = el('div', '', 'budget-diff')
  if (!s?.budgets) {
    box.hidden = true
    return box
  }
  const fmt = (n) => Number(n || 0).toLocaleString()
  const diff = s.before.tokens - s.after.tokens
  const head = el('div', '', 'row')
  head.append(
    el('h3', '组装前后'),
    el('strong', fmt(s.before.tokens) + ' → ' + fmt(s.after.tokens) + ' tokens'),
  )
  box.append(
    head,
    el(
      'p',
      '文本 ' +
        fmt(s.before.chars) +
        ' → ' +
        fmt(s.after.chars) +
        ' 字符 · 估算' +
        (diff < 0 ? '增加 ' : '减少 ') +
        fmt(Math.abs(diff)) +
        ' tokens',
    ),
  )
  for (const [key, label] of [
    ['history', '近期对话'],
    ['tools', '历史工具'],
    ['memory', '自动记忆'],
  ]) {
    const v = s.budgets[key]
    const row = el('div', '', 'budget-line'),
      bars = el('div', '', 'bars')
    for (const n of [v.before, v.after]) {
      const bar = el('span')
      bar.style.width = (100 * n) / Math.max(1, v.before, v.after) + '%'
      bars.append(bar)
    }
    const count = el('div', fmt(v.before) + ' → ' + fmt(v.after))
    count.append(el('small', v.limit ? '预算 ' + fmt(v.limit) : '不限'))
    row.append(el('span', label), bars, count)
    box.append(row)
  }
  const chips = el('div', '', 'chips')
  for (const [k, name] of Object.entries({
    examples: '示例隔离',
    reminders: '分离提醒',
    quotes: '分离引用',
    past_tools: '历史工具返回',
    tool_summaries: '已带入工具摘要',
    missing_tool_summaries: '缺少工具摘要',
    empty_tools: '空结果',
    duplicate_tools: '重复结果',
    omitted_tools: '超额省略的工具摘要',
    budget_dropped: '对话超额省略',
    memory_items: '自动记忆',
    memory_mentions: '含本人线索',
    memory_omitted: '记忆超额省略',
    recalled: '主动召回',
  })) {
    if (s[k])
      chips.append(
        el('span', name + ' ' + s[k] + (['examples', 'budget_dropped'].includes(k) ? ' 轮' : ' 条')),
      )
  }
  box.append(
    chips,
    el(
      'p',
      '灰色为处理前，紫色为处理后。总量含引导和当轮工具交互，按文本估算，不含工具定义、媒体和签名。',
    ),
  )
  return box
}
function chart(values) {
  const node = el('div', '', 'distribution')
  const entries = Object.entries(values)
    .filter(([, n]) => n > 0)
    .sort((a, b) => b[1] - a[1])
  const total = entries.reduce((n, x) => n + x[1], 0)
  node.append(el('h3', '上下文构成'), el('p', '各段按文本字符数估算，不含媒体字节与签名。'))
  const band = el('div', '', 'band')
  node.append(band)
  entries.forEach(([label, count], i) => {
    const part = el('div'),
      row = el('div', '', 'slice')
    const color = [
      '#da608b',
      '#9381db',
      '#4ea693',
      '#d69c50',
      '#6d9dcc',
      '#dd7769',
      '#88a859',
      '#96776c',
      '#868796',
    ][i % 9]
    const percent = ((100 * count) / total).toFixed(1) + '%'
    part.style.background = color
    part.style.width = percent
    part.title = label + ' ' + percent
    band.append(part)
    const dot = el('i')
    dot.style.background = color
    row.append(
      dot,
      el('span', label),
      el('strong', count.toLocaleString() + ' 字符'),
      el('span', percent),
    )
    node.append(row)
  })
  return node
}

export { bridge, icons, icon, el, budgetReport, chart }
