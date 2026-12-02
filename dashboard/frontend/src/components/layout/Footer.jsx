import { Link } from 'react-router-dom'

export default function Footer() {
  return (
    <footer className="border-t border-black/[0.06] dark:border-white/[0.08] bg-[#f5f5f7] dark:bg-black mt-16 transition-colors duration-200">
      <div className="max-w-[1680px] mx-auto px-4 sm:px-6 py-7 flex flex-col sm:flex-row items-center justify-between gap-4 text-xs text-[#86868b]">
        <div className="flex items-center gap-2">
          <span className="font-semibold text-[#1d1d1f] dark:text-[#f5f5f7]">AfterDark</span>
          <span>·</span>
          <span>Stream &amp; Discover</span>
        </div>
        <div className="flex items-center gap-6 font-medium">
          <Link to="/" className="hover:text-[#1d1d1f] dark:hover:text-white transition-colors">Discover</Link>
          <Link to="/trending" className="hover:text-[#1d1d1f] dark:hover:text-white transition-colors">Trending</Link>
          <Link to="/liked" className="hover:text-[#1d1d1f] dark:hover:text-white transition-colors">Liked</Link>
        </div>
      </div>
    </footer>
  )
}
