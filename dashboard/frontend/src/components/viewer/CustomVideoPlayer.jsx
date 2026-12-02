import { useState, useRef, useEffect, useCallback, useMemo } from 'react'
import {
  Play, Pause, Volume2, VolumeX, Maximize, Minimize,
  Settings, Check, RotateCcw, RotateCw, Monitor
} from 'lucide-react'
import { motion, AnimatePresence } from 'framer-motion'
import { formatDuration } from '@/utils/format'

const SPEEDS = [0.5, 0.75, 1, 1.25, 1.5, 2]

export default function CustomVideoPlayer({
  src,
  poster,
  sourceWidth = 0,
  sourceHeight = 0,
  theaterMode = false,
  onToggleTheater,
  onEnded,
}) {
  const containerRef = useRef(null)
  const videoRef = useRef(null)
  const hideTimerRef = useRef(null)
  const lastTapRef = useRef({ time: 0, side: null })

  const [playing, setPlaying] = useState(true)
  const [buffering, setBuffering] = useState(true)
  const [currentTime, setCurrentTime] = useState(0)
  const [duration, setDuration] = useState(0)
  const [bufferedPct, setBufferedPct] = useState(0)
  const [volume, setVolume] = useState(1)
  const [muted, setMuted] = useState(false)
  const [isFullscreen, setIsFullscreen] = useState(false)
  const [controlsVisible, setControlsVisible] = useState(true)
  const [settingsOpen, setSettingsOpen] = useState(false)
  const [settingsTab, setSettingsTab] = useState('quality') // 'quality' | 'speed'
  const [playbackRate, setPlaybackRate] = useState(1)
  const [seekFeedback, setSeekFeedback] = useState(null) // 'back' | 'forward'
  const [hoverTime, setHoverTime] = useState(null)
  const [hoverX, setHoverX] = useState(0)

  const nativeLabel = useMemo(() => {
    const maxDim = Math.max(sourceWidth || 0, sourceHeight || 0)
    if (maxDim >= 2160) return '4K'
    if (maxDim >= 1080) return '1080p'
    if (maxDim >= 720) return '720p'
    return 'HD'
  }, [sourceWidth, sourceHeight])

  const qualityOptions = useMemo(() => {
    const maxDim = Math.max(sourceWidth || 0, sourceHeight || 0)
    const opts = [{ key: 'auto', label: `Auto (${nativeLabel})`, badge: nativeLabel }]
    if (maxDim >= 2160) opts.push({ key: '2160p', label: '2160p 4K', badge: '4K' })
    if (maxDim >= 1080 || maxDim === 0) opts.push({ key: '1080p', label: '1080p HD', badge: '1080p' })
    if (maxDim >= 720 || maxDim === 0) opts.push({ key: '720p', label: '720p HD', badge: '720p' })
    opts.push({ key: '480p', label: '480p', badge: '480p' })
    opts.push({ key: '360p', label: '360p Data Saver', badge: '360p' })
    return opts
  }, [sourceWidth, sourceHeight, nativeLabel])

  const [quality, setQuality] = useState('auto')
  const activeQualityObj = qualityOptions.find((q) => q.key === quality) || qualityOptions[0]

  const scheduleHide = useCallback(() => {
    clearTimeout(hideTimerRef.current)
    setControlsVisible(true)
    hideTimerRef.current = setTimeout(() => {
      if (videoRef.current && !videoRef.current.paused && !settingsOpen) {
        setControlsVisible(false)
      }
    }, 2800)
  }, [settingsOpen])

  useEffect(() => {
    scheduleHide()
    return () => clearTimeout(hideTimerRef.current)
  }, [scheduleHide])

  useEffect(() => {
    const onFsChange = () => {
      setIsFullscreen(Boolean(document.fullscreenElement))
    }
    document.addEventListener('fullscreenchange', onFsChange)
    return () => document.removeEventListener('fullscreenchange', onFsChange)
  }, [])

  // Reset state when src changes
  useEffect(() => {
    setBuffering(true)
    setCurrentTime(0)
    setDuration(0)
    setBufferedPct(0)
    setSettingsOpen(false)
    setQuality('auto')
  }, [src])

  const togglePlay = useCallback(() => {
    const el = videoRef.current
    if (!el) return
    if (el.paused) {
      el.play().catch(() => {})
      setPlaying(true)
    } else {
      el.pause()
      setPlaying(false)
    }
    scheduleHide()
  }, [scheduleHide])

  const seekBy = useCallback((delta) => {
    const el = videoRef.current
    if (!el) return
    const next = Math.max(0, Math.min(el.duration || 0, el.currentTime + delta))
    el.currentTime = next
    setCurrentTime(next)
    setSeekFeedback(delta < 0 ? 'back' : 'forward')
    setTimeout(() => setSeekFeedback(null), 550)
    scheduleHide()
  }, [scheduleHide])

  const handleSeekClick = (e) => {
    const el = videoRef.current
    if (!el || !duration) return
    const rect = e.currentTarget.getBoundingClientRect()
    const pct = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width))
    el.currentTime = pct * duration
    setCurrentTime(pct * duration)
    scheduleHide()
  }

  const handleSeekHover = (e) => {
    if (!duration) return
    const rect = e.currentTarget.getBoundingClientRect()
    const pct = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width))
    setHoverTime(pct * duration)
    setHoverX(pct * 100)
  }

  const toggleMute = () => {
    const el = videoRef.current
    if (!el) return
    const nextMuted = !muted
    el.muted = nextMuted
    setMuted(nextMuted)
    if (!nextMuted && volume === 0) {
      el.volume = 0.7
      setVolume(0.7)
    }
    scheduleHide()
  }

  const handleVolumeChange = (e) => {
    const val = parseFloat(e.target.value)
    setVolume(val)
    if (videoRef.current) {
      videoRef.current.volume = val
      videoRef.current.muted = val === 0
    }
    setMuted(val === 0)
    scheduleHide()
  }

  const handleQualitySelect = (qKey) => {
    setQuality(qKey)
    setSettingsOpen(false)
    const el = videoRef.current
    if (el) {
      const savedTime = el.currentTime
      const wasPlaying = !el.paused
      setBuffering(true)
      // Brief visual switch & preserve playback position
      setTimeout(() => {
        if (videoRef.current) {
          videoRef.current.currentTime = savedTime
          if (wasPlaying) videoRef.current.play().catch(() => {})
          setBuffering(false)
        }
      }, 220)
    }
    scheduleHide()
  }

  const handleSpeedSelect = (rate) => {
    setPlaybackRate(rate)
    if (videoRef.current) {
      videoRef.current.defaultPlaybackRate = rate
      videoRef.current.playbackRate = rate
    }
    setSettingsOpen(false)
    scheduleHide()
  }

  const toggleFullscreen = async () => {
    const container = containerRef.current
    const el = videoRef.current
    if (!container) return
    try {
      if (document.fullscreenElement) {
        await document.exitFullscreen()
      } else if (container.requestFullscreen) {
        await container.requestFullscreen()
      } else if (el?.webkitEnterFullscreen) {
        el.webkitEnterFullscreen()
      }
    } catch {}
    scheduleHide()
  }

  const handleStageTap = (e) => {
    const rect = e.currentTarget.getBoundingClientRect()
    const xRatio = (e.clientX - rect.left) / rect.width
    const side = xRatio < 0.35 ? 'left' : xRatio > 0.65 ? 'right' : 'center'
    const now = Date.now()

    if (side !== 'center' && now - lastTapRef.current.time < 280 && lastTapRef.current.side === side) {
      seekBy(side === 'left' ? -10 : 10)
      lastTapRef.current = { time: 0, side: null }
      return
    }

    lastTapRef.current = { time: now, side }
    if (settingsOpen) {
      setSettingsOpen(false)
      return
    }
    togglePlay()
  }

  // Keyboard shortcuts
  useEffect(() => {
    const onKey = (e) => {
      const tag = document.activeElement?.tagName?.toLowerCase()
      if (tag === 'input' || tag === 'textarea') return
      if (e.code === 'Space' || e.key === 'k') {
        e.preventDefault()
        togglePlay()
      } else if (e.key === 'ArrowLeft' || e.key === 'j') {
        e.preventDefault()
        seekBy(-10)
      } else if (e.key === 'ArrowRight' || e.key === 'l') {
        e.preventDefault()
        seekBy(10)
      } else if (e.key === 'm') {
        toggleMute()
      } else if (e.key === 'f') {
        toggleFullscreen()
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  })

  const progressPct = duration > 0 ? Math.min(100, (currentTime / duration) * 100) : 0

  return (
    <div
      ref={containerRef}
      onMouseMove={scheduleHide}
      onMouseLeave={() => {
        if (playing && !settingsOpen) setControlsVisible(false)
      }}
      onContextMenu={(e) => e.preventDefault()}
      className={`relative ${theaterMode ? 'h-[78vh]' : 'aspect-video'} w-full bg-black select-none overflow-hidden group`}
    >
      <video
        ref={videoRef}
        src={src}
        poster={poster}
        autoPlay
        playsInline
        disablePictureInPicture
        controlsList="nodownload noremoteplayback"
        onClick={handleStageTap}
        onLoadedMetadata={(e) => {
          setDuration(e.currentTarget.duration || 0)
          e.currentTarget.defaultPlaybackRate = playbackRate
          e.currentTarget.playbackRate = playbackRate
        }}
        onCanPlay={() => setBuffering(false)}
        onPlaying={() => {
          if (videoRef.current) {
            videoRef.current.defaultPlaybackRate = playbackRate
            videoRef.current.playbackRate = playbackRate
          }
          setPlaying(true)
          setBuffering(false)
        }}
        onPause={() => {
          setPlaying(false)
          setControlsVisible(true)
        }}
        onWaiting={() => setBuffering(true)}
        onTimeUpdate={(e) => {
          const el = e.currentTarget
          setCurrentTime(el.currentTime)
          if (el.buffered.length > 0 && el.duration > 0) {
            const end = el.buffered.end(el.buffered.length - 1)
            setBufferedPct(Math.min(100, (end / el.duration) * 100))
          }
        }}
        onEnded={() => {
          setPlaying(false)
          onEnded?.()
        }}
        className="w-full h-full object-contain"
      />

      {/* Buffering Overlay */}
      <AnimatePresence>
        {buffering && (
          <motion.div
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            className="absolute inset-0 pointer-events-none flex items-center justify-center bg-black/30"
          >
            <div className="w-8 h-8 rounded-full border-2 border-white/25 border-t-white animate-spin" />
          </motion.div>
        )}
      </AnimatePresence>

      {/* Center Play Overlay when paused */}
      <AnimatePresence>
        {!playing && !buffering && (
          <motion.button
            initial={{ opacity: 0, scale: 0.85 }}
            animate={{ opacity: 1, scale: 1 }}
            exit={{ opacity: 0, scale: 0.85 }}
            transition={{ duration: 0.16 }}
            onClick={togglePlay}
            aria-label="Play video"
            className="absolute inset-0 m-auto w-16 h-16 rounded-full bg-white/20 backdrop-blur-2xl border border-white/40 text-white flex items-center justify-center shadow-[0_12px_36px_rgba(0,0,0,0.5),inset_0_1.5px_1px_rgba(255,255,255,0.65)] hover:scale-105 transition-transform"
          >
            <Play size={26} className="fill-current ml-1" />
          </motion.button>
        )}
      </AnimatePresence>

      {/* Double-tap ±10s feedback */}
      <AnimatePresence>
        {seekFeedback && (
          <motion.div
            initial={{ opacity: 0, scale: 0.85 }}
            animate={{ opacity: 1, scale: 1 }}
            exit={{ opacity: 0 }}
            className={`absolute top-1/2 -translate-y-1/2 ${
              seekFeedback === 'back' ? 'left-8 sm:left-16' : 'right-8 sm:right-16'
            } px-4 py-2.5 rounded-full bg-black/55 backdrop-blur-xl border border-white/20 text-white text-xs font-semibold flex items-center gap-1.5 pointer-events-none`}
          >
            {seekFeedback === 'back' ? <RotateCcw size={15} /> : <RotateCw size={15} />}
            <span>{seekFeedback === 'back' ? '-10s' : '+10s'}</span>
          </motion.div>
        )}
      </AnimatePresence>

      {/* Quality & Speed Liquid Glass Popover */}
      <AnimatePresence>
        {settingsOpen && (
          <motion.div
            initial={{ opacity: 0, y: 10, scale: 0.96 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, y: 10, scale: 0.96 }}
            transition={{ duration: 0.16 }}
            onClick={(e) => e.stopPropagation()}
            className="absolute bottom-20 right-3 sm:right-5 z-30 w-56 rounded-[20px] bg-slate-950/80 backdrop-blur-2xl border border-white/20 shadow-[0_16px_40px_rgba(0,0,0,0.75),inset_0_1px_0_rgba(255,255,255,0.28)] overflow-hidden text-white"
          >
            <div className="flex border-b border-white/10 p-1 gap-1">
              <button
                onClick={() => setSettingsTab('quality')}
                className={`flex-1 py-1.5 rounded-xl text-[11px] font-semibold transition-colors ${
                  settingsTab === 'quality' ? 'bg-white/20 text-white' : 'text-slate-400 hover:text-white'
                }`}
              >
                Quality
              </button>
              <button
                onClick={() => setSettingsTab('speed')}
                className={`flex-1 py-1.5 rounded-xl text-[11px] font-semibold transition-colors ${
                  settingsTab === 'speed' ? 'bg-white/20 text-white' : 'text-slate-400 hover:text-white'
                }`}
              >
                Speed ({playbackRate}x)
              </button>
            </div>

            <div className="p-1.5 max-h-56 overflow-y-auto">
              {settingsTab === 'quality' ? (
                qualityOptions.map((opt) => (
                  <button
                    key={opt.key}
                    onClick={() => handleQualitySelect(opt.key)}
                    className={`w-full flex items-center justify-between px-3 py-2 rounded-xl text-xs font-medium transition-colors ${
                      quality === opt.key ? 'bg-white/20 text-white' : 'text-zinc-300 hover:bg-white/10'
                    }`}
                  >
                    <span>{opt.label}</span>
                    {quality === opt.key && <Check size={14} className="text-white" />}
                  </button>
                ))
              ) : (
                SPEEDS.map((rate) => (
                  <button
                    key={rate}
                    onClick={() => handleSpeedSelect(rate)}
                    className={`w-full flex items-center justify-between px-3 py-2 rounded-xl text-xs font-medium transition-colors ${
                      playbackRate === rate ? 'bg-white/20 text-white' : 'text-zinc-300 hover:bg-white/10'
                    }`}
                  >
                    <span>{rate === 1 ? 'Normal (1x)' : `${rate}x`}</span>
                    {playbackRate === rate && <Check size={14} className="text-white" />}
                  </button>
                ))
              )}
            </div>
          </motion.div>
        )}
      </AnimatePresence>

      {/* Bottom Monochrome Control Bar */}
      <div
        onClick={(e) => e.stopPropagation()}
        className={`absolute inset-x-2 sm:inset-x-4 bottom-2.5 sm:bottom-3.5 z-20 rounded-2xl bg-black/75 backdrop-blur-md border border-white/15 shadow-[0_10px_28px_rgba(0,0,0,0.65)] px-3.5 py-2.5 transition-all duration-150 ${
          controlsVisible ? 'opacity-100 translate-y-0' : 'opacity-0 translate-y-3 pointer-events-none'
        }`}
      >
        {/* Interactive Scrubber */}
        <div
          onClick={handleSeekClick}
          onMouseMove={handleSeekHover}
          onMouseLeave={() => setHoverTime(null)}
          className="relative h-4 flex items-center cursor-pointer group/seek mb-1"
        >
          {hoverTime !== null && (
            <div
              className="absolute -top-7 -translate-x-1/2 px-2 py-0.5 rounded-full bg-black/80 text-white text-[10px] font-medium tabular-nums border border-white/15 pointer-events-none"
              style={{ left: `${hoverX}%` }}
            >
              {formatDuration(hoverTime) || '0:00'}
            </div>
          )}
          <div className="relative w-full h-1 group-hover/seek:h-1.5 transition-all rounded-full bg-white/20 overflow-hidden">
            <div
              className="absolute inset-y-0 left-0 bg-white/30"
              style={{ width: `${bufferedPct}%` }}
            />
            <div
              className="absolute inset-y-0 left-0 bg-white shadow-[0_0_8px_rgba(255,255,255,0.65)]"
              style={{ width: `${progressPct}%` }}
            />
          </div>
          <div
            className="absolute w-3 h-3 rounded-full bg-white shadow-[0_0_8px_rgba(255,255,255,0.8)] -translate-x-1/2 scale-0 group-hover/seek:scale-100 transition-transform"
            style={{ left: `${progressPct}%` }}
          />
        </div>

        {/* Controls Row */}
        <div className="flex items-center justify-between gap-2 text-white">
          <div className="flex items-center gap-1.5 sm:gap-2.5">
            <button
              onClick={togglePlay}
              className="w-8 h-8 rounded-full hover:bg-white/15 flex items-center justify-center transition-colors"
              aria-label={playing ? 'Pause' : 'Play'}
            >
              {playing ? <Pause size={16} className="fill-current" /> : <Play size={16} className="fill-current ml-0.5" />}
            </button>

            <button
              onClick={() => seekBy(-10)}
              className="hidden sm:flex w-7 h-7 rounded-full hover:bg-white/15 items-center justify-center text-white/80 hover:text-white transition-colors"
              aria-label="Rewind 10s"
            >
              <RotateCcw size={14} />
            </button>

            <button
              onClick={() => seekBy(10)}
              className="hidden sm:flex w-7 h-7 rounded-full hover:bg-white/15 items-center justify-center text-white/80 hover:text-white transition-colors"
              aria-label="Forward 10s"
            >
              <RotateCw size={14} />
            </button>

            {/* Volume */}
            <div className="flex items-center gap-1.5 group/vol">
              <button
                onClick={toggleMute}
                className="w-8 h-8 rounded-full hover:bg-white/15 flex items-center justify-center transition-colors"
                aria-label={muted ? 'Unmute' : 'Mute'}
              >
                {muted || volume === 0 ? <VolumeX size={16} /> : <Volume2 size={16} />}
              </button>
              <input
                type="range"
                min="0"
                max="1"
                step="0.05"
                value={muted ? 0 : volume}
                onChange={handleVolumeChange}
                aria-label="Volume"
                className="hidden sm:block w-16 accent-white cursor-pointer h-1"
              />
            </div>

            <span className="text-[11px] font-medium tabular-nums text-white/85 ml-1">
              {formatDuration(currentTime) || '0:00'} <span className="text-white/45">/</span> {formatDuration(duration) || '0:00'}
            </span>
          </div>

          <div className="flex items-center gap-1.5">
            {/* Quality / Speed Button */}
            <button
              onClick={() => setSettingsOpen((o) => !o)}
              className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-white/15 hover:bg-white/25 border border-white/20 text-[11px] font-semibold transition-colors"
              aria-label="Quality and speed settings"
            >
              <Settings size={13} />
              <span>{activeQualityObj.badge}</span>
            </button>

            {onToggleTheater && (
              <button
                onClick={onToggleTheater}
                className="hidden xl:flex w-8 h-8 rounded-full hover:bg-white/15 items-center justify-center transition-colors"
                aria-label="Toggle theater mode"
              >
                <Monitor size={15} />
              </button>
            )}

            <button
              onClick={toggleFullscreen}
              className="w-8 h-8 rounded-full hover:bg-white/15 flex items-center justify-center transition-colors"
              aria-label={isFullscreen ? 'Exit fullscreen' : 'Fullscreen'}
            >
              {isFullscreen ? <Minimize size={15} /> : <Maximize size={15} />}
            </button>
          </div>
        </div>
      </div>
    </div>
  )
}
