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
  let prompt
  const capture = (data, dryRun) => {
    if (dryRun) prompt = data.prompt
  }
  ctx.eventSource.on(ctx.eventTypes.GENERATE_AFTER_DATA, capture)
  try {
    await ctx.generate('normal', {}, true)
  } finally {
    ctx.eventSource.removeListener(ctx.eventTypes.GENERATE_AFTER_DATA, capture)
    ctx.chat.length = 0
    ctx.updateChatMetadata({}, true)
  }
  if (!Array.isArray(prompt) || !prompt.length) return { error: 'empty' }

  // Restrict matching to the native history collection. Example dialogue and
  // prompts can contain identical text, even the result of a lastMessage macro.
  const items = promptManager.messages.collection.flatMap(group =>
    (group?.collection || []).filter(m => m.content || m.tool_calls))
  if (items.length !== prompt.length) return { error: 'layout' }
  let index = 0
  const messages = prompt.map(({ role, content }, i) => {
    const row = chat[index]
    if (row && /^chatHistory-\d+$/.test(items[i].identifier) &&
        role === rows[index][0] && (content === row.mes || content === row.name + ': ' + row.mes)) {
      return { slot: index++ }
    }
    return { role, content }
  })
  if (index !== rows.length) return { error: 'history' }
  return { character: card.name, preset: oai_settings.preset_settings_openai, messages }
}
