import test from 'node:test'
import assert from 'node:assert/strict'
import { catalogue, guideDiff, parseGuide, place, slotIds, withLayout } from '../src/guide.js'

const labels = {
  opening: '人设之前',
  memory: '记忆之前',
  history: '聊天记录之前',
  format: '格式要求',
}
const parse = (obj) => parseGuide(JSON.stringify(obj))
const custom = { title: '称呼', text: '测试文本' }

test('all four slots start empty and accept their first entry', () => {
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
    _layout: { format: ['custom_2'], opening: ['custom_1'] },
  }
  const start = catalogue(parse(old))
  const obj = withLayout(old, place(start, start[1], 'opening', 'custom_1'))
  assert.deepEqual(slotIds(catalogue(parse(obj)), 'opening'), ['custom_2', 'custom_1'])
  assert.deepEqual(slotIds(catalogue(parse(obj)), 'format'), [])
  const next = withLayout(obj, place(catalogue(obj), start[1], 'history'))
  assert.deepEqual(slotIds(catalogue(parse(next)), 'history'), ['custom_2'])
  assert.deepEqual(withLayout(next, place(catalogue(next), start[1], 'format')), old)
})

test('undo restores deleted entries and keeps independent edits', () => {
  const old = {
    custom_1: custom,
    custom_3: { title: '添加', text: '改写前' },
    _layout: { opening: ['custom_1', 'custom_3'] },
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
