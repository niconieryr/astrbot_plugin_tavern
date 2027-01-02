// Defaults for profiles saved before editable sections. JSON object order may vary.
export const slots = ['summon', 'bridge', 'role', 'intimacy', 'style', 'extra', 'format']
export const fixedSlots = [
  'system_extra',
  'startup',
  'opening',
  'continuation',
  'init_end',
  'before_sync',
  'sync_end',
]
export const fixedLabels = {
  system_extra: '系统补充',
  startup: '启动消息',
  opening: '开场引导',
  continuation: '继续对话引导',
  init_end: '初始收尾',
  before_sync: '末尾引导',
  sync_end: '当轮补充',
}
export const defaultOrderSteps = [
  { step: '01', slot: 'system_extra', role: 'system', label: '系统协议与补充', source: '插件协议 + 可编辑 system_extra' },
  { step: '02', slot: 'startup', role: 'user', label: '启动消息', source: '可编辑 startup' },
  { step: '03', slot: 'opening', role: 'assistant', label: '开场引导', source: '可编辑 opening' },
  { step: '04', slot: 'summon', role: 'init_world', label: '召唤术', source: '固定位置 summon（最多一条）' },
  { step: '05', slot: 'persona', role: 'init_world', label: '人设与常驻背景', source: '自动注入（人设、示例、常驻背景）' },
  { step: '06', slot: 'bridge', role: 'init_world', label: '衔接', source: '固定位置 bridge（最多一条）' },
  { step: '07', slot: 'archive', role: 'init_world', label: '群资料、初始行动与归档', source: '自动注入（群背景、群友、阶段总结/归档摘录）' },
  { step: '08', slot: 'continuation', role: 'init_world', label: '继续对话引导', source: '可编辑 continuation' },
  { step: '09', slot: 'sections', role: 'init_world', label: '自定义大类', source: '按自定义顺序输出启用正文与补充词条（位于历史前）' },
  { step: '10', slot: 'init_end', role: 'init_world', label: '初始收尾', source: '可编辑 init_end' },
  { step: '11', slot: 'history', role: 'history', label: '近期历史与下一条输入', source: '自动注入（清洗后历史 + 说话人/引用/提及/媒体/工具摘要）' },
  { step: '12', slot: 'before_sync', role: 'assistant', label: '末尾引导', source: '可编辑 before_sync' },
  { step: '13', slot: 'sync', role: 'sync', label: '同步区', source: '自动注入（时间、动态群状态、自动记忆与线索、临时提醒）' },
  { step: '14', slot: 'sync_end', role: 'sync', label: '当轮补充', source: '可编辑 sync_end' },
  { step: '15', slot: 'current', role: 'current', label: '当前交互', source: '真实工具调用、结果、追加消息与回复' },
]
export const single = (slot) => slot === 'summon' || slot === 'bridge'
export const afterChat = slots.filter((slot) => !single(slot))
export const sectionsOf = (edits, labels) =>
  edits?._sections ?? afterChat.map((id) => ({ id, name: labels[id] }))
export const slotsOf = (edits) =>
  edits?._sections ? ['summon', 'bridge', ...edits._sections.map((s) => s.id)] : slots
export function labelsOf(edits, defaults) {
  return {
    summon: defaults.summon,
    bridge: defaults.bridge,
    ...Object.fromEntries(sectionsOf(edits, defaults).map(({ id, name }) => [id, name])),
  }
}
export const available = (list, slot, id, order = slots) =>
  order.includes(slot) && (!single(slot) || !list.some((m) => m.slot === slot && m.id !== id))
const injectionKeys = ['persona', 'memory', 'history']
// The fixed init_end step follows the last editable section, or bridge if none remain.
const injectionSlot = (key, after, order) =>
  key === 'history' && after === 'init_end' ? order.at(-1) : after
export function validPanelSettings(data) {
  if (!data?.values || !data.revision || !slots.every((s) => data.slots?.[s])) return false
  return injectionKeys.every((key) => {
    const source = data.injections?.[key]
    return Array.isArray(source?.items) && source.items.length > 0 &&
      slots.includes(injectionSlot(key, source.after, slots))
  })
}
export const injectionsAfter = (injections, slot, order = slots) =>
  injectionKeys
    .filter((key) => injectionSlot(key, injections[key].after, order) === slot)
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
  if ('_sections' in obj) {
    if (!Array.isArray(obj._sections)) return null
    const ids = new Set()
    const names = new Set(['召唤术', '衔接'])
    for (const item of obj._sections) {
      if (!record(item) || Object.keys(item).length !== 2) return null
      const { id, name } = item
      if (typeof id !== 'string' || ids.has(id) ||
          (!afterChat.includes(id) && !/^section_[a-z0-9_]{1,48}$/.test(id)) ||
          !validProfileName(name) || names.has(name)) return null
      ids.add(id)
      names.add(name)
    }
  }
  const order = slotsOf(obj)
  if ('_bases' in obj) {
    if (!record(obj._bases)) return null
    for (const [slot, base] of Object.entries(obj._bases)) {
      if (
        !order.includes(slot) || single(slot) || !record(base) ||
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
  if ('_fixed' in obj) {
    if (!record(obj._fixed)) return null
    for (const [slot, item] of Object.entries(obj._fixed)) {
      if (
        !fixedSlots.includes(slot) ||
        !record(item) ||
        typeof item.text !== 'string' ||
        ('enabled' in item && typeof item.enabled !== 'boolean') ||
        Object.keys(item).some((key) => !['text', 'enabled'].includes(key))
      ) return null
    }
  }
  const pending = new Set()
  for (const [id, entry] of Object.entries(obj)) {
    if (id === '_layout' || id === '_bases' || id === '_sections' || id === '_fixed') continue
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
    if (!order.includes(slot) || !Array.isArray(ids) || (single(slot) && ids.length > 1)) return null
    for (const id of ids) if (!pending.delete(id)) return null
  }
  return pending.size ? null : obj
}

export function withFixed(edits, slot, value) {
  if (!fixedSlots.includes(slot)) return edits
  const fixed = { ...edits._fixed }
  if (value?.text) {
    const item = { text: value.text }
    if (value.enabled === false) item.enabled = false
    fixed[slot] = item
  } else {
    delete fixed[slot]
  }
  const next = { ...edits, _fixed: fixed }
  if (!Object.keys(fixed).length) delete next._fixed
  return next
}

export function withBase(edits, slot, value) {
  if (!slotsOf(edits).includes(slot) || single(slot)) return edits
  const bases = { ...edits._bases }
  if (value?.text) bases[slot] = value
  else delete bases[slot]
  const next = { ...edits, _bases: bases }
  if (!Object.keys(bases).length) delete next._bases
  return next
}

export function saveSection(edits, defaults, name, id) {
  const sections = sectionsOf(edits, defaults)
  const labels = labelsOf(edits, defaults)
  if (!validProfileName(name) || Object.keys(labels).some((k) => k !== id && labels[k] === name))
    return edits
  if (id) {
    if (!sections.some((s) => s.id === id)) return edits
    return { ...edits, _sections: sections.map((s) => s.id === id ? { id, name } : s) }
  }
  const key = 'section_' + crypto.getRandomValues(new Uint32Array(2)).join('_')
  return { ...edits, _sections: [...sections, { id: key, name }] }
}

export function reorderSection(edits, defaults, id, index) {
  const sections = [...sectionsOf(edits, defaults)]
  const from = sections.findIndex((s) => s.id === id)
  if (from < 0 || from === index || !Number.isInteger(index) || index < 0 || index >= sections.length)
    return edits
  const [item] = sections.splice(from, 1)
  sections.splice(index, 0, item)
  return { ...edits, _sections: sections }
}

export function deleteSection(edits, defaults, id) {
  const sections = sectionsOf(edits, defaults)
  if (!sections.some((s) => s.id === id)) return edits
  const next = withBase(edits, id, null)
  next._sections = sections.filter((s) => s.id !== id)
  for (const key of edits._layout?.[id] || []) delete next[key]
  return withLayout(next, catalogue(next))
}

// Bases appear in previews and change reviews, never in drag targets or option lists.
export function catalogue(edits, includeBases = false) {
  return slotsOf(edits).flatMap((slot) => {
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
  for (const slot of slotsOf(edits)) {
    const ids = slotIds(list, slot)
    if (ids.length) layout[slot] = ids
  }
  if (list.length) obj._layout = layout
  else delete obj._layout
  return obj
}

// Insert before an anchor or at the end of the requested slot.
export function place(list, entry, slot, before, order = slots) {
  if (entry.id === before || !available(list, slot, entry.id, order)) return list
  const others = list.filter((m) => m.id !== entry.id)
  const index = others.findIndex(
    (m) => order.indexOf(m.slot) > order.indexOf(slot) || m.id === before,
  )
  others.splice(index < 0 ? others.length : index, 0, { ...entry, slot })
  return others
}

export function guideDiff(defaults, original, edits, apply) {
  const saved = catalogue(original)
  const next = catalogue(edits)
  const oldLabels = labelsOf(original, defaults)
  const labels = labelsOf(edits, defaults)
  const order = slotsOf(edits)
  const oldOrder = slotsOf(original)
  const all = [...new Set([...oldOrder, ...order])]
  const membership = all.some((s) => !(s in oldLabels) || !(s in labels))
  const sectionsChanged = membership || order.some((s, i) => s !== oldOrder[i] || labels[s] !== oldLabels[s])
  const moved = all.filter((s) => slotIds(saved, s).join() !== slotIds(next, s).join())
  const changes = []
  const describeBase = (value) => value ? (value.enabled === false ? '（关闭）\n' : '') + value.text : ''
  for (const slot of fixedSlots) {
    const before = original._fixed?.[slot]
    const after = edits._fixed?.[slot]
    if (before?.text === after?.text && (before?.enabled ?? true) === (after?.enabled ?? true))
      continue
    changes.push({
      key: 'fixed:' + slot,
      name: fixedLabels[slot] + ' · 固定槽位',
      before: describeBase(before),
      after: describeBase(after),
      undo: () => apply(withFixed(edits, slot, before)),
    })
  }
  for (const slot of order) {
    if (!(slot in oldLabels)) continue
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
  // A removed section, its base, and the placement of its children are one undo.
  // Preserve independent text and switch changes on all surviving records.
  function describe(list, values, names, other, includeSections, includeEntries) {
    const otherSlots = new Set(slotsOf(other))
    return slotsOf(values)
      .filter((s) => (includeSections && !single(s)) || (includeEntries && moved.includes(s)))
      .map((slot) => {
        const lines = [names[slot]]
        if (includeSections && !otherSlots.has(slot) && values._bases?.[slot])
          lines.push('基础正文 · ' + describeBase(values._bases[slot]))
        if (includeEntries && moved.includes(slot)) {
          const items = list.filter((m) => m.slot === slot)
          for (const [i, m] of items.entries()) {
            const extra = !other[m.id] ? '\n' + m.text : ''
            lines.push(i + 1 + '. ' + (m.title || '未命名') + (m.enabled === false ? '（关闭）' : '') + extra)
          }
        }
        return lines.join('\n')
      }).join('\n\n') || '（空）'
  }
  function structure(includeSections, includeEntries) {
    changes.push({
      key: includeSections ? 'sections' : undefined,
      name: includeSections
        ? membership ? '猫神引导 · 大类增删、命名与词条排版' : '猫神引导 · 大类名称与顺序'
        : '猫神引导 · 词条增删与排版',
      before: describe(saved, original, oldLabels, edits, includeSections, includeEntries),
      after: describe(next, edits, labels, original, includeSections, includeEntries),
      undo: () => {
        const restored = { ...edits }
        if (includeSections) {
          if (original._sections) restored._sections = original._sections
          else delete restored._sections
          if (membership) {
            const bases = { ...edits._bases }
            for (const id of all) {
              if (!(id in oldLabels)) delete bases[id]
              else if (!(id in labels) && original._bases?.[id]) bases[id] = original._bases[id]
            }
            if (Object.keys(bases).length) restored._bases = bases
            else delete restored._bases
          }
        }
        if (includeEntries) {
          for (const m of next) if (!original[m.id]) delete restored[m.id]
          for (const m of saved) if (!edits[m.id]) restored[m.id] = original[m.id]
        }
        apply(includeEntries ? withLayout(restored, saved) : restored)
      },
    })
  }
  if (sectionsChanged) structure(true, membership)
  if (!membership && moved.length) structure(false, true)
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
          const names = labelsOf(p.entries, labels)
          const contents = other.has(p.id)
            ? ''
            : '\n  大类 · ' + (sectionsOf(p.entries, labels).map((s) => s.name).join(' → ') || '（空）') +
              catalogue(p.entries, true)
                .map(
                  (m) =>
                    '\n  ' +
                    names[m.slot] +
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
