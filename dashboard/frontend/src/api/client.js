import axios from 'axios'
import { getVisitorIdentity } from '@/utils/visitor'

const API_BASE_URL = import.meta.env.VITE_API_BASE_URL || '/api/v1'

export const httpClient = axios.create({
  baseURL: API_BASE_URL,
  timeout: 20_000,
  headers: {
    Accept: 'application/json',
  },
})

// Attach Telegram WebApp InitData and Visitor Identity on every request
httpClient.interceptors.request.use((config) => {
  const { visitorId } = getVisitorIdentity()
  if (visitorId) {
    config.headers['X-Visitor-Id'] = visitorId
  }
  const initData = typeof window !== 'undefined' ? window.Telegram?.WebApp?.initData : ''
  if (initData) {
    config.headers['X-Telegram-Init-Data'] = initData
  }
  return config
})

// Retry once on transient network/tunnel gateway errors (502/503/504) for idempotent GETs
httpClient.interceptors.response.use(
  (response) => response,
  async (error) => {
    if (axios.isCancel(error) || error?.code === 'ERR_CANCELED' || error?.name === 'AbortError') {
      const abortErr = new Error('Request aborted')
      abortErr.name = 'AbortError'
      return Promise.reject(abortErr)
    }

    const config = error?.config
    const status = error?.response?.status
    const isTransient = !status || status === 502 || status === 503 || status === 504

    if (config && config.method === 'get' && isTransient && !config._retried) {
      config._retried = true
      await new Promise((r) => setTimeout(r, 400))
      return httpClient.request(config)
    }

    const detail = error?.response?.data?.detail || error?.response?.data?.error
    if (detail) {
      error.message = typeof detail === 'string' ? detail : JSON.stringify(detail)
    }
    return Promise.reject(error)
  }
)

// In-flight GET deduplication for identical non-aborted requests
const inflightGets = new Map()
function dedupGet(url, params = {}) {
  const key = `${url}?${new URLSearchParams(params).toString()}`
  if (inflightGets.has(key)) {
    return inflightGets.get(key)
  }
  const promise = httpClient
    .get(url, { params })
    .then((r) => r.data)
    .finally(() => {
      inflightGets.delete(key)
    })
  inflightGets.set(key, promise)
  return promise
}

export const api = {
  getMedia: ({ limit = 50, offset = 0, filter = 'all', sort = 'newest', search = '', likedOnly = false, seed = null, signal } = {}) => {
    const { visitorId } = getVisitorIdentity()
    const params = {
      limit: String(limit),
      offset: String(offset),
      filter,
      sort,
      search,
      visitor_id: visitorId,
    }
    if (likedOnly) {
      params.liked_by = visitorId
    }
    if (sort === 'random' && seed) {
      params.seed = String(seed)
    }
    if (signal) {
      return httpClient.get('/media', { params, signal }).then((r) => r.data)
    }
    return dedupGet('/media', params)
  },

  getMediaById: (id) => {
    const { visitorId } = getVisitorIdentity()
    return dedupGet(`/media/${encodeURIComponent(id)}`, { visitor_id: visitorId }).then((payload) => {
      if (payload && typeof payload === 'object' && payload.item) {
        return payload.item
      }
      return payload
    })
  },

  getRandomMedia: ({ count = 18, exclude = null, filter = 'video' } = {}) => {
    const { visitorId } = getVisitorIdentity()
    const params = {
      count: String(count),
      filter,
      visitor_id: visitorId,
      _t: String(Date.now()),
    }
    if (exclude) params.exclude = String(exclude)
    return httpClient
      .get('/media/random', {
        params,
        headers: { 'Cache-Control': 'no-cache', Pragma: 'no-cache' },
      })
      .then((r) => r.data?.items || [])
  },

  recordView: (id) =>
    httpClient.post(`/media/${encodeURIComponent(id)}/view`).then((r) => r.data),

  toggleLike: (id) => {
    const { visitorId } = getVisitorIdentity()
    return httpClient
      .post(`/media/${encodeURIComponent(id)}/like`, { visitor_id: visitorId })
      .then((r) => r.data)
  },

  getComments: (id) =>
    httpClient
      .get(`/media/${encodeURIComponent(id)}/comments`)
      .then((r) => r.data?.comments || []),

  addComment: (id, content, authorName) => {
    const identity = getVisitorIdentity()
    return httpClient
      .post(`/media/${encodeURIComponent(id)}/comments`, {
        visitor_id: identity.visitorId,
        author_name: authorName || identity.authorName,
        content,
      })
      .then((r) => r.data)
  },

  deleteComment: (mediaId, commentId) => {
    const { visitorId } = getVisitorIdentity()
    return httpClient
      .delete(`/media/${encodeURIComponent(mediaId)}/comments/${encodeURIComponent(commentId)}`, {
        params: { visitor_id: visitorId },
      })
      .then((r) => r.data)
  },

  getHealth: () => dedupGet('/health'),

  sync: (limit = 'all') =>
    httpClient.post('/sync', null, { params: { limit } }).then((r) => r.data),

  aiTitles: (batchSize = 25) =>
    httpClient.post('/ai-titles', null, { params: { batch_size: batchSize } }).then((r) => r.data),

  chat: (message) =>
    httpClient.post('/chat', { message }).then((r) => r.data),

  chatResult: (taskId) =>
    httpClient.get(`/chat/result/${encodeURIComponent(taskId)}`).then((r) => r.data),

  getVisitors: (password) =>
    httpClient.get('/visitors', { params: { password } }).then((r) => r.data),

  track: (data) =>
    httpClient.post('/track', data).catch(() => {}),

  thumbUrl: (itemOrId) => {
    if (typeof itemOrId === 'object' && itemOrId !== null) {
      if (itemOrId.thumb_url) return itemOrId.thumb_url
      const isImg = itemOrId.media_kind === 'image' || itemOrId.file_type === 'image'
      return isImg ? `${API_BASE_URL}/thumb/${itemOrId.message_id}/image` : `${API_BASE_URL}/thumb/${itemOrId.message_id}`
    }
    return `${API_BASE_URL}/thumb/${itemOrId}`
  },

  fileUrl: (itemOrId) => {
    if (typeof itemOrId === 'object' && itemOrId !== null) {
      if (itemOrId.stream_url) return itemOrId.stream_url
      return `${API_BASE_URL}/file/${itemOrId.message_id}`
    }
    return `${API_BASE_URL}/file/${itemOrId}`
  },
}
