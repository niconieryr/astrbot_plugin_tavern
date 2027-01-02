<script setup>
import { computed, ref, nextTick } from 'vue'
import {
  guides,
  savedProfile,
  activeProfile,
  editingProfile,
  applyProfiles,
  selectProfile,
  ask,
} from './store'
import { createProfile, deleteProfile, updateProfile, validProfileName } from './guide'

const action = ref('')
const name = ref('')
const modal = ref()
const input = ref()
const current = computed(() => activeProfile.value.id === editingProfile.value.id)
const switching = computed(() => savedProfile.value.id !== activeProfile.value.id)
const error = computed(() => {
  if (!validProfileName(name.value)) return '名称需为 1 至 40 字，不能包含首尾空格或换行。'
  const except = action.value === '重命名' ? editingProfile.value.id : null
  return guides.value.profiles.some((p) => p.id !== except && p.name === name.value)
    ? '已有同名配置，请换个名称。'
    : ''
})
function propose(kind) {
  action.value = kind
  const original = editingProfile.value.name
  const base = kind === '新建' ? '新配置' : Array.from(original).slice(0, 32).join('') + ' 副本'
  name.value = kind === '重命名' ? original : base
  if (kind !== '重命名')
    for (let i = 2; guides.value.profiles.some((p) => p.name === name.value); i++)
      name.value = base + ' ' + i
  modal.value.showModal()
  nextTick(() => input.value.select())
}
function submit() {
  if (error.value) return
  const source = editingProfile.value
  if (action.value === '重命名') {
    applyProfiles(updateProfile(guides.value, source.id, { name: name.value }))
  } else {
    const data = createProfile(guides.value, name.value, action.value === '复制' ? source : null)
    applyProfiles(data)
    selectProfile(data.profiles.at(-1).id)
  }
  modal.value.close()
}
function remove() {
  const { id, name } = editingProfile.value
  ask('删除引导配置「' + name + '」及其中的基础正文和全部词条？未保存的内容会丢失。', () => {
    applyProfiles(deleteProfile(guides.value, id))
  })
}
</script>

<template>
  <div class="profile-bar">
    <div class="profile-picker">
      <label class="inline"
        >编辑配置
        <select :value="editingProfile.id" @change="selectProfile($event.target.value)">
          <option v-for="p in guides.profiles" :key="p.id" :value="p.id">
            {{ p.name }}{{ p.id === savedProfile.id ? ' · 当前' : '' }}
          </option>
        </select>
      </label>
      <button v-if="!current" @click="applyProfiles({ ...guides, active: editingProfile.id })">
        设为当前
      </button>
      <span v-else class="tag">{{ switching ? '保存后切换' : '当前配置' }}</span>
    </div>
    <div class="profile-actions">
      <button class="link" @click="propose('新建')"><Ico name="plus" />新建</button>
      <button class="link" @click="propose('复制')"><Ico name="layers" />复制</button>
      <button class="link" @click="propose('重命名')">重命名</button>
      <button
        class="link delete-entry"
        :disabled="current"
        :title="current ? '请先将其他配置设为当前' : '删除这套引导配置'"
        @click="remove"
      >
        删除
      </button>
    </div>
    <span v-if="!current || switching" class="hint profile-status" role="status">
      当前「{{ savedProfile.name }}」<template v-if="switching">
        → 保存后「{{ activeProfile.name }}」</template
      >
    </span>
  </div>
  <dialog ref="modal" class="prompt">
    <form class="stack" @submit.prevent="submit">
      <h2>{{ action }}引导配置</h2>
      <span class="hint" v-if="action === '复制'"
        >复制「{{
          editingProfile.name
        }}」的全部大类、正文、词条、开关和顺序，包括未保存的修改。副本可以独立编辑。</span
      >
      <span class="hint" v-else-if="action === '新建'"
        >正文和词条均留空。召唤术和衔接各写一条，位于近期历史之前的五个初始大类可自由调整。新配置不会自动切换为当前配置。</span
      >
      <label
        >配置名称
        <input v-model="name" ref="input" :aria-invalid="!!error" required autocomplete="off" />
      </label>
      <span class="warning" v-if="error" role="alert">{{ error }}</span>
      <div class="tools">
        <button type="button" @click="modal.close()">取消</button>
        <button type="submit" class="primary" :disabled="!!error">{{ action }}</button>
      </div>
    </form>
  </dialog>
</template>
