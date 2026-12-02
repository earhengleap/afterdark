const SIZES = {
  sm: 'w-4 h-4 border-2',
  md: 'w-6 h-6 border-2',
  lg: 'w-8 h-8 border-2',
}

export default function Spinner({ size = 'md', className = '' }) {
  return (
    <div
      role="status"
      aria-label="Loading"
      className={`rounded-full border-black/20 dark:border-white/25 border-t-[#1d1d1f] dark:border-t-white animate-spin ${SIZES[size] || SIZES.md} ${className}`}
    />
  )
}
