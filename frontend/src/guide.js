// Pin the order independently of the host's JSON key ordering.
export const slots = ['opening', 'memory', 'history', 'format']
const record = (v) => v && typeof v === 'object' && !Array.isArray(v)

// Permit blank titles and text while typing. Only the server validates a save.
export function parseGuide(raw) {
  let obj
  try {
    obj = JSON.parse(raw)
  } catch {
    return null
  }
  if (!record(obj) || ('_layout' in obj && !record(obj._layout))) return null
  const pending = new Set()
  for (const [id, entry] of Object.entries(obj)) {
    if (id === '_layout') continue
    if (
      !/^custom_[a-z0-9_]{1,48}$/.test(id) ||
      !record(entry) ||
      typeof entry.title !== 'string' ||
      typeof entry.text !== 'string' ||
      ('enabled' in entry && typeof entry.enabled !== 'boolean') ||
      Object.keys(entry).some((key) => !['title', 'text', 'enabled'].includes(key))
    )
      return null
    pending.add(id)
  }
  for (const [slot, ids] of Object.entries(obj._layout || {})) {
    if (!slots.includes(slot) || !Array.isArray(ids)) return null
    for (const id of ids) if (!pending.delete(id)) return null
  }
  return pending.size ? null : obj
}

export function catalogue(edits) {
  return slots.flatMap((slot) =>
    (edits?._layout?.[slot] || []).map((id) => ({ id, slot, ...edits[id] })),
  )
}

export const slotIds = (list, slot) => list.filter((m) => m.slot === slot).map((m) => m.id)

export function withLayout(edits, list) {
  const obj = { ...edits }
  const layout = {}
  for (const slot of slots) {
    const ids = slotIds(list, slot)
    if (ids.length) layout[slot] = ids
  }
  if (list.length) obj._layout = layout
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

export function guideDiff(labels, original, edits, apply) {
  const saved = catalogue(original)
  const next = catalogue(edits)
  const changes = []
  const moved = slots.filter((s) => slotIds(saved, s).join() !== slotIds(next, s).join())
  if (moved.length) {
    // Added/deleted records and their positions must be restored together.
    function describe(list, values, other) {
      return moved
        .map((slot) => {
          const items = list.filter((m) => m.slot === slot)
          const lines = items.map((m, i) => {
            const extra = !other[m.id] ? '\n' + values[m.id].text : ''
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
        for (const m of next) if (!original[m.id]) delete restored[m.id]
        for (const m of saved) if (!edits[m.id]) restored[m.id] = original[m.id]
        apply(withLayout(restored, saved))
      },
    })
  }
  const names = { title: '标题', enabled: '开关', text: '正文' }
  for (const m of next) {
    if (!original[m.id]) continue
    for (const [k, name] of Object.entries(names)) {
      const a = original[m.id]?.[k],
        b = edits[m.id]?.[k]
      if (a === b) continue
      const fallback = k === 'enabled' ? true : ''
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
