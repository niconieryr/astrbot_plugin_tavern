// Presentation only. Keep every captured field accessible even on old traces
// where the backend cannot compare adjacent requests.
// The sync reminder can move between requests. The backend already pairs
// outputs with the following input, even when the shared prefix changed.
function freshReturns(rows, step, appended) {
  const fresh = new Set()
  const diff = step.comparison || {}
  if (!(step.step > 1 && Number.isInteger(diff.matched)) || (!appended && diff.status !== 'changed'))
    return fresh
  for (const row of rows) {
    if (row.kind !== 'return' || !row.lastBatch || row.msg <= diff.matched) continue
    if (appended) {
      fresh.add(row)
      continue
    }
    const matched =
      step.source &&
      step.previousCalls?.some(
        (call) =>
          !call.reply &&
          !call.blocked &&
          call.name === row.toolName &&
          (call.id || call.name) === row.callKey &&
          call.source === step.source &&
          Object.hasOwn(call, 'result'),
      )
    if (matched) fresh.add(row)
  }
  return fresh
}

// A provider can reuse the tool name as the call ID. Match duplicates only
// when both sides of the final batch have the same number of entries.
export function pairLatest(calls, returns) {
  const pairs = new Map()
  const remaining = calls.filter((row) => row.lastBatch && row.kind === 'call')
  for (const result of returns) {
    if (pairs.has(result)) continue
    const matches = (row) => row.toolName === result.toolName && row.callKey === result.callKey
    const candidates = remaining.filter(matches)
    const results = returns.filter(matches)
    if (candidates.length === results.length) results.forEach((row, i) => pairs.set(row, candidates[i]))
  }
  return pairs
}

export function requestGroups(rows, step) {
  const diff = step.comparison || {}
  const compared = step.step > 1 && Number.isInteger(diff.matched)
  const appended = compared && diff.status === 'append' && diff.matched === diff.total
  const fresh = freshReturns(rows, step, appended)
  const groups = { current: [], returns: [], inject: [], tools: [], history: [], guide: [], params: [] }
  for (const row of rows) {
    let key
    switch (row.kind) {
      case 'current':
      case 'inject':
      case 'guide':
        key = row.kind
        break
      case 'module':
        key = 'guide'
        break
      case 'return':
        key = fresh.has(row) ? 'returns' : 'tools'
        break
      case 'call':
        key = 'tools'
        break
      case 'tool':
      case 'param':
        key = 'params'
        break
      default:
        key = 'history'
    }
    groups[key].push(row)
  }
  let note = ''
  if (step.step > 1) {
    if (appended) note = '前 ' + diff.matched + ' 条消息与上次一致'
    else if (diff.status === 'same') note = '消息与上次一致'
    else if (diff.status === 'shorter') note = '消息减少，从第 ' + diff.index + ' 条开始缺失'
    else if (diff.status === 'changed' || diff.status === 'roll')
      note =
        (diff.index ? '第 ' + diff.index + ' 条起变化' : '请求有变化') +
        (diff.first ? ' · ' + diff.first : '')
    else note = '无法与上次比较'
  }
  return { ...groups, note }
}

// Collapse adjacent fragments of a single provider message. Standalone
// settings have no message index, so group them separately by section.
export function orderedRows(rows) {
  const result = []
  for (const row of rows) {
    const key = row.msg || row.kind
    let group = result.at(-1)
    if (!group || group.key !== key) {
      group = { key, rows: [] }
      result.push(group)
    }
    group.rows.push(row)
  }
  return result
}

// Group history uses CSV with quoted newlines and a footer outside the table.
// Read only complete five-column records and stop before the footer.
function historyPreview(value) {
  const header = /^id,time,role,sender,text\r?\n/.exec(value)
  if (!header) return null
  let count = 0,
    preview = '',
    quoted = false,
    fields = ['']
  for (let i = header[0].length; i <= value.length; i++) {
    const c = value[i] ?? '\n'
    if (c === '"') {
      if (quoted && value[i + 1] === '"') {
        fields[fields.length - 1] += '"'
        i++
      } else quoted = !quoted
    } else if (!quoted && c === ',') fields.push('')
    else if (!quoted && c === '\n') {
      if (fields.length !== 5) break
      if (!count) preview = [fields[3], fields[4].trim()].filter(Boolean).join(' · ')
      count++
      fields = ['']
    } else fields[fields.length - 1] += c
  }
  if (!count && !value.slice(header[0].length).startsWith('has_more=false')) return null
  return { preview: count ? preview.slice(0, 120) : '未匹配到群消息', resultCount: count + ' 条消息' }
}

export function resultSummary(name, value) {
  if (name === 'get_group_message_history' && typeof value === 'string') {
    const history = historyPreview(value)
    if (history) return history
  }
  return { preview: resultsPreview(value), resultCount: resultCount(name, value) }
}

function resultsPreview(value) {
  const payload = value?.results ?? value?.result ?? value?.content ?? value
  const entry = Array.isArray(payload) ? payload[0] : payload
  const text = entry?.text ?? entry?.title ?? entry?.content ?? entry
  if (typeof text !== 'string') return Array.isArray(payload) ? payload.length + ' 条记录' : ''
  return text
    .replace(/^id,time,role,sender,text\r?\n/, '')
    .trim()
    .slice(0, 120)
}

function resultCount(name, value) {
  if (name === 'recall_long_term_memory' && Array.isArray(value?.results))
    return value.results.length + ' 条记忆'
  if (Array.isArray(value?.results)) return value.results.length + ' 条结果'
  if (Array.isArray(value)) return value.length + ' 项'
  return ''
}
