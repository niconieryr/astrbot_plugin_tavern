// Pin the order independently of the host's JSON key ordering.
export const slots = ['summon', 'bridge', 'role', 'intimacy', 'style', 'extra', 'format']
export const single = (slot) => slot === 'summon' || slot === 'bridge'
export const afterChat = slots.filter((slot) => !single(slot))
export const available = (list, slot, id) =>
  slots.includes(slot) && (!single(slot) || !list.some((m) => m.slot === slot && m.id !== id))
export const injectionsAfter = (injections, slot) =>
  ['persona', 'memory', 'history']
    .filter((key) => injections[key].after === slot)
    .map((key) => injections[key])
const record = (v) => v && typeof v === 'object' && !Array.isArray(v)

// Permit blank titles and text while typing. Only the server validates a save.
export function parseProfiles(raw) {
  let data
  try {
    data = JSON.parse(raw)
  } catch {
    return null
  }
  if (!record(data)) return null
  if (!('profiles' in data)) {
    if (!readEntries(data)) return null
    const id = 'profile_default'
    return { active: id, profiles: [{ id, name: '默认配置', entries: data }] }
  }
  if (!Array.isArray(data.profiles) || Object.keys(data).length !== 2) return null
  const ids = new Set()
  const names = new Set()
  for (const item of data.profiles) {
    if (!record(item) || Object.keys(item).length !== 3) return null
    const { id, name, entries } = item
    if (
      typeof id !== 'string' ||
      !/^profile_[a-z0-9_]{1,48}$/.test(id) ||
      ids.has(id) ||
      !validProfileName(name) ||
      names.has(name) ||
      !readEntries(entries)
    )
      return null
    ids.add(id)
    names.add(name)
  }
  return ids.has(data.active) ? data : null
}

export function validProfileName(name) {
  return (
    typeof name === 'string' &&
    !!name &&
    name.trim() === name &&
    Array.from(name).length <= 40 &&
    !/[\x00-\x1f\x7f]/.test(name)
  )
}

export function profileById(data, id = data?.active) {
  return data?.profiles.find((p) => p.id === id)
}

export function updateProfile(data, id, patch) {
  return { ...data, profiles: data.profiles.map((p) => (p.id === id ? { ...p, ...patch } : p)) }
}

export function createProfile(data, name, source) {
  const id = 'profile_' + crypto.getRandomValues(new Uint32Array(2)).join('_')
  const entries = source ? structuredClone(source.entries) : {}
  return { ...data, profiles: [...data.profiles, { id, name, entries }] }
}

export function deleteProfile(data, id) {
  if (id === data.active) return data
  return { ...data, profiles: data.profiles.filter((p) => p.id !== id) }
}

// Preview just this profile, even if another draft still has an empty entry.
export function previewValues(values, profile) {
  if (!profile || values.prompt_backend === 'SillyTavern') return values
  return {
    ...values,
    guide_entries: JSON.stringify({ active: profile.id, profiles: [profile] }),
  }
}

export function parseGuide(raw) {
  return profileById(parseProfiles(raw))?.entries ?? null
}

function readEntries(obj) {
  if (!record(obj) || ('_layout' in obj && !record(obj._layout))) return null
  if ('_bases' in obj) {
    if (!record(obj._bases)) return null
    for (const [slot, base] of Object.entries(obj._bases)) {
      if (
        !slots.includes(slot) || single(slot) || !record(base) ||
        typeof base.text !== 'string' ||
        ('enabled' in base && typeof base.enabled !== 'boolean') ||
        Object.keys(base).some((key) => !['text', 'enabled'].includes(key))
      ) return null
    }
  }
  // Mirror guides._layout on the parsed copy. Leave the original setting untouched.
  const layout = obj._layout || {}
  if (['opening', 'memory', 'history'].some((key) => key in layout)) {
    if (Object.entries(layout).some(([key, ids]) =>
      !['opening', 'memory', 'history', 'format'].includes(key) || !Array.isArray(ids)))
      return null
    const { opening = [], memory = [], history = [], format = [] } = layout
    obj._layout = {
      summon: opening.slice(0, 1),
      bridge: memory.slice(0, 1),
      role: [...opening.slice(1), ...memory.slice(1), ...history],
      format,
    }
  }
  const pending = new Set()
  for (const [id, entry] of Object.entries(obj)) {
    if (id === '_layout' || id === '_bases') continue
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
    if (!slots.includes(slot) || !Array.isArray(ids) || (single(slot) && ids.length > 1)) return null
    for (const id of ids) if (!pending.delete(id)) return null
  }
  return pending.size ? null : obj
}

export function withBase(edits, slot, value) {
  if (!slots.includes(slot) || single(slot)) return edits
  const bases = { ...edits._bases }
  if (value?.text) bases[slot] = value
  else delete bases[slot]
  const next = { ...edits, _bases: bases }
  if (!Object.keys(bases).length) delete next._bases
  return next
}

// Bases appear in previews and change reviews, never in drag targets or option lists.
export function catalogue(edits, includeBases = false) {
  return slots.flatMap((slot) => {
    const items = (edits?._layout?.[slot] || []).map((id) => ({ id, slot, ...edits[id] }))
    const base = edits?._bases?.[slot]
    if (includeBases && base?.text.trim())
      items.unshift({ id: slot, slot, title: '基础正文', base: true, ...base })
    return items
  })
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
  if (entry.id === before || !available(list, slot, entry.id)) return list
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
  const describeBase = (value) => value ? (value.enabled === false ? '（关闭）\n' : '') + value.text : ''
  for (const slot of slots) {
    const before = original._bases?.[slot]
    const after = edits._bases?.[slot]
    if (before?.text === after?.text && (before?.enabled ?? true) === (after?.enabled ?? true))
      continue
    changes.push({
      key: 'base:' + slot,
      name: labels[slot] + ' · 基础正文',
      before: describeBase(before),
      after: describeBase(after),
      undo: () => apply(withBase(edits, slot, before)),
    })
  }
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

export function profileDiff(labels, saved, draft, apply) {
  const changes = []
  const previous = new Map(saved.profiles.map((p) => [p.id, p]))
  const current = new Map(draft.profiles.map((p) => [p.id, p]))
  const switched = saved.active !== draft.active
  const canRevertSwitch = switched && current.has(saved.active)
  if (canRevertSwitch) {
    changes.push({
      name: '猫神引导 · 当前配置',
      before: previous.get(saved.active).name,
      after: current.get(draft.active).name,
      undo: () => apply({ ...draft, active: saved.active }),
    })
  }
  // Names can be reused after deletion. Undo membership and renames atomically,
  // retaining independent entry edits in every surviving profile.
  if (
    previous.size !== current.size ||
    draft.profiles.some((p) => previous.get(p.id)?.name !== p.name)
  ) {
    const describe = (data, other) =>
      data.profiles
        .map((p) => {
          const contents = other.has(p.id)
            ? ''
            : catalogue(p.entries, true)
                .map(
                  (m) =>
                    '\n  ' +
                    labels[m.slot] +
                    ' · ' +
                    m.title +
                    (m.enabled === false ? '（关闭）' : '') +
                    '\n' +
                    m.text,
                )
                .join('')
          return (p.id === data.active ? '当前 · ' : '') + p.name + contents
        })
        .join('\n\n')
    changes.push({
      name: '猫神引导 · 配置增删和命名',
      before: describe(saved, current),
      after: describe(draft, previous),
      undo: () =>
        apply({
          active: previous.has(draft.active) ? draft.active : saved.active,
          profiles: saved.profiles.map((p) => ({
            ...p,
            entries: current.get(p.id)?.entries ?? p.entries,
          })),
        }),
    })
  }
  for (const p of draft.profiles) {
    const old = previous.get(p.id)
    if (!old) continue
    const diff = guideDiff(labels, old.entries, p.entries, (entries) =>
      apply(updateProfile(draft, p.id, { entries })),
    )
    for (const change of diff)
      changes.push({
        ...change,
        key: p.id + ':' + (change.key || 'layout'),
        name: p.name + ' · ' + change.name,
      })
  }
  return changes
}
