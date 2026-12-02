import { useState, useEffect, useMemo } from 'react'
import { useSearchParams, Link } from 'react-router-dom'
import {
  Users, Monitor, Smartphone, Tablet, Bot,
  Globe, Clock, ArrowLeft, Lock, Eye,
  Database, Activity, RefreshCw, LogOut, FileText
} from 'lucide-react'
import { api } from '@/api/client'
import Spinner from '@/components/ui/Spinner'
import Navbar from '@/components/layout/Navbar'
import Footer from '@/components/layout/Footer'

function formatBytes(bytes) {
  if (!bytes || bytes <= 0) return '0 B'
  const units = ['B', 'KB', 'MB', 'GB', 'TB']
  const i = Math.min(Math.floor(Math.log(bytes) / Math.log(1024)), units.length - 1)
  const val = bytes / Math.pow(1024, i)
  return `${val.toFixed(i >= 2 ? 1 : 0)} ${units[i]}`
}

function formatTime(ts) {
  if (!ts) return '—'
  try {
    return new Date(ts).toLocaleString('en-US', {
      month: 'short',
      day: 'numeric',
      hour: '2-digit',
      minute: '2-digit',
      hour12: false,
    })
  } catch {
    return '—'
  }
}

function isBotVisit(v) {
  return v?.type === 'bot' || v?.device_type === 'Bot' || String(v?.page || '').startsWith('/bot/')
}

function isMediaView(v) {
  const p = String(v?.page || '')
  return p.startsWith('/view/') || p.startsWith('/watch/') || p.startsWith('/video/')
}

function KpiCard({ icon: Icon, label, value, subtext, accent = false }) {
  return (
    <div className="bg-[#141414] border border-white/[0.08] rounded-lg p-4 flex flex-col justify-between gap-3">
      <div className="flex items-center justify-between">
        <span className="text-[11px] font-semibold uppercase tracking-wider text-zinc-400">
          {label}
        </span>
        <Icon size={16} className={accent ? 'text-[#ff9000]' : 'text-zinc-500'} />
      </div>
      <div>
        <div className={`text-2xl font-bold tabular-nums tracking-tight ${accent ? 'text-[#ff9000]' : 'text-white'}`}>
          {value ?? '—'}
        </div>
        {subtext && (
          <p className="text-xs text-zinc-500 mt-1 truncate">{subtext}</p>
        )}
      </div>
    </div>
  )
}

function DeviceBar({ label, count, total, icon: Icon, highlight = false }) {
  const pct = total > 0 ? Math.round((count / total) * 100) : 0
  return (
    <div className="flex items-center gap-3">
      <Icon size={15} className={highlight ? 'text-[#ff9000] shrink-0' : 'text-zinc-400 shrink-0'} />
      <span className="text-zinc-300 text-xs font-medium w-16 shrink-0">{label}</span>
      <div className="flex-1 bg-[#0a0a0a] border border-white/[0.06] rounded-sm h-2 overflow-hidden">
        <div
          className={`h-full transition-all duration-500 ${highlight ? 'bg-[#ff9000]' : 'bg-zinc-400'}`}
          style={{ width: `${pct}%` }}
        />
      </div>
      <span className="text-zinc-400 text-xs tabular-nums w-16 text-right shrink-0">
        {count} <span className="text-zinc-600">({pct}%)</span>
      </span>
    </div>
  )
}

export default function VisitorsPage() {
  const [searchParams, setSearchParams] = useSearchParams()
  const [password, setPassword] = useState(searchParams.get('password') || '')
  const [inputPw, setInputPw] = useState('')
  const [data, setData] = useState(null)
  const [health, setHealth] = useState(null)
  const [loading, setLoading] = useState(false)
  const [refreshing, setRefreshing] = useState(false)
  const [error, setError] = useState('')
  const [logFilter, setLogFilter] = useState('all') // 'all' | 'web' | 'bot'

  useEffect(() => {
    document.title = 'Admin Dashboard — AfterDark'
  }, [])

  const fetchDashboard = async (pw, { isRefresh = false } = {}) => {
    if (isRefresh) setRefreshing(true)
    else setLoading(true)
    setError('')
    try {
      const [visitorsRes, healthRes] = await Promise.all([
        api.getVisitors(pw),
        api.getHealth().catch(() => null),
      ])
      if (visitorsRes.error || visitorsRes.detail) {
        throw new Error(visitorsRes.error || visitorsRes.detail)
      }
      setData(visitorsRes)
      if (healthRes) setHealth(healthRes)
      setPassword(pw)
      setSearchParams({ password: pw })
    } catch (err) {
      setError(err.message || 'Invalid password or server error')
      if (!isRefresh) setData(null)
    } finally {
      setLoading(false)
      setRefreshing(false)
    }
  }

  // Auto-fetch if password in URL
  useEffect(() => {
    const pw = searchParams.get('password')
    if (pw) fetchDashboard(pw)
  }, []) // eslint-disable-line react-hooks/exhaustive-deps

  const handleLock = () => {
    setPassword('')
    setInputPw('')
    setData(null)
    setError('')
    setSearchParams({})
  }

  const visits = useMemo(() => data?.visitors || [], [data])

  const analytics = useMemo(() => {
    const totalVisits = data?.total ?? visits.length
    const botVisits = visits.filter(isBotVisit)
    const webVisits = visits.filter(v => !isBotVisit(v))
    const mediaViews = visits.filter(isMediaView)

    const uniqueIps = new Set(webVisits.map(v => v.ip).filter(Boolean)).size
    const uniqueBotUsers = new Set(
      botVisits.map(v => v.tg_user_id || v.tg_username).filter(Boolean)
    ).size

    // Device counts from backend stats, with fallback from visits
    const deviceList = data?.stats?.devices || []
    const getDeviceCount = (type) =>
      deviceList.find(d => d.type?.toLowerCase() === type.toLowerCase())?.count || 0

    const desktopCount = getDeviceCount('Desktop')
    const mobileCount = getDeviceCount('Mobile')
    const tabletCount = getDeviceCount('Tablet')
    const botDeviceCount = getDeviceCount('Bot')
    const totalDevices = desktopCount + mobileCount + tabletCount + botDeviceCount || 1

    // Top pages
    const pageCounts = {}
    visits.forEach(v => {
      const p = v.page || '/'
      pageCounts[p] = (pageCounts[p] || 0) + 1
    })
    const topPages = Object.entries(pageCounts)
      .sort((a, b) => b[1] - a[1])
      .slice(0, 8)
    const maxPageHits = topPages[0]?.[1] || 1

    // Top countries
    const topCountries = (data?.stats?.top_countries || []).filter(
      c => c.country && c.country !== '?'
    ).slice(0, 5)

    return {
      totalVisits,
      botVisits,
      webVisits,
      mediaViews,
      uniqueIps,
      uniqueBotUsers,
      desktopCount,
      mobileCount,
      tabletCount,
      botDeviceCount,
      totalDevices,
      topPages,
      maxPageHits,
      topCountries,
    }
  }, [data, visits])

  const filteredVisits = useMemo(() => {
    if (logFilter === 'bot') return visits.filter(isBotVisit)
    if (logFilter === 'web') return visits.filter(v => !isBotVisit(v))
    return visits
  }, [visits, logFilter])

  // Password Gate
  if (!password || (!data && !loading)) {
    return (
      <div className="min-h-screen bg-[#0a0a0a] text-white flex flex-col">
        <Navbar />
        <main className="flex-1 flex items-center justify-center px-4 pt-20 pb-12">
          <div className="bg-[#141414] border border-white/[0.08] rounded-lg p-7 w-full max-w-sm">
            <div className="flex items-center gap-3 mb-6">
              <div className="w-10 h-10 rounded-md bg-[#ff9000]/10 border border-[#ff9000]/30 flex items-center justify-center shrink-0">
                <Lock size={18} className="text-[#ff9000]" />
              </div>
              <div>
                <h1 className="text-white font-bold text-base tracking-tight">Admin Dashboard</h1>
                <p className="text-zinc-500 text-xs">Enter access password to continue</p>
              </div>
            </div>

            <form
              onSubmit={(e) => {
                e.preventDefault()
                fetchDashboard(inputPw)
              }}
              className="flex flex-col gap-3"
            >
              <input
                type="password"
                value={inputPw}
                onChange={(e) => setInputPw(e.target.value)}
                placeholder="Password"
                autoFocus
                className="w-full h-10 px-3.5 rounded-md bg-[#0a0a0a] border border-white/[0.1] text-sm text-white placeholder-zinc-600 focus:outline-none focus:border-[#ff9000] transition-colors"
              />
              {error && (
                <p className="text-red-400 text-xs font-medium">{error}</p>
              )}
              <button
                type="submit"
                disabled={loading || !inputPw}
                className="h-10 rounded-md bg-[#ff9000] hover:bg-[#ff9e1b] text-black font-bold text-sm flex items-center justify-center gap-2 transition-colors disabled:opacity-40 disabled:cursor-not-allowed"
              >
                {loading ? <Spinner size="sm" /> : <Eye size={15} />}
                <span>Unlock Console</span>
              </button>
            </form>

            <div className="mt-5 pt-4 border-t border-white/[0.08]">
              <Link
                to="/"
                className="inline-flex items-center gap-1.5 text-zinc-500 text-xs hover:text-white transition-colors"
              >
                <ArrowLeft size={13} />
                <span>Back to Gallery</span>
              </Link>
            </div>
          </div>
        </main>
        <Footer />
      </div>
    )
  }

  // Initial loading
  if (loading && !data) {
    return (
      <div className="min-h-screen bg-[#0a0a0a] text-white flex flex-col">
        <Navbar />
        <main className="flex-1 flex items-center justify-center pt-16">
          <Spinner size="lg" />
        </main>
        <Footer />
      </div>
    )
  }

  if (!data) return null

  const mediaTotal = health?.stats?.total ?? health?.total_media
  const mediaVideos = health?.stats?.videos ?? 0
  const mediaImages = health?.stats?.images ?? 0
  const mediaBytes = health?.stats?.bytes ?? 0

  return (
    <div className="min-h-screen bg-[#0a0a0a] text-white flex flex-col">
      <Navbar />

      <main className="flex-1 pt-20 pb-12">
        <div className="max-w-7xl mx-auto px-4 sm:px-6 space-y-6">
          {/* Header Bar */}
          <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4 pb-4 border-b border-white/[0.08]">
            <div className="flex items-center gap-3">
              <Link
                to="/"
                className="p-2 rounded-md bg-[#141414] border border-white/[0.08] text-zinc-400 hover:text-white hover:border-white/[0.16] transition-colors"
                title="Back to Gallery"
              >
                <ArrowLeft size={16} />
              </Link>
              <div>
                <div className="flex items-center gap-2">
                  <h1 className="text-lg font-bold tracking-tight text-white">
                    Admin Console
                  </h1>
                  <span className="px-1.5 py-0.5 text-[10px] font-bold uppercase tracking-wider bg-[#ff9000] text-black rounded-sm">
                    Live
                  </span>
                </div>
                <p className="text-xs text-zinc-500">
                  Traffic telemetry, bot activity &amp; media library overview
                </p>
              </div>
            </div>

            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => fetchDashboard(password, { isRefresh: true })}
                disabled={refreshing}
                className="h-8 px-3 rounded-md bg-[#141414] border border-white/[0.08] hover:border-white/[0.18] text-xs font-medium text-zinc-300 hover:text-white flex items-center gap-1.5 transition-colors disabled:opacity-50"
              >
                <RefreshCw size={13} className={refreshing ? 'animate-spin text-[#ff9000]' : ''} />
                <span>Refresh</span>
              </button>
              <button
                type="button"
                onClick={handleLock}
                className="h-8 px-3 rounded-md bg-[#141414] border border-white/[0.08] hover:border-red-500/40 text-xs font-medium text-zinc-400 hover:text-red-400 flex items-center gap-1.5 transition-colors"
              >
                <LogOut size={13} />
                <span>Lock</span>
              </button>
            </div>
          </div>

          {/* KPI Summary Cards */}
          <div className="grid grid-cols-2 lg:grid-cols-4 gap-3 sm:gap-4">
            <KpiCard
              icon={Users}
              label="Total Visits"
              value={analytics.totalVisits.toLocaleString()}
              subtext={`${analytics.webVisits.length} web · ${analytics.uniqueIps} unique IPs`}
              accent
            />
            <KpiCard
              icon={Bot}
              label="Bot Actions"
              value={analytics.botVisits.length.toLocaleString()}
              subtext={
                analytics.uniqueBotUsers > 0
                  ? `${analytics.uniqueBotUsers} active Telegram users`
                  : 'Telegram bot commands'
              }
            />
            <KpiCard
              icon={Eye}
              label="Media Views"
              value={analytics.mediaViews.length.toLocaleString()}
              subtext={
                analytics.totalVisits > 0
                  ? `${Math.round((analytics.mediaViews.length / analytics.totalVisits) * 100)}% of logged traffic`
                  : 'Watch & view routes'
              }
            />
            <KpiCard
              icon={Database}
              label="Total Media"
              value={mediaTotal !== undefined ? mediaTotal.toLocaleString() : '—'}
              subtext={
                mediaTotal !== undefined
                  ? `${mediaVideos} videos · ${mediaImages} photos · ${formatBytes(mediaBytes)}`
                  : 'Health stats unavailable'
              }
            />
          </div>

          {/* Middle Grid: Device Breakdown, Top Pages, Recent Bot Actions */}
          <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
            {/* Device Breakdown */}
            <section className="bg-[#141414] border border-white/[0.08] rounded-lg p-5 flex flex-col">
              <div className="flex items-center justify-between mb-4">
                <h2 className="text-sm font-semibold text-white flex items-center gap-2">
                  <Monitor size={15} className="text-[#ff9000]" />
                  <span>Device Breakdown</span>
                </h2>
                <span className="text-[11px] text-zinc-500 tabular-nums">
                  {analytics.totalDevices} events
                </span>
              </div>
              <div className="space-y-3.5">
                <DeviceBar
                  label="Desktop"
                  count={analytics.desktopCount}
                  total={analytics.totalDevices}
                  icon={Monitor}
                  highlight={analytics.desktopCount >= analytics.mobileCount}
                />
                <DeviceBar
                  label="Mobile"
                  count={analytics.mobileCount}
                  total={analytics.totalDevices}
                  icon={Smartphone}
                  highlight={analytics.mobileCount > analytics.desktopCount}
                />
                <DeviceBar
                  label="Tablet"
                  count={analytics.tabletCount}
                  total={analytics.totalDevices}
                  icon={Tablet}
                />
                <DeviceBar
                  label="Bot API"
                  count={analytics.botDeviceCount}
                  total={analytics.totalDevices}
                  icon={Bot}
                />
              </div>

              {analytics.topCountries.length > 0 && (
                <div className="mt-6 pt-4 border-t border-white/[0.06]">
                  <div className="text-[11px] font-semibold uppercase tracking-wider text-zinc-500 mb-2.5 flex items-center gap-1.5">
                    <Globe size={12} />
                    <span>Top Regions</span>
                  </div>
                  <div className="flex flex-wrap gap-1.5">
                    {analytics.topCountries.map(({ country, count }) => (
                      <span
                        key={country}
                        className="px-2 py-1 rounded bg-[#0a0a0a] border border-white/[0.06] text-xs text-zinc-300 tabular-nums"
                      >
                        {country} <span className="text-zinc-500">{count}</span>
                      </span>
                    ))}
                  </div>
                </div>
              )}
            </section>

            {/* Top Pages */}
            <section className="bg-[#141414] border border-white/[0.08] rounded-lg p-5 flex flex-col">
              <div className="flex items-center justify-between mb-4">
                <h2 className="text-sm font-semibold text-white flex items-center gap-2">
                  <FileText size={15} className="text-[#ff9000]" />
                  <span>Top Pages</span>
                </h2>
                <span className="text-[11px] text-zinc-500">By hits</span>
              </div>

              {analytics.topPages.length > 0 ? (
                <div className="space-y-2.5">
                  {analytics.topPages.map(([page, count]) => {
                    const widthPct = Math.round((count / analytics.maxPageHits) * 100)
                    return (
                      <div key={page} className="space-y-1">
                        <div className="flex items-center justify-between gap-2 text-xs">
                          <span className="font-mono text-zinc-300 truncate" title={page}>
                            {page}
                          </span>
                          <span className="text-zinc-400 tabular-nums shrink-0 font-medium">
                            {count}
                          </span>
                        </div>
                        <div className="h-1 bg-[#0a0a0a] rounded-sm overflow-hidden">
                          <div
                            className="h-full bg-zinc-500"
                            style={{ width: `${widthPct}%` }}
                          />
                        </div>
                      </div>
                    )
                  })}
                </div>
              ) : (
                <p className="text-xs text-zinc-500 my-auto">No page data recorded.</p>
              )}
            </section>

            {/* Recent Bot Actions */}
            <section className="bg-[#141414] border border-white/[0.08] rounded-lg p-5 flex flex-col">
              <div className="flex items-center justify-between mb-4">
                <h2 className="text-sm font-semibold text-white flex items-center gap-2">
                  <Activity size={15} className="text-[#ff9000]" />
                  <span>Recent Bot Actions</span>
                </h2>
                <span className="text-[11px] text-zinc-500 tabular-nums">
                  {analytics.botVisits.length} logged
                </span>
              </div>

              {analytics.botVisits.length > 0 ? (
                <div className="divide-y divide-white/[0.06] max-h-64 overflow-y-auto pr-1">
                  {analytics.botVisits.slice(0, 12).map((bot, idx) => {
                    const actionName = bot.action || String(bot.page || '').replace('/bot/', '') || 'command'
                    const actor = bot.tg_username
                      ? `@${bot.tg_username}`
                      : bot.tg_user_id
                        ? `ID:${bot.tg_user_id}`
                        : 'Telegram User'
                    return (
                      <div key={idx} className="py-2.5 first:pt-0 last:pb-0 flex items-center justify-between gap-3">
                        <div className="min-w-0">
                          <div className="flex items-center gap-2">
                            <span className="px-1.5 py-0.5 rounded-sm bg-[#ff9000]/15 border border-[#ff9000]/30 text-[#ff9000] text-[10px] font-mono font-semibold">
                              {actionName}
                            </span>
                            <span className="text-xs text-zinc-300 truncate">{actor}</span>
                          </div>
                        </div>
                        <span className="text-[11px] text-zinc-500 tabular-nums shrink-0">
                          {formatTime(bot.ts)}
                        </span>
                      </div>
                    )
                  })}
                </div>
              ) : (
                <div className="flex-1 flex flex-col items-center justify-center py-8 text-center">
                  <Bot size={20} className="text-zinc-600 mb-2" />
                  <p className="text-xs text-zinc-500">No bot actions recorded yet.</p>
                </div>
              )}
            </section>
          </div>

          {/* Live Visitor Log Table */}
          <section className="bg-[#141414] border border-white/[0.08] rounded-lg overflow-hidden">
            <div className="px-5 py-4 border-b border-white/[0.08] flex flex-col sm:flex-row sm:items-center justify-between gap-3">
              <div className="flex items-center gap-2">
                <Clock size={15} className="text-[#ff9000]" />
                <h2 className="text-sm font-semibold text-white">Live Visitor Log</h2>
                <span className="text-xs text-zinc-500 tabular-nums">
                  ({filteredVisits.length} shown)
                </span>
              </div>

              <div className="flex items-center gap-1 bg-[#0a0a0a] border border-white/[0.08] rounded-md p-0.5 self-start sm:self-auto">
                {[
                  { id: 'all', label: 'All' },
                  { id: 'web', label: 'Web' },
                  { id: 'bot', label: 'Bot' },
                ].map(tab => (
                  <button
                    key={tab.id}
                    type="button"
                    onClick={() => setLogFilter(tab.id)}
                    className={`px-2.5 py-1 rounded-sm text-xs font-medium transition-colors ${
                      logFilter === tab.id
                        ? 'bg-[#ff9000] text-black font-bold'
                        : 'text-zinc-400 hover:text-white'
                    }`}
                  >
                    {tab.label}
                  </button>
                ))}
              </div>
            </div>

            {filteredVisits.length > 0 ? (
              <div className="overflow-x-auto">
                <table className="w-full text-left border-collapse">
                  <thead>
                    <tr className="border-b border-white/[0.08] bg-[#0f0f0f] text-[11px] font-semibold uppercase tracking-wider text-zinc-500">
                      <th className="py-2.5 px-4">Time</th>
                      <th className="py-2.5 px-4">Visitor</th>
                      <th className="py-2.5 px-4">Page / Action</th>
                      <th className="py-2.5 px-4">Location</th>
                      <th className="py-2.5 px-4">Device</th>
                      <th className="py-2.5 px-4">Referrer</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-white/[0.06] text-xs">
                    {filteredVisits.slice(0, 100).map((visit, idx) => {
                      const bot = isBotVisit(visit)
                      const tgLabel = visit.tg_username
                        ? `@${visit.tg_username}`
                        : visit.tg_user_id
                          ? `ID: ${visit.tg_user_id}`
                          : null
                      const location =
                        visit.country && visit.country !== '?'
                          ? `${visit.city && visit.city !== '?' ? `${visit.city}, ` : ''}${visit.country}`
                          : '—'
                      const deviceStr = [visit.device_type, visit.browser]
                        .filter(val => val && val !== '?')
                        .join(' · ') || '—'

                      return (
                        <tr key={idx} className="hover:bg-white/[0.02] transition-colors">
                          <td className="py-2.5 px-4 text-zinc-400 tabular-nums whitespace-nowrap">
                            {formatTime(visit.ts)}
                          </td>
                          <td className="py-2.5 px-4 whitespace-nowrap">
                            {tgLabel ? (
                              <span className="inline-flex items-center px-1.5 py-0.5 rounded-sm bg-[#ff9000]/15 border border-[#ff9000]/30 text-[#ff9000] font-semibold text-[11px]">
                                {tgLabel}
                              </span>
                            ) : (
                              <span className="font-mono text-zinc-300">
                                {visit.ip || 'Anonymous'}
                              </span>
                            )}
                          </td>
                          <td className="py-2.5 px-4 max-w-[240px] truncate">
                            <div className="flex items-center gap-2">
                              {bot && (
                                <span className="px-1 py-0.5 rounded-sm bg-white/[0.08] text-zinc-300 text-[10px] font-bold uppercase shrink-0">
                                  BOT
                                </span>
                              )}
                              <span className="font-mono text-zinc-200 truncate" title={visit.page}>
                                {visit.page || '/'}
                              </span>
                            </div>
                          </td>
                          <td className="py-2.5 px-4 text-zinc-400 whitespace-nowrap">
                            {location}
                          </td>
                          <td className="py-2.5 px-4 text-zinc-400 whitespace-nowrap">
                            {deviceStr}
                          </td>
                          <td className="py-2.5 px-4 text-zinc-500 max-w-[160px] truncate" title={visit.referrer}>
                            {visit.referrer || 'Direct'}
                          </td>
                        </tr>
                      )
                    })}
                  </tbody>
                </table>
              </div>
            ) : (
              <div className="py-12 text-center text-xs text-zinc-500">
                No matching visitor entries found.
              </div>
            )}
          </section>
        </div>
      </main>

      <Footer />
    </div>
  )
}
