import { useState, useEffect, useCallback } from 'react'
import { api } from '@/api/client'
import useStore from '@/store/useStore'

const API_BASE_URL = import.meta.env.VITE_API_BASE_URL || '/api/v1'
export const POLL_INTERVAL = 8000

export function useHealth() {
  const { health, setHealth } = useStore()
  const [loading, setLoading] = useState(!health)

  const fetchHealth = useCallback(async () => {
    try {
      const data = await api.getHealth()
      setHealth(data)
    } catch {
      // Silently ignore transient poll errors
    } finally {
      setLoading(false)
    }
  }, [setHealth])

  useEffect(() => {
    fetchHealth()
    const interval = setInterval(fetchHealth, POLL_INTERVAL)
    return () => clearInterval(interval)
  }, [fetchHealth])

  return { health, loading }
}

/**
 * Global low-latency SSE subscription to backend Telegram group updates,
 * paired with instant tab-focus refresh and lightweight health fallback.
 */
export function useLiveSync() {
  const setHealth = useStore((s) => s.setHealth)
  const bumpLiveVersion = useStore((s) => s.bumpLiveVersion)
  const updateItemThumb = useStore((s) => s.updateItemThumb)

  useEffect(() => {
    let es = null
    let reconnectTimer = null
    let closed = false

    const pullHealth = () => {
      api.getHealth().then(setHealth).catch(() => {})
    }

    const connectSSE = () => {
      if (closed || typeof EventSource === 'undefined') return
      try {
        es = new EventSource(`${API_BASE_URL}/events`)
        es.onmessage = (evt) => {
          try {
            const payload = JSON.parse(evt.data)
            if (payload.type === 'new_media' || payload.type === 'sync' || payload.type === 'thumbs_batch_ready') {
              bumpLiveVersion()
            } else if (payload.type === 'thumb_ready' && payload.message_id && payload.thumb_url) {
              updateItemThumb(payload.message_id, payload.thumb_url)
            }
          } catch {}
        }
        es.onerror = () => {
          try { es?.close() } catch {}
          es = null
          if (!closed) {
            reconnectTimer = setTimeout(connectSSE, 3000)
          }
        }
      } catch {
        if (!closed) {
          reconnectTimer = setTimeout(connectSSE, 5000)
        }
      }
    }

    pullHealth()
    connectSSE()

    const pollInterval = setInterval(pullHealth, POLL_INTERVAL)
    const onVisibility = () => {
      if (document.visibilityState === 'visible') {
        bumpLiveVersion()
        pullHealth()
      }
    }
    document.addEventListener('visibilitychange', onVisibility)

    return () => {
      closed = true
      clearTimeout(reconnectTimer)
      clearInterval(pollInterval)
      document.removeEventListener('visibilitychange', onVisibility)
      try { es?.close() } catch {}
    }
  }, [setHealth, bumpLiveVersion, updateItemThumb])
}
