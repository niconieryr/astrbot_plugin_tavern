import test from 'node:test'
import assert from 'node:assert/strict'
import { available, catalogue, guideDiff, injectionsAfter, parseGuide, place, slots, slotIds, validPanelSettings, withBase, withLayout } from '../src/guide.js'

const labels = {
  summon: '召唤术',
  bridge: '衔接',
  role: '角色控制',
  intimacy: '涩涩要求',
  style: '文风要求',
  extra: '额外设定',
  format: '格式要求',
}
const parse = (obj) => parseGuide(JSON.stringify(obj))
const custom = { title: '称呼', text: '测试文本' }

test('section bases precede the selected options and stay separate from the sortable list', () => {
  const original = {custom_a: custom, custom_b: {...custom, title:'选项二'}, _layout: {style:['custom_b','custom_a']}}
  const data = withBase(withBase(original, 'style', {text:'基础'}), 'extra', {text:'独立',enabled:false})
  assert.deepEqual(parse(data), data)
  assert.deepEqual(catalogue(data,true).map(m=>m.id), ['style','custom_b','custom_a','extra'])
  assert.deepEqual(catalogue(data), catalogue(original))
  const sorted = withLayout(data, place(catalogue(data), catalogue(data)[1], 'role'))
  assert.deepEqual(sorted._bases, data._bases)
  assert.deepEqual(withBase(withBase(data,'style',{text:''}),'extra',null),original)
  assert.deepEqual(withBase(original,'summon',{text:'非法'}),original)
})

test('undo a base separately from toggling and removing supplements', () => {
  const original = {custom_a: custom, _layout: {role:['custom_a']}, _bases:{role:{text:'初版'}}}
  let draft = withBase({...original, custom_a:{ ...custom,enabled:false }}, 'role', {text:'新正文',enabled:false})
  const diff = () => guideDiff(labels,original,draft,(e)=>draft=e)
  assert.equal(diff().length,2)
  assert.match(diff()[0].after,/新正文/)
  diff()[0].undo()
  assert.deepEqual(draft._bases,original._bases)
  assert.equal(draft.custom_a.enabled,false)
  draft = {_bases:{role:{text:'保留'}}}
  diff().find((c)=>!c.key).undo()
  assert.deepEqual(draft.custom_a,custom)
  assert.equal(draft._bases.role.text,'保留')
})

test('invalid base data is never silently erased', () => {
  for (const value of [null,[],{summon:{text:'x'}},{bridge:{text:'x'}},{other:{text:'x'}},
    {role:null},{style:{text:1}},{format:{text:'x', enabled:0}},{extra:{text:'x',other:1}}])
    assert.equal(parse({_bases:value}),null)
})

test('all seven slots start empty and accept their first entry', () => {
  assert.deepEqual(catalogue(parse({})), [])
  for (const slot of Object.keys(labels)) {
    const draft = withLayout({ custom_1: custom }, place([], { id: 'custom_1' }, slot))
    const list = catalogue(parse(draft))
    assert.deepEqual(slotIds(list, slot), ['custom_1'])
    assert.equal(list[0].title, custom.title)
    assert.equal(list[0].text, custom.text)
    const empty = withLayout({}, [])
    assert.deepEqual(catalogue(parse(empty)), [])
    let restored
    guideDiff(labels, draft, empty, (o) => (restored = o))[0].undo()
    assert.deepEqual(restored, draft)
  }
})

test('moving an entry across an empty category and reordering round trip', () => {
  const old = {
    custom_1: custom,
    custom_2: { title: '补充', text: '另一个' },
    _layout: { format: ['custom_2'], role: ['custom_1'] },
  }
  const start = catalogue(parse(old))
  const obj = withLayout(old, place(start, start[1], 'role', 'custom_1'))
  assert.deepEqual(slotIds(catalogue(parse(obj)), 'role'), ['custom_2', 'custom_1'])
  assert.deepEqual(slotIds(catalogue(parse(obj)), 'format'), [])
  const next = withLayout(obj, place(catalogue(obj), start[1], 'extra'))
  assert.deepEqual(slotIds(catalogue(parse(next)), 'extra'), ['custom_2'])
  assert.deepEqual(withLayout(next, place(catalogue(next), start[1], 'format')), old)
})

test('undo restores deleted entries and keeps independent edits', () => {
  const old = {
    custom_1: custom,
    custom_3: { title: '添加', text: '改写前' },
    _layout: { style: ['custom_1', 'custom_3'] },
  }
  const draft = {
    custom_3: { ...old.custom_3, text: '改写后' },
    custom_2: { title: '另一个', text: '新内容' },
    _layout: { format: ['custom_3', 'custom_2'] },
  }
  let result
  const changes = guideDiff(labels, old, draft, (o) => (result = o))
  assert.equal(changes.length, 2)
  assert.match(changes[0].before, /测试文本/)
  assert.match(changes[0].after, /新内容/)
  changes[0].undo()
  assert.deepEqual(result, { ...old, custom_3: draft.custom_3 })
  guideDiff(labels, old, result, (o) => (result = o))[0].undo()
  assert.deepEqual(result, old)
})

test('saved custom title, text and switch can be undone separately', () => {
  const old = { custom_1: custom, _layout: { format: ['custom_1'] } }
  let draft = { ...old, custom_1: { title: '改名', text: '新文本', enabled: false } }
  for (let i = 3; i > 0; i--) {
    const changes = guideDiff(labels, old, draft, (o) => (draft = o))
    assert.equal(changes.length, i)
    changes[0].undo()
    assert.deepEqual(parse(draft), draft)
  }
  assert.deepEqual(draft, old)
})

function settings() {
  return {
    values: { guide_entries: '{}' },
    revision: 'test',
    slots: labels,
    injections: {
      persona: { after: 'summon', items: ['人设'] },
      memory: { after: 'bridge', items: ['归档'] },
      history: { after: 'init_end', items: ['历史'] },
    },
  }
}

test('load and save accept the fixed history boundary and legacy settings', () => {
  const data = settings()
  assert.equal(validPanelSettings(data), true)
  data.values.guide_entries = '{"_sections":[]}'
  data.revision = 'saved'
  assert.equal(validPanelSettings(data), true)
  data.injections.history.after = 'bridge'
  assert.equal(validPanelSettings(data), true)
})

test('panel rejects incomplete settings and unknown injection boundaries', () => {
  for (const field of ['values', 'revision', 'slots', 'injections']) {
    const data = settings()
    delete data[field]
    assert.equal(validPanelSettings(data), false)
  }
  const data = settings()
  data.injections.history.after = 'unknown'
  assert.equal(validPanelSettings(data), false)
  data.injections.history.after = 'init_end'
  data.injections.persona.after = 'init_end'
  assert.equal(validPanelSettings(data), false)
  data.injections.persona.after = 'summon'
  data.injections.memory.items = []
  assert.equal(validPanelSettings(data), false)
})

test('the rail and preview place three sources in the same order even if the host sorts JSON', () => {
  const sources = {
    history: { after: 'init_end', title: '聊天记录' },
    memory: { after: 'bridge', title: '记忆' },
    persona: { after: 'summon', title: '人设' },
  }
  assert.deepEqual(slots.flatMap((slot) => [
    labels[slot], ...injectionsAfter(sources, slot).map((s) => s.title)
  ]), ['召唤术', '人设', '衔接', '记忆', '角色控制', '涩涩要求', '文风要求', '额外设定', '格式要求', '聊天记录'])
  for (const order of [['summon', 'bridge'], ['summon', 'bridge', 'custom_b', 'custom_a']]) {
    assert.deepEqual(order.flatMap((slot) => [
      slot, ...injectionsAfter(sources, slot, order).map((s) => s.title)
    ]), ['summon', '人设', 'bridge', '记忆', ...order.slice(2), '聊天记录'])
  }
})

test('occupied single sections reject a second entry and allow a move after deletion', () => {
  for (const slot of ['summon', 'bridge']) {
    const list = [{ id:'custom_a', slot, enabled:false }, { id:'custom_b', slot:'role' }]
    assert.equal(available(list, slot), false)
    assert.equal(available(list, slot, 'custom_a'), true)
    assert.deepEqual(place(list, list[1], slot), list)
    assert.equal(place(list.slice(1), list[1], slot)[0].slot, slot)
    assert.equal(parse({ custom_a: custom, custom_b: custom, _layout:{ [slot]:['custom_a','custom_b'] } }), null)
  }
})

test('legacy lists keep entries, disabled flags and relative order without overwriting raw data', () => {
  const obj = {
    ...Object.fromEntries(['a','b','c','d','e','f'].map((key) => ['custom_' + key, { title:key, text:key, enabled:key !== 'c' }])),
    _layout:{ opening:['custom_a','custom_b'], memory:['custom_c','custom_d'], history:['custom_e'], format:['custom_f'] }
  }
  const data = parse(obj)
  assert.deepEqual(data._layout, { summon:['custom_a'], bridge:['custom_c'], role:['custom_b','custom_d','custom_e'], format:['custom_f'] })
  assert.equal(catalogue(data)[1].enabled, false)
  assert.equal(catalogue(data).length, 6)
  assert.equal(parse({...obj, _layout: { ...obj._layout, role: [] }}), null)
  assert.deepEqual(parse(data), data)
})

test('an invalid record is never treated as an empty draft', () => {
  for (const bad of [
    { a: { title: '越界' } },
    { custom_1: custom },
    { _layout: { rules: ['custom_1'] } },
    { custom_1: custom, _layout: { memory: ['custom_1'], format: ['custom_1'] } },
    { _layout: { missing: ['a'] } },
    { custom_1: { ...custom, need: 'group' }, _layout: { format: ['custom_1'] } },
    { constructor: {} },
  ])
    assert.equal(parse(bad), null)
})
