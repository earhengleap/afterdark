import { useState, useRef, useEffect, useCallback } from 'react'
import { Play, Image as ImageIcon, Eye, Heart, VolumeX } from 'lucide-react'
import { api } from '@/api/client'
import useStore from '@/store/useStore'
import { formatDuration, formatDate } from '@/utils/format'

const DAY_MS = 86_400_000

export default function MediaCard({ item, index, onClick }) {
  const { layout } = useStore()
  const isCompact = layout === 'compact'

  const [imgLoaded, setImgLoaded] = useState(false)
  const [imgError, setImgError] = useState(false)
  const [isPreviewing, setIsPreviewing] = useState(false)
  const [videoReady, setVideoReady] = useState(false)
  const [previewProgress, setPreviewProgress] = useState(0)

  const videoRef = useRef(null)
  const hoverTimerRef = useRef(null)
  const holdTimerRef = useRef(null)
  const touchStartPos = useRef(null)
  const wasHoldingRef = useRef(false)
  const activeSessionRef = useRef(0)

  const isVideo = item.file_type === 'video' || item.media_kind === 'video'
  const title = item.ai_title || item.caption || item.file_name || 'Untitled'
  const duration = formatDuration(item.duration)
  const dateLabel = formatDate(item.timestamp || item.ai_title_generated_at)

  const quality = !item.width ? null
    : item.width >= 3840 ? '4K'
    : item.width >= 1920 ? 'HD'
    : (item.width >= 1280 || item.height >= 720) ? 'HD'
    : null

  const isNew = item.timestamp && (Date.now() - item.timestamp * 1000) < 3 * DAY_MS
  const eager = index < 12

  const views = Number(item.views || 0)
  const likes = Number(item.likes || 0)

  // --- Stop and reset preview cleanly ---
  const stopPreview = useCallback(() => {
    activeSessionRef.current += 1
    clearTimeout(hoverTimerRef.current)
    clearTimeout(holdTimerRef.current)
    setVideoReady(false)
    setIsPreviewing(false)
    setPreviewProgress(0)
    if (videoRef.current) {
      try {
        videoRef.current.pause()
        videoRef.current.removeAttribute('src')
        videoRef.current.load()
      } catch {}
    }
  }, [])

  // --- Desktop Hover Interaction (150ms intent prevents flash when sweeping cursor) ---
  const handleMouseEnter = () => {
    if (!isVideo) return
    clearTimeout(hoverTimerRef.current)
    hoverTimerRef.current = setTimeout(() => {
      activeSessionRef.current += 1
      setVideoReady(false)
      setIsPreviewing(true)
    }, 150)
  }

  const handleMouseLeave = () => {
    stopPreview()
  }

  // --- Mobile Touch-and-Hold Interaction ---
  const handleTouchStart = (e) => {
    if (!isVideo) return
    const touch = e.touches[0]
    touchStartPos.current = { x: touch.clientX, y: touch.clientY }
    wasHoldingRef.current = false

    clearTimeout(holdTimerRef.current)
    holdTimerRef.current = setTimeout(() => {
      wasHoldingRef.current = true
      activeSessionRef.current += 1
      setVideoReady(false)
      setIsPreviewing(true)
      if (typeof navigator !== 'undefined' && navigator.vibrate) {
        try { navigator.vibrate(16) } catch {}
      }
    }, 220)
  }

  const handleTouchMove = (e) => {
    if (!touchStartPos.current) return
    const touch = e.touches[0]
    const dx = Math.abs(touch.clientX - touchStartPos.current.x)
    const dy = Math.abs(touch.clientY - touchStartPos.current.y)
    if (dx > 8 || dy > 8) {
      clearTimeout(holdTimerRef.current)
      if (isPreviewing) stopPreview()
    }
  }

  const handleTouchEnd = () => {
    clearTimeout(holdTimerRef.current)
    if (wasHoldingRef.current) {
      stopPreview()
      setTimeout(() => {
        wasHoldingRef.current = false
      }, 150)
    }
  }

  const handleCardClick = (e) => {
    if (wasHoldingRef.current) {
      e.preventDefault()
      e.stopPropagation()
      wasHoldingRef.current = false
      return
    }
    stopPreview()
    onClick?.(e)
  }

  const tryStartPlayback = useCallback(() => {
    const el = videoRef.current
    if (!el) return
    el.defaultMuted = true
    el.muted = true
    el.playsInline = true
    const p = el.play()
    if (p !== undefined) {
      p.catch(() => {})
    }
  }, [])

  // Start playback and only reveal video once a real decoded frame is painted
  useEffect(() => {
    if (!isPreviewing || !videoRef.current) return
    const el = videoRef.current
    const sessionId = activeSessionRef.current
    let frameReqId = null
    let cancelled = false

    tryStartPlayback()

    if (typeof el.requestVideoFrameCallback === 'function') {
      frameReqId = el.requestVideoFrameCallback(() => {
        if (!cancelled && activeSessionRef.current === sessionId) {
          setVideoReady(true)
        }
      })
    }

    return () => {
      cancelled = true
      if (frameReqId !== null && typeof el.cancelVideoFrameCallback === 'function') {
        try { el.cancelVideoFrameCallback(frameReqId) } catch {}
      }
    }
  }, [isPreviewing, tryStartPlayback])

  useEffect(() => {
    return () => {
      clearTimeout(hoverTimerRef.current)
      clearTimeout(holdTimerRef.current)
    }
  }, [])

  const markVideoPlaying = () => {
    const el = videoRef.current
    if (!el) return
    if (typeof el.requestVideoFrameCallback !== 'function' || el.currentTime > 0.02) {
      setVideoReady(true)
    }
  }

  const handleCanPlay = () => {
    const el = videoRef.current
    if (el && el.paused) {
      tryStartPlayback()
    }
  }

  const handleTimeUpdate = () => {
    const el = videoRef.current
    if (!el) return
    if (el.currentTime > 0.02 && !videoReady) {
      setVideoReady(true)
    }
    if (el.duration) {
      setPreviewProgress((el.currentTime / el.duration) * 100)
    }
  }

  return (
    <div
      className={`media-card group cursor-pointer rounded-2xl bg-white dark:bg-[#141416]
                 border transition-[transform,border-color,box-shadow] duration-200 ease-out overflow-hidden relative select-none
                 hover:-translate-y-0.5
                 ${isPreviewing && videoReady
                   ? 'border-black/30 dark:border-white/35 shadow-[0_12px_28px_rgba(0,0,0,0.12)] dark:shadow-[0_14px_32px_rgba(0,0,0,0.7)] z-20'
                   : 'border-black/[0.06] dark:border-white/[0.08] shadow-[0_1px_4px_rgba(0,0,0,0.03)] hover:shadow-[0_10px_24px_rgba(0,0,0,0.08)] dark:hover:shadow-[0_12px_28px_rgba(0,0,0,0.55)] hover:border-black/[0.14] dark:hover:border-white/[0.18]'
                 }`}
      onClick={handleCardClick}
      onMouseEnter={handleMouseEnter}
      onMouseLeave={handleMouseLeave}
      onTouchStart={handleTouchStart}
      onTouchMove={handleTouchMove}
      onTouchEnd={handleTouchEnd}
      onTouchCancel={handleTouchEnd}
    >
      {/* Thumbnail & Video Preview Frame */}
      <div className={`relative overflow-hidden bg-[#e4e4e7] dark:bg-[#1c1c1e] ${isCompact ? 'aspect-[4/3]' : 'aspect-video'}`}>
        {!imgLoaded && !imgError && (
          <div className="absolute inset-0 shimmer-bg" />
        )}

        {/* Static Cover Image stays visible underneath so video crossfades cleanly with zero black flash */}
        {!imgError && (
          <img
            src={item.thumb_url || api.thumbUrl(item)}
            alt={title}
            draggable={false}
            loading={eager ? 'eager' : 'lazy'}
            decoding="async"
            fetchpriority={index < 4 ? 'high' : 'auto'}
            onLoad={() => setImgLoaded(true)}
            onError={(e) => {
              if (!isVideo && e.target.src !== api.fileUrl(item)) {
                e.target.src = api.fileUrl(item)
              } else if (!e.target.dataset.fallbackTried) {
                e.target.dataset.fallbackTried = '1'
                e.target.src = '/assets/video-placeholder.svg'
              } else {
                e.target.onerror = null
                setImgError(true)
                setImgLoaded(true)
              }
            }}
            className={`absolute inset-0 w-full h-full object-cover will-change-transform
                       transition-[opacity,transform] duration-300 ease-out
                       ${imgLoaded ? 'opacity-100' : 'opacity-0'}
                       group-hover:scale-[1.03]`}
          />
        )}

        {/* Live Video Preview (smoothly fades in over thumbnail only after decoded frame is ready) */}
        {isVideo && isPreviewing && (
          <div className="absolute inset-0 w-full h-full z-10 pointer-events-none">
            <video
              ref={videoRef}
              src={api.fileUrl(item)}
              autoPlay
              muted
              playsInline
              loop
              preload="auto"
              disablePictureInPicture
              controlsList="nodownload noremoteplayback"
              onLoadedData={handleCanPlay}
              onCanPlay={handleCanPlay}
              onPlaying={markVideoPlaying}
              onTimeUpdate={handleTimeUpdate}
              onError={stopPreview}
              onContextMenu={(e) => e.preventDefault()}
              className={`w-full h-full object-cover transition-opacity duration-200 ease-out ${
                videoReady ? 'opacity-100' : 'opacity-0'
              }`}
            />

            {/* Monochrome Preview Scrubber Line */}
            <div
              className={`absolute inset-x-0 bottom-0 h-0.5 bg-white/20 z-20 overflow-hidden transition-opacity duration-200 ${
                videoReady ? 'opacity-100' : 'opacity-0'
              }`}
            >
              <div
                className="h-full bg-white transition-[width] duration-100 ease-linear"
                style={{ width: `${previewProgress}%` }}
              />
            </div>

            {/* Frosted Preview Badge */}
            <div
              className={`absolute top-2 right-2 z-20 flex items-center gap-1 px-2 py-0.5 rounded-full bg-black/60 backdrop-blur-md text-[10px] font-semibold text-white border border-white/10 shadow-sm transition-opacity duration-200 ${
                videoReady ? 'opacity-100' : 'opacity-0'
              }`}
            >
              <VolumeX size={11} className="text-white/80" />
              <span>Preview</span>
            </div>
          </div>
        )}

        {imgError && (
          <div className="absolute inset-0 flex flex-col items-center justify-center gap-1.5 bg-zinc-100 dark:bg-[#1c1c1e]">
            {isVideo ? <Play size={22} className="text-[#86868b]" /> : <ImageIcon size={22} className="text-[#86868b]" />}
            <span className="text-[11px] text-[#86868b]">No Preview</span>
          </div>
        )}

        {/* Gradient shadow overlay */}
        <div
          className={`absolute inset-x-0 bottom-0 h-14 bg-gradient-to-t from-black/60 via-black/15 to-transparent pointer-events-none transition-opacity duration-200 ${
            isPreviewing && videoReady ? 'opacity-0' : 'opacity-100'
          }`}
        />

        {quality && (
          <span
            className={`absolute bottom-2 left-2 z-10 leading-none text-[10px] font-semibold px-2 py-1 rounded-full bg-black/55 backdrop-blur-md text-white border border-white/10 transition-opacity duration-200 ${
              isPreviewing && videoReady ? 'opacity-0' : 'opacity-100'
            }`}
          >
            {quality}
          </span>
        )}

        {duration && (
          <span
            className={`absolute bottom-2 right-2 z-10 leading-none text-[11px] font-medium px-2 py-1 rounded-full bg-black/60 backdrop-blur-md text-white tabular-nums border border-white/10 transition-opacity duration-200 ${
              isPreviewing && videoReady ? 'opacity-0' : 'opacity-100'
            }`}
          >
            {duration}
          </span>
        )}

        {isNew && (
          <span
            className={`absolute top-2 left-2 z-10 leading-none text-[10px] font-semibold px-2 py-0.5 rounded-full bg-white/90 text-[#1d1d1f] backdrop-blur-md shadow-sm transition-opacity duration-200 ${
              isPreviewing && videoReady ? 'opacity-0' : 'opacity-100'
            }`}
          >
            New
          </span>
        )}

        {/* Play Icon Circle (smoothly fades out once video preview starts, no abrupt flash) */}
        {isVideo && (
          <div
            className={`absolute inset-0 flex items-center justify-center transition-opacity duration-200 bg-black/15 pointer-events-none ${
              isPreviewing && videoReady
                ? 'opacity-0'
                : 'opacity-0 group-hover:opacity-100'
            }`}
          >
            <div className="w-11 h-11 rounded-full bg-white/90 dark:bg-white/95 text-[#1d1d1f] flex items-center justify-center shadow-lg backdrop-blur-md transition-transform duration-200 group-hover:scale-105">
              <Play size={16} className="fill-current ml-0.5" />
            </div>
          </div>
        )}
      </div>

      {/* Card Body */}
      <div className="p-3.5 relative">
        <p className="text-[13px] font-medium text-[#1d1d1f] dark:text-[#f5f5f7] line-clamp-2 leading-snug min-h-[2.25rem]">
          {title}
        </p>

        <div className="flex items-center justify-between mt-2.5 text-[11px] text-[#86868b] tabular-nums">
          <div className="flex items-center gap-3">
            <span className="flex items-center gap-1">
              <Eye size={12} />
              {views.toLocaleString()}
            </span>
            <span className={`flex items-center gap-1 ${item.user_liked || item.liked ? 'text-rose-500 font-medium' : ''}`}>
              <Heart size={12} className={item.user_liked || item.liked ? 'fill-rose-500 text-rose-500' : ''} />
              {likes.toLocaleString()}
            </span>
          </div>
          {dateLabel && <span className="text-[10.5px] truncate max-w-[90px]">{dateLabel}</span>}
        </div>
      </div>
    </div>
  )
}
