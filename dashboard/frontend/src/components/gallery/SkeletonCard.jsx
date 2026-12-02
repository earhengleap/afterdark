import useStore from '@/store/useStore'

export default function SkeletonCard({ index = 0 }) {
  const { layout } = useStore()
  const isCompact = layout === 'compact'

  return (
    <div
      className="rounded-2xl bg-white dark:bg-[#141416] border border-black/[0.06] dark:border-white/[0.08] overflow-hidden"
      style={{ animationDelay: `${Math.min(index * 20, 200)}ms` }}
    >
      <div className={`${isCompact ? 'aspect-[4/3]' : 'aspect-video'} shimmer-bg`} />
      <div className="p-3.5 space-y-2.5">
        <div className="h-3.5 rounded-full shimmer-bg w-11/12" />
        <div className="h-3 rounded-full shimmer-bg w-2/3" />
        <div className="flex items-center justify-between pt-1">
          <div className="flex gap-2">
            <div className="h-2.5 w-10 rounded-full shimmer-bg" />
            <div className="h-2.5 w-8 rounded-full shimmer-bg" />
          </div>
          <div className="h-2.5 w-10 rounded-full shimmer-bg" />
        </div>
      </div>
    </div>
  )
}
