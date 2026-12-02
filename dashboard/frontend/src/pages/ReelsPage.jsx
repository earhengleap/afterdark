import { useState, useEffect, useRef, useCallback } from 'react'
import { useNavigate } from 'react-router-dom'
import {
  ArrowLeft,
  Heart,
  Eye,
  Volume2,
  VolumeX,
  Play,
  Pause,
  ChevronUp,
  ChevronDown,
  Maximize2,
  MoreHorizontal,
  Gauge,
  Scan,
  Share2,
  X,
  RotateCcw,
  RotateCw,
  FastForward,
  MessageCircle,
  Send,
  Trash2,
} from 'lucide-react'
import { AnimatePresence, motion } from 'framer-motion'
import { api } from '@/api/client'
import { formatDate, formatDuration, getMediaWatchPath, setDocumentMeta } from '@/utils/format'
import { getVisitorIdentity, setVisitorDisplayName } from '@/utils/visitor'
import useStore from '@/store/useStore'

const SPEEDS = [0.75, 1, 1.25, 1.5, 2]

function ReelSlide({
  item,
  index,
  isActive,
  muted,
  autoScroll,
  playbackRate,
  videoFit,
  onToggleMute,
  onAutoUnmute,
  onOpenComments,
  onOpenSettings,
  onEnded,
  onOpenWatch,
  onShare,
  onStepPrev,
  onStepNext,
  hasPrev,
  hasNext,
}) {
  const videoRef = useRef(null)
  const tapTimerRef = useRef(null)
  const lastTapRef = useRef(0)
  const holdTimerRef = useRef(null)
  const holdSpeedRef = useRef(false)
  const didHoldRef = useRef(false)
  const holdStartPosRef = useRef({ x: 0, y: 0 })
  const lastVolumeRef = useRef(1)
  const viewedRef = useRef(false)
  const progressBarRef = useRef(null)

  const [playing, setPlaying] = useState(false)
  const [pausedByUser, setPausedByUser] = useState(false)
  const [ready, setReady] = useState(false)
  const [currentTime, setCurrentTime] = useState(0)
  const [duration, setDuration] = useState(item.duration || 0)
  const [scrubbing, setScrubbing] = useState(false)
  const [scrubTime, setScrubTime] = useState(0)
  const [viewsCount, setViewsCount] = useState(Number(item.views || 0))
  const [liked, setLiked] = useState(Boolean(item.user_liked ?? item.liked))
  const [likesCount, setLikesCount] = useState(Number(item.likes || 0))
  const [commentsCount, setCommentsCount] = useState(Number(item.comments_count || 0))
  const [showPlayPulse, setShowPlayPulse] = useState(false)
  const [heartBurst, setHeartBurst] = useState(false)
  const [seekBadge, setSeekBadge] = useState(null) // { side: 'left' | 'right', text: '-3s' | '+3s' }
  const [holdSpeed, setHoldSpeed] = useState(false)

  const { addToast } = useStore()
  const mediaId = item.message_id || item.id
  const title = item.ai_title || item.caption || item.file_name || 'Untitled Video'
  const dateLabel = formatDate(item.timestamp || item.ai_title_generated_at)
  const rawThumb = item.thumb_url || api.thumbUrl(item)
  const hasRealThumb = Boolean(rawThumb) && !String(rawThumb).includes('video-placeholder') && !item.thumb_unavailable

  useEffect(() => {
    setViewsCount(Number(item.views || 0))
    setLiked(Boolean(item.user_liked ?? item.liked))
    setLikesCount(Number(item.likes || 0))
    setCommentsCount(Number(item.comments_count || 0))
  }, [item.views, item.user_liked, item.liked, item.likes, item.comments_count])

  useEffect(() => {
    viewedRef.current = false
  }, [mediaId])

  useEffect(() => {
    if (!isActive || !mediaId || viewedRef.current) return
    viewedRef.current = true
    api.recordView(mediaId)
      .then((res) => {
        if (res?.views !== undefined) setViewsCount(Number(res.views))
      })
      .catch(() => {})
  }, [isActive, mediaId])

  // Auto-play active slide, pause inactive slides (ONLY depends on isActive — never restarts on mute/speed change!)
  useEffect(() => {
    const el = videoRef.current
    if (!el) return
    el.muted = muted
    el.defaultPlaybackRate = playbackRate
    el.playbackRate = playbackRate
    lastVolumeRef.current = el.volume
    if (isActive) {
      setPausedByUser(false)
      el.currentTime = 0
      const p = el.play()
      if (p && typeof p.then === 'function') {
        p.then(() => {
          el.defaultPlaybackRate = playbackRate
          el.playbackRate = playbackRate
          setPlaying(true)
        }).catch(() => {
          // Browser blocked unmuted autoplay on initial load — fall back cleanly to muted autoplay
          el.muted = true
          el.play().then(() => {
            el.defaultPlaybackRate = playbackRate
            el.playbackRate = playbackRate
            setPlaying(true)
          }).catch(() => setPlaying(false))
        })
      }
    } else {
      clearTimeout(holdTimerRef.current)
      holdTimerRef.current = null
      holdSpeedRef.current = false
      setHoldSpeed(false)
      el.pause()
      setReady(false)
      setPlaying(false)
      setPausedByUser(false)
      setCurrentTime(0)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isActive])

  useEffect(() => {
    if (videoRef.current) videoRef.current.muted = muted
  }, [muted])

  useEffect(() => {
    const el = videoRef.current
    if (!el) return
    el.defaultPlaybackRate = playbackRate
    el.playbackRate = playbackRate
  }, [playbackRate])

  useEffect(() => {
    return () => {
      clearTimeout(tapTimerRef.current)
      clearTimeout(holdTimerRef.current)
    }
  }, [])

  const triggerLike = useCallback(async (forceLike = false) => {
    if (forceLike && liked) return
    const nextLiked = forceLike ? true : !liked
    const prevLikes = likesCount
    const nextCount = Math.max(0, prevLikes + (nextLiked ? 1 : -1))
    setLiked(nextLiked)
    setLikesCount(nextCount)
    try {
      const res = await api.toggleLike(mediaId)
      if (res && typeof res.liked === 'boolean') {
        setLiked(res.liked)
        setLikesCount(res.likes ?? nextCount)
      }
    } catch {
      setLiked(!nextLiked)
      setLikesCount(prevLikes)
      addToast('Failed to update like', 'error')
    }
  }, [liked, likesCount, mediaId, addToast])

  const togglePlay = useCallback(() => {
    const el = videoRef.current
    if (!el) return
    if (el.paused) {
      setPausedByUser(false)
      el.play().then(() => setPlaying(true)).catch(() => {})
    } else {
      setPausedByUser(true)
      el.pause()
      setPlaying(false)
    }
    setShowPlayPulse(true)
    setTimeout(() => setShowPlayPulse(false), 380)
  }, [])

  const handleStagePointerDown = (e) => {
    if (e.button && e.button !== 0) return
    const rect = e.currentTarget.getBoundingClientRect()
    const relX = (e.clientX - rect.left) / rect.width
    didHoldRef.current = false
    holdStartPosRef.current = { x: e.clientX, y: e.clientY }
    clearTimeout(holdTimerRef.current)
    if (relX < 0.33 || relX > 0.67) {
      holdTimerRef.current = setTimeout(() => {
        holdTimerRef.current = null
        holdSpeedRef.current = true
        didHoldRef.current = true
        clearTimeout(tapTimerRef.current)
        lastTapRef.current = 0
        const el = videoRef.current
        if (el) {
          el.defaultPlaybackRate = 2
          el.playbackRate = 2
          if (el.paused) {
            setPausedByUser(false)
            el.play().then(() => setPlaying(true)).catch(() => {})
          }
        }
        setHoldSpeed(true)
      }, 320)
    }
  }

  const handleStagePointerMove = (e) => {
    if (!holdTimerRef.current) return
    const dx = Math.abs(e.clientX - holdStartPosRef.current.x)
    const dy = Math.abs(e.clientY - holdStartPosRef.current.y)
    if (dx > 10 || dy > 10) {
      clearTimeout(holdTimerRef.current)
      holdTimerRef.current = null
    }
  }

  const endHoldSpeed = () => {
    clearTimeout(holdTimerRef.current)
    holdTimerRef.current = null
    if (holdSpeedRef.current || holdSpeed || didHoldRef.current) {
      holdSpeedRef.current = false
      setHoldSpeed(false)
      const el = videoRef.current
      if (el) {
        el.defaultPlaybackRate = playbackRate
        el.playbackRate = playbackRate
      }
    }
  }

  // Single tap toggles play/pause; double tap Left 33% = -3s, Center 34% = Like, Right 33% = +3s; hold Left/Right = 2x speed
  const handleStageClick = (e) => {
    if (didHoldRef.current) {
      didHoldRef.current = false
      return
    }
    const rect = e.currentTarget.getBoundingClientRect()
    const relX = (e.clientX - rect.left) / rect.width
    const now = Date.now()
    if (now - lastTapRef.current < 260) {
      clearTimeout(tapTimerRef.current)
      lastTapRef.current = 0
      if (relX >= 0.33 && relX <= 0.67) {
        setSeekBadge(null)
        setHeartBurst(true)
        setTimeout(() => setHeartBurst(false), 620)
        triggerLike(true)
        return
      }
      const isLeft = relX < 0.33
      const el = videoRef.current
      if (el) {
        const delta = isLeft ? -3 : 3
        const maxDur = Number.isFinite(el.duration) && el.duration > 0 ? el.duration : duration || 0
        const nextTime = maxDur > 0
          ? Math.max(0, Math.min(maxDur, el.currentTime + delta))
          : Math.max(0, el.currentTime + delta)
        el.currentTime = nextTime
        setCurrentTime(nextTime)
      }
      setHeartBurst(false)
      setSeekBadge({ side: isLeft ? 'left' : 'right', text: isLeft ? '-3s' : '+3s' })
      setTimeout(() => setSeekBadge(null), 500)
      return
    }
    lastTapRef.current = now
    tapTimerRef.current = setTimeout(() => {
      togglePlay()
    }, 220)
  }

  const getScrubTimeFromClientX = useCallback((clientX) => {
    const bar = progressBarRef.current
    if (!bar || !duration) return 0
    const rect = bar.getBoundingClientRect()
    const pct = Math.max(0, Math.min(1, (clientX - rect.left) / rect.width))
    return pct * duration
  }, [duration])

  const handleScrubStart = (e) => {
    e.stopPropagation()
    const el = videoRef.current
    if (!el || !duration) return
    try {
      e.currentTarget.setPointerCapture(e.pointerId)
    } catch {}
    const nextTime = getScrubTimeFromClientX(e.clientX)
    setScrubbing(true)
    setScrubTime(nextTime)
    setCurrentTime(nextTime)
    el.currentTime = nextTime
  }

  const handleScrubMove = (e) => {
    if (!scrubbing) return
    e.stopPropagation()
    const el = videoRef.current
    const nextTime = getScrubTimeFromClientX(e.clientX)
    setScrubTime(nextTime)
    setCurrentTime(nextTime)
    if (el) el.currentTime = nextTime
  }

  const handleScrubEnd = (e) => {
    if (!scrubbing) return
    e.stopPropagation()
    const el = videoRef.current
    const nextTime = getScrubTimeFromClientX(e.clientX)
    if (el) el.currentTime = nextTime
    setCurrentTime(nextTime)
    setScrubbing(false)
    try {
      if (e.currentTarget.hasPointerCapture(e.pointerId)) {
        e.currentTarget.releasePointerCapture(e.pointerId)
      }
    } catch {}
  }

  const displayTime = scrubbing ? scrubTime : currentTime
  const progressPct = duration > 0 ? Math.min(100, (displayTime / duration) * 100) : 0

  return (
    <section
      data-reel-index={index}
      className="relative w-full h-[100dvh] snap-start snap-always flex items-center justify-center bg-black overflow-hidden select-none"
      onClick={handleStageClick}
      onPointerDown={handleStagePointerDown}
      onPointerMove={handleStagePointerMove}
      onPointerUp={endHoldSpeed}
      onPointerCancel={endHoldSpeed}
      onPointerLeave={endHoldSpeed}
      onContextMenu={(e) => e.preventDefault()}
    >
      {/* Full-viewport Stage preserving every video's exact original aspect ratio */}
      <div className="relative w-full h-full bg-black overflow-hidden">
        {/* Subtle blurred loading backdrop while video has not started playing */}
        {hasRealThumb ? (
          <img
            src={rawThumb}
            alt={title}
            draggable={false}
            className={`absolute inset-0 w-full h-full ${
              videoFit === 'cover' ? 'object-cover' : 'object-contain'
            } blur-md scale-[1.03] transition-opacity duration-200 pointer-events-none z-10 ${
              ready ? 'opacity-0' : 'opacity-100'
            }`}
          />
        ) : (
          !ready && (
            <div className="absolute inset-0 bg-zinc-950/80 backdrop-blur-md pointer-events-none z-10" />
          )
        )}

        {/* Video Element (dedicated single active stream at original aspect ratio) */}
        <video
          ref={videoRef}
          src={isActive ? api.fileUrl(item) : undefined}
          playsInline
          muted={muted}
          loop={!autoScroll}
          preload={isActive ? 'auto' : 'none'}
          disablePictureInPicture
          controlsList="nodownload noremoteplayback"
          onLoadedMetadata={() => {
            const el = videoRef.current
            if (!el) return
            el.defaultPlaybackRate = playbackRate
            el.playbackRate = playbackRate
            if (el.duration) setDuration(el.duration)
          }}
          onLoadedData={() => {
            const el = videoRef.current
            if (el) {
              el.defaultPlaybackRate = playbackRate
              el.playbackRate = playbackRate
            }
            setReady(true)
          }}
          onPlaying={() => {
            const el = videoRef.current
            if (el) {
              const rate = holdSpeedRef.current ? 2 : playbackRate
              el.defaultPlaybackRate = rate
              el.playbackRate = rate
            }
            setReady(true)
            setPlaying(true)
          }}
          onPause={() => setPlaying(false)}
          onTimeUpdate={() => {
            const el = videoRef.current
            if (!el) return
            if (!scrubbing) setCurrentTime(el.currentTime)
            if (el.duration && el.duration !== duration) setDuration(el.duration)
          }}
          onEnded={() => {
            if (autoScroll && isActive) onEnded?.(index)
          }}
          onVolumeChange={() => {
            const el = videoRef.current
            if (!el || !isActive) return
            const volChanged = Math.abs(el.volume - lastVolumeRef.current) > 0.001
            lastVolumeRef.current = el.volume
            if (muted && (volChanged || !el.muted)) {
              el.muted = false
              onAutoUnmute?.()
            }
          }}
          onContextMenu={(e) => e.preventDefault()}
          className={`w-full h-full bg-black ${
            videoFit === 'cover' ? 'object-cover' : 'object-contain'
          }`}
        />

        {/* Center Play / Pause feedback (only shown when user manually pauses, never while initial video loads) */}
        {(pausedByUser || showPlayPulse) && !seekBadge && !heartBurst && (
          <div className="absolute inset-0 flex items-center justify-center pointer-events-none z-20">
            <div className="w-14 h-14 rounded-full bg-black/55 backdrop-blur-md border border-white/15 text-white flex items-center justify-center shadow-2xl">
              {playing ? <Pause size={22} className="fill-current" /> : <Play size={22} className="fill-current ml-0.5" />}
            </div>
          </div>
        )}

        {/* Double-tap Center Like Heart Burst */}
        <AnimatePresence>
          {heartBurst && (
            <motion.div
              initial={{ scale: 0.5, opacity: 0 }}
              animate={{ scale: 1.2, opacity: 1 }}
              exit={{ scale: 1.45, opacity: 0 }}
              transition={{ duration: 0.45, ease: 'easeOut' }}
              className="absolute inset-0 flex items-center justify-center pointer-events-none z-30"
            >
              <Heart size={76} className="text-rose-500 fill-rose-500 drop-shadow-[0_8px_24px_rgba(244,63,94,0.6)]" />
            </motion.div>
          )}
        </AnimatePresence>

        {/* Hold Left/Right 2x Fast-Forward Indicator (TikTok style, centered) */}
        <AnimatePresence>
          {holdSpeed && (
            <div className="absolute top-[calc(env(safe-area-inset-top,0px)+16px)] inset-x-0 flex justify-center z-30 pointer-events-none">
              <motion.div
                initial={{ opacity: 0, y: -6, scale: 0.92 }}
                animate={{ opacity: 1, y: 0, scale: 1 }}
                exit={{ opacity: 0, y: -4, scale: 0.94 }}
                transition={{ duration: 0.14 }}
                className="inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-full bg-black/75 backdrop-blur-md border border-white/20 text-white text-xs font-semibold tracking-tight shadow-xl"
              >
                <span>2x</span>
                <FastForward size={13} className="fill-current" />
              </motion.div>
            </div>
          )}
        </AnimatePresence>

        {/* Double-tap Left (-3s) / Right (+3s) Seek Indicator with Rewind/Forward Icon */}
        <AnimatePresence>
          {seekBadge && (
            <motion.div
              initial={{ opacity: 0, scale: 0.85 }}
              animate={{ opacity: 1, scale: 1 }}
              exit={{ opacity: 0, scale: 0.9 }}
              transition={{ duration: 0.18 }}
              className={`absolute top-1/2 -translate-y-1/2 z-30 pointer-events-none inline-flex items-center gap-1.5 px-4 py-2 rounded-full bg-black/70 backdrop-blur-md border border-white/20 text-white text-xs font-semibold tracking-tight shadow-xl ${
                seekBadge.side === 'left' ? 'left-[16%]' : 'right-[16%]'
              }`}
            >
              {seekBadge.side === 'left' ? (
                <>
                  <RotateCcw size={14} />
                  <span>3s</span>
                </>
              ) : (
                <>
                  <span>3s</span>
                  <RotateCw size={14} />
                </>
              )}
            </motion.div>
          )}
        </AnimatePresence>

        {/* Top & Bottom subtle legibility gradients */}
        <div className="absolute inset-x-0 top-0 h-24 bg-gradient-to-b from-black/60 to-transparent pointer-events-none z-10" />
        <div className="absolute inset-x-0 bottom-0 h-48 bg-gradient-to-t from-black/90 via-black/40 to-transparent pointer-events-none z-10" />

        {/* Bottom-left Metadata (safe-area aware for mobile) */}
        <div
          onClick={(e) => e.stopPropagation()}
          className="absolute left-3.5 right-20 bottom-[calc(env(safe-area-inset-bottom,0px)+22px)] z-20 pointer-events-auto"
        >
          <p className="text-[13.5px] sm:text-[15px] font-semibold text-white leading-snug line-clamp-2 drop-shadow">
            {title}
          </p>
          <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-white/75 tabular-nums">
            <span className="inline-flex items-center gap-1">
              <Eye size={12} />
              {viewsCount.toLocaleString()}
            </span>
            {dateLabel && <span>{dateLabel}</span>}
            {duration > 0 && (
              <span>
                {formatDuration(currentTime) || '0:00'} / {formatDuration(duration)}
              </span>
            )}
          </div>
        </div>

        {/* Right-side Douyin/TikTok Action Rail */}
        <div
          onClick={(e) => e.stopPropagation()}
          className="absolute right-2.5 sm:right-3.5 bottom-[calc(env(safe-area-inset-bottom,0px)+26px)] z-20 flex flex-col items-center gap-3.5"
        >
          <button
            type="button"
            onClick={(e) => {
              e.stopPropagation()
              triggerLike(false)
            }}
            aria-label={liked ? 'Unlike' : 'Like'}
            className="flex flex-col items-center gap-1 cursor-pointer"
          >
            <span
              className={`w-10 h-10 sm:w-11 sm:h-11 rounded-full backdrop-blur-md border flex items-center justify-center transition-transform active:scale-90 ${
                liked
                  ? 'bg-rose-500 border-rose-400 text-white'
                  : 'bg-black/50 border-white/15 text-white hover:bg-white/20'
              }`}
            >
              <Heart size={19} className={liked ? 'fill-current' : ''} />
            </span>
            <span className="text-[10.5px] font-medium text-white/90 tabular-nums">
              {likesCount.toLocaleString()}
            </span>
          </button>

          <button
            type="button"
            onClick={(e) => {
              e.stopPropagation()
              onOpenComments(item)
            }}
            aria-label="Comments"
            className="flex flex-col items-center gap-1 cursor-pointer"
          >
            <span className="w-10 h-10 sm:w-11 sm:h-11 rounded-full bg-black/50 backdrop-blur-md border border-white/15 text-white hover:bg-white/20 flex items-center justify-center transition-transform active:scale-90">
              <MessageCircle size={18} />
            </span>
            <span className="text-[10.5px] font-medium text-white/90 tabular-nums">
              {commentsCount.toLocaleString()}
            </span>
          </button>

          <button
            type="button"
            onClick={(e) => {
              e.stopPropagation()
              onOpenSettings()
            }}
            aria-label="Reel settings"
            className="flex flex-col items-center gap-1 cursor-pointer"
          >
            <span className="w-10 h-10 sm:w-11 sm:h-11 rounded-full bg-black/50 backdrop-blur-md border border-white/15 text-white hover:bg-white/20 flex items-center justify-center transition-transform active:scale-90">
              <MoreHorizontal size={19} />
            </span>
            <span className="text-[10px] text-white/80">More</span>
          </button>
        </div>

        {/* Smooth Hold & Drag Scrubbable Progress Bar (Douyin/TikTok style) */}
        <div
          ref={progressBarRef}
          onClick={(e) => e.stopPropagation()}
          onPointerDown={handleScrubStart}
          onPointerMove={handleScrubMove}
          onPointerUp={handleScrubEnd}
          onPointerCancel={handleScrubEnd}
          className="absolute inset-x-0 bottom-[env(safe-area-inset-bottom,0px)] h-7 flex items-end z-30 cursor-pointer touch-none group/bar select-none"
        >
          {scrubbing && duration > 0 && (
            <div
              className="absolute bottom-7 -translate-x-1/2 px-2.5 py-1 rounded-full bg-black/80 backdrop-blur-md border border-white/15 text-[11px] font-semibold text-white tabular-nums shadow-xl pointer-events-none whitespace-nowrap"
              style={{ left: `${Math.max(12, Math.min(88, progressPct))}%` }}
            >
              {formatDuration(scrubTime) || '0:00'} / {formatDuration(duration)}
            </div>
          )}
          <div
            className={`relative w-full bg-white/25 transition-all ${
              scrubbing ? 'h-1.5' : 'h-[2.5px] group-hover/bar:h-1'
            }`}
          >
            <div
              className={`relative h-full bg-white ${
                scrubbing ? 'transition-none' : 'transition-[width] duration-100 ease-linear'
              }`}
              style={{ width: `${progressPct}%` }}
            >
              <span
                className={`absolute right-0 top-1/2 -translate-y-1/2 translate-x-1/2 rounded-full bg-white shadow-md transition-transform ${
                  scrubbing ? 'w-3.5 h-3.5 scale-100' : 'w-2.5 h-2.5 scale-0 group-hover/bar:scale-100'
                }`}
              />
            </div>
          </div>
        </div>
      </div>

      {/* Desktop Prev / Next step buttons */}
      <div
        onClick={(e) => e.stopPropagation()}
        className="hidden md:flex flex-col items-center gap-2 fixed right-5 top-1/2 -translate-y-1/2 z-20"
      >
        <button
          type="button"
          disabled={!hasPrev}
          onClick={onStepPrev}
          aria-label="Previous video"
          className="w-10 h-10 rounded-full bg-white/10 hover:bg-white/20 border border-white/15 text-white disabled:opacity-25 flex items-center justify-center transition-colors cursor-pointer"
        >
          <ChevronUp size={20} />
        </button>
        <button
          type="button"
          disabled={!hasNext}
          onClick={onStepNext}
          aria-label="Next video"
          className="w-10 h-10 rounded-full bg-white/10 hover:bg-white/20 border border-white/15 text-white disabled:opacity-25 flex items-center justify-center transition-colors cursor-pointer"
        >
          <ChevronDown size={20} />
        </button>
      </div>
    </section>
  )
}

export default function ReelsPage() {
  const navigate = useNavigate()
  const { addToast } = useStore()
  const containerRef = useRef(null)

  const [videos, setVideos] = useState([])
  const [loading, setLoading] = useState(true)
  const [hasMore, setHasMore] = useState(true)
  const [activeIndex, setActiveIndex] = useState(0)
  const [muted, setMuted] = useState(true)
  const userExplicitlyMutedRef = useRef(false)
  const [autoScroll, setAutoScroll] = useState(true)
  const [playbackRate, setPlaybackRate] = useState(1)
  const [videoFit, setVideoFit] = useState('contain')
  const [settingsOpen, setSettingsOpen] = useState(false)
  const [commentItem, setCommentItem] = useState(null)
  const [comments, setComments] = useState([])
  const [commentsLoading, setCommentsLoading] = useState(false)
  const [commentText, setCommentText] = useState('')
  const [authorName, setAuthorName] = useState(() => getVisitorIdentity().authorName || '')
  const [submittingComment, setSubmittingComment] = useState(false)
  const fetchingMoreRef = useRef(false)
  const randomSeedRef = useRef(`${Date.now()}-${Math.random().toString(36).slice(2, 8)}`)
  const identity = getVisitorIdentity()

  useEffect(() => {
    setDocumentMeta({
      title: 'Reels — AfterDark',
      description: 'Vertical full-screen video feed with auto-scroll on AfterDark.',
    })
  }, [])

  const loadVideos = useCallback(async (offset = 0, append = false) => {
    if (append && fetchingMoreRef.current) return
    if (append) fetchingMoreRef.current = true
    try {
      const data = await api.getMedia({
        limit: 20,
        offset,
        filter: 'video',
        sort: 'random',
        seed: randomSeedRef.current,
      })
      const list = Array.isArray(data) ? data : (data?.items || [])
      const total = data?.total ?? data?.total_count ?? list.length
      setVideos((prev) => {
        if (!append) return list
        const seen = new Set(prev.map((x) => x.message_id))
        return [...prev, ...list.filter((x) => !seen.has(x.message_id))]
      })
      setHasMore(offset + list.length < total && list.length > 0)
    } catch {
      if (!append) setVideos([])
      setHasMore(false)
    } finally {
      setLoading(false)
      fetchingMoreRef.current = false
    }
  }, [])

  useEffect(() => {
    loadVideos(0, false)
  }, [loadVideos])

  // Track active slide via IntersectionObserver
  useEffect(() => {
    const root = containerRef.current
    if (!root || videos.length === 0) return

    const observer = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          if (entry.isIntersecting && entry.intersectionRatio >= 0.6) {
            const idx = Number(entry.target.getAttribute('data-reel-index'))
            if (!Number.isNaN(idx)) setActiveIndex(idx)
          }
        }
      },
      { root, threshold: 0.6 }
    )

    const slides = root.querySelectorAll('[data-reel-index]')
    slides.forEach((s) => observer.observe(s))
    return () => observer.disconnect()
  }, [videos.length])

  // Prefetch next batch when user nears the end
  useEffect(() => {
    if (hasMore && videos.length > 0 && activeIndex >= videos.length - 4) {
      loadVideos(videos.length, true)
    }
  }, [activeIndex, videos.length, hasMore, loadVideos])

  const scrollToIndex = useCallback((targetIdx) => {
    const root = containerRef.current
    if (!root) return
    const slide = root.querySelector(`[data-reel-index="${targetIdx}"]`)
    if (slide) {
      slide.scrollIntoView({ behavior: 'smooth', block: 'start' })
    }
  }, [])

  const handleVideoEnded = useCallback((idx) => {
    if (!autoScroll) return
    const nextIdx = idx + 1
    if (nextIdx < videos.length) {
      scrollToIndex(nextIdx)
    }
  }, [autoScroll, videos.length, scrollToIndex])

  const handleShare = useCallback(async (item) => {
    const url = `${window.location.origin}${getMediaWatchPath(item)}`
    try {
      if (navigator.share) {
        await navigator.share({ title: item.ai_title || 'AfterDark', url })
        return
      }
      await navigator.clipboard.writeText(url)
      addToast('Link copied', 'success')
    } catch {}
  }, [addToast])

  const openComments = useCallback(async (item) => {
    setCommentItem(item)
    setComments([])
    setCommentsLoading(true)
    try {
      const list = await api.getComments(item.message_id || item.id)
      setComments(Array.isArray(list) ? list : [])
    } catch {
      setComments([])
    } finally {
      setCommentsLoading(false)
    }
  }, [])

  const handleAddComment = useCallback(async (e) => {
    e.preventDefault()
    if (!commentItem || !commentText.trim() || submittingComment) return
    const targetId = commentItem.message_id || commentItem.id
    setSubmittingComment(true)
    try {
      if (authorName.trim()) setVisitorDisplayName(authorName.trim())
      const res = await api.addComment(targetId, commentText.trim(), authorName.trim())
      const created = res?.comment || res
      if (created) {
        setComments((prev) => [created, ...prev])
        setVideos((prev) =>
          prev.map((v) =>
            (v.message_id || v.id) === targetId
              ? { ...v, comments_count: Number(v.comments_count || 0) + 1 }
              : v
          )
        )
        setCommentText('')
      }
    } catch {
      addToast('Failed to post comment', 'error')
    } finally {
      setSubmittingComment(false)
    }
  }, [commentItem, commentText, authorName, submittingComment, addToast])

  const handleDeleteComment = useCallback(async (commentId) => {
    if (!commentItem) return
    const targetId = commentItem.message_id || commentItem.id
    try {
      await api.deleteComment(targetId, commentId)
      setComments((prev) => prev.filter((c) => c.id !== commentId))
      setVideos((prev) =>
        prev.map((v) =>
          (v.message_id || v.id) === targetId
            ? { ...v, comments_count: Math.max(0, Number(v.comments_count || 1) - 1) }
            : v
        )
      )
    } catch {
      addToast('Failed to delete comment', 'error')
    }
  }, [commentItem, addToast])

  // Keyboard & hardware volume key detection + auto-unmute on first user gesture (unless user explicitly muted)
  useEffect(() => {
    const onKeyDown = (e) => {
      if (e.key === 'AudioVolumeUp' || e.key === 'AudioVolumeDown' || e.key === 'VolumeUp' || e.key === 'VolumeDown') {
        userExplicitlyMutedRef.current = false
        setMuted(false)
        return
      }
      if (e.key === 'Escape') {
        if (commentItem) { setCommentItem(null); return }
        if (settingsOpen) { setSettingsOpen(false); return }
      }
      const tag = (e.target?.tagName || '').toLowerCase()
      if (tag === 'input' || tag === 'textarea') return
      if (e.key === 'ArrowDown' || e.key === 'j') {
        e.preventDefault()
        if (activeIndex + 1 < videos.length) scrollToIndex(activeIndex + 1)
      } else if (e.key === 'ArrowUp' || e.key === 'k') {
        e.preventDefault()
        if (activeIndex - 1 >= 0) scrollToIndex(activeIndex - 1)
      } else if (e.key.toLowerCase() === 'm') {
        setMuted((m) => {
          const next = !m
          userExplicitlyMutedRef.current = next
          return next
        })
      }
    }
    const onFirstGesture = () => {
      if (!userExplicitlyMutedRef.current) {
        setMuted(false)
      }
    }
    window.addEventListener('keydown', onKeyDown)
    window.addEventListener('pointerdown', onFirstGesture, { once: true, passive: true })
    return () => {
      window.removeEventListener('keydown', onKeyDown)
      window.removeEventListener('pointerdown', onFirstGesture)
    }
  }, [activeIndex, videos.length, scrollToIndex, settingsOpen])

  const activeItem = videos[activeIndex]

  return (
    <div className="relative h-[100dvh] w-full bg-black text-white overflow-hidden">

      {/* Top-Left Brand Label */}
      <div className="fixed top-[calc(env(safe-area-inset-top,0px)+14px)] left-4 z-30 h-9 flex items-center pointer-events-none select-none">
        <span className="text-[15px] sm:text-base font-bold tracking-tight text-white/95 drop-shadow-[0_2px_8px_rgba(0,0,0,0.7)]">
          AfterDark
        </span>
      </div>

      {/* Top-Right Auto Scroll Toggle (clean Lucide-style up-arrow with masked slash when off) */}
      <button
        type="button"
        onClick={() => {
          setAutoScroll((prev) => {
            const next = !prev
            addToast(next ? 'Auto Scroll: On' : 'Auto Scroll: Off', 'info')
            return next
          })
        }}
        aria-label="Toggle Auto Scroll"
        aria-pressed={autoScroll}
        title={autoScroll ? 'Auto Scroll: On' : 'Auto Scroll: Off'}
        className={`fixed top-[calc(env(safe-area-inset-top,0px)+14px)] right-3.5 z-30 w-9 h-9 flex items-center justify-center transition-all cursor-pointer active:scale-90 drop-shadow-[0_2px_8px_rgba(0,0,0,0.85)] ${
          autoScroll ? 'text-white' : 'text-white/75 hover:text-white'
        }`}
      >
        <svg
          viewBox="0 0 24 24"
          className="w-[22px] h-[22px]"
          fill="none"
          stroke="currentColor"
          strokeWidth="2"
          strokeLinecap="round"
          strokeLinejoin="round"
        >
          {!autoScroll && (
            <defs>
              <mask id="auto-scroll-off-mask">
                <rect width="24" height="24" fill="white" />
                <line x1="3" y1="3" x2="21" y2="21" stroke="black" strokeWidth="4.5" strokeLinecap="round" />
              </mask>
            </defs>
          )}
          <g mask={!autoScroll ? 'url(#auto-scroll-off-mask)' : undefined}>
            <path d="m17 11-5-5-5 5" />
            <path d="m17 18-5-5-5 5" />
          </g>
          {!autoScroll && <line x1="3" y1="3" x2="21" y2="21" />}
        </svg>
      </button>

      {/* Vertical Snap-Scroll Feed */}
      {loading && videos.length === 0 ? (
        <div className="h-full flex items-center justify-center">
          <div className="w-8 h-8 rounded-full border-2 border-white/25 border-t-white animate-spin" />
        </div>
      ) : videos.length === 0 ? (
        <div className="h-full flex flex-col items-center justify-center gap-3 px-4 text-center">
          <p className="text-sm text-white/80">No videos available for Reels mode.</p>
          <button
            type="button"
            onClick={() => navigate('/')}
            className="px-5 py-2 rounded-full bg-white text-black text-xs font-semibold cursor-pointer"
          >
            Back to Discover
          </button>
        </div>
      ) : (
        <div
          ref={containerRef}
          className="h-[100dvh] w-full overflow-y-scroll snap-y snap-mandatory overscroll-y-contain touch-pan-y no-scrollbar scroll-smooth"
        >
          {videos.map((item, idx) => (
            <ReelSlide
              key={item.message_id || item.id}
              item={item}
              index={idx}
              isActive={idx === activeIndex}
              muted={muted}
              autoScroll={autoScroll}
              playbackRate={playbackRate}
              videoFit={videoFit}
              onToggleMute={() => {
                setMuted((m) => {
                  const next = !m
                  userExplicitlyMutedRef.current = next
                  return next
                })
              }}
              onAutoUnmute={() => {
                userExplicitlyMutedRef.current = false
                setMuted(false)
              }}
              onOpenComments={openComments}
              onOpenSettings={() => setSettingsOpen(true)}
              onEnded={handleVideoEnded}
              onOpenWatch={(v) => navigate(getMediaWatchPath(v))}
              onShare={handleShare}
              onStepPrev={() => idx > 0 && scrollToIndex(idx - 1)}
              onStepNext={() => idx + 1 < videos.length && scrollToIndex(idx + 1)}
              hasPrev={idx > 0}
              hasNext={idx + 1 < videos.length}
            />
          ))}
        </div>
      )}

      {/* Comment Bottom Sheet / Drawer */}
      <AnimatePresence>
        {commentItem && (
          <motion.div
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            transition={{ duration: 0.16 }}
            onClick={() => setCommentItem(null)}
            className="fixed inset-0 z-50 bg-black/60 backdrop-blur-sm flex items-end sm:items-center justify-center p-0 sm:p-4"
          >
            <motion.div
              initial={{ y: 40, opacity: 0 }}
              animate={{ y: 0, opacity: 1 }}
              exit={{ y: 30, opacity: 0 }}
              transition={{ duration: 0.18, ease: 'easeOut' }}
              onClick={(e) => e.stopPropagation()}
              className="w-full sm:max-w-md h-[72dvh] sm:h-[540px] flex flex-col rounded-t-3xl sm:rounded-3xl bg-[#141416] border-t sm:border border-white/12 text-white shadow-2xl overflow-hidden"
            >
              <div className="px-5 py-4 border-b border-white/10 flex items-center justify-between shrink-0">
                <span className="text-sm font-semibold">
                  Comments ({comments.length})
                </span>
                <button
                  type="button"
                  onClick={() => setCommentItem(null)}
                  aria-label="Close comments"
                  className="w-7 h-7 rounded-full bg-white/10 hover:bg-white/20 flex items-center justify-center cursor-pointer"
                >
                  <X size={14} />
                </button>
              </div>

              <div className="flex-1 overflow-y-auto px-5 py-3 space-y-3">
                {commentsLoading ? (
                  <div className="h-full flex items-center justify-center">
                    <div className="w-6 h-6 rounded-full border-2 border-white/25 border-t-white animate-spin" />
                  </div>
                ) : comments.length === 0 ? (
                  <div className="h-full flex items-center justify-center text-xs text-white/50">
                    No comments yet. Be the first to comment!
                  </div>
                ) : (
                  comments.map((c) => (
                    <div
                      key={c.id}
                      className="p-3 rounded-2xl bg-white/[0.05] border border-white/[0.07] flex items-start justify-between gap-3"
                    >
                      <div className="min-w-0">
                        <div className="flex items-center gap-2 text-[11px]">
                          <span className="font-semibold text-white">
                            {c.author_name || 'Anonymous'}
                          </span>
                          <span className="text-white/45">
                            {c.created_at ? formatDate(new Date(c.created_at).getTime() / 1000) : 'Just now'}
                          </span>
                        </div>
                        <p className="text-xs text-white/85 mt-1 break-words leading-relaxed">
                          {c.content}
                        </p>
                      </div>
                      {c.visitor_id === identity.visitorId && (
                        <button
                          type="button"
                          onClick={() => handleDeleteComment(c.id)}
                          aria-label="Delete comment"
                          className="shrink-0 p-1.5 rounded-full text-white/40 hover:text-rose-400 hover:bg-white/10 transition-colors cursor-pointer"
                        >
                          <Trash2 size={13} />
                        </button>
                      )}
                    </div>
                  ))
                )}
              </div>

              <form
                onSubmit={handleAddComment}
                className="p-3.5 pb-[calc(env(safe-area-inset-bottom,0px)+14px)] border-t border-white/10 bg-[#111113] space-y-2 shrink-0"
              >
                {!identity.isTelegram && (
                  <input
                    type="text"
                    value={authorName}
                    onChange={(e) => setAuthorName(e.target.value)}
                    placeholder="Your name"
                    maxLength={40}
                    className="w-full h-9 px-3.5 rounded-full bg-white/[0.06] border border-white/10 text-xs text-white placeholder-white/45 focus:outline-none focus:border-white/30"
                  />
                )}
                <div className="flex items-center gap-2">
                  <input
                    type="text"
                    value={commentText}
                    onChange={(e) => setCommentText(e.target.value)}
                    placeholder="Add a comment..."
                    maxLength={500}
                    className="flex-1 h-10 px-4 rounded-full bg-white/[0.06] border border-white/10 text-xs sm:text-sm text-white placeholder-white/45 focus:outline-none focus:border-white/30"
                  />
                  <button
                    type="submit"
                    disabled={!commentText.trim() || submittingComment}
                    aria-label="Send comment"
                    className="w-10 h-10 rounded-full bg-white text-black flex items-center justify-center hover:opacity-90 disabled:opacity-40 cursor-pointer shrink-0"
                  >
                    <Send size={15} />
                  </button>
                </div>
              </form>
            </motion.div>
          </motion.div>
        )}
      </AnimatePresence>

      {/* 3-Dot Action / Settings Sheet (Douyin/TikTok Bottom Sheet on Mobile, Modal Card on Desktop) */}
      <AnimatePresence>
        {settingsOpen && (
          <motion.div
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            transition={{ duration: 0.16 }}
            onClick={() => setSettingsOpen(false)}
            className="fixed inset-0 z-50 bg-black/60 backdrop-blur-sm flex items-end sm:items-center justify-center p-0 sm:p-4"
          >
            <motion.div
              initial={{ y: 40, opacity: 0 }}
              animate={{ y: 0, opacity: 1 }}
              exit={{ y: 30, opacity: 0 }}
              transition={{ duration: 0.18, ease: 'easeOut' }}
              onClick={(e) => e.stopPropagation()}
              className="w-full sm:max-w-sm rounded-t-3xl sm:rounded-3xl bg-[#16161a]/95 backdrop-blur-2xl border-t sm:border border-white/12 p-5 pb-[calc(env(safe-area-inset-bottom,0px)+22px)] space-y-3.5 text-white shadow-2xl"
            >
              {/* Mobile sheet handle */}
              <div className="w-9 h-1 rounded-full bg-white/20 mx-auto -mt-1.5 mb-1 sm:hidden" />

              <div className="flex items-center justify-between">
                <div>
                  <h3 className="text-sm font-semibold tracking-tight">Playback &amp; More</h3>
                  {activeItem && (
                    <p className="text-[11px] text-white/50 truncate max-w-[240px]">
                      {activeItem.ai_title || activeItem.caption || activeItem.file_name || 'Current Reel'}
                    </p>
                  )}
                </div>
                <button
                  type="button"
                  onClick={() => setSettingsOpen(false)}
                  aria-label="Close settings"
                  className="w-8 h-8 rounded-full bg-white/10 hover:bg-white/20 flex items-center justify-center transition-colors cursor-pointer"
                >
                  <X size={15} />
                </button>
              </div>

              {/* Video Fit (Fit vs Fill Screen) */}
              <div className="flex items-center justify-between gap-3 p-3.5 rounded-2xl bg-white/[0.06] border border-white/[0.08]">
                <div className="flex items-center gap-3 min-w-0">
                  <div className="w-8 h-8 rounded-xl bg-white/10 flex items-center justify-center shrink-0">
                    <Scan size={16} className="text-white/90" />
                  </div>
                  <div className="min-w-0">
                    <p className="text-xs font-semibold">Display Fit</p>
                    <p className="text-[11px] text-white/50 truncate">Original ratio or full screen</p>
                  </div>
                </div>
                <div className="inline-flex p-1 rounded-full bg-black/50 border border-white/10 shrink-0">
                  {['contain', 'cover'].map((mode) => (
                    <button
                      key={mode}
                      type="button"
                      onClick={() => setVideoFit(mode)}
                      className={`px-3 py-1 rounded-full text-[11px] font-semibold transition-all cursor-pointer ${
                        videoFit === mode ? 'bg-white text-black shadow-sm' : 'text-white/65 hover:text-white'
                      }`}
                    >
                      {mode === 'contain' ? 'Fit' : 'Fill'}
                    </button>
                  ))}
                </div>
              </div>

              {/* Playback Speed */}
              <div className="p-3.5 rounded-2xl bg-white/[0.06] border border-white/[0.08] space-y-2.5">
                <div className="flex items-center justify-between text-xs font-semibold">
                  <div className="flex items-center gap-2.5">
                    <div className="w-8 h-8 rounded-xl bg-white/10 flex items-center justify-center">
                      <Gauge size={16} className="text-white/90" />
                    </div>
                    <span>Playback Speed</span>
                  </div>
                  <span className="px-2 py-0.5 rounded-full bg-white/12 text-[11px] font-semibold text-white/90 tabular-nums">
                    {playbackRate}x
                  </span>
                </div>
                <div className="grid grid-cols-5 gap-1.5">
                  {SPEEDS.map((rate) => (
                    <button
                      key={rate}
                      type="button"
                      onClick={() => setPlaybackRate(rate)}
                      className={`py-2 rounded-xl text-xs font-semibold transition-all cursor-pointer tabular-nums ${
                        playbackRate === rate
                          ? 'bg-white text-black shadow-sm'
                          : 'bg-black/45 text-white/75 hover:bg-white/12 hover:text-white'
                      }`}
                    >
                      {rate}x
                    </button>
                  ))}
                </div>
              </div>

              {/* TikTok-style Quick Action Tiles */}
              <div className="grid grid-cols-4 gap-2 pt-1">
                <button
                  type="button"
                  onClick={() => {
                    setSettingsOpen(false)
                    navigate('/')
                  }}
                  className="flex flex-col items-center gap-1.5 py-2 rounded-2xl hover:bg-white/[0.06] transition-colors cursor-pointer"
                >
                  <span className="w-11 h-11 rounded-full bg-white/[0.08] border border-white/10 flex items-center justify-center text-white">
                    <ArrowLeft size={17} />
                  </span>
                  <span className="text-[11px] font-medium text-white/80">Gallery</span>
                </button>

                <button
                  type="button"
                  onClick={() => {
                    setMuted((m) => {
                      const next = !m
                      userExplicitlyMutedRef.current = next
                      return next
                    })
                  }}
                  className="flex flex-col items-center gap-1.5 py-2 rounded-2xl hover:bg-white/[0.06] transition-colors cursor-pointer"
                >
                  <span className="w-11 h-11 rounded-full bg-white/[0.08] border border-white/10 flex items-center justify-center text-white">
                    {muted ? <VolumeX size={17} /> : <Volume2 size={17} />}
                  </span>
                  <span className="text-[11px] font-medium text-white/80">{muted ? 'Unmute' : 'Mute'}</span>
                </button>

                <button
                  type="button"
                  disabled={!activeItem}
                  onClick={() => {
                    if (!activeItem) return
                    setSettingsOpen(false)
                    handleShare(activeItem)
                  }}
                  className="flex flex-col items-center gap-1.5 py-2 rounded-2xl hover:bg-white/[0.06] disabled:opacity-40 transition-colors cursor-pointer"
                >
                  <span className="w-11 h-11 rounded-full bg-white/[0.08] border border-white/10 flex items-center justify-center text-white">
                    <Share2 size={17} />
                  </span>
                  <span className="text-[11px] font-medium text-white/80">Share</span>
                </button>

                <button
                  type="button"
                  disabled={!activeItem}
                  onClick={() => {
                    if (!activeItem) return
                    setSettingsOpen(false)
                    navigate(getMediaWatchPath(activeItem))
                  }}
                  className="flex flex-col items-center gap-1.5 py-2 rounded-2xl hover:bg-white/[0.06] disabled:opacity-40 transition-colors cursor-pointer"
                >
                  <span className="w-11 h-11 rounded-full bg-white text-black flex items-center justify-center shadow-sm">
                    <Maximize2 size={17} />
                  </span>
                  <span className="text-[11px] font-semibold text-white">Full Player</span>
                </button>
              </div>
            </motion.div>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  )
}
