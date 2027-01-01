// A read-only page belongs to one session. Never select/open a saved chat.
async ({ character, rows }) => {
  const st = await import('/script.js')
  const { promptManager, oai_settings } = await import('/scripts/openai.js')
  const { worldInfoCache } = await import('/scripts/world-info.js')
  const ctx = SillyTavern.getContext()
  if (st.main_api !== 'openai') return { error: 'api' }
  const target = character || st.active_character
  if (!target) return { error: 'card' }
  let id = ctx.characters.findIndex(c => c.avatar === target)
  if (id < 0 && character) {
    const matches = ctx.characters.filter(c => c.name === target)
    if (matches.length !== 1) return { error: 'card' }
    id = ctx.characters.indexOf(matches[0])
  }
  if (id < 0 || ctx.groupId) return { error: 'card' }
  await st.unshallowCharacter(id)
  const card = ctx.characters[id]
  st.setCharacterId(id)
  st.setCharacterName(card.name)
  promptManager.handleCharacterSelected({ detail: { id: String(id), character: card } })
  ctx.updateChatMetadata({}, true)
  worldInfoCache.clear()
  const chat = rows.map(([role, text]) => ({
    name: role === 'user' ? ctx.name1 : card.name,
    is_user: role === 'user',
    is_system: false,
    // Literal QQ text must not run template macros in the page.
    mes: text.replaceAll('\r', '').replaceAll('{{', '｛｛').replaceAll('}}', '｝｝') || '（附件）',
    extra: {},
  }))
  ctx.chat.splice(0, ctx.chat.length, ...chat)
  // Capture history by object identity before extensions insert new prompts.
  // Examples and lastMessage expansions can contain the same text as a QQ turn.
  const slots = new Map()
  const locateHistory = data => {
    if (!data.dryRun) return
    const items = promptManager.messages.collection.flatMap(group =>
      (group?.collection || []).filter(m => m.content || m.tool_calls))
    slots.clear()
    if (items.length !== data.chat.length) return
    for (const [i, message] of data.chat.entries()) {
      const slot = slots.size
      const row = chat[slot]
      if (row && /^chatHistory-\d+$/.test(items[i].identifier) &&
          message.role === rows[slot][0] &&
          (message.content === row.mes || message.content === row.name + ': ' + row.mes)) {
        slots.set(message, { slot, content: message.content })
      }
    }
  }
  let generated
  const capture = (data, dryRun) => {
    if (dryRun) generated = data
  }
  ctx.eventSource.makeFirst(ctx.eventTypes.CHAT_COMPLETION_PROMPT_READY, locateHistory)
  ctx.eventSource.on(ctx.eventTypes.GENERATE_AFTER_DATA, capture)
  try {
    await ctx.generate('normal', {}, true)
  } finally {
    ctx.eventSource.removeListener(ctx.eventTypes.CHAT_COMPLETION_PROMPT_READY, locateHistory)
    ctx.eventSource.removeListener(ctx.eventTypes.GENERATE_AFTER_DATA, capture)
    ctx.chat.length = 0
    ctx.updateChatMetadata({}, true)
  }
  const prompt = generated?.prompt
  if (!Array.isArray(prompt) || !prompt.length) return { error: 'empty' }
  if (slots.size !== rows.length) return { error: 'history' }
  const messages = []
  let next = 0
  for (const message of prompt) {
    const { role, content } = message
    const original = slots.get(message)
    if (original) {
      if (original.slot !== next || role !== rows[next][0] || content !== original.content)
        return { error: 'history' }
      messages.push({ slot: next++ })
    } else {
      messages.push({ role, content })
    }
  }
  if (next !== rows.length) return { error: 'history' }
  const loaded = [], missing = []
  if (window.tavernLoadedScripts) {
    const ext = await import('/scripts/extensions.js')
    for (const name of ext.extensionNames) {
      if (!name.startsWith('third-party/') || !ext.findExtension(name)?.enabled) continue
      const js = ext.getExtensionManifest(name)?.js
      if (!js) continue
      const url = new URL('/scripts/extensions/' + name + '/' + js, location.href)
      const list = window.tavernLoadedScripts.has(url.href) ? loaded : missing
      list.push(name.slice('third-party/'.length))
    }
  }
  return { character: card.name, preset: oai_settings.preset_settings_openai, messages, loaded, missing }
}
