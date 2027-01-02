import test from 'node:test'
import assert from 'node:assert/strict'
import { requestGroups, orderedRows, resultSummary, pairLatest, toolTitle, replyFields } from '../src/request-groups.mjs'

test('reply fields keep line breaks and do not invent an omitted think_nya', () => {
  const game_content = '<game>公开</game>'
  const think_nya = '样本一\n样本二'
  assert.deepEqual(replyFields({ think_nya, game_content }), [
    ['think_nya', think_nya], ['game_content', game_content],
  ])
  assert.deepEqual(replyFields({ game_content }), [['game_content', game_content]])
  for (const [value, display] of [['', '""'], [null, 'null'], ['〔已隐藏〕', '〔已隐藏〕']])
    assert.deepEqual(replyFields({ think_nya: value }), [['think_nya', display]])
})

test('ArtRoom uses the mode on new calls and preserves old tool names', () => {
  for (const [mode, label] of [['draw', '画图'], ['selfie', '自拍'], ['edit', '改图']]) {
    assert.equal(toolTitle('artroom', mode), label)
    assert.equal(toolTitle('artroom_' + mode), label)
  }
  assert.deepEqual(['artroom', 'artroom'].map(toolTitle), ['光绘画室', '光绘画室'])
})

const response = { kind: 'return', msg: 9, toolName: 'lookup', callKey: 'lookup', lastBatch: true }
const old = { ...response, msg: 7, lastBatch: false }
const append = { step: 3, comparison: { status: 'append', matched: 7, total: 7 } }

test('only show new responses from the final batch, never cross-turn results', () => {
  const rows = [old, response]
  assert.deepEqual(requestGroups(rows, append).returns, [response])
  assert.deepEqual(requestGroups(rows, append).tools, [old])
  for (const step of [
    { ...append, step: 1 },
    { step: 2 },
    ...['missing', 'unavailable', 'same', 'shorter', 'roll'].map((status) => ({
      step: 2,
      comparison: { status },
    })),
  ]) {
    const g = requestGroups(rows, step)
    assert.deepEqual(g.returns, [])
    assert.deepEqual(g.tools, rows)
  }
})

test('changed sync or tool reminder still allows a confirmed response', () => {
  const call = { name: 'lookup', source: 'gemini', result: 'sample' }
  const step = {
    step: 3,
    comparison: { status: 'changed', first: '同步区', matched: 6, total: 7, index: 7 },
    source: 'gemini',
    previousCalls: [call],
  }
  const g = requestGroups([old, response], step)
  assert.deepEqual(g.returns, [response])
  assert.deepEqual(g.tools, [old])
  assert.match(g.note, /同步区/)
  for (const override of [
    { id: 'other' },
    { source: 'hook' },
    { blocked: true },
    { reply: true },
    { name: 'other' },
  ]) {
    assert.deepEqual(
      requestGroups([response], { ...step, previousCalls: [{ ...call, ...override }] }).returns,
      [],
    )
  }
})

test('same-name parallel calls pair in order only if unambiguous', () => {
  const a = { ...response, kind: 'call', msg: 8 }
  const b = { ...a }
  const second = { ...response }
  const both = pairLatest([a, b], [response, second])
  assert.equal(both.get(response), a)
  assert.equal(both.get(second), b)
  assert.equal(pairLatest([a, b], [response]).size, 0)
  assert.equal(pairLatest([a], [response, second]).size, 0)
  assert.equal(pairLatest([{ ...a, lastBatch: false }], [response]).size, 0)
})

test('rows are preserved in both views, including mixed messages and unfamiliar fields', () => {
  const rows = [
    'guide',
    'history',
    'module',
    'module',
    'current',
    'inject',
    'call',
    'return',
    'other',
    'param',
    'param',
    'tool',
  ].map((kind, i) => Object.freeze({ kind, msg: [0, 1, 1, 1, 2, 3, 4, 5, 5, 0, 0, 0][i] }))
  Object.freeze(rows)
  const groups = requestGroups(rows, { step: 1 })
  const all = Object.values(groups).filter(Array.isArray).flat()
  assert.equal(all.length, rows.length)
  assert.ok(rows.every((r) => all.includes(r)))
  const ordered = orderedRows(rows)
  assert.deepEqual(
    ordered.map((g) => g.rows.length),
    [1, 3, 1, 1, 1, 2, 2, 1],
  )
  assert.deepEqual(
    ordered.flatMap((g) => g.rows),
    rows,
  )
})

test('history summaries handle quoted commas, escaped quotes, multiple lines and the footer', () => {
  const header = 'id,time,role,sender,text\r\n'
  const data = header + '1,12:00,user,甲,"a,""b""\nc"\r\n2,12:01,user,乙,d\r\nhas_more=true\nnext'
  const summarize = (value) => resultSummary('get_group_message_history', value)
  assert.deepEqual(summarize(data), { preview: '甲 · a,"b"\nc', resultCount: '2 条消息' })
  assert.equal(summarize(header + 'has_more=false').resultCount, '0 条消息')
  assert.equal(summarize('unknown').resultCount, '')
  assert.deepEqual(resultSummary('recall_long_term_memory', { results: [{ content: '示例' }] }), {
    preview: '示例',
    resultCount: '1 条记忆',
  })
})
