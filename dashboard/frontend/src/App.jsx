import { Component, useEffect } from 'react'
import { BrowserRouter, Routes, Route, Link, useLocation } from 'react-router-dom'
import GalleryPage from '@/pages/GalleryPage'
import ReelsPage from '@/pages/ReelsPage'
import ViewPage from '@/pages/ViewPage'
import VisitorsPage from '@/pages/VisitorsPage'
import Navbar from '@/components/layout/Navbar'
import Footer from '@/components/layout/Footer'
import Toast from '@/components/ui/Toast'
import { useLiveSync } from '@/hooks/useHealth'
import useStore from '@/store/useStore'

class RouteErrorBoundary extends Component {
  constructor(props) {
    super(props)
    this.state = { hasError: false }
  }

  static getDerivedStateFromError() {
    return { hasError: true }
  }

  componentDidUpdate(prevProps) {
    if (this.state.hasError && prevProps.resetKey !== this.props.resetKey) {
      this.setState({ hasError: false })
    }
  }

  render() {
    if (this.state.hasError) {
      return (
        <div className="min-h-screen bg-[#f5f5f7] dark:bg-black text-[#1d1d1f] dark:text-[#f5f5f7] flex flex-col items-center justify-center px-4 text-center">
          <h1 className="text-xl font-semibold">Something went wrong</h1>
          <p className="text-sm text-[#6e6e73] dark:text-[#86868b] mt-1">
            Please refresh or return to Discover.
          </p>
          <a
            href="/"
            className="mt-5 px-5 py-2 rounded-full bg-[#0071e3] text-white text-xs font-medium"
          >
            Back to Discover
          </a>
        </div>
      )
    }
    return this.props.children
  }
}

function NotFoundPage() {
  return (
    <div className="min-h-screen bg-[#f5f5f7] dark:bg-black text-[#1d1d1f] dark:text-[#f5f5f7] flex flex-col relative overflow-x-hidden transition-colors duration-300">
      <Navbar />
      <main className="flex-1 flex flex-col items-center justify-center px-4 text-center pt-28 relative z-10">
        <div className="p-8 rounded-3xl bg-white dark:bg-[#161618] border border-black/[0.06] dark:border-white/[0.08] shadow-sm max-w-md w-full">
          <span className="text-6xl font-bold tracking-tight text-[#1d1d1f] dark:text-white">404</span>
          <h1 className="text-xl font-semibold text-[#1d1d1f] dark:text-white mt-3">Page Not Found</h1>
          <p className="text-sm text-[#86868b] dark:text-[#98989d] mt-1">
            The page you requested does not exist on AfterDark.
          </p>
          <Link
            to="/"
            className="inline-block mt-6 px-6 py-2.5 rounded-full bg-[#1d1d1f] dark:bg-white text-white dark:text-[#1d1d1f] text-xs font-semibold hover:opacity-90 transition-opacity"
          >
            Back to Discover
          </Link>
        </div>
      </main>
      <Footer />
    </div>
  )
}

function AppRoutes() {
  const location = useLocation()

  useEffect(() => {
    window.scrollTo({ top: 0, behavior: 'instant' })
  }, [location.pathname])

  return (
    <RouteErrorBoundary resetKey={location.pathname}>
      <Routes>
        <Route path="/" element={<GalleryPage mode="discover" />} />
        <Route path="/trending" element={<GalleryPage mode="trending" />} />
        <Route path="/reels" element={<ReelsPage />} />
        <Route path="/liked" element={<GalleryPage mode="liked" />} />
        <Route path="/watch/:id" element={<ViewPage />} />
        <Route path="/watch/:id/*" element={<ViewPage />} />
        <Route path="/view/:id" element={<ViewPage />} />
        <Route path="/view/:id/*" element={<ViewPage />} />
        <Route path="/video/:id" element={<ViewPage />} />
        <Route path="/video/:id/*" element={<ViewPage />} />
        <Route path="/visitors" element={<VisitorsPage />} />
        <Route path="/analytics" element={<VisitorsPage />} />
        <Route path="/admin" element={<VisitorsPage />} />
        <Route path="*" element={<NotFoundPage />} />
      </Routes>
    </RouteErrorBoundary>
  )
}

export default function App() {
  const theme = useStore((s) => s.theme) || 'light'
  useLiveSync()

  useEffect(() => {
    document.documentElement.classList.toggle('dark', theme === 'dark')
  }, [theme])

  useEffect(() => {
    const handleContextMenu = (e) => {
      e.preventDefault()
    }

    const handleKeyDown = (e) => {
      const key = e.key?.toUpperCase()
      const isDevTools =
        e.key === 'F12' ||
        (e.ctrlKey && e.shiftKey && (key === 'I' || key === 'J' || key === 'C')) ||
        (e.ctrlKey && (key === 'U' || key === 'S')) ||
        (e.metaKey && e.altKey && (key === 'I' || key === 'J' || key === 'C' || key === 'U' || key === 'S'))

      if (isDevTools) {
        e.preventDefault()
      }
    }

    document.addEventListener('contextmenu', handleContextMenu)
    document.addEventListener('keydown', handleKeyDown)
    return () => {
      document.removeEventListener('contextmenu', handleContextMenu)
      document.removeEventListener('keydown', handleKeyDown)
    }
  }, [])

  useEffect(() => {
    if (window.Telegram && window.Telegram.WebApp) {
      try {
        const tg = window.Telegram.WebApp
        tg.ready()
        tg.expand()
        document.documentElement.style.setProperty('--tg-theme-bg-color', tg.backgroundColor || '#000000')
      } catch (e) {
        console.warn('Telegram WebApp init failed:', e)
      }
    }
  }, [])

  return (
    <BrowserRouter>
      <AppRoutes />
      <Toast />
    </BrowserRouter>
  )
}
