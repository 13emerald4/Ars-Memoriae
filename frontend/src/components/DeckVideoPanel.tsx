import { useEffect, useId, useMemo, useRef, useState, type CSSProperties } from 'react'
import { api, API_BASE } from '../api/client'
import type { Deck, DeckVideoChapter, LessonDifficulty } from '../api/types'
import { getErrorMessage } from '../utils/errors'
import {
  DEFAULT_VIDEO_SPEED,
  DEFAULT_VIDEO_SPEED_PCT,
  formatVideoSpeed,
  MAX_VIDEO_SPEED_PCT,
  MIN_VIDEO_SPEED_PCT,
  normalizeVideoSpeed,
  parseVideoSpeedInput,
  percentToSpeed,
  speedToPercent,
  stepVideoSpeed,
  VIDEO_SPEED_STEP_PCT,
} from '../utils/videoSpeed'
import { dialogs } from './dialogs'
import { ErrorNote, Section } from './ui'

const CAPTIONS_STORAGE_KEY = 'ars_memoriae.video_captions_enabled'
const VIDEO_DIFFICULTY_STORAGE_KEY = 'ars_memoriae.video_difficulty'
const VIDEO_SPEED_STORAGE_KEY = 'ars_memoriae.video_playback_speed'

const VIDEO_TIERS: Array<{ id: LessonDifficulty; label: string }> = [
  { id: 'easy', label: 'Easy' },
  { id: 'medium', label: 'Med' },
  { id: 'hard', label: 'Hard' },
]

function formatClock(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds))
  const h = Math.floor(s / 3600)
  const m = Math.floor((s % 3600) / 60)
  const rem = s % 60
  if (h > 0) {
    return `${h}:${String(m).padStart(2, '0')}:${String(rem).padStart(2, '0')}`
  }
  return `${m}:${String(rem).padStart(2, '0')}`
}

function resolveVideoSrc(videoUrl: string | null | undefined): string | null {
  if (!videoUrl) return null
  if (/^https?:\/\//i.test(videoUrl)) return videoUrl
  return `${API_BASE}${videoUrl}`
}

function resolveCaptionsSrc(videoUrl: string | null | undefined): string | null {
  if (!videoUrl) return null
  const clean = videoUrl.split(/[?#]/, 1)[0]
  if (!/\.(mp4|webm)$/i.test(clean)) return null
  const vttPath = clean.replace(/\.(mp4|webm)$/i, '.vtt')
  if (/^https?:\/\//i.test(vttPath)) return vttPath
  return `${API_BASE}${vttPath}`
}

function readStoredCaptions(): boolean {
  try {
    const raw = window.localStorage.getItem(CAPTIONS_STORAGE_KEY)
    if (raw === 'false') return false
    return true
  } catch {
    return true
  }
}

function readStoredDifficulty(): LessonDifficulty {
  try {
    const raw = window.localStorage.getItem(VIDEO_DIFFICULTY_STORAGE_KEY)
    if (raw === 'easy' || raw === 'medium' || raw === 'hard') return raw
    return 'medium'
  } catch {
    return 'medium'
  }
}

function readStoredSpeed(): number {
  try {
    const raw = window.localStorage.getItem(VIDEO_SPEED_STORAGE_KEY)
    if (!raw) return DEFAULT_VIDEO_SPEED
    const parsed = Number(raw)
    if (!Number.isFinite(parsed)) return DEFAULT_VIDEO_SPEED
    return normalizeVideoSpeed(parsed)
  } catch {
    return DEFAULT_VIDEO_SPEED
  }
}

function useVideoPlayer(deck: Deck | null) {
  const videoRef = useRef<HTMLVideoElement | null>(null)
  const [speed, setSpeed] = useState<number>(readStoredSpeed)
  const [currentTime, setCurrentTime] = useState(0)
  const [captionsEnabled, setCaptionsEnabled] = useState<boolean>(readStoredCaptions)
  const [hasCaptions, setHasCaptions] = useState<boolean>(true)
  const [selectedTier, setSelectedTier] = useState<LessonDifficulty>(readStoredDifficulty)

  const variants = deck?.video_variants || {}
  const availableTiers = useMemo(
    () => VIDEO_TIERS.filter((t) => Boolean(variants[t.id]?.video_url)),
    [variants],
  )

  const activeTier: LessonDifficulty = useMemo(() => {
    if (variants[selectedTier]?.video_url) return selectedTier
    if (variants.medium?.video_url) return 'medium'
    if (availableTiers.length > 0) return availableTiers[0].id
    return selectedTier
  }, [variants, selectedTier, availableTiers])

  const activeVideoUrl =
    (availableTiers.length > 0 ? variants[activeTier]?.video_url : null) ??
    deck?.video_url ??
    null

  const activeChaptersRaw =
    (availableTiers.length > 0 ? variants[activeTier]?.chapters : null) ??
    deck?.video_chapters ??
    []

  const captionsSrc = resolveCaptionsSrc(activeVideoUrl)

  useEffect(() => {
    setHasCaptions(Boolean(captionsSrc))
  }, [captionsSrc])

  useEffect(() => {
    setCurrentTime(0)
  }, [deck?.id, activeVideoUrl])

  useEffect(() => {
    if (videoRef.current) {
      videoRef.current.playbackRate = speed
    }
  }, [deck?.id, activeVideoUrl, speed])

  const syncTrackMode = (enabled: boolean) => {
    const el = videoRef.current
    if (!el || !el.textTracks || el.textTracks.length === 0) return
    el.textTracks[0].mode = enabled ? 'showing' : 'hidden'
  }

  useEffect(() => {
    syncTrackMode(captionsEnabled && hasCaptions)
  }, [captionsEnabled, hasCaptions, deck?.id, captionsSrc])

  useEffect(() => {
    const el = videoRef.current
    if (!el || !el.textTracks) return
    const tracks = el.textTracks
    const handleTrackChange = () => {
      if (tracks.length === 0) return
      const showing = tracks[0].mode === 'showing'
      setCaptionsEnabled(showing)
      try {
        window.localStorage.setItem(CAPTIONS_STORAGE_KEY, String(showing))
      } catch {
        // ignore storage failures
      }
    }
    tracks.addEventListener('change', handleTrackChange)
    return () => tracks.removeEventListener('change', handleTrackChange)
  }, [deck?.id, captionsSrc, hasCaptions])

  const chapters = useMemo<DeckVideoChapter[]>(
    () => [...activeChaptersRaw].sort((a, b) => a.start - b.start),
    [activeChaptersRaw],
  )

  const activeChapterIdx = useMemo(() => {
    if (chapters.length === 0) return -1
    let idx = -1
    for (let i = 0; i < chapters.length; i += 1) {
      if (currentTime >= chapters[i].start - 0.15) {
        idx = i
      }
    }
    return idx
  }, [chapters, currentTime])

  const handleSelectTier = (tier: LessonDifficulty) => {
    setSelectedTier(tier)
    try {
      window.localStorage.setItem(VIDEO_DIFFICULTY_STORAGE_KEY, tier)
    } catch {
      // ignore storage failures
    }
  }

  const handleSpeedChange = (nextSpeed: number) => {
    const normalized = normalizeVideoSpeed(nextSpeed)
    setSpeed(normalized)
    try {
      window.localStorage.setItem(VIDEO_SPEED_STORAGE_KEY, normalized.toFixed(2))
    } catch {
      // ignore storage failures
    }
    if (videoRef.current) {
      videoRef.current.playbackRate = normalized
    }
  }

  const handleToggleCaptions = () => {
    setCaptionsEnabled((prev) => {
      const next = !prev
      try {
        window.localStorage.setItem(CAPTIONS_STORAGE_KEY, String(next))
      } catch {
        // ignore storage failures
      }
      syncTrackMode(next && hasCaptions)
      return next
    })
  }

  const handleSeekChapter = (chapter: DeckVideoChapter) => {
    const el = videoRef.current
    if (!el) return
    el.currentTime = Math.max(0, chapter.start)
    el.playbackRate = speed
    void el.play().catch(() => {})
  }

  return {
    videoRef,
    activeVideoUrl,
    activeTier,
    availableTiers,
    variants,
    speed,
    captionsSrc,
    captionsEnabled,
    hasCaptions,
    setHasCaptions,
    syncTrackMode,
    chapters,
    activeChapterIdx,
    setCurrentTime,
    handleSelectTier,
    handleSpeedChange,
    handleToggleCaptions,
    handleSeekChapter,
  }
}

function VideoDifficultySelector({
  activeTier,
  variants,
  onSelect,
}: {
  activeTier: LessonDifficulty
  variants: Partial<Record<LessonDifficulty, { video_url?: string }>>
  onSelect: (tier: LessonDifficulty) => void
}) {
  return (
    <div
      role="group"
      aria-label="Video difficulty"
      className="inline-flex rounded-lg border border-slate-700 bg-slate-900/90 p-0.5 text-[0.6875rem]"
    >
      {VIDEO_TIERS.map((t) => {
        const isActive = activeTier === t.id
        const available = Boolean(variants[t.id]?.video_url)
        return (
          <button
            key={t.id}
            type="button"
            disabled={!available}
            onClick={() => onSelect(t.id)}
            title={
              available
                ? `Switch to ${t.label} Socratic walkthrough`
                : `${t.label} video unavailable`
            }
            className={`px-2 py-0.5 rounded font-semibold transition cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed ${
              isActive
                ? t.id === 'easy'
                  ? 'bg-emerald-500/25 text-emerald-200 border border-emerald-500/40'
                  : t.id === 'hard'
                    ? 'bg-amber-500/25 text-amber-200 border border-amber-500/40'
                    : 'bg-sky-500/25 text-sky-200 border border-sky-500/40'
                : 'text-slate-400 hover:text-slate-200'
            }`}
          >
            {t.label}
          </button>
        )
      })}
    </div>
  )
}

function SpeedSelector({
  speed,
  onChange,
}: {
  speed: number
  onChange: (next: number) => void
}) {
  const sliderId = useId()
  const editInputRef = useRef<HTMLInputElement | null>(null)
  const cancelledRef = useRef(false)
  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState('')

  const speedPct = speedToPercent(speed)
  const normalized = percentToSpeed(speedPct)
  const formatted = formatVideoSpeed(normalized)

  useEffect(() => {
    if (editing) {
      editInputRef.current?.focus()
      editInputRef.current?.select()
    }
  }, [editing])

  const startEditing = () => {
    cancelledRef.current = false
    setDraft(normalized.toFixed(2))
    setEditing(true)
  }

  const commitDraft = () => {
    if (cancelledRef.current) {
      cancelledRef.current = false
      setEditing(false)
      return
    }
    const parsed = parseVideoSpeedInput(draft)
    if (parsed !== null) {
      onChange(parsed)
    }
    setEditing(false)
  }

  const sliderVars = {
    '--attr-min': MIN_VIDEO_SPEED_PCT,
    '--attr-max': MAX_VIDEO_SPEED_PCT,
    '--control-value': speedPct,
  } as CSSProperties

  return (
    <div
      role="group"
      aria-label="Playback speed"
      className="inline-flex items-center gap-1 rounded-lg border border-slate-700 bg-slate-800/80 px-1.5 py-0.5 text-[0.6875rem]"
    >
      <button
        type="button"
        disabled={speedPct <= MIN_VIDEO_SPEED_PCT}
        onClick={() => onChange(stepVideoSpeed(normalized, -VIDEO_SPEED_STEP_PCT))}
        aria-label="Decrease playback speed by 1%"
        title="Decrease speed by 1% (-0.01x)"
        className="inline-flex h-5 w-5 items-center justify-center rounded font-mono text-slate-300 transition hover:bg-slate-700/80 hover:text-slate-100 disabled:opacity-40 disabled:cursor-not-allowed"
      >
        −
      </button>

      <label htmlFor={sliderId} className="sr-only">
        Playback speed
      </label>
      <input
        id={sliderId}
        type="range"
        min={MIN_VIDEO_SPEED_PCT}
        max={MAX_VIDEO_SPEED_PCT}
        step={VIDEO_SPEED_STEP_PCT}
        value={speedPct}
        aria-valuetext={`${formatted} (${speedPct}%)`}
        onChange={(e) => onChange(percentToSpeed(Number(e.target.value)))}
        onDoubleClick={() => onChange(DEFAULT_VIDEO_SPEED)}
        title="Drag or use arrow keys to adjust speed in 1% increments (0.50x–2.50x). Double-click to reset to 1.00x."
        style={sliderVars}
        className="video-speed-slider w-24 sm:w-28"
      />

      <button
        type="button"
        disabled={speedPct >= MAX_VIDEO_SPEED_PCT}
        onClick={() => onChange(stepVideoSpeed(normalized, VIDEO_SPEED_STEP_PCT))}
        aria-label="Increase playback speed by 1%"
        title="Increase speed by 1% (+0.01x)"
        className="inline-flex h-5 w-5 items-center justify-center rounded font-mono text-slate-300 transition hover:bg-slate-700/80 hover:text-slate-100 disabled:opacity-40 disabled:cursor-not-allowed"
      >
        +
      </button>

      {editing ? (
        <input
          ref={editInputRef}
          type="text"
          inputMode="decimal"
          aria-label="Exact playback speed"
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          onBlur={commitDraft}
          onKeyDown={(e) => {
            if (e.key === 'Enter') {
              e.preventDefault()
              commitDraft()
            } else if (e.key === 'Escape') {
              e.preventDefault()
              e.stopPropagation()
              cancelledRef.current = true
              setEditing(false)
            }
          }}
          className="w-12 rounded border border-sky-500/60 bg-slate-900 px-1 py-0.5 text-center font-mono text-[0.6875rem] tabular-nums text-sky-100 outline-none focus-visible:ring-1 focus-visible:ring-sky-400"
        />
      ) : (
        <button
          type="button"
          onClick={startEditing}
          title="Click to type an exact speed (0.50x–2.50x or 50%–250%)"
          className="min-w-[3.1rem] rounded bg-sky-500/20 px-1.5 py-0.5 text-center font-mono font-semibold tabular-nums text-sky-200 transition hover:bg-sky-500/30"
        >
          {formatted}
        </button>
      )}

      {speedPct !== DEFAULT_VIDEO_SPEED_PCT && (
        <button
          type="button"
          onClick={() => onChange(DEFAULT_VIDEO_SPEED)}
          aria-label="Reset playback speed to 1.00x"
          title="Reset speed to 1.00x"
          className="rounded px-1 py-0.5 font-mono text-[0.625rem] text-slate-400 transition hover:bg-slate-700/80 hover:text-slate-100"
        >
          1x
        </button>
      )}
    </div>
  )
}

function CaptionsToggle({
  enabled,
  visible,
  onToggle,
}: {
  enabled: boolean
  visible: boolean
  onToggle: () => void
}) {
  if (!visible) return null
  return (
    <button
      type="button"
      onClick={onToggle}
      aria-pressed={enabled}
      title={enabled ? 'Disable closed captions' : 'Enable closed captions'}
      className={`px-2 py-1 rounded-lg border text-[0.6875rem] font-semibold transition cursor-pointer ${
        enabled
          ? 'border-sky-500/50 bg-sky-500/20 text-sky-200 hover:bg-sky-500/30'
          : 'border-slate-700 bg-slate-800/80 text-slate-400 hover:text-slate-200'
      }`}
    >
      {enabled ? 'CC On' : 'CC Off'}
    </button>
  )
}

function VideoPlayerBody({
  videoRef,
  videoSrc,
  captionsSrc,
  captionsEnabled,
  hasCaptions,
  onCaptionsError,
  onSyncTrackMode,
  speed,
  chapters,
  activeChapterIdx,
  autoPlay = false,
  maxHeightClass = 'max-h-[540px]',
  onTimeUpdate,
  onSeekChapter,
}: {
  videoRef: React.RefObject<HTMLVideoElement | null>
  videoSrc: string
  captionsSrc: string | null
  captionsEnabled: boolean
  hasCaptions: boolean
  onCaptionsError: () => void
  onSyncTrackMode: (enabled: boolean) => void
  speed: number
  chapters: DeckVideoChapter[]
  activeChapterIdx: number
  autoPlay?: boolean
  maxHeightClass?: string
  onTimeUpdate: (time: number) => void
  onSeekChapter: (chapter: DeckVideoChapter) => void
}) {
  return (
    <div className="space-y-3">
      <div className="overflow-hidden rounded-xl border border-slate-700/80 bg-black shadow-lg">
        <video
          ref={videoRef}
          key={videoSrc}
          src={videoSrc}
          controls
          autoPlay={autoPlay}
          preload={autoPlay ? 'auto' : 'metadata'}
          playsInline
          onLoadedMetadata={() => {
            if (videoRef.current) videoRef.current.playbackRate = speed
            onSyncTrackMode(captionsEnabled && hasCaptions)
          }}
          onTimeUpdate={(e) => onTimeUpdate(e.currentTarget.currentTime)}
          className={`w-full ${maxHeightClass} aspect-video bg-black`}
        >
          {captionsSrc && hasCaptions && (
            <track
              kind="subtitles"
              src={captionsSrc}
              srcLang="en"
              label="English"
              default={captionsEnabled}
              onError={onCaptionsError}
            />
          )}
        </video>
      </div>

      {chapters.length > 0 && (
        <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-2.5">
          <div className="text-[0.6875rem] font-semibold uppercase tracking-wider text-slate-400 px-1.5 pb-1.5">
            Chapters
          </div>
          <div className="grid gap-1.5 sm:grid-cols-2">
            {chapters.map((ch, idx) => {
              const isActive = idx === activeChapterIdx
              return (
                <button
                  key={ch.id || `${ch.start}-${ch.title}`}
                  type="button"
                  onClick={() => onSeekChapter(ch)}
                  className={`flex items-center gap-2.5 rounded-lg px-2.5 py-1.5 text-left text-xs transition border cursor-pointer ${
                    isActive
                      ? 'border-sky-500/60 bg-sky-500/15 text-sky-100'
                      : 'border-slate-800/80 bg-slate-900/40 text-slate-300 hover:border-slate-700 hover:bg-slate-800/60'
                  }`}
                >
                  <span
                    className={`font-mono text-[0.6875rem] tabular-nums px-1.5 py-0.5 rounded shrink-0 ${
                      isActive
                        ? 'bg-sky-500/25 text-sky-200 font-semibold'
                        : 'bg-slate-800 text-slate-400'
                    }`}
                  >
                    {formatClock(ch.start)}
                  </span>
                  <span className="truncate flex-1">{ch.title}</span>
                </button>
              )
            })}
          </div>
        </div>
      )}
    </div>
  )
}

export function DeckVideoPanel({ deck, onChange }: { deck: Deck; onChange: () => void }) {
  const fileInputRef = useRef<HTMLInputElement | null>(null)
  const [collapsed, setCollapsed] = useState(false)
  const [uploading, setUploading] = useState(false)
  const [removing, setRemoving] = useState(false)
  const [error, setError] = useState<unknown>(null)

  const {
    videoRef,
    activeVideoUrl,
    activeTier,
    availableTiers,
    variants,
    speed,
    captionsSrc,
    captionsEnabled,
    hasCaptions,
    setHasCaptions,
    syncTrackMode,
    chapters,
    activeChapterIdx,
    setCurrentTime,
    handleSelectTier,
    handleSpeedChange,
    handleToggleCaptions,
    handleSeekChapter,
  } = useVideoPlayer(deck)

  useEffect(() => {
    setError(null)
  }, [deck.id])

  const videoSrc = resolveVideoSrc(activeVideoUrl)

  const handleFileChange = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    e.target.value = ''
    if (!file) return
    setUploading(true)
    setError(null)
    try {
      const uploaded = await api.uploadMedia(file)
      if (availableTiers.length > 0) {
        const nextVariants = {
          ...(deck.video_variants || {}),
          [activeTier]: {
            ...(deck.video_variants?.[activeTier] || {}),
            video_url: uploaded.url,
          },
        }
        const patch: Record<string, unknown> = { video_variants: nextVariants }
        if (activeTier === 'medium') {
          patch.video_url = uploaded.url
        }
        await api.updateDeck(deck.id, patch)
      } else {
        await api.updateDeck(deck.id, { video_url: uploaded.url })
      }
      onChange()
    } catch (err: unknown) {
      setError(getErrorMessage(err, 'Failed to upload video.'))
    } finally {
      setUploading(false)
    }
  }

  const handleRemove = async () => {
    const ok = await dialogs.confirm({
      title: `Remove video from “${deck.name}”?`,
      confirmLabel: 'Remove',
      danger: true,
    })
    if (!ok) return
    setRemoving(true)
    setError(null)
    try {
      await api.updateDeck(deck.id, { video_url: null, video_chapters: [], video_variants: {} })
      onChange()
    } catch (err: unknown) {
      setError(getErrorMessage(err, 'Failed to remove video.'))
    } finally {
      setRemoving(false)
    }
  }

  const filePicker = (
    <input
      ref={fileInputRef}
      type="file"
      accept="video/mp4,video/webm,.mp4,.webm"
      className="hidden"
      onChange={handleFileChange}
    />
  )

  if (!videoSrc) {
    return (
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-slate-800 bg-slate-900/50 px-4 py-2.5 text-xs text-slate-400">
        {filePicker}
        <div className="flex items-center gap-2 min-w-0">
          <span className="inline-flex h-5 w-5 items-center justify-center rounded bg-slate-800 text-sky-400 shrink-0">
            <svg viewBox="0 0 20 20" fill="currentColor" className="w-3.5 h-3.5">
              <path d="M6.3 2.84A1.5 1.5 0 004 4.11v11.78a1.5 1.5 0 002.3 1.27l9.344-5.891a1.5 1.5 0 000-2.538L6.3 2.841z" />
            </svg>
          </span>
          <span className="truncate">
            No lecture video attached to <strong className="text-slate-200">{deck.name}</strong> yet.
          </span>
        </div>
        <div className="flex items-center gap-2">
          <ErrorNote error={error} />
          <button
            type="button"
            onClick={() => fileInputRef.current?.click()}
            disabled={uploading}
            className="btn px-2.5 py-1 text-xs"
          >
            {uploading ? 'Uploading…' : 'Upload MP4'}
          </button>
        </div>
      </div>
    )
  }

  return (
    <Section
      title={`Lecture Video: ${deck.name}`}
      description={
        chapters.length > 0
          ? `${chapters.length} chapter${chapters.length === 1 ? '' : 's'} — click any chapter to jump`
          : 'Walkthrough video attached to this deck.'
      }
      actions={
        <div className="flex flex-wrap items-center gap-1.5">
          {filePicker}
          {availableTiers.length > 0 && (
            <VideoDifficultySelector
              activeTier={activeTier}
              variants={variants}
              onSelect={handleSelectTier}
            />
          )}
          <CaptionsToggle
            enabled={captionsEnabled}
            visible={Boolean(captionsSrc && hasCaptions)}
            onToggle={handleToggleCaptions}
          />
          <SpeedSelector speed={speed} onChange={handleSpeedChange} />
          <button
            type="button"
            onClick={() => fileInputRef.current?.click()}
            disabled={uploading}
            className="btn px-2.5 py-1 text-xs"
          >
            {uploading ? 'Uploading…' : 'Replace MP4'}
          </button>
          <button
            type="button"
            onClick={handleRemove}
            disabled={removing}
            className="btn px-2.5 py-1 text-xs text-rose-300 hover:text-rose-200"
          >
            {removing ? 'Removing…' : 'Remove'}
          </button>
          <button
            type="button"
            onClick={() => setCollapsed((c) => !c)}
            className="btn px-2.5 py-1 text-xs"
          >
            {collapsed ? 'Show' : 'Hide'}
          </button>
        </div>
      }
    >
      <ErrorNote error={error} />
      {!collapsed && (
        <VideoPlayerBody
          videoRef={videoRef}
          videoSrc={videoSrc}
          captionsSrc={captionsSrc}
          captionsEnabled={captionsEnabled}
          hasCaptions={hasCaptions}
          onCaptionsError={() => setHasCaptions(false)}
          onSyncTrackMode={syncTrackMode}
          speed={speed}
          chapters={chapters}
          activeChapterIdx={activeChapterIdx}
          onTimeUpdate={setCurrentTime}
          onSeekChapter={handleSeekChapter}
        />
      )}
    </Section>
  )
}

export function DeckVideoModal({ deck, onClose }: { deck: Deck | null; onClose: () => void }) {
  const {
    videoRef,
    activeVideoUrl,
    activeTier,
    availableTiers,
    variants,
    speed,
    captionsSrc,
    captionsEnabled,
    hasCaptions,
    setHasCaptions,
    syncTrackMode,
    chapters,
    activeChapterIdx,
    setCurrentTime,
    handleSelectTier,
    handleSpeedChange,
    handleToggleCaptions,
    handleSeekChapter,
  } = useVideoPlayer(deck)

  useEffect(() => {
    if (!deck) return
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !e.defaultPrevented) onClose()
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [deck, onClose])

  const videoSrc = resolveVideoSrc(activeVideoUrl)
  if (!deck || !videoSrc) return null

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/80 backdrop-blur-xs p-4"
      onClick={onClose}
      role="dialog"
      aria-modal="true"
      aria-label={`Lecture video for ${deck.name}`}
    >
      <div
        className="w-full max-w-4xl max-h-[92vh] overflow-y-auto rounded-2xl border border-slate-700 bg-slate-900 shadow-2xl p-4 sm:p-5 space-y-3"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="min-w-0">
            <h2 className="text-sm sm:text-base font-semibold text-slate-100 truncate">
              {deck.name}
            </h2>
            {chapters.length > 0 && (
              <p className="text-xs text-slate-400">
                {chapters.length} chapter{chapters.length === 1 ? '' : 's'} — click any chapter to jump
              </p>
            )}
          </div>
          <div className="flex flex-wrap items-center gap-2 shrink-0">
            {availableTiers.length > 0 && (
              <VideoDifficultySelector
                activeTier={activeTier}
                variants={variants}
                onSelect={handleSelectTier}
              />
            )}
            <CaptionsToggle
              enabled={captionsEnabled}
              visible={Boolean(captionsSrc && hasCaptions)}
              onToggle={handleToggleCaptions}
            />
            <SpeedSelector speed={speed} onChange={handleSpeedChange} />
            <button
              type="button"
              onClick={onClose}
              className="btn px-2.5 py-1 text-xs"
            >
              Close
            </button>
          </div>
        </div>

        <VideoPlayerBody
          videoRef={videoRef}
          videoSrc={videoSrc}
          captionsSrc={captionsSrc}
          captionsEnabled={captionsEnabled}
          hasCaptions={hasCaptions}
          onCaptionsError={() => setHasCaptions(false)}
          onSyncTrackMode={syncTrackMode}
          speed={speed}
          chapters={chapters}
          activeChapterIdx={activeChapterIdx}
          autoPlay
          maxHeightClass="max-h-[65vh]"
          onTimeUpdate={setCurrentTime}
          onSeekChapter={handleSeekChapter}
        />
      </div>
    </div>
  )
}
