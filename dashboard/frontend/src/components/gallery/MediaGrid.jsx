import { useEffect, useRef } from 'react'
import { useNavigate } from 'react-router-dom'
import { motion } from 'framer-motion'
import { Film, SearchX } from 'lucide-react'
import { useMedia } from '@/hooks/useMedia'
import MediaCard from './MediaCard'
import SkeletonCard from './SkeletonCard'
import useStore from '@/store/useStore'
import { getMediaWatchPath } from '@/utils/format'

const SKELETON_COUNT = 20

export default function MediaGrid({ mode = 'discover' }) {
  const navigate = useNavigate()
  const { items, loading, hasMore, loadMore } = useMedia()
  const { layout, search, filter, likedOnly } = useStore()
  const sentinelRef = useRef(null)
  const observerRef = useRef(null)

  const isCompact = layout === 'compact'

  // Explicit responsive column counts
  const gridClass = isCompact
    ? 'grid grid-cols-3 sm:grid-cols-4 md:grid-cols-5 lg:grid-cols-6 xl:grid-cols-7 2xl:grid-cols-8 gap-2.5 sm:gap-3'
    : 'grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-5 2xl:grid-cols-6 gap-3 sm:gap-3.5'

  useEffect(() => {
    if (observerRef.current) observerRef.current.disconnect()

    observerRef.current = new IntersectionObserver(
      ([entry]) => {
        if (entry.isIntersecting && !loading && hasMore) loadMore()
      },
      { rootMargin: '900px' }
    )

    if (sentinelRef.current) observerRef.current.observe(sentinelRef.current)
    return () => observerRef.current?.disconnect()
  }, [loading, hasMore, loadMore])

  /* ── Initial skeleton ── */
  if (loading && items.length === 0) {
    return (
      <div className={gridClass}>
        {Array.from({ length: SKELETON_COUNT }).map((_, i) => (
          <SkeletonCard key={i} index={i} />
        ))}
      </div>
    )
  }

  /* ── Empty state ── */
  if (!loading && items.length === 0) {
    const isLikedTab = likedOnly || mode === 'liked'
    return (
      <div className="flex flex-col items-center justify-center py-24 gap-3.5 animate-fadeIn">
        <div className="w-16 h-16 rounded-2xl bg-white dark:bg-[#161618] border border-black/[0.06] dark:border-white/[0.08] shadow-sm flex items-center justify-center">
          {search
            ? <SearchX size={26} className="text-[#86868b] dark:text-[#636366]" />
            : <Film size={26} className="text-[#86868b] dark:text-[#636366]" />
          }
        </div>
        <div className="text-center">
          <p className="text-[#1d1d1f] dark:text-white font-semibold text-sm">
            {search ? `No results for "${search}"` : isLikedTab ? 'No liked media yet' : 'No media found'}
          </p>
          <p className="text-[#86868b] dark:text-[#98989d] text-xs mt-1">
            {isLikedTab
              ? 'Tap the heart button on any video or photo to save it here'
              : filter !== 'all'
                ? `No ${filter}s in your library yet`
                : search
                  ? 'Try a different search term'
                  : 'No media available yet'}
          </p>
        </div>
      </div>
    )
  }

  return (
    <>
      <div className={gridClass}>
        {items.map((item, index) => (
          <MediaCard
            key={item.message_id}
            item={item}
            index={index}
            onClick={() => navigate(getMediaWatchPath(item))}
          />
        ))}
      </div>

      {/* Infinite scroll loading indicator */}
      {loading && items.length > 0 && (
        <div className="flex items-center justify-center gap-2.5 py-8 text-xs font-medium text-[#6e6e73] dark:text-[#98989d]">
          <div className="w-4 h-4 rounded-full border-2 border-black/15 dark:border-white/20 border-t-[#1d1d1f] dark:border-t-white animate-spin" />
          <span>Loading more...</span>
        </div>
      )}

      {/* Infinite scroll sentinel */}
      <div ref={sentinelRef} className="h-4 mt-4" />

      {/* End of list */}
      {!hasMore && items.length > 0 && (
        <div className="flex items-center gap-4 justify-center py-10">
          <div className="h-px flex-1 max-w-32 bg-zinc-200 dark:bg-white/[0.08]" />
          <span className="text-zinc-400 dark:text-zinc-600 text-xs font-medium">End of results</span>
          <div className="h-px flex-1 max-w-32 bg-zinc-200 dark:bg-white/[0.08]" />
        </div>
      )}
    </>
  )
}
