import { useState } from 'react'
import { motion, AnimatePresence } from 'framer-motion'

const POSITION_STYLES = {
  top: {
    container: 'bottom-full left-1/2 -translate-x-1/2 mb-2',
    initial: { opacity: 0, scale: 0.94, y: 4 },
    animate: { opacity: 1, scale: 1, y: 0 },
  },
  bottom: {
    container: 'top-full left-1/2 -translate-x-1/2 mt-2',
    initial: { opacity: 0, scale: 0.94, y: -4 },
    animate: { opacity: 1, scale: 1, y: 0 },
  },
  'bottom-end': {
    container: 'top-full right-0 mt-2',
    initial: { opacity: 0, scale: 0.94, y: -4 },
    animate: { opacity: 1, scale: 1, y: 0 },
  },
  'bottom-start': {
    container: 'top-full left-0 mt-2',
    initial: { opacity: 0, scale: 0.94, y: -4 },
    animate: { opacity: 1, scale: 1, y: 0 },
  },
  left: {
    container: 'right-full top-1/2 -translate-y-1/2 mr-2',
    initial: { opacity: 0, scale: 0.94, x: 4 },
    animate: { opacity: 1, scale: 1, x: 0 },
  },
  right: {
    container: 'left-full top-1/2 -translate-y-1/2 ml-2',
    initial: { opacity: 0, scale: 0.94, x: -4 },
    animate: { opacity: 1, scale: 1, x: 0 },
  },
}

export default function Tooltip({ label, position = 'bottom', children, className = '' }) {
  const [open, setOpen] = useState(false)

  if (!label) return children

  const pos = POSITION_STYLES[position] || POSITION_STYLES.bottom

  return (
    <div
      className={`relative inline-flex items-center ${className}`}
      onMouseEnter={() => setOpen(true)}
      onMouseLeave={() => setOpen(false)}
      onClick={() => setOpen(false)}
      onBlur={() => setOpen(false)}
    >
      {children}
      <AnimatePresence>
        {open && (
          <motion.div
            role="tooltip"
            initial={pos.initial}
            animate={pos.animate}
            exit={pos.initial}
            transition={{ duration: 0.14, ease: 'easeOut' }}
            className={`pointer-events-none absolute z-[120] whitespace-nowrap rounded-full px-3 py-1 text-[11px] font-medium bg-white/95 dark:bg-[#1c1c1e]/95 backdrop-blur-xl border border-black/[0.08] dark:border-white/[0.1] shadow-lg text-[#1d1d1f] dark:text-white ${pos.container}`}
          >
            {label}
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  )
}
