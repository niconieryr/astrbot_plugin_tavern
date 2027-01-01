// The order follows Preset.project, even if the host sorts JSON object keys.
export const boundaries = {
  opening: '当前人设',
  persona: '人设示例',
  examples: '常驻背景',
  world: '历史归档',
  rules: '真实对话与工具回放',
  tail: '同步本轮信息',
}
export const slots = Object.keys(boundaries)
const isCustom = (id) => /^custom_[a-z0-9_]{1,48}$/.test(id)
const record = (v) => v && typeof v === 'object' && !Array.isArray(v)

// Check shape here. Allow incomplete names and bodies while typing.
export function parseGuide(raw, builtins) {
  let obj
  try {
    obj = JSON.parse(raw)
  } catch {
    return null
  }
  if (!record(obj) || ('_layout' in obj && !record(obj._layout))) return null
  const known = new Map(builtins.map((m) => [m.id, m]))
  const custom = new Set()
  for (const [id, patch] of Object.entries(obj)) {
    if (id === '_layout') continue
    if (!record(patch)) return null
    const m = known.get(id)
    if (!m) {
      if (!isCustom(id) || typeof patch.title !== 'string' || typeof patch.text !== 'string')
        return null
      custom.add(id)
    }
    for (const [k, value] of Object.entries(patch)) {
      if (k === 'enabled') {
        if (typeof value !== 'boolean') return null
      } else if (
        typeof value !== 'string' ||
        !(k === 'text' || (m ? k === 'before_tool' && k in m : k === 'title'))
      )
        return null
    }
  }
  const placed = new Set()
  for (const [slot, ids] of Object.entries(obj._layout || {})) {
    if (!slots.includes(slot) || !Array.isArray(ids)) return null
    for (const id of ids) {
      if (placed.has(id) || (!known.has(id) && !custom.delete(id))) return null
      placed.add(id)
    }
  }
  return custom.size ? null : obj
}

export function catalogue(builtins, edits) {
  const layout = edits?._layout
  if (!layout) return builtins
  const known = new Map(builtins.map((m) => [m.id, m]))
  const placed = new Set(Object.values(layout).flat())
  return slots.flatMap((slot) => [
    ...(layout[slot] || []).map((id) =>
      known.has(id)
        ? { ...known.get(id), slot }
        : { id, slot, custom: true, group: '自定义', title: edits[id].title },
    ),
    ...builtins.filter((m) => m.slot === slot && !placed.has(m.id)),
  ])
}

export const slotIds = (list, slot) => list.filter((m) => m.slot === slot).map((m) => m.id)

export function withLayout(builtins, edits, list) {
  const obj = { ...edits }
  const layout = {}
  for (const slot of slots) {
    const ids = slotIds(list, slot)
    if (ids.length && ids.join() !== slotIds(builtins, slot).join()) layout[slot] = ids
  }
  if (Object.keys(layout).length) obj._layout = layout
  else delete obj._layout
  return obj
}

// Insert before an anchor or at the end of the requested slot.
export function place(list, entry, slot, before) {
  if (entry.id === before) return list
  const others = list.filter((m) => m.id !== entry.id)
  const index = others.findIndex(
    (m) => slots.indexOf(m.slot) > slots.indexOf(slot) || m.id === before,
  )
  others.splice(index < 0 ? others.length : index, 0, { ...entry, slot })
  return others
}

export function guideDiff(builtins, labels, original, edits, apply) {
  const saved = catalogue(builtins, original)
  const next = catalogue(builtins, edits)
  const changes = []
  const moved = slots.filter((s) => slotIds(saved, s).join() !== slotIds(next, s).join())
  if (moved.length) {
    // Added/deleted records and their positions must be restored together.
    function describe(list, values, other) {
      return moved
        .map((slot) => {
          const items = list.filter((m) => m.slot === slot)
          const lines = items.map((m, i) => {
            const extra = m.custom && !other[m.id] ? '\n' + values[m.id].text : ''
            const state = values[m.id]?.enabled === false ? '（关闭）' : ''
            return i + 1 + '. ' + (m.title || '未命名') + state + extra
          })
          return labels[slot] + '\n' + (lines.join('\n') || '（空）')
        })
        .join('\n\n')
    }
    changes.push({
      name: '猫神引导 · 词条增删与排版',
      before: describe(saved, original, edits),
      after: describe(next, edits, original),
      undo: () => {
        const restored = { ...edits }
        for (const m of next) if (m.custom && !original[m.id]) delete restored[m.id]
        for (const m of saved) if (m.custom && !edits[m.id]) restored[m.id] = original[m.id]
        apply(withLayout(builtins, restored, saved))
      },
    })
  }
  const names = { title: '标题', enabled: '开关', text: '正文', before_tool: '工具前接话' }
  for (const m of next) {
    if (m.custom && !original[m.id]) continue
    for (const [k, name] of Object.entries(names)) {
      const a = original[m.id]?.[k],
        b = edits[m.id]?.[k]
      if (a === b) continue
      const fallback = k === 'enabled' ? true : m[k]
      changes.push({
        name: (m.title || '未命名') + ' · ' + name,
        key: m.id + ':' + k,
        before: a ?? fallback,
        after: b ?? fallback,
        undo: () => {
          const obj = { ...edits, [m.id]: { ...edits[m.id], [k]: a } }
          if (a === undefined) delete obj[m.id][k]
          if (!Object.keys(obj[m.id]).length) delete obj[m.id]
          apply(obj)
        },
      })
    }
  }
  return changes
}
