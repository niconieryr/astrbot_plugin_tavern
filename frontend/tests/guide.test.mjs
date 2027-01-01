import test from 'node:test'
import assert from 'node:assert/strict'
import { catalogue, guideDiff, parseGuide, place, slotIds, withLayout } from '../src/guide.js'

const base = [
  { id: 'a', title: '开场', slot: 'opening', text: '甲' },
  { id: 'b', title: '问候', slot: 'opening', text: '乙' },
  { id: 'c', title: '规则', slot: 'rules', text: '丙', before_tool: '等一下' },
]
const labels = { opening: '人设之前', rules: '归档之后', tail: '同步前' }
const parse = (obj) => parseGuide(JSON.stringify(obj), base)
const custom = { title: '称呼', text: '测试文本' }

test('legacy overrides need no layout and moving back removes it', () => {
  const old = { c: { enabled: false, before_tool: '稍等' } }
  assert.deepEqual(catalogue(base, parse(old)), base)
  const moved = withLayout(base, old, place(base, base[2], 'opening', 'a'))
  const list = catalogue(base, parse(moved))
  assert.deepEqual(slotIds(list, 'opening'), ['c', 'a', 'b'])
  assert.deepEqual(slotIds(list, 'rules'), [])
  assert.deepEqual(withLayout(base, moved, place(list, list[0], 'rules')), old)
})

test('moving, adding and removing entries round trip without dropping later built-ins', () => {
  const obj = { custom_1: custom }
  const added = withLayout(base, obj, place(base, { id: 'custom_1' }, 'opening', 'b'))
  const list = catalogue(base, parse(added))
  assert.deepEqual(slotIds(list, 'opening'), ['a', 'custom_1', 'b'])
  assert.equal(list[1].title, custom.title)
  const moved = withLayout(base, added, place(list, list[0], 'tail'))
  const next = catalogue([...base, { id: 'new', slot: 'opening' }], parse(moved))
  assert.deepEqual(slotIds(next, 'opening'), ['custom_1', 'b', 'new'])
  assert.deepEqual(slotIds(next, 'tail'), ['a'])
  assert.deepEqual(
    withLayout(
      base,
      {},
      list.filter((m) => !m.custom),
    ),
    {},
  )
})

test('undoing structure restores deleted entries while keeping separate edits', () => {
  const old = { custom_1: custom, _layout: { opening: ['custom_1', 'a', 'b'] } }
  const draft = {
    a: { text: '保留改写' },
    custom_2: { title: '另一个', text: '新内容' },
    _layout: { tail: ['b', 'custom_2'] },
  }
  let result
  const changes = guideDiff(base, labels, old, draft, (o) => (result = o))
  assert.equal(changes.length, 2)
  assert.match(changes[0].before, /测试文本/)
  assert.match(changes[0].after, /新内容/)
  changes[0].undo()
  assert.deepEqual(result, { ...old, a: draft.a })
  guideDiff(base, labels, old, result, (o) => (result = o))[0].undo()
  assert.deepEqual(result, old)
})

test('saved custom title, text and switch can be undone separately', () => {
  const old = { custom_1: custom, _layout: { tail: ['custom_1'] } }
  let draft = { ...old, custom_1: { title: '改名', text: '新文本', enabled: false } }
  for (let i = 3; i > 0; i--) {
    const changes = guideDiff(base, labels, old, draft, (o) => (draft = o))
    assert.equal(changes.length, i)
    changes[0].undo()
    assert.deepEqual(parse(draft), draft)
  }
  assert.deepEqual(draft, old)
})

test('an invalid record is never treated as an empty draft', () => {
  for (const bad of [
    { a: { title: '越界' } },
    { custom_1: custom },
    { _layout: { rules: ['custom_1'] } },
    { _layout: { rules: ['a'], tail: ['a'] } },
    { _layout: { missing: ['a'] } },
    { custom_1: { ...custom, need: 'group' }, _layout: { tail: ['custom_1'] } },
    { constructor: {} },
  ])
    assert.equal(parse(bad), null)
})
