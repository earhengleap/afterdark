import { useEffect } from 'react'
import Navbar from '@/components/layout/Navbar'
import FilterBar from '@/components/layout/FilterBar'
import MediaGrid from '@/components/gallery/MediaGrid'
import Footer from '@/components/layout/Footer'
import useStore from '@/store/useStore'
import { setDocumentMeta } from '@/utils/format'

export default function GalleryPage({ mode = 'discover' }) {
  const {
    applyGalleryMode,
    mediaStats,
    engagementTotals,
    totalCount,
  } = useStore()

  const isLikedMode = mode === 'liked'
  const isTrendingMode = mode === 'trending'

  const pageTitle = isTrendingMode
    ? 'Trending'
    : isLikedMode
      ? 'Liked'
      : 'Discover'

  useEffect(() => {
    applyGalleryMode(mode)
  }, [mode, applyGalleryMode])

  useEffect(() => {
    setDocumentMeta({
      title: `${pageTitle} — AfterDark`,
      description: isTrendingMode
        ? 'Most viewed and liked videos and photos on AfterDark.'
        : isLikedMode
          ? 'Your liked videos and photos on AfterDark.'
          : 'Browse, discover, and stream curated videos and photos on AfterDark.',
    })
  }, [pageTitle, isTrendingMode, isLikedMode])

  const totalItems = mediaStats?.total || totalCount || 0
  const totalViews = engagementTotals?.total_views || 0
  const totalLikes = engagementTotals?.total_likes || 0

  return (
    <div className="min-h-screen bg-[#f5f5f7] dark:bg-black text-[#1d1d1f] dark:text-[#f5f5f7] flex flex-col relative transition-colors duration-200">
      <Navbar />

      <main className="flex-1 relative z-10 max-w-[1600px] w-full mx-auto px-4 sm:px-6 pt-28 lg:pt-20 pb-12">
        <header className="mb-5">
          <h1 className="text-2xl sm:text-3xl font-bold tracking-tight text-[#1d1d1f] dark:text-white">
            {pageTitle}
          </h1>
          {(totalItems > 0 || totalViews > 0 || totalLikes > 0) && (
            <p className="text-xs text-[#86868b] dark:text-[#98989d] mt-1">
              {Number(totalItems).toLocaleString()} items · {Number(totalViews).toLocaleString()} views · {Number(totalLikes).toLocaleString()} likes
            </p>
          )}
        </header>

        <FilterBar />

        <MediaGrid mode={mode} />
      </main>

      <Footer />
    </div>
  )
}
