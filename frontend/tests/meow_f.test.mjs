import test from 'node:test'
import assert from 'node:assert/strict'
import {
  defaultOrderSteps,
  fixedLabels,
  fixedSlots,
  guideDiff,
  parseGuide,
  withFixed,
} from '../src/guide.js'
import { toolTitle } from '../src/request-groups.mjs'

const labels = {
  summon: '召唤术',
  bridge: '衔接',
  role: '角色控制',
  intimacy: '涩涩要求',
  style: '文风要求',
  extra: '额外设定',
  format: '格式要求',
}

test('fixed slots round trip, toggle, clear, and undo independently', () => {
  assert.deepEqual(fixedSlots, [
    'system_extra',
    'startup',
    'opening',
    'continuation',
    'init_end',
    'before_sync',
    'sync_end',
  ])
  assert.equal(defaultOrderSteps.length, 15)
  assert.equal(defaultOrderSteps[0].step, '01')
  assert.equal(defaultOrderSteps[14].step, '15')

  let draft = withFixed({}, 'system_extra', { text: '系统补充' })
  draft = withFixed(draft, 'sync_end', { text: '末尾', enabled: false })
  assert.deepEqual(parseGuide(JSON.stringify(draft)), draft)

  const changes = guideDiff(labels, {}, draft, (next) => {
    draft = next
  })
  assert.equal(changes.length, 2)
  assert.match(changes[0].name, new RegExp(fixedLabels.system_extra))
  changes[0].undo()
  assert.equal(draft._fixed.system_extra, undefined)
  assert.deepEqual(draft._fixed.sync_end, { text: '末尾', enabled: false })

  draft = withFixed(draft, 'sync_end', { text: '' })
  assert.equal(draft._fixed, undefined)
})

test('invalid _fixed metadata is rejected without silently erasing data', () => {
  for (const bad of [
    null,
    [],
    { unknown: { text: 'x' } },
    { startup: { text: 42 } },
    { opening: { text: 'x', enabled: 'true' } },
    { init_end: { text: 'x', extra: 1 } },
  ]) {
    assert.equal(parseGuide(JSON.stringify({ _fixed: bad })), null)
  }
})

test('toolTitle supports both soliumbra_reply and legacy say', () => {
  assert.equal(toolTitle('soliumbra_reply'), '发送消息')
  assert.equal(toolTitle('say'), '发送消息')
})
