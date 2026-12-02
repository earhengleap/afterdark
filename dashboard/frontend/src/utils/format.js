/**
 * Shared formatting utilities for media metadata.
 */

/** Full size string: "1.23 GB", "45.6 MB", "789 KB" */
export function formatBytes(bytes) {
  if (!bytes) return null
  const gb = bytes / 1e9
  if (gb >= 1) return `${gb.toFixed(2)} GB`
  const mb = bytes / 1e6
  if (mb >= 1) return `${mb.toFixed(1)} MB`
  return `${(bytes / 1e3).toFixed(0)} KB`
}

/** Compact size string for badges: "1.2G", "456M", "789K" */
export function formatBytesCompact(bytes) {
  if (!bytes) return null
  const mb = bytes / 1e6
  if (mb >= 1000) return `${(bytes / 1e9).toFixed(1)}G`
  if (mb >= 1) return `${mb.toFixed(0)}M`
  return `${(bytes / 1e3).toFixed(0)}K`
}

/** Duration string: "1:23:45" or "4:05" */
export function formatDuration(secs) {
  if (!secs) return null
  const h = Math.floor(secs / 3600)
  const m = Math.floor((secs % 3600) / 60)
  const s = Math.floor(secs % 60)
  if (h > 0) return `${h}:${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`
  return `${m}:${String(s).padStart(2, '0')}`
}

/** Date string from unix timestamp: "Jan 1, 2025" */
export function formatDate(ts) {
  if (!ts) return null
  return new Date(ts * 1000).toLocaleDateString('en-US', {
    year: 'numeric', month: 'short', day: 'numeric',
  })
}

/** URL-safe slug from media title */
export function slugifyTitle(text) {
  if (!text) return ''
  return String(text)
    .toLowerCase()
    .replace(/[^a-z0-9\s-]/g, '')
    .trim()
    .replace(/[\s_-]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, 64)
}

/** Clean, professional watch URL: /watch/12679/title-slug */
export function getMediaWatchPath(itemOrId) {
  if (!itemOrId) return '/'
  if (typeof itemOrId !== 'object') return `/watch/${itemOrId}`
  const id = itemOrId.message_id || itemOrId.id
  const rawTitle = itemOrId.ai_title || itemOrId.caption || itemOrId.file_name || ''
  const slug = slugifyTitle(rawTitle)
  return slug ? `/watch/${id}/${slug}` : `/watch/${id}`
}

/** Update document title and OpenGraph/meta description tags cleanly */
export function setDocumentMeta({ title, description }) {
  if (typeof document === 'undefined') return
  const cleanTitle = title || 'AfterDark — Stream & Discover'
  const cleanDesc = description || 'High-definition video streaming and curated media discovery.'
  document.title = cleanTitle

  const setMeta = (selector, content) => {
    const el = document.querySelector(selector)
    if (el) el.setAttribute('content', content)
  }

  setMeta('meta[name="description"]', cleanDesc)
  setMeta('meta[property="og:title"]', cleanTitle)
  setMeta('meta[property="og:description"]', cleanDesc)
  setMeta('meta[name="twitter:title"]', cleanTitle)
  setMeta('meta[name="twitter:description"]', cleanDesc)
}
