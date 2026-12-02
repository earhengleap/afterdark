import { useEffect } from 'react'
import { CheckCircle2, AlertCircle, AlertTriangle, Info, X } from 'lucide-react'
import { AnimatePresence, motion } from 'framer-motion'
import useStore from '@/store/useStore'

const ICONS = {
  success: CheckCircle2,
  error: AlertCircle,
  warning: AlertTriangle,
  info: Info,
}

const ACCENTS = {
  success: 'text-emerald-500',
  error: 'text-rose-500',
  warning: 'text-amber-500',
  info: 'text-[#1d1d1f] dark:text-white',
}

function ToastItem({ toast, onRemove }) {
  const Icon = ICONS[toast.type] || Info

  useEffect(() => {
    const timer = setTimeout(() => onRemove(toast.id), 4000)
    return () => clearTimeout(timer)
  }, [toast.id, onRemove])

  return (
    <motion.div
      initial={{ opacity: 0, y: 16, scale: 0.96 }}
      animate={{ opacity: 1, y: 0, scale: 1 }}
      exit={{ opacity: 0, y: 12, scale: 0.96 }}
      transition={{ duration: 0.2 }}
      className="flex items-center gap-2.5 px-4 py-2.5 rounded-2xl
                 bg-white/90 dark:bg-[#1c1c1e]/90 backdrop-blur-2xl
                 border border-black/[0.08] dark:border-white/[0.1]
                 shadow-xl shadow-black/15 dark:shadow-black/50
                 text-xs font-medium text-[#1d1d1f] dark:text-white"
    >
      <Icon size={15} className={ACCENTS[toast.type] || ACCENTS.info} />
      <span>{toast.message}</span>
      <button
        type="button"
        onClick={() => onRemove(toast.id)}
        className="ml-1 p-0.5 rounded-full text-[#86868b] hover:text-[#1d1d1f] dark:hover:text-white transition-colors cursor-pointer"
      >
        <X size={13} />
      </button>
    </motion.div>
  )
}

export default function Toast() {
  const { toasts, removeToast } = useStore()

  return (
    <div className="fixed bottom-5 right-5 z-[110] flex flex-col gap-2 items-end pointer-events-none">
      <AnimatePresence>
        {toasts.map((toast) => (
          <div key={toast.id} className="pointer-events-auto">
            <ToastItem toast={toast} onRemove={removeToast} />
          </div>
        ))}
      </AnimatePresence>
    </div>
  )
}
