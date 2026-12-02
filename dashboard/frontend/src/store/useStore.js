import { create } from 'zustand'

let toastIdCounter = 0

const useStore = create((set, get) => ({
  // Data
  items: [],
  totalCount: 0,
  engagementTotals: { total_views: 0, total_likes: 0, total_comments: 0 },
  mediaStats: { total: 0, videos: 0, images: 0 },
  hasMore: true,
  loading: false,
  syncing: false,
  generatingAI: false,
  health: null,
  liveVersion: 0,

  // Theme
  theme: (typeof localStorage !== 'undefined' && localStorage.getItem('afterdark_theme')) || 'light',

  // Filters
  filter: 'all',
  sort: 'newest',
  randomSeed: String(Date.now()),
  search: '',
  likedOnly: false,
  layout: 'spacious',

  // Viewer
  viewerOpen: false,
  viewerIndex: -1,

  // Toast
  toasts: [],

  // --- Data actions ---
  setItems: (items, totalCount) =>
    set({ items, totalCount, hasMore: items.length < totalCount }),

  appendItems: (newItems) =>
    set((state) => {
      const seen = new Set(state.items.map((x) => x.message_id))
      const uniqueNew = newItems.filter((x) => !seen.has(x.message_id))
      const merged = [...state.items, ...uniqueNew]
      return { items: merged, hasMore: merged.length < state.totalCount }
    }),

  mergeFreshTopItems: (freshItems, totalCount) =>
    set((state) => {
      if (!state.items.length) {
        return { items: freshItems, totalCount, hasMore: freshItems.length < totalCount }
      }
      const freshById = new Map(freshItems.map((x) => [x.message_id, x]))
      const existingIds = new Set(state.items.map((x) => x.message_id))
      const brandNew = freshItems.filter((x) => !existingIds.has(x.message_id))
      const updatedExisting = state.items.map((oldItem) => {
        const fresh = freshById.get(oldItem.message_id)
        return fresh ? { ...oldItem, ...fresh } : oldItem
      })
      const merged = [...brandNew, ...updatedExisting]
      const effectiveTotal = Math.max(totalCount ?? merged.length, merged.length)
      return {
        items: merged,
        totalCount: effectiveTotal,
        hasMore: merged.length < effectiveTotal,
      }
    }),

  updateItemThumb: (messageId, thumbUrl) =>
    set((state) => {
      if (!thumbUrl) return state
      let changed = false
      const nextItems = state.items.map((item) => {
        if (Number(item.message_id) === Number(messageId) && item.thumb_url !== thumbUrl) {
          changed = true
          return { ...item, thumb_url: thumbUrl, thumb_unavailable: false }
        }
        return item
      })
      return changed ? { items: nextItems } : state
    }),

  bumpLiveVersion: () => set((state) => ({ liveVersion: state.liveVersion + 1 })),

  setLoading: (loading) => set({ loading }),
  setSyncing: (syncing) => set({ syncing }),
  setGeneratingAI: (generatingAI) => set({ generatingAI }),
  setHealth: (health) => set({ health }),
  setTotalCount: (totalCount) => set({ totalCount }),
  setEngagementTotals: (engagementTotals) => set({ engagementTotals }),
  setMediaStats: (mediaStats) => set({ mediaStats }),

  // --- Theme actions ---
  toggleTheme: () =>
    set((state) => {
      const next = state.theme === 'dark' ? 'light' : 'dark'
      if (typeof localStorage !== 'undefined') {
        localStorage.setItem('afterdark_theme', next)
      }
      if (typeof document !== 'undefined') {
        document.documentElement.classList.toggle('dark', next === 'dark')
      }
      return { theme: next }
    }),

  // --- Filter actions ---
  setFilter: (filter) => set({ filter, items: [], hasMore: true }),
  setSort: (sort) =>
    set((state) => ({
      sort,
      randomSeed: sort === 'random' ? String(Date.now()) : state.randomSeed,
      items: [],
      hasMore: true,
    })),
  setSearch: (search) => set({ search, items: [], hasMore: true }),
  setLikedOnly: (likedOnly) => set({ likedOnly, items: [], hasMore: true }),
  applyGalleryMode: (mode) =>
    set((state) => {
      const targetLikedOnly = mode === 'liked'
      const targetSort = mode === 'trending' ? 'views' : 'newest'
      if (state.likedOnly === targetLikedOnly && state.sort === targetSort) {
        return state
      }
      return {
        likedOnly: targetLikedOnly,
        sort: targetSort,
        items: [],
        hasMore: true,
      }
    }),
  setLayout: (layout) => set({ layout }),

  // --- Viewer actions ---
  openViewer: (index) => set({ viewerOpen: true, viewerIndex: index }),
  closeViewer: () => set({ viewerOpen: false, viewerIndex: -1 }),
  nextItem: () => {
    const { viewerIndex, items } = get()
    if (viewerIndex < items.length - 1) {
      set({ viewerIndex: viewerIndex + 1 })
    }
  },
  prevItem: () => {
    const { viewerIndex } = get()
    if (viewerIndex > 0) {
      set({ viewerIndex: viewerIndex - 1 })
    }
  },

  // --- Toast actions ---
  addToast: (message, type = 'info') => {
    const id = ++toastIdCounter
    set((state) => ({
      toasts: [...state.toasts, { id, message, type, createdAt: Date.now() }],
    }))
    return id
  },

  removeToast: (id) =>
    set((state) => ({
      toasts: state.toasts.filter((t) => t.id !== id),
    })),
}))

export default useStore
