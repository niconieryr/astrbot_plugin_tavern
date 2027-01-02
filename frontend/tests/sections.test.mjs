import test from 'node:test'
import assert from 'node:assert/strict'
import {
  catalogue, createProfile, deleteSection, guideDiff, labelsOf, parseGuide,
  parseProfiles, place, reorderSection, saveSection, sectionsOf, slotsOf,
  withBase, withLayout,
} from '../src/guide.js'

const defaults = {
  summon: '召唤术', bridge: '衔接', role: '角色控制', intimacy: '涩涩要求',
  style: '文风要求', extra: '额外设定', format: '格式要求',
}
const legacy = {
  _bases: { role: { text: '基础', enabled: false }, style: { text: '文风' } },
  _layout: { role: ['custom_x', 'custom_y'], format: ['custom_z'] },
  custom_x: { title: '甲', text: '正文甲' },
  custom_y: { title: '乙', text: '正文乙', enabled: false },
  custom_z: { title: '丙', text: '正文丙' },
}
const read = (data) => parseGuide(JSON.stringify(data))
const list = (data) => catalogue(data, true).map((m) => m.id)

test('legacy sections can be renamed and reordered without remapping contents', () => {
  assert.equal(read(legacy)._sections, undefined)
  let draft = saveSection(legacy, defaults, '新名称', 'role')
  draft = reorderSection(draft, defaults, 'role', 4)
  assert.equal(labelsOf(read(draft), defaults).role, '新名称')
  assert.deepEqual(slotsOf(draft), ['summon', 'bridge', 'intimacy', 'style', 'extra', 'format', 'role'])
  assert.deepEqual(list(draft), ['style', 'custom_z', 'role', 'custom_x', 'custom_y'])
  assert.deepEqual(draft._bases, legacy._bases)
  assert.deepEqual(draft._layout, legacy._layout)
  assert.equal(draft.custom_y.enabled, false)
  draft = withBase(draft, 'role', { text: '新版' })
  const undo = guideDiff(defaults, legacy, draft, (v) => { draft = v })
  const change = undo.find((c) => c.key === 'sections')
  assert.match(change.after, /格式要求.*新名称/s)
  change.undo()
  assert.deepEqual(read(draft), withBase(legacy, 'role', { text: '新版' }))
})

test('add and populate a new section, move options across it, and copy independently', () => {
  let draft = saveSection(legacy, defaults, '新类')
  const id = slotsOf(draft).at(-1)
  assert.match(id, /^section_/)
  assert.deepEqual(list(draft), list(legacy))
  assert.equal(guideDiff(defaults, legacy, draft).length, 1)
  draft = reorderSection(draft, defaults, id, 1)
  draft = withBase(draft, id, { text: '新基础' })
  for (const key of ['custom_z', 'custom_y']) {
    const items = catalogue(draft)
    draft = withLayout(draft, place(items, items.find((m) => m.id === key), id, undefined, slotsOf(draft)))
  }
  assert.deepEqual(list(read(draft)), ['role', 'custom_x', id, 'custom_z', 'custom_y', 'style'])
  const data = parseProfiles(JSON.stringify(draft))
  const copy = createProfile(data, '复制', data.profiles[0]).profiles[1]
  copy.entries._sections.reverse()
  copy.entries._bases[id].text = '修改'
  assert.deepEqual(data.profiles[0].entries, draft)
})

test('delete removes the base and children, undo keeps unrelated edits and moved children', () => {
  let draft = deleteSection(legacy, defaults, 'role')
  assert.deepEqual(list(read(draft)), ['style', 'custom_z'])
  assert.equal(draft._bases.role, undefined)
  assert.equal(draft.custom_x, undefined)
  assert.equal(draft.custom_y, undefined)
  draft = saveSection(draft, defaults, '角色控制')
  draft = withBase(draft, slotsOf(draft).at(-1), { text: '新增正文' })
  draft = withBase(draft, 'style', { text: '修改后' })
  const changes = guideDiff(defaults, legacy, draft, (v) => { draft = v })
  const removal = changes.find((c) => c.key === 'sections')
  assert.match(removal.before, /基础.*正文乙/s)
  assert.match(removal.after, /新增正文/)
  removal.undo()
  assert.deepEqual(read(draft), withBase(legacy, 'style', { text: '修改后' }))
  const items = catalogue(legacy)
  const moved = withLayout(legacy, place(items, items[0], 'format'))
  assert.deepEqual(list(read(deleteSection(moved, defaults, 'role'))), ['style', 'custom_z', 'custom_x'])
})

test('an explicit empty list stays empty across saves and accepts a fresh section', () => {
  let draft = legacy
  for (const { id } of sectionsOf(draft, defaults)) draft = deleteSection(draft, defaults, id)
  assert.deepEqual(read(draft), { _sections: [] })
  assert.deepEqual(slotsOf(read(draft)), ['summon', 'bridge'])
  assert.deepEqual(sectionsOf(read(draft), defaults), [])
  assert.deepEqual(list(withBase(draft, 'role', { text: '不恢复' })), [])
  assert.deepEqual(sectionsOf(saveSection(read(draft), defaults, '重新开始'), defaults).map((s) => s.name), ['重新开始'])
})

test('protect fixed positions and reject duplicate or malformed sections and orphaned contents', () => {
  for (const id of ['summon', 'bridge']) {
    assert.equal(deleteSection(legacy, defaults, id), legacy)
    assert.equal(reorderSection(legacy, defaults, id, 1), legacy)
    assert.equal(saveSection(legacy, defaults, '改名', id), legacy)
    assert.equal(saveSection(legacy, defaults, defaults[id]), legacy)
  }
  assert.equal(saveSection(legacy, defaults, '文风要求', 'role'), legacy)
  const s = { id: 'section_new', name: '新类' }
  for (const bad of [null, {}, [null], [s, s], [{ ...s, id: 'custom_a' }], [{ ...s, id: 'bridge' }],
    [{ ...s, name: '衔接' }], [{ ...s, name: ' ' }], [s, { ...s, id: 'role' }], [{ ...s, extra: 1 }]]) {
    assert.equal(read({ _sections: bad }), null)
  }
  assert.equal(read({ ...legacy, _sections: [] }), null)
  assert.equal(read({ _sections: [], _layout: { role: [] } }), null)
  assert.equal(read({ _sections: [], _bases: legacy._bases }), null)
})
