const VISITOR_ID_KEY = 'afterdark_visitor_id'
const VISITOR_NAME_KEY = 'afterdark_visitor_name'

export function getVisitorIdentity() {
  try {
    const tgUser = window?.Telegram?.WebApp?.initDataUnsafe?.user
    if (tgUser && tgUser.id) {
      const fullName = [tgUser.first_name, tgUser.last_name].filter(Boolean).join(' ').trim()
      const displayName = fullName || (tgUser.username ? `@${tgUser.username}` : `User ${tgUser.id}`)
      return {
        visitorId: `tg_${tgUser.id}`,
        authorName: displayName,
        isTelegram: true,
      }
    }
  } catch {
    // ignore
  }

  let visitorId = ''
  try {
    visitorId = localStorage.getItem(VISITOR_ID_KEY) || ''
    if (!visitorId) {
      visitorId = `web_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 8)}`
      localStorage.setItem(VISITOR_ID_KEY, visitorId)
    }
  } catch {
    visitorId = 'web_guest'
  }

  let authorName = 'Guest'
  try {
    authorName = localStorage.getItem(VISITOR_NAME_KEY) || 'Guest'
  } catch {
    // ignore
  }

  return { visitorId, authorName, isTelegram: false }
}

export function setVisitorDisplayName(name) {
  const clean = (name || '').trim().slice(0, 60)
  try {
    if (clean) {
      localStorage.setItem(VISITOR_NAME_KEY, clean)
    }
  } catch {
    // ignore
  }
  return clean || 'Guest'
}
