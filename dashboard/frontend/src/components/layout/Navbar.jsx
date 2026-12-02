import { useState, useRef, useCallback, useEffect } from 'react'
import { Link, useLocation, useNavigate } from 'react-router-dom'
import { Search, X, Sun, Moon, Play, Clock, CornerDownLeft } from 'lucide-react'
import { motion, AnimatePresence } from 'framer-motion'
import Tooltip from '@/components/ui/Tooltip'
import useStore from '@/store/useStore'

const RECENT_KEY = 'afterdark_recent_searches'
const MAX_RECENT = 6

function loadRecent() {
  try {
    const raw = JSON.parse(localStorage.getItem(RECENT_KEY) || '[]')
    return Array.isArray(raw) ? raw.filter((x) => typeof x === 'string').slice(0, MAX_RECENT) : []
  } catch {
    return []
  }
}

function saveRecent(list) {
  try {
    localStorage.setItem(RECENT_KEY, JSON.stringify(list.slice(0, MAX_RECENT)))
  } catch {}
}

const isMac = typeof navigator !== 'undefined' && /mac/i.test(navigator.platform || '')

function SearchPanel({ recent, query, activeIndex, onPick, onRemove, onClearAll }) {
  const q = query.trim()
  const rows = []
  if (q) rows.push({ type: 'query', value: q })
  recent
    .filter((r) => !q || (r.toLowerCase().includes(q.toLowerCase()) && r.toLowerCase() !== q.toLowerCase()))
    .forEach((r) => rows.push({ type: 'recent', value: r }))

  if (!rows.length) {
    return (
      <div className="px-4 py-5 text-center text-xs text-[#86868b] dark:text-[#98989d]">
        Type to search titles, captions and files
      </div>
    )
  }

  const hasRecent = rows.some((r) => r.type === 'recent')

  return (
    <div className="py-1.5">
      {hasRecent && (
        <div className="flex items-center justify-between px-4 pt-1.5 pb-1">
          <span className="text-[10.5px] font-semibold uppercase tracking-wider text-[#86868b] dark:text-[#98989d]">
            {q ? 'Matching recent' : 'Recent'}
          </span>
          {!q && (
            <button
              type="button"
              onMouseDown={(e) => e.preventDefault()}
              onClick={onClearAll}
              className="text-[11px] font-medium text-[#86868b] hover:text-[#1d1d1f] dark:hover:text-white transition-colors"
            >
              Clear all
            </button>
          )}
        </div>
      )}
      <ul role="listbox">
        {rows.map((row, i) => {
          const active = i === activeIndex
          return (
            <li key={`${row.type}-${row.value}`} role="option" aria-selected={active}>
              <div
                onMouseDown={(e) => e.preventDefault()}
                onClick={() => onPick(row.value)}
                className={`group mx-1.5 flex items-center gap-3 px-3 py-2 rounded-xl cursor-pointer transition-colors ${
                  active ? 'bg-black/[0.06] dark:bg-white/[0.1]' : 'hover:bg-black/[0.04] dark:hover:bg-white/[0.07]'
                }`}
              >
                {row.type === 'query' ? (
                  <Search size={14} className="shrink-0 text-[#1d1d1f] dark:text-white" />
                ) : (
                  <Clock size={14} className="shrink-0 text-[#86868b]" />
                )}
                <span className="flex-1 min-w-0 truncate text-[13px] text-[#1d1d1f] dark:text-[#f5f5f7]">
                  {row.type === 'query' ? (
                    <>Search for <span className="font-semibold">“{row.value}”</span></>
                  ) : (
                    row.value
                  )}
                </span>
                {row.type === 'query' ? (
                  <CornerDownLeft size={13} className="shrink-0 text-[#86868b]" />
                ) : (
                  <button
                    type="button"
                    onMouseDown={(e) => e.preventDefault()}
                    onClick={(e) => {
                      e.stopPropagation()
                      onRemove(row.value)
                    }}
                    className="shrink-0 w-5 h-5 rounded-full flex items-center justify-center text-[#86868b] opacity-0 group-hover:opacity-100 hover:bg-black/10 dark:hover:bg-white/15 hover:text-[#1d1d1f] dark:hover:text-white transition-all"
                    aria-label={`Remove ${row.value} from recent searches`}
                  >
                    <X size={11} />
                  </button>
                )}
              </div>
            </li>
          )
        })}
      </ul>
    </div>
  )
}

export default function Navbar() {
  const location = useLocation()
  const navigate = useNavigate()
  const { search, setSearch, theme, toggleTheme } = useStore()

  const [localSearch, setLocalSearch] = useState(search)
  const [focused, setFocused] = useState(false)
  const [activeIndex, setActiveIndex] = useState(-1)
  const [recent, setRecent] = useState(loadRecent)
  const [mobileSearchOpen, setMobileSearchOpen] = useState(false)
  const searchRef = useRef(null)
  const mobileSearchRef = useRef(null)
  const debounceRef = useRef(null)

  // Keep the box in sync if the store search is cleared elsewhere (e.g. "Reset" in empty state)
  useEffect(() => {
    setLocalSearch(search)
  }, [search])

  // Global shortcuts: "/" or Ctrl/Cmd+K focuses search, Escape blurs
  useEffect(() => {
    const onKey = (e) => {
      const tag = (e.target?.tagName || '').toLowerCase()
      const typing = tag === 'input' || tag === 'textarea' || e.target?.isContentEditable
      const isCmdK = (e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k'
      if (isCmdK || (e.key === '/' && !typing)) {
        e.preventDefault()
        if (window.matchMedia('(min-width: 768px)').matches) {
          searchRef.current?.focus()
          searchRef.current?.select()
        } else {
          setMobileSearchOpen(true)
          setTimeout(() => mobileSearchRef.current?.focus(), 30)
        }
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])

  useEffect(() => () => clearTimeout(debounceRef.current), [])

  const applySearch = useCallback((val) => {
    clearTimeout(debounceRef.current)
    setSearch(val)
    if (val && location.pathname !== '/' && location.pathname !== '/trending' && location.pathname !== '/liked') {
      navigate('/')
    }
  }, [setSearch, location.pathname, navigate])

  const handleSearchChange = useCallback((val) => {
    setLocalSearch(val)
    setActiveIndex(-1)
    clearTimeout(debounceRef.current)
    debounceRef.current = setTimeout(() => setSearch(val), 200)
  }, [setSearch])

  const commitRecent = useCallback((val) => {
    const v = val.trim()
    if (!v) return
    setRecent((prev) => {
      const next = [v, ...prev.filter((x) => x.toLowerCase() !== v.toLowerCase())].slice(0, MAX_RECENT)
      saveRecent(next)
      return next
    })
  }, [])

  const submitSearch = useCallback((val) => {
    const v = (val ?? localSearch).trim()
    setLocalSearch(v)
    applySearch(v)
    commitRecent(v)
    setActiveIndex(-1)
    searchRef.current?.blur()
    mobileSearchRef.current?.blur()
  }, [localSearch, applySearch, commitRecent])

  const removeRecent = useCallback((val) => {
    setRecent((prev) => {
      const next = prev.filter((x) => x !== val)
      saveRecent(next)
      return next
    })
  }, [])

  const clearAllRecent = useCallback(() => {
    setRecent([])
    saveRecent([])
  }, [])

  const clearSearch = () => {
    setLocalSearch('')
    applySearch('')
    setActiveIndex(-1)
    ;(mobileSearchOpen ? mobileSearchRef : searchRef).current?.focus()
  }

  // Rows shown in the panel (mirrors SearchPanel) for keyboard navigation
  const panelRows = (() => {
    const q = localSearch.trim()
    const rows = []
    if (q) rows.push(q)
    recent
      .filter((r) => !q || (r.toLowerCase().includes(q.toLowerCase()) && r.toLowerCase() !== q.toLowerCase()))
      .forEach((r) => rows.push(r))
    return rows
  })()

  const handleKeyDown = (e) => {
    if (e.key === 'ArrowDown') {
      e.preventDefault()
      setActiveIndex((i) => (panelRows.length ? (i + 1) % panelRows.length : -1))
    } else if (e.key === 'ArrowUp') {
      e.preventDefault()
      setActiveIndex((i) => (panelRows.length ? (i <= 0 ? panelRows.length - 1 : i - 1) : -1))
    } else if (e.key === 'Enter') {
      e.preventDefault()
      submitSearch(activeIndex >= 0 ? panelRows[activeIndex] : localSearch)
    } else if (e.key === 'Escape') {
      if (localSearch) {
        clearSearch()
      } else {
        e.currentTarget.blur()
      }
      if (mobileSearchOpen && !localSearch) setMobileSearchOpen(false)
    }
  }

  const navItems = [
    { to: '/', label: 'Discover', active: location.pathname === '/' },
    { to: '/trending', label: 'Trending', active: location.pathname === '/trending' },
    { to: '/reels', label: 'Reels', active: location.pathname === '/reels' },
    { to: '/liked', label: 'Liked', active: location.pathname === '/liked' },
  ]

  const isDark = (theme || 'light') === 'dark'
  const showPanel = focused

  return (
    <header className="fixed top-0 inset-x-0 z-50 bg-white/80 dark:bg-[#0c0c0e]/80 backdrop-blur-xl backdrop-saturate-150 border-b border-black/[0.06] dark:border-white/[0.08] transition-colors duration-200">
      <div className="max-w-[1680px] mx-auto px-4 sm:px-6 h-16 flex items-center justify-between gap-4">
        {/* Left: Brand Mark */}
        <div className="shrink-0 flex items-center gap-6">
          <Link to="/" className="flex items-center gap-2.5 select-none group">
            <div className="w-8 h-8 rounded-xl bg-[#1d1d1f] dark:bg-white text-white dark:text-black flex items-center justify-center shadow-sm group-hover:scale-105 transition-transform duration-150">
              <Play size={14} className="fill-current ml-0.5" />
            </div>
            <span className="font-semibold text-[17px] tracking-tight text-[#1d1d1f] dark:text-[#f5f5f7]">
              AfterDark
            </span>
          </Link>

          {/* Desktop Segmented Nav */}
          <nav className="hidden lg:flex items-center p-1 rounded-full bg-black/[0.05] dark:bg-white/[0.08] border border-black/[0.04] dark:border-white/[0.06]">
            {navItems.map(({ to, label, active }) => (
              <Link
                key={to}
                to={to}
                className={`relative px-4 py-1.5 rounded-full text-[13px] font-medium tracking-tight transition-colors ${
                  active
                    ? 'text-[#1d1d1f] dark:text-white'
                    : 'text-[#6e6e73] dark:text-[#98989d] hover:text-[#1d1d1f] dark:hover:text-white'
                }`}
              >
                {active && (
                  <motion.span
                    layoutId="nav-pill"
                    transition={{ type: 'spring', stiffness: 480, damping: 36 }}
                    className="absolute inset-0 rounded-full bg-white dark:bg-[#2c2c2e] shadow-[0_1px_4px_rgba(0,0,0,0.08)] dark:shadow-[0_1px_6px_rgba(0,0,0,0.45)] border border-black/[0.05] dark:border-white/[0.1]"
                  />
                )}
                <span className="relative z-10">{label}</span>
              </Link>
            ))}
          </nav>
        </div>

        {/* Center/Right: Spotlight Search (expands on focus) */}
        <div className="hidden md:flex flex-1 justify-end">
          <div
            className={`relative w-full transition-[max-width] duration-200 ease-out ${
              focused ? 'max-w-xl' : 'max-w-sm'
            }`}
          >
            <div
              className={`flex items-center h-10 rounded-full border transition-all duration-150 ${
                focused
                  ? 'bg-white dark:bg-[#1c1c1e] border-black/25 dark:border-white/30 shadow-[0_6px_24px_rgba(0,0,0,0.10)] dark:shadow-[0_6px_28px_rgba(0,0,0,0.6)]'
                  : 'bg-black/[0.05] dark:bg-white/[0.08] border-transparent hover:bg-black/[0.07] dark:hover:bg-white/[0.11]'
              }`}
            >
              <Search
                size={15}
                className={`ml-3.5 shrink-0 transition-colors ${
                  focused ? 'text-[#1d1d1f] dark:text-white' : 'text-[#86868b]'
                }`}
              />
              <input
                ref={searchRef}
                type="text"
                role="combobox"
                aria-expanded={showPanel}
                aria-autocomplete="list"
                autoComplete="off"
                spellCheck={false}
                value={localSearch}
                onChange={(e) => handleSearchChange(e.target.value)}
                onFocus={() => setFocused(true)}
                onBlur={() => {
                  setFocused(false)
                  setActiveIndex(-1)
                }}
                onKeyDown={handleKeyDown}
                placeholder="Search videos, photos..."
                className="flex-1 min-w-0 h-full bg-transparent px-2.5 text-[13.5px] text-[#1d1d1f] dark:text-[#f5f5f7] placeholder-[#86868b] focus:outline-none"
              />
              {localSearch ? (
                <Tooltip label="Clear" position="bottom">
                  <motion.button
                    whileTap={{ scale: 0.9 }}
                    onMouseDown={(e) => e.preventDefault()}
                    onClick={clearSearch}
                    className="mr-2 w-6 h-6 rounded-full bg-black/10 dark:bg-white/15 text-[#6e6e73] dark:text-[#aeaeb2] hover:text-[#1d1d1f] dark:hover:text-white flex items-center justify-center transition-colors"
                    aria-label="Clear search"
                  >
                    <X size={12} />
                  </motion.button>
                </Tooltip>
              ) : (
                !focused && (
                  <kbd className="mr-3 hidden lg:inline-flex items-center gap-0.5 px-1.5 h-5 rounded-md border border-black/10 dark:border-white/15 bg-white/60 dark:bg-white/[0.06] text-[10.5px] font-medium text-[#86868b] font-sans">
                    {isMac ? '⌘' : 'Ctrl'} K
                  </kbd>
                )
              )}
            </div>

            <AnimatePresence>
              {showPanel && (
                <motion.div
                  initial={{ opacity: 0, y: -6, scale: 0.985 }}
                  animate={{ opacity: 1, y: 0, scale: 1 }}
                  exit={{ opacity: 0, y: -4, scale: 0.99 }}
                  transition={{ duration: 0.14, ease: 'easeOut' }}
                  className="absolute left-0 right-0 top-[calc(100%+8px)] rounded-2xl overflow-hidden bg-white/95 dark:bg-[#1c1c1e]/95 backdrop-blur-xl border border-black/[0.08] dark:border-white/[0.1] shadow-[0_18px_48px_rgba(0,0,0,0.16)] dark:shadow-[0_18px_48px_rgba(0,0,0,0.7)]"
                >
                  <SearchPanel
                    recent={recent}
                    query={localSearch}
                    activeIndex={activeIndex}
                    onPick={submitSearch}
                    onRemove={removeRecent}
                    onClearAll={clearAllRecent}
                  />
                  <div className="flex items-center justify-between px-4 py-2 border-t border-black/[0.06] dark:border-white/[0.08] text-[10.5px] text-[#86868b]">
                    <span>↑↓ navigate · Enter search · Esc close</span>
                    <span>Press / anywhere to search</span>
                  </div>
                </motion.div>
              )}
            </AnimatePresence>
          </div>
        </div>

        {/* Right Controls */}
        <div className="shrink-0 flex items-center gap-2">
          <Tooltip label="Search" position="bottom">
            <motion.button
              whileTap={{ scale: 0.92 }}
              onClick={() => {
                setMobileSearchOpen((v) => !v)
                setTimeout(() => mobileSearchRef.current?.focus(), 60)
              }}
              className="md:hidden w-9 h-9 rounded-full bg-black/[0.05] dark:bg-white/[0.08] text-[#1d1d1f] dark:text-[#f5f5f7] flex items-center justify-center transition-colors"
              aria-label="Toggle search"
            >
              <Search size={15} />
            </motion.button>
          </Tooltip>

          <Tooltip label={isDark ? 'Switch to Light' : 'Switch to Dark'} position="bottom-end">
            <motion.button
              whileTap={{ scale: 0.92 }}
              onClick={() => toggleTheme && toggleTheme()}
              className="w-9 h-9 rounded-full bg-black/[0.05] dark:bg-white/[0.08] hover:bg-black/[0.09] dark:hover:bg-white/[0.14] text-[#1d1d1f] dark:text-[#f5f5f7] flex items-center justify-center transition-colors"
              aria-label="Toggle theme"
            >
              {isDark ? <Sun size={16} /> : <Moon size={16} />}
            </motion.button>
          </Tooltip>
        </div>
      </div>

      {/* Animated Mobile Search Bar */}
      <AnimatePresence initial={false}>
        {mobileSearchOpen && (
          <motion.div
            initial={{ opacity: 0, height: 0 }}
            animate={{ opacity: 1, height: 'auto' }}
            exit={{ opacity: 0, height: 0 }}
            transition={{ duration: 0.18, ease: 'easeOut' }}
            className="md:hidden overflow-hidden border-t border-black/[0.06] dark:border-white/[0.08]"
          >
            <div className="px-4 py-2.5 space-y-2.5">
              <div className="flex items-center h-10 rounded-full bg-black/[0.05] dark:bg-white/[0.08] focus-within:bg-white dark:focus-within:bg-[#1c1c1e] border border-transparent focus-within:border-black/25 dark:focus-within:border-white/30 transition-all">
                <Search size={15} className="ml-3.5 shrink-0 text-[#86868b]" />
                <input
                  ref={mobileSearchRef}
                  type="search"
                  enterKeyHint="search"
                  autoComplete="off"
                  spellCheck={false}
                  value={localSearch}
                  onChange={(e) => handleSearchChange(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter') {
                      e.preventDefault()
                      submitSearch(localSearch)
                      setMobileSearchOpen(false)
                    } else if (e.key === 'Escape') {
                      clearSearch()
                      setMobileSearchOpen(false)
                    }
                  }}
                  placeholder="Search videos, photos..."
                  className="flex-1 min-w-0 h-full bg-transparent px-2.5 text-[14px] text-[#1d1d1f] dark:text-[#f5f5f7] placeholder-[#86868b] focus:outline-none [&::-webkit-search-cancel-button]:hidden"
                />
                {localSearch && (
                  <button
                    onClick={clearSearch}
                    className="mr-2 w-6 h-6 rounded-full bg-black/10 dark:bg-white/15 text-[#6e6e73] dark:text-[#aeaeb2] flex items-center justify-center"
                    aria-label="Clear search"
                  >
                    <X size={12} />
                  </button>
                )}
              </div>

              {recent.length > 0 && !localSearch && (
                <div className="flex items-center gap-2 overflow-x-auto no-scrollbar -mx-1 px-1">
                  {recent.map((r) => (
                    <button
                      key={r}
                      onClick={() => {
                        submitSearch(r)
                        setMobileSearchOpen(false)
                      }}
                      className="shrink-0 inline-flex items-center gap-1.5 px-3 h-7 rounded-full bg-black/[0.05] dark:bg-white/[0.08] text-xs text-[#1d1d1f] dark:text-[#f5f5f7]"
                    >
                      <Clock size={11} className="text-[#86868b]" />
                      {r}
                    </button>
                  ))}
                </div>
              )}
            </div>
          </motion.div>
        )}
      </AnimatePresence>

      {/* Mobile Segmented Nav Strip */}
      <div className="lg:hidden border-t border-black/[0.05] dark:border-white/[0.06] px-4 py-2 flex items-center justify-center">
        <div className="flex items-center p-1 rounded-full bg-black/[0.05] dark:bg-white/[0.08] w-full max-w-sm">
          {navItems.map(({ to, label, active }) => (
            <Link
              key={to}
              to={to}
              className={`relative flex-1 text-center py-1.5 rounded-full text-xs font-medium transition-colors ${
                active
                  ? 'text-[#1d1d1f] dark:text-white'
                  : 'text-[#6e6e73] dark:text-[#98989d]'
              }`}
            >
              {active && (
                <motion.span
                  layoutId="mobile-nav-pill"
                  transition={{ type: 'spring', stiffness: 480, damping: 36 }}
                  className="absolute inset-0 rounded-full bg-white dark:bg-[#2c2c2e] shadow-sm"
                />
              )}
              <span className="relative z-10">{label}</span>
            </Link>
          ))}
        </div>
      </div>
    </header>
  )
}
