import { useEffect, useState, useRef } from 'react'
import { useParams, Link, useNavigate } from 'react-router-dom'
import {
  ArrowLeft, Eye, Heart, ChevronRight,
  MessageCircle, Share2, Play, Send, Trash2, Maximize2,
  HardDrive, Clock, Calendar, Monitor, Film, Image as ImageIcon,
  SkipForward
} from 'lucide-react'
import { motion, AnimatePresence } from 'framer-motion'
import Navbar from '@/components/layout/Navbar'
import Footer from '@/components/layout/Footer'
import Tooltip from '@/components/ui/Tooltip'
import { api } from '@/api/client'
import useStore from '@/store/useStore'
import { formatBytes, formatDuration, formatDate, getMediaWatchPath, setDocumentMeta } from '@/utils/format'
import { getVisitorIdentity, setVisitorDisplayName } from '@/utils/visitor'
import CustomVideoPlayer from '@/components/viewer/CustomVideoPlayer'

function RelatedCard({ item }) {
  const [thumbLoaded, setThumbLoaded] = useState(false)
  const isVid = item.file_type === 'video' || item.media_kind === 'video'
  const duration = formatDuration(item.duration)
  const views = Number(item.views || 0)
  const likes = Number(item.likes || 0)

  return (
    <Link
      to={getMediaWatchPath(item)}
      className="group flex gap-3 p-2 rounded-2xl bg-white dark:bg-[#161618] border border-black/[0.06] dark:border-white/[0.08] hover:border-black/[0.14] dark:hover:border-white/[0.16] shadow-sm hover:shadow-md transition-all duration-200"
    >
      <div className="relative w-36 shrink-0 aspect-video rounded-[12px] overflow-hidden bg-[#e4e4e7] dark:bg-[#1c1c1e]">
        {!thumbLoaded && (
          <div className="absolute inset-0 shimmer-bg" />
        )}
        <img
          src={item.thumb_url || api.thumbUrl(item)}
          alt={item.ai_title || item.file_name}
          draggable={false}
          onLoad={() => setThumbLoaded(true)}
          className={`w-full h-full object-cover group-hover:scale-105 transition-all duration-300 ${thumbLoaded ? 'opacity-100' : 'opacity-0'}`}
          loading="lazy"
          onError={(e) => {
            e.target.onerror = null
            e.target.src = '/assets/video-placeholder.svg'
            setThumbLoaded(true)
          }}
        />
        {duration && (
          <span className="absolute bottom-1.5 right-1.5 text-[10px] font-medium bg-black/50 backdrop-blur-xl text-white border border-white/25 px-1.5 py-0.5 rounded-full tabular-nums">
            {duration}
          </span>
        )}
        {isVid && (
          <div className="absolute inset-0 flex items-center justify-center opacity-0 group-hover:opacity-100 transition-opacity bg-black/15">
            <div className="w-7 h-7 rounded-full bg-white/80 dark:bg-white/25 backdrop-blur-xl border border-white/70 text-slate-950 dark:text-white flex items-center justify-center shadow">
              <Play size={12} className="fill-current ml-0.5" />
            </div>
          </div>
        )}
      </div>

      <div className="flex-1 min-w-0 flex flex-col justify-between py-0.5 pr-1">
        <p className="text-xs font-medium text-slate-900 dark:text-slate-100 line-clamp-2 leading-snug">
          {item.ai_title || item.caption || item.file_name || 'Untitled'}
        </p>
        <div className="flex items-center justify-between text-[11px] text-slate-500 dark:text-slate-400 mt-1 tabular-nums">
          <div className="flex items-center gap-2.5">
            <span className="flex items-center gap-1"><Eye size={11} />{views.toLocaleString()}</span>
            <span className="flex items-center gap-1"><Heart size={11} />{likes.toLocaleString()}</span>
          </div>
        </div>
      </div>
    </Link>
  )
}

function WatchSkeleton() {
  return (
    <div className="grid grid-cols-1 xl:grid-cols-12 gap-6">
      <div className="xl:col-span-8 space-y-5">
        <div className="aspect-video rounded-2xl shimmer-bg border border-black/[0.06] dark:border-white/[0.08]" />
        <div className="p-6 rounded-2xl bg-white dark:bg-[#161618] border border-black/[0.06] dark:border-white/[0.08] space-y-4">
          <div className="h-5 w-3/4 rounded-full shimmer-bg" />
          <div className="h-4 w-1/2 rounded-full shimmer-bg" />
        </div>
      </div>
      <div className="xl:col-span-4 space-y-3">
        {Array.from({ length: 6 }).map((_, idx) => (
          <div key={idx} className="flex gap-3 p-2 rounded-2xl bg-white dark:bg-[#161618] border border-black/[0.06] dark:border-white/[0.08]">
            <div className="w-36 shrink-0 aspect-video rounded-[12px] shimmer-bg" />
            <div className="flex-1 py-1 space-y-2">
              <div className="h-3 w-11/12 rounded-full shimmer-bg" />
              <div className="h-2.5 w-2/3 rounded-full shimmer-bg" />
            </div>
          </div>
        ))}
      </div>
    </div>
  )
}

export default function ViewPage() {
  const { id } = useParams()
  const navigate = useNavigate()
  const { addToast } = useStore()

  const identity = getVisitorIdentity()
  const [media, setMedia] = useState(null)
  const [related, setRelated] = useState([])
  const [loading, setLoading] = useState(true)
  const [imgZoomed, setImgZoomed] = useState(false)
  const [fullImgLoaded, setFullImgLoaded] = useState(false)
  const [theaterMode, setTheaterMode] = useState(false)
  const [autoplayNext, setAutoplayNext] = useState(true)

  const [views, setViews] = useState(0)
  const [likes, setLikes] = useState(0)
  const [liked, setLiked] = useState(false)
  const [liking, setLiking] = useState(false)

  const [comments, setComments] = useState([])
  const [authorName, setAuthorName] = useState(identity.authorName)
  const [commentText, setCommentText] = useState('')
  const [submittingComment, setSubmittingComment] = useState(false)
  const [confirmDeleteId, setConfirmDeleteId] = useState(null)

  const videoRef = useRef(null)
  const viewedIdRef = useRef(null)

  useEffect(() => {
    if (!id) return
    setLoading(true)
    setFullImgLoaded(false)
    setMedia(null)
    window.scrollTo({ top: 0, behavior: 'smooth' })

    api.getMediaById(id)
      .then((data) => {
        setMedia(data)
        setViews(Number(data.views || 0))
        setLikes(Number(data.likes || 0))
        setLiked(Boolean(data.liked))
        const mediaTitle = data.ai_title || data.caption || data.file_name || 'Now Playing'
        setDocumentMeta({
          title: `${mediaTitle} — AfterDark`,
          description: data.ai_description || data.caption || 'Watch in high definition on AfterDark.',
        })
        const canonicalPath = getMediaWatchPath(data)
        if (window.location.pathname !== canonicalPath) {
          window.history.replaceState(null, '', canonicalPath)
        }
        api.track({ page: canonicalPath, referrer: document.referrer })

        if (viewedIdRef.current !== String(id)) {
          viewedIdRef.current = String(id)
          api.recordView(id)
            .then((res) => {
              if (res?.views !== undefined) setViews(Number(res.views))
            })
            .catch(() => {})
        }
      })
      .catch(() => addToast('Failed to load media item', 'error'))
      .finally(() => setLoading(false))

    api.getComments(id)
      .then((list) => setComments(list))
      .catch(() => setComments([]))

    api.getRandomMedia({ count: 14, exclude: id, filter: 'all' })
      .then((items) => setRelated(items))
      .catch(() => {})
  }, [id, addToast])

  const handleToggleLike = async () => {
    if (liking || !id) return
    setLiking(true)
    try {
      const res = await api.toggleLike(id)
      setLikes(Number(res.likes || 0))
      setLiked(Boolean(res.liked))
    } catch {
      addToast('Failed to update like', 'error')
    } finally {
      setLiking(false)
    }
  }

  const handleAddComment = async (e) => {
    e.preventDefault()
    const clean = commentText.trim()
    if (!clean || submittingComment) return
    setSubmittingComment(true)
    const savedName = setVisitorDisplayName(authorName)
    try {
      const res = await api.addComment(id, clean, savedName)
      if (res?.comment) {
        setComments((prev) => [res.comment, ...prev])
        setCommentText('')
        addToast('Comment posted', 'success')
      }
    } catch {
      addToast('Failed to post comment', 'error')
    } finally {
      setSubmittingComment(false)
    }
  }

  const handleDeleteComment = async (commentId) => {
    try {
      await api.deleteComment(id, commentId)
      setComments((prev) => prev.filter((c) => c.id !== commentId))
      addToast('Comment deleted', 'info')
    } catch {
      addToast('Could not delete comment', 'error')
    } finally {
      setConfirmDeleteId(null)
    }
  }

  const handleCopyLink = () => {
    navigator.clipboard?.writeText(window.location.href)
    addToast('Link copied', 'success')
  }

  const playNextItem = () => {
    if (related.length > 0) {
      navigate(getMediaWatchPath(related[0]))
    }
  }

  const isVideo = media && (media.file_type === 'video' || media.media_kind === 'video')
  const title = media?.ai_title || media?.caption || media?.file_name || `Media #${id}`
  const fileSize = media?.file_size || media?.size || 0
  const quality = !media?.width ? null
    : media.width >= 3840 ? '4K'
    : media.width >= 1920 ? '1080p'
    : (media.width >= 1280 || media.height >= 720) ? '720p'
    : 'SD'

  return (
    <div className="min-h-screen text-slate-900 dark:text-slate-100 flex flex-col relative overflow-x-hidden">
      {/* iOS 27 Refractive Liquid Glass Canvas */}
      <div className="fixed inset-0 -z-10 bg-[#f5f5f7] dark:bg-black transition-colors duration-300" />

      <Navbar />

      <main className="flex-1 pt-32 lg:pt-24 pb-10 px-4 sm:px-6 max-w-[1640px] w-full mx-auto relative z-10">
        {/* Top Utility & Liquid Glass Breadcrumb Row */}
        <div className="mb-4 flex flex-wrap items-center justify-between gap-3 pt-1">
          <nav className="inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-full bg-white/80 dark:bg-[#161618]/80 backdrop-blur-xl border border-black/[0.06] dark:border-white/[0.08] text-xs text-[#86868b] dark:text-[#98989d] min-w-0">
            <Link to="/" className="hover:text-slate-950 dark:hover:text-white transition-colors font-medium shrink-0">Discover</Link>
            <ChevronRight size={13} className="shrink-0 opacity-60" />
            <span className="shrink-0">{isVideo ? 'Videos' : 'Photos'}</span>
            <ChevronRight size={13} className="shrink-0 opacity-60" />
            <span className="text-slate-950 dark:text-white font-semibold truncate max-w-[180px] sm:max-w-sm">
              {title}
            </span>
          </nav>

          <div className="flex items-center gap-2">
            <Tooltip label="Go back" position="bottom">
              <motion.button
                whileTap={{ scale: 0.95 }}
                onClick={() => navigate(-1)}
                className="inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-full bg-white dark:bg-[#161618] border border-black/[0.08] dark:border-white/[0.1] hover:bg-black/[0.04] dark:hover:bg-white/[0.08] text-xs font-medium text-[#1d1d1f] dark:text-white transition-colors cursor-pointer"
              >
                <ArrowLeft size={13} />
                <span>Back</span>
              </motion.button>
            </Tooltip>

            <Tooltip label={theaterMode ? 'Exit theater' : 'Theater mode'} position="bottom">
              <motion.button
                whileTap={{ scale: 0.95 }}
                onClick={() => setTheaterMode((t) => !t)}
                className={`hidden xl:inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-full text-xs font-medium transition-all ${
                  theaterMode
                    ? 'bg-[#1d1d1f] dark:bg-white text-white dark:text-black shadow-sm'
                    : 'bg-white dark:bg-[#161618] border border-black/[0.08] dark:border-white/[0.1] text-[#1d1d1f] dark:text-white hover:bg-black/[0.04] dark:hover:bg-white/[0.08]'
                }`}
              >
                <Maximize2 size={13} />
                <span>Theater</span>
              </motion.button>
            </Tooltip>

            {related.length > 0 && (
              <Tooltip label="Next random video" position="bottom-end">
                <motion.button
                  whileTap={{ scale: 0.95 }}
                  onClick={playNextItem}
                  className="inline-flex items-center gap-1.5 px-4 py-1.5 rounded-full bg-[#1d1d1f] dark:bg-white text-white dark:text-[#1d1d1f] text-xs font-semibold hover:opacity-90 transition-opacity cursor-pointer"
                >
                  <span>Next</span>
                  <SkipForward size={13} />
                </motion.button>
              </Tooltip>
            )}
          </div>
        </div>

        {loading ? (
          <WatchSkeleton />
        ) : !media ? (
          <div className="text-center py-20 rounded-2xl bg-white dark:bg-[#161618] border border-black/[0.06] dark:border-white/[0.08]">
            <p className="text-base font-semibold text-slate-900 dark:text-white">Media not found</p>
            <Link to="/" className="inline-block mt-4 px-5 py-2 rounded-full bg-[#1d1d1f] dark:bg-white text-white dark:text-[#1d1d1f] text-xs font-semibold hover:opacity-90 transition-opacity">
              Return to Discover
            </Link>
          </div>
        ) : (
          <div className="grid grid-cols-1 xl:grid-cols-12 gap-6">
            {/* Main Player + Details + Comments */}
            <div className={`${theaterMode ? 'xl:col-span-12' : 'xl:col-span-8'} space-y-5`}>
              {/* Liquid Glass Bezel Player Stage */}
              <div
                onContextMenu={(e) => e.preventDefault()}
                className="relative rounded-2xl overflow-hidden bg-black border border-black/[0.06] dark:border-white/[0.08] shadow-xl shadow-black/10 dark:shadow-black/50"
              >
                <div className="rounded-[18px] overflow-hidden bg-black">
                  {isVideo ? (
                    <CustomVideoPlayer
                      src={api.fileUrl(media)}
                      poster={media.thumb_url || api.thumbUrl(media)}
                      sourceWidth={media.width || 0}
                      sourceHeight={media.height || 0}
                      theaterMode={theaterMode}
                      onToggleTheater={() => setTheaterMode((t) => !t)}
                      onEnded={() => { if (autoplayNext) playNextItem() }}
                    />
                  ) : (
                    <div
                      onClick={() => setImgZoomed((z) => !z)}
                      className="relative min-h-[280px] flex items-center justify-center bg-black cursor-zoom-in p-2"
                    >
                      {!fullImgLoaded && (
                        <div className="absolute inset-0 flex items-center justify-center bg-black">
                          <div className="w-7 h-7 rounded-full border-2 border-white/25 border-t-white animate-spin" />
                        </div>
                      )}
                      <img
                        src={api.fileUrl(media)}
                        alt={title}
                        draggable={false}
                        onLoad={() => setFullImgLoaded(true)}
                        onError={() => setFullImgLoaded(true)}
                        onContextMenu={(e) => e.preventDefault()}
                        className={`transition-all duration-300 rounded-xl ${
                          fullImgLoaded ? 'opacity-100' : 'opacity-0'
                        } ${
                          imgZoomed ? 'max-h-none scale-105 cursor-zoom-out' : 'max-h-[80vh] object-contain'
                        }`}
                      />
                    </div>
                  )}
                </div>
              </div>

              {/* Info & Engagement Liquid Glass Card */}
              <div className="p-5 sm:p-6 rounded-2xl bg-white dark:bg-[#161618] border border-black/[0.06] dark:border-white/[0.08] space-y-4">
                <div className="flex flex-wrap items-start justify-between gap-4">
                  <div className="space-y-2.5 flex-1 min-w-[240px]">
                    <div className="flex flex-wrap items-center gap-2 text-[11px] font-semibold">
                      <span className="inline-flex items-center gap-1 px-3 py-1 rounded-full bg-black/[0.04] dark:bg-white/[0.06] text-[#1d1d1f] dark:text-white">
                        {isVideo ? <Film size={11} /> : <ImageIcon size={11} />}
                        {isVideo ? 'Video' : 'Photo'}
                      </span>
                      {quality && (
                        <span className="px-3 py-1 rounded-full bg-black/[0.04] dark:bg-white/[0.06] text-[#515154] dark:text-[#d1d1d6]">
                          {quality}
                        </span>
                      )}
                      {media.mime_type && (
                        <span className="px-3 py-1 rounded-full bg-black/[0.04] dark:bg-white/[0.06] text-[#515154] dark:text-[#d1d1d6] uppercase">
                          {media.mime_type.split('/')[1] || media.mime_type}
                        </span>
                      )}
                    </div>

                    <h1 className="text-lg sm:text-2xl font-semibold tracking-tight text-slate-950 dark:text-white leading-snug">
                      {title}
                    </h1>
                  </div>

                  {/* Liquid Droplet Pill Actions */}
                  <div className="flex flex-wrap items-center gap-2">
                    <div className="flex items-center gap-1.5 px-3.5 py-2 rounded-full bg-black/[0.04] dark:bg-white/[0.06] text-xs font-medium text-[#1d1d1f] dark:text-white tabular-nums">
                      <Eye size={14} className="text-[#86868b] dark:text-[#98989d]" />
                      <span>{views.toLocaleString()}</span>
                    </div>

                    <Tooltip label={liked ? 'Unlike' : 'Like'} position="top">
                      <motion.button
                        whileTap={{ scale: 0.88 }}
                        onClick={handleToggleLike}
                        disabled={liking}
                        className={`flex items-center gap-1.5 px-4 py-2 rounded-full text-xs font-medium transition-all ${
                          liked
                            ? 'bg-gradient-to-b from-rose-400 to-rose-600 text-white border border-rose-200/60 shadow-[0_6px_20px_rgba(244,63,94,0.42),inset_0_1px_1px_rgba(255,255,255,0.6)]'
                            : 'bg-black/[0.04] dark:bg-white/[0.08] hover:bg-black/[0.08] dark:hover:bg-white/[0.12] text-[#1d1d1f] dark:text-white'
                        }`}
                      >
                        <Heart size={14} className={liked ? 'fill-white' : ''} />
                        <span className="tabular-nums">{likes.toLocaleString()}</span>
                      </motion.button>
                    </Tooltip>

                    <Tooltip label="Copy link" position="top">
                      <motion.button
                        whileTap={{ scale: 0.94 }}
                        onClick={handleCopyLink}
                        className="flex items-center gap-1.5 px-4 py-2 rounded-full bg-black/[0.04] dark:bg-white/[0.08] hover:bg-black/[0.08] dark:hover:bg-white/[0.12] text-xs font-medium text-[#1d1d1f] dark:text-white transition-colors cursor-pointer"
                      >
                        <Share2 size={14} />
                        <span className="hidden sm:inline">Share</span>
                      </motion.button>
                    </Tooltip>
                  </div>
                </div>

                {(media.ai_description || media.caption) && (
                  <p className="text-xs sm:text-sm text-slate-700 dark:text-slate-300 leading-relaxed pt-3 border-t border-white/60 dark:border-white/10">
                    {media.ai_description || media.caption}
                  </p>
                )}

                {/* Date */}
                <div className="pt-1 flex items-center">
                  <div className="inline-flex items-center gap-2 px-3 py-1.5 rounded-full bg-black/[0.04] dark:bg-white/[0.06] text-xs text-[#6e6e73] dark:text-[#98989d]">
                    <Calendar size={13} className="text-[#1d1d1f] dark:text-white shrink-0" />
                    <span>{formatDate(media.timestamp || media.ai_title_generated_at) || 'Recent'}</span>
                  </div>
                </div>
              </div>

              {/* Comments Card */}
              <div className="p-5 sm:p-6 rounded-2xl bg-white dark:bg-[#161618] border border-black/[0.06] dark:border-white/[0.08] space-y-4">
                <h2 className="text-sm font-semibold text-[#1d1d1f] dark:text-white flex items-center gap-2">
                  <MessageCircle size={16} className="text-[#1d1d1f] dark:text-white" />
                  <span>Comments ({comments.length})</span>
                </h2>

                <form onSubmit={handleAddComment} className="flex flex-col sm:flex-row gap-2.5">
                  {!identity.isTelegram && (
                    <input
                      type="text"
                      value={authorName}
                      onChange={(e) => setAuthorName(e.target.value)}
                      placeholder="Your name"
                      maxLength={40}
                      className="sm:w-40 h-10 px-4 rounded-full bg-black/[0.04] dark:bg-white/[0.06] border border-black/[0.06] dark:border-white/[0.08] text-xs text-[#1d1d1f] dark:text-white placeholder-[#86868b] focus:outline-none focus:ring-2 focus:ring-black/15 dark:focus:ring-white/20"
                    />
                  )}
                  <div className="flex-1 flex gap-2">
                    <input
                      type="text"
                      value={commentText}
                      onChange={(e) => setCommentText(e.target.value)}
                      placeholder="Add a comment..."
                      maxLength={500}
                      className="flex-1 h-10 px-4 rounded-full bg-black/[0.04] dark:bg-white/[0.06] border border-black/[0.06] dark:border-white/[0.08] text-sm text-[#1d1d1f] dark:text-white placeholder-[#86868b] focus:outline-none focus:ring-2 focus:ring-black/15 dark:focus:ring-white/20"
                    />
                    <motion.button
                      whileTap={{ scale: 0.95 }}
                      type="submit"
                      disabled={!commentText.trim() || submittingComment}
                      className="px-5 h-10 rounded-full bg-[#1d1d1f] dark:bg-white text-white dark:text-[#1d1d1f] text-xs font-semibold flex items-center gap-1.5 hover:opacity-90 transition-opacity disabled:opacity-40 cursor-pointer"
                    >
                      <Send size={13} />
                      <span>Post</span>
                    </motion.button>
                  </div>
                </form>

                <div className="space-y-2.5 pt-2">
                  {comments.length === 0 ? (
                    <p className="text-xs text-slate-500 dark:text-slate-400 py-4 text-center">No comments yet.</p>
                  ) : (
                    <AnimatePresence initial={false}>
                      {comments.map((c) => (
                        <motion.div
                          key={c.id}
                          initial={{ opacity: 0, y: 6 }}
                          animate={{ opacity: 1, y: 0 }}
                          exit={{ opacity: 0, scale: 0.96 }}
                          transition={{ duration: 0.16 }}
                          className="p-3.5 rounded-2xl bg-black/[0.03] dark:bg-white/[0.04] border border-black/[0.05] dark:border-white/[0.06] flex items-start justify-between gap-3"
                        >
                          <div className="space-y-1 min-w-0">
                            <div className="flex items-center gap-2 text-xs">
                              <span className="font-semibold text-slate-900 dark:text-white">{c.author_name}</span>
                              <span className="text-[10px] text-slate-500 dark:text-slate-400">{c.created_at}</span>
                            </div>
                            <p className="text-sm text-slate-700 dark:text-slate-200 break-words">{c.content}</p>
                          </div>
                          {c.visitor_id === identity.visitorId && (
                            <Tooltip label="Delete" position="left">
                              <button
                                onClick={() => setConfirmDeleteId(c.id)}
                                className="p-1.5 rounded-full text-slate-400 hover:text-rose-500 hover:bg-white/40 dark:hover:bg-white/10 transition-colors shrink-0"
                                title="Delete comment"
                              >
                                <Trash2 size={13} />
                              </button>
                            </Tooltip>
                          )}
                        </motion.div>
                      ))}
                    </AnimatePresence>
                  )}
                </div>
              </div>
            </div>

            {/* Up Next Liquid Glass Sidebar */}
            <aside className={`${theaterMode ? 'xl:col-span-12' : 'xl:col-span-4'} space-y-3`}>
              <div className="flex items-center justify-between px-1">
                <h2 className="text-sm font-semibold text-slate-950 dark:text-white">Up Next</h2>
                <button
                  onClick={() => setAutoplayNext((a) => !a)}
                  className={`px-3.5 py-1 rounded-full text-[11px] font-semibold transition-all ${
                    autoplayNext
                      ? 'bg-[#1d1d1f] dark:bg-white text-white dark:text-[#1d1d1f]'
                      : 'bg-black/[0.04] dark:bg-white/[0.06] text-[#86868b] dark:text-[#98989d] hover:text-[#1d1d1f] dark:hover:text-white'
                  }`}
                >
                  Autoplay {autoplayNext ? 'On' : 'Off'}
                </button>
              </div>

              <div className={theaterMode ? 'grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3' : 'space-y-2.5'}>
                {related.map((item) => (
                  <RelatedCard key={item.message_id} item={item} />
                ))}
              </div>
            </aside>
          </div>
        )}
      </main>

      {/* Liquid Glass Delete Comment Confirmation Modal */}
      <AnimatePresence>
        {confirmDeleteId !== null && (
          <motion.div
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-slate-900/35 dark:bg-black/60 backdrop-blur-md"
            onClick={() => setConfirmDeleteId(null)}
          >
            <motion.div
              initial={{ opacity: 0, scale: 0.94, y: 8 }}
              animate={{ opacity: 1, scale: 1, y: 0 }}
              exit={{ opacity: 0, scale: 0.94, y: 8 }}
              transition={{ type: 'spring', stiffness: 420, damping: 32 }}
              onClick={(e) => e.stopPropagation()}
              className="w-full max-w-xs rounded-3xl bg-white/95 dark:bg-[#1c1c1e]/95 backdrop-blur-2xl border border-black/[0.08] dark:border-white/[0.1] shadow-2xl p-5 space-y-4 text-center"
            >
              <div className="space-y-1">
                <h3 className="text-sm font-semibold text-slate-950 dark:text-white">Delete Comment?</h3>
                <p className="text-xs text-slate-600 dark:text-slate-400">This cannot be undone.</p>
              </div>
              <div className="flex gap-2">
                <button
                  onClick={() => setConfirmDeleteId(null)}
                  className="flex-1 py-2 rounded-full bg-black/[0.05] dark:bg-white/[0.08] hover:bg-black/[0.1] dark:hover:bg-white/[0.14] text-xs font-medium text-[#1d1d1f] dark:text-white transition-colors cursor-pointer"
                >
                  Cancel
                </button>
                <button
                  onClick={() => handleDeleteComment(confirmDeleteId)}
                  className="flex-1 py-2 rounded-full bg-gradient-to-b from-rose-400 to-rose-600 text-xs font-semibold text-white shadow-[0_4px_16px_rgba(244,63,94,0.4)]"
                >
                  Delete
                </button>
              </div>
            </motion.div>
          </motion.div>
        )}
      </AnimatePresence>

      <Footer />
    </div>
  )
}
