import { useState, useRef, useEffect } from 'react'
import {
  Film,
  Image as ImageIcon,
  Layers,
  LayoutGrid,
  Rows3,
  ArrowUpDown,
  ChevronDown,
  Check,
  Clock,
  Eye,
  Heart,
  HardDrive,
  History,
  Shuffle,
} from 'lucide-react'
import { motion, AnimatePresence } from 'framer-motion'
import Tooltip from '@/components/ui/Tooltip'
import useStore from '@/store/useStore'

const SORTS = [
  { key: 'newest', label: 'Newest', icon: Clock },
  { key: 'views', label: 'Most Viewed', icon: Eye },
  { key: 'likes', label: 'Most Liked', icon: Heart },
  { key: 'largest', label: 'Largest', icon: HardDrive },
  { key: 'oldest', label: 'Oldest', icon: History },
  { key: 'random', label: 'Random', icon: Shuffle },
]

export default function FilterBar() {
  const { filter, setFilter, sort, setSort, layout, setLayout } = useStore()
  const [sortOpen, setSortOpen] = useState(false)
  const dropdownRef = useRef(null)

  const filters = [
    { key: 'all', label: 'All', icon: Layers },
    { key: 'video', label: 'Videos', icon: Film },
    { key: 'image', label: 'Photos', icon: ImageIcon },
  ]

  const currentSort = SORTS.find((s) => s.key === sort) || SORTS[0]

  useEffect(() => {
    if (!sortOpen) return
    const onPointerDown = (e) => {
      if (dropdownRef.current && !dropdownRef.current.contains(e.target)) {
        setSortOpen(false)
      }
    }
    const onKeyDown = (e) => {
      if (e.key === 'Escape') setSortOpen(false)
    }
    document.addEventListener('mousedown', onPointerDown)
    document.addEventListener('touchstart', onPointerDown, { passive: true })
    window.addEventListener('keydown', onKeyDown)
    return () => {
      document.removeEventListener('mousedown', onPointerDown)
      document.removeEventListener('touchstart', onPointerDown)
      window.removeEventListener('keydown', onKeyDown)
    }
  }, [sortOpen])

  return (
    <div className="flex flex-wrap items-center justify-between gap-3 py-3 mb-5">
      {/* Apple Segmented Control */}
      <div className="inline-flex items-center p-1 rounded-full bg-black/[0.05] dark:bg-white/[0.07] border border-black/[0.04] dark:border-white/[0.06]">
        {filters.map(({ key, label, icon: Icon }) => {
          const active = filter === key
          return (
            <button
              key={key}
              onClick={() => setFilter(key)}
              className={`relative flex items-center gap-1.5 px-3.5 py-1.5 rounded-full text-xs font-medium tracking-tight transition-colors ${
                active
                  ? 'text-[#1d1d1f] dark:text-white'
                  : 'text-[#6e6e73] dark:text-[#98989d] hover:text-[#1d1d1f] dark:hover:text-white'
              }`}
            >
              {active && (
                <motion.span
                  layoutId="filter-pill"
                  transition={{ type: 'spring', stiffness: 480, damping: 36 }}
                  className="absolute inset-0 rounded-full bg-white dark:bg-[#2c2c2e] shadow-[0_1px_4px_rgba(0,0,0,0.08)] dark:shadow-[0_1px_6px_rgba(0,0,0,0.45)] border border-black/[0.05] dark:border-white/[0.1]"
                />
              )}
              <span className="relative z-10 flex items-center gap-1.5">
                <Icon size={13} />
                <span>{label}</span>
              </span>
            </button>
          )
        })}
      </div>

      {/* Sort & Grid Density Controls */}
      <div className="flex items-center gap-2">
        <div ref={dropdownRef} className="relative">
          <button
            type="button"
            onClick={() => setSortOpen((o) => !o)}
            aria-haspopup="listbox"
            aria-expanded={sortOpen}
            className={`inline-flex items-center gap-2 h-9 pl-3 pr-2.5 rounded-full border text-xs font-medium transition-all duration-150 cursor-pointer ${
              sortOpen
                ? 'bg-white dark:bg-[#1c1c1e] border-black/25 dark:border-white/30 shadow-[0_4px_16px_rgba(0,0,0,0.08)] dark:shadow-[0_4px_20px_rgba(0,0,0,0.5)] text-[#1d1d1f] dark:text-white'
                : 'bg-white dark:bg-[#1c1c1e] border-black/[0.07] dark:border-white/[0.08] hover:border-black/20 dark:hover:border-white/20 shadow-[0_1px_3px_rgba(0,0,0,0.04)] dark:shadow-none text-[#1d1d1f] dark:text-[#f5f5f7]'
            }`}
          >
            <ArrowUpDown size={12} className="text-[#86868b] shrink-0" />
            <span>{currentSort.label}</span>
            <ChevronDown
              size={13}
              className={`text-[#86868b] transition-transform duration-150 ${sortOpen ? 'rotate-180' : ''}`}
            />
          </button>

          <AnimatePresence>
            {sortOpen && (
              <motion.div
                initial={{ opacity: 0, y: -6, scale: 0.97 }}
                animate={{ opacity: 1, y: 0, scale: 1 }}
                exit={{ opacity: 0, y: -4, scale: 0.98 }}
                transition={{ duration: 0.14, ease: 'easeOut' }}
                role="listbox"
                aria-label="Sort media"
                className="absolute right-0 top-[calc(100%+6px)] z-40 w-44 p-1.5 rounded-2xl
                           bg-white/95 dark:bg-[#1c1c1e]/95 backdrop-blur-xl
                           border border-black/[0.08] dark:border-white/[0.1]
                           shadow-[0_18px_48px_rgba(0,0,0,0.16)] dark:shadow-[0_18px_48px_rgba(0,0,0,0.7)]"
              >
                {SORTS.map(({ key, label, icon: SortIcon }) => {
                  const selected = sort === key
                  return (
                    <button
                      key={key}
                      type="button"
                      role="option"
                      aria-selected={selected}
                      onClick={() => {
                        setSort(key)
                        setSortOpen(false)
                      }}
                      className={`w-full flex items-center justify-between gap-2 px-2.5 py-2 rounded-xl text-xs transition-colors cursor-pointer ${
                        selected
                          ? 'bg-black/[0.06] dark:bg-white/[0.1] text-[#1d1d1f] dark:text-white font-semibold'
                          : 'text-[#515154] dark:text-[#aeaeb2] hover:bg-black/[0.04] dark:hover:bg-white/[0.07] hover:text-[#1d1d1f] dark:hover:text-white font-medium'
                      }`}
                    >
                      <span className="flex items-center gap-2">
                        <SortIcon size={13} className={selected ? 'text-[#1d1d1f] dark:text-white' : 'text-[#86868b]'} />
                        <span>{label}</span>
                      </span>
                      {selected && <Check size={13} className="text-[#1d1d1f] dark:text-white shrink-0" />}
                    </button>
                  )
                })}
              </motion.div>
            )}
          </AnimatePresence>
        </div>

        <div className="hidden sm:flex items-center p-1 rounded-full bg-black/[0.05] dark:bg-white/[0.07]">
          <Tooltip label="Spacious grid" position="bottom">
            <motion.button
              whileTap={{ scale: 0.94 }}
              onClick={() => setLayout('spacious')}
              className={`p-1.5 rounded-full transition-all ${
                layout === 'spacious'
                  ? 'bg-white dark:bg-[#2c2c2e] text-[#1d1d1f] dark:text-white shadow-sm'
                  : 'text-[#86868b] hover:text-[#1d1d1f] dark:hover:text-white'
              }`}
              aria-label="Spacious grid"
            >
              <LayoutGrid size={14} />
            </motion.button>
          </Tooltip>
          <Tooltip label="Compact grid" position="bottom-end">
            <motion.button
              whileTap={{ scale: 0.94 }}
              onClick={() => setLayout('compact')}
              className={`p-1.5 rounded-full transition-all ${
                layout === 'compact'
                  ? 'bg-white dark:bg-[#2c2c2e] text-[#1d1d1f] dark:text-white shadow-sm'
                  : 'text-[#86868b] hover:text-[#1d1d1f] dark:hover:text-white'
              }`}
              aria-label="Compact grid"
            >
              <Rows3 size={14} />
            </motion.button>
          </Tooltip>
        </div>
      </div>
    </div>
  )
}
