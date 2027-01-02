import test from 'node:test'
import assert from 'node:assert/strict'
import {
  catalogue,
  createProfile,
  deleteProfile,
  parseProfiles,
  previewValues,
  profileById,
  profileDiff,
  updateProfile,
  withBase,
} from '../src/guide.js'

const labels = {
  summon: '召唤术',
  bridge: '衔接',
  role: '角色控制',
  intimacy: '涩涩要求',
  style: '文风要求',
  extra: '额外设定',
  format: '格式要求',
}
const entries = {
  custom_a: { title: '称呼', text: '甲', enabled: false },
  custom_b: { title: '习惯', text: '乙' },
  _layout: { style: ['custom_b', 'custom_a'] },
}
const read = (data) => parseProfiles(JSON.stringify(data))
const single = read(entries)
const original = profileById(single)
const pair = createProfile(single, '第二版', original)
const copy = pair.profiles[1]

test('copied bases, inactive edits, profile review and profile undo stay independent', () => {
  const first = read(withBase(entries,'extra',{text:'初稿'}))
  let draft = createProfile(first,'副本',profileById(first))
  draft.profiles[1].entries._bases.extra.text='改写'
  assert.equal(profileById(first).entries._bases.extra.text,'初稿')
  const changes=profileDiff(labels,first,draft,(next)=>draft=next)
  assert.equal(changes.length,1)
  assert.match(changes[0].after,/改写/)
  changes[0].undo()
  assert.deepEqual(draft,first)
})

test('legacy entries are the active profile, new ones start empty', () => {
  assert.equal(original.name, '默认配置')
  assert.deepEqual(original.entries, entries)
  const next = createProfile(single, '空白')
  assert.equal(next.active, original.id)
  assert.deepEqual(catalogue(next.profiles[1].entries), [])
  assert.deepEqual(read(next), next)
  assert.deepEqual(deleteProfile(next, next.profiles[1].id), single)
  assert.equal(deleteProfile(single, single.active), single)
})

test('a copied guide can add an independent base and multiple options before style', () => {
  const data = read(pair)
  const draft = data.profiles[1].entries
  draft._layout.intimacy = ['custom_c', 'custom_d']
  draft.custom_c = { title: '第三条', text: '丙' }
  draft.custom_d = { title: '第四条', text: '丁' }
  const next = updateProfile(data, copy.id, {
    entries: withBase(draft, 'intimacy', { text: '基础', enabled: false }),
  })
  const loaded = read(next)
  assert.deepEqual(profileById(loaded).entries, entries)
  const parts = catalogue(profileById(loaded, copy.id).entries, true)
  assert.deepEqual(parts.map((m) => m.id), ['intimacy', 'custom_c', 'custom_d', 'custom_b', 'custom_a'])
  assert.deepEqual(parts.filter((m) => m.enabled !== false).map((m) => m.text), ['丙', '丁', '乙'])
  assert.match(profileDiff(labels, pair, loaded)[0].name, /涩涩要求 · 基础正文/)
})

test('copies preserve order and disabled flags and own all their data', () => {
  const data = createProfile(single, '复刻', original)
  const next = data.profiles[1]
  assert.notEqual(next.id, data.active)
  assert.deepEqual(next.entries, entries)
  next.entries._layout.style.reverse()
  next.entries.custom_a.enabled = true
  next.entries.custom_a.text = '新内容'
  assert.deepEqual(original.entries, entries)
  assert.deepEqual(read(data), data)
})

test('preview isolates each side including unsaved edits without activating it', () => {
  const data = read(pair)
  data.profiles[1].entries.custom_b.text = '副本内容'
  const values = { world: '共享背景', guide_entries: JSON.stringify(data) }
  const [a, b] = data.profiles.map((p) => previewValues(values, p))
  assert.equal(a.world, b.world)
  assert.equal(profileById(parseProfiles(a.guide_entries)).id, original.id)
  assert.equal(profileById(parseProfiles(b.guide_entries)).id, copy.id)
  assert.ok(!a.guide_entries.includes('副本内容'))
  assert.equal(parseProfiles(b.guide_entries).profiles.length, 1)
  assert.deepEqual(parseProfiles(values.guide_entries), data)
  assert.equal(data.active, original.id)
  const st = { ...values, prompt_backend: 'SillyTavern' }
  assert.equal(previewValues(st, copy), st)
})

test('a switch and edits to identically named entries undo independently', () => {
  let data = read(pair)
  data.active = copy.id
  data.profiles[0].entries.custom_b.text = '甲变更'
  data.profiles[1].entries.custom_b.text = '乙变更'
  const diff = () => profileDiff(labels, pair, data, (v) => (data = v))
  assert.equal(diff().length, 3)
  assert.notEqual(diff()[1].key, diff()[2].key)
  diff()[1].undo()
  assert.equal(profileById(data).entries.custom_b.text, '乙变更')
  diff()[0].undo()
  assert.equal(profileById(data).entries.custom_b.text, '乙')
  diff()[0].undo()
  assert.deepEqual(data, pair)
})

test('restoring deleted profiles handles reused names without reverting other edits', () => {
  let data = deleteProfile({ ...pair, active: copy.id }, original.id)
  data = updateProfile(data, copy.id, { name: original.name, entries: {} })
  const diff = () => profileDiff(labels, pair, data, (v) => (data = v))
  assert.deepEqual(read(data), data)
  diff()[0].undo()
  assert.deepEqual(read(data), data)
  assert.deepEqual(profileById(data, original.id), original)
  assert.deepEqual(profileById(data, copy.id).entries, {})
  for (let i = 0; i < 2 && diff().length; i++) diff()[0].undo()
  assert.deepEqual(data, pair)
})

test('unknown, malformed, or ambiguous records cannot be silently overwritten', () => {
  for (const invalid of [
    { active: copy.id, profiles: [] },
    { profiles: [copy] },
    { ...pair, active: 'profile_missing' },
    { ...pair, extra: 1 },
    { ...pair, profiles: [original, original] },
    updateProfile(pair, copy.id, { entries: null }),
    updateProfile(pair, copy.id, { name: original.name }),
    updateProfile(pair, copy.id, { name: ' 备用' }),
    updateProfile(pair, copy.id, { name: '换\n行' }),
    updateProfile(pair, copy.id, { name: '长'.repeat(41) }),
    updateProfile(pair, copy.id, { id: '__proto__' }),
  ])
    assert.equal(read(invalid), null)
})
