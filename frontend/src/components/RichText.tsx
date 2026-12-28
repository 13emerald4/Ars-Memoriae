import { useId, useState, type ReactNode } from 'react'
import { mediaUrl } from '../api/client'
import { copyToClipboard } from '../utils/clipboard'
import { safeHref, safeMediaSrc } from '../utils/urlSafety'
import { CodeEditor } from './CodeEditor'

/* Lives apart from ui.tsx on purpose: this module pulls in the code editor,
   and ui.tsx (Spinner, ErrorNote, Modal) is imported by every page including
   the sign-in screen. Keeping them together put the editor in the entry
   bundle. */

const FENCE_LANG_ALIASES: Record<string, string> = {
  ts: 'typescript',
  tsx: 'typescript',
  typescript: 'typescript',
  js: 'javascript',
  jsx: 'javascript',
  javascript: 'javascript',
  py: 'python',
  python: 'python',
  java: 'java',
  cpp: 'cpp',
  'c++': 'cpp',
  c: 'c',
  go: 'go',
  rust: 'rust',
  rs: 'rust',
  sql: 'sql',
}

function normalizeFenceLanguage(raw?: string, fallback?: string): string {
  const key = (raw || '').trim().toLowerCase()
  if (key && FENCE_LANG_ALIASES[key]) return FENCE_LANG_ALIASES[key]
  if (key) return key
  const fb = (fallback || '').trim().toLowerCase()
  return (fb && FENCE_LANG_ALIASES[fb]) || fb || 'typescript'
}

export type MarkdownSegment =
  | { type: 'prose'; content: string }
  | { type: 'code'; lang: string; rawLang: string; content: string }

function appendSegment(segments: MarkdownSegment[], seg: MarkdownSegment) {
  if (seg.type === 'prose') {
    const trimmed = seg.content.trim()
    if (!trimmed) return
    const prev = segments[segments.length - 1]
    if (prev && prev.type === 'prose') {
      prev.content = `${prev.content}\n\n${trimmed}`
      return
    }
    segments.push({ type: 'prose', content: trimmed })
    return
  }
  segments.push(seg)
}

/**
 * CommonMark-aware backtick fence parser:
 * - Matches opening fences of N >= 3 backticks and only closes on >= N backticks,
 *   so 4-backtick ````markdown blocks wrapping inner 3-backtick ```ts blocks never split.
 * - Unwraps `markdown`/`md` fenced blocks recursively so transcribed README files
 *   render as clean formatted prose + headings + inner code blocks.
 */
export function parseMarkdownSegments(text: string, fallbackLang?: string): MarkdownSegment[] {
  const lines = text.split(/\r?\n/)
  const segments: MarkdownSegment[] = []
  let proseBuf: string[] = []

  const flushProse = () => {
    if (proseBuf.length > 0) {
      appendSegment(segments, { type: 'prose', content: proseBuf.join('\n') })
      proseBuf = []
    }
  }

  let i = 0
  while (i < lines.length) {
    const openMatch = lines[i].match(/^[ \t]*(`{3,}|~{3,})([a-zA-Z0-9_+#.-]*)[ \t]*$/)
    if (!openMatch) {
      proseBuf.push(lines[i])
      i++
      continue
    }

    flushProse()
    const fenceChar = openMatch[1][0]
    const fenceLen = openMatch[1].length
    const rawLang = (openMatch[2] || '').trim().toLowerCase()
    const codeLines: string[] = []
    i++

    while (i < lines.length) {
      const closeMatch = lines[i].match(/^[ \t]*(`{3,}|~{3,})[ \t]*$/)
      if (closeMatch && closeMatch[1][0] === fenceChar && closeMatch[1].length >= fenceLen) {
        i++
        break
      }
      codeLines.push(lines[i])
      i++
    }

    const innerContent = codeLines.join('\n')
    if (rawLang === 'markdown' || rawLang === 'md') {
      const unwrapped = parseMarkdownSegments(innerContent, fallbackLang)
      for (const child of unwrapped) {
        appendSegment(segments, child)
      }
    } else {
      appendSegment(segments, {
        type: 'code',
        lang: normalizeFenceLanguage(rawLang, fallbackLang),
        rawLang,
        content: innerContent,
      })
    }
  }

  flushProse()
  if (segments.length === 0 && text.trim()) {
    segments.push({ type: 'prose', content: text })
  }
  return segments
}

function PlainCodeBlock({
  code,
  language,
  rawLang,
}: {
  code: string
  language: string
  rawLang: string
}) {
  const [copied, setCopied] = useState(false)
  const cleanCode = code.replace(/\n+$/, '')
  const badgeLabel = rawLang ? language : ''

  return (
    <div
      className="my-2.5 rounded-lg border border-ink-line/80 bg-[#0d121c]/90"
      onClick={(e) => e.stopPropagation()}
    >
      <div className="flex items-center justify-between gap-2 border-b border-ink-line/60 bg-[#121826]/80 px-3 py-1 text-xs rounded-t-lg">
        <span className="font-mono text-[0.625rem] font-semibold uppercase tracking-wider text-slate-400">
          {badgeLabel || 'code'}
        </span>
        <button
          type="button"
          onClick={(e) => {
            e.stopPropagation()
            void copyToClipboard(cleanCode)
            setCopied(true)
            setTimeout(() => setCopied(false), 1800)
          }}
          className="rounded px-2 py-0.5 text-[0.6875rem] font-medium text-slate-400 hover:bg-slate-800 hover:text-slate-100 transition cursor-pointer shrink-0"
          title="Copy code snippet"
        >
          {copied ? 'Copied ✓' : 'Copy'}
        </button>
      </div>
      <pre className="m-0 px-3.5 py-2.5 font-mono text-[0.8125rem] leading-relaxed text-slate-200 whitespace-pre-wrap break-words [tab-size:2]">
        <code>{cleanCode}</code>
      </pre>
    </div>
  )
}

function QuestionCodeIdeBlock({
  code,
  language,
  deckId,
  fullContext,
  compact,
  codeBlockLabel = 'Question Code',
}: {
  code: string
  language: string
  deckId?: string | null
  fullContext?: string
  compact?: boolean
  codeBlockLabel?: string
}) {
  const [copied, setCopied] = useState(false)
  const cleanCode = code.replace(/\n+$/, '')
  const linesCount = Math.max(cleanCode.split('\n').length, 1)
  const maxPx = compact ? 220 : 440
  const heightPx = `${Math.min(maxPx, Math.max(54, linesCount * 24 + 28))}px`

  const firstLine = cleanCode.split('\n')[0]?.trim() || ''
  const titleLabel =
    firstLine.startsWith('//') && firstLine.length <= 64
      ? firstLine.replace(/^\/\/\s*-*\s*/, '').replace(/\s*-*$/, '') || codeBlockLabel
      : codeBlockLabel

  return (
    <div
      className="my-2.5 rounded-xl border border-[#2d333b] bg-[#1a1a1a] shadow-lg overflow-hidden"
      onClick={(e) => e.stopPropagation()}
    >
      <div className="flex items-center justify-between gap-2 border-b border-[#2b3038] bg-[#20242c] px-3 py-1.5 text-xs">
        <div className="flex items-center gap-2 min-w-0">
          <span className="text-[#2cbb5d] font-bold font-mono select-none">&lt;/&gt;</span>
          <span className="rounded bg-[#282e38] border border-[#3a414d] px-1.5 py-0.5 font-mono text-[0.625rem] font-semibold uppercase tracking-wide text-sky-300 shrink-0">
            {language}
          </span>
          <span className="text-[0.6875rem] font-medium text-slate-300 truncate">{titleLabel}</span>
          {!compact && (
            <span className="hidden md:inline text-[0.625rem] text-slate-500 ml-1">
              · Highlight code to Define / Ask LLM
            </span>
          )}
        </div>
        <button
          type="button"
          onClick={(e) => {
            e.stopPropagation()
            void copyToClipboard(cleanCode)
            setCopied(true)
            setTimeout(() => setCopied(false), 1800)
          }}
          className="rounded px-2 py-0.5 text-[0.6875rem] font-medium text-slate-300 hover:bg-[#2d333d] hover:text-white transition cursor-pointer shrink-0"
          title="Copy code snippet"
        >
          {copied ? 'Copied ✓' : 'Copy'}
        </button>
      </div>
      <CodeEditor
        code={cleanCode}
        onChange={() => {}}
        language={language}
        readOnly={true}
        hideHeader={true}
        hideFooter={true}
        borderless={true}
        height={heightPx}
        deckId={deckId}
        context={fullContext}
        placeholder=""
      />
    </div>
  )
}

/** Strips slide/markdown inline styling markers so diff/grading sees pure prose. */
export function stripSlideMarkup(text: string): string {
  return text
    .replace(/\{star\}/g, '')
    .replace(/\{\/?(?:red|green|blue|u|purple)\}/g, '')
    .replace(/==([^=\n]+)==/g, '$1')
    .replace(/\*\*([^*\n]+)\*\*/g, '$1')
}

/** True when a card contains slide-emphasis markers or embedded images. */
export function hasSlideStyling(text: string): boolean {
  return /\{(?:red|green|blue|u|star|purple)\}|==[^=\n]+==|!\[[^\]]*\]\([^)]+\)/.test(text)
}

function SlideStarIcon({ keyProp }: { keyProp: string }) {
  const gradId = useId()
  return (
    <span
      key={keyProp}
      title="Destacado con estrella en la diapositiva"
      className="inline-flex items-center align-text-bottom mr-1 select-none"
    >
      <svg
        viewBox="0 0 24 24"
        className="w-[1.15em] h-[1.15em] drop-shadow-[0_0_5px_rgba(192,132,252,0.75)]"
        aria-label="Estrella destacada"
      >
        <defs>
          <linearGradient id={gradId} x1="0%" y1="0%" x2="100%" y2="100%">
            <stop offset="0%" stopColor="#d8b4fe" />
            <stop offset="55%" stopColor="#9333ea" />
            <stop offset="100%" stopColor="#581c87" />
          </linearGradient>
        </defs>
        <path
          d="M12 2l3.09 6.26L22 9.27l-5 4.87 1.18 6.88L12 17.77l-6.18 3.25L7 14.14 2 9.27l6.91-1.01L12 2z"
          fill={`url(#${gradId})`}
          stroke="#e9d5ff"
          strokeWidth="1.2"
          strokeLinejoin="round"
        />
      </svg>
    </span>
  )
}

function renderInlineMarkdown(text: string, keyPrefix: string, inHighlight = false): ReactNode[] {
  const nodes: ReactNode[] = []
  const tokenRegex =
    /(``[^`\n]+``|`[^`\n]+`|\{star\}|==[^=\n]+==|\{red\}[^\n]*?\{\/red\}|\{green\}[^\n]*?\{\/green\}|\{blue\}[^\n]*?\{\/blue\}|\{purple\}[^\n]*?\{\/purple\}|\{u\}[^\n]*?\{\/u\}|\[[^\]\n]+\]\(https?:\/\/[^)\s]+\)|\*\*[^*\n]+\*\*|(?<!\*)\*(?!\s)[^*\n]+(?<!\s)\*(?!\*)|(?<=^|[\s(])_[^_\n]+_(?=$|[\s.,;:)!?]))/g
  let lastIdx = 0
  let match: RegExpExecArray | null
  let idx = 0

  while ((match = tokenRegex.exec(text)) !== null) {
    if (match.index > lastIdx) {
      nodes.push(<span key={`${keyPrefix}-t-${idx++}`}>{text.slice(lastIdx, match.index)}</span>)
    }
    const token = match[0]
    if (token === '{star}') {
      nodes.push(<SlideStarIcon key={`${keyPrefix}-st-${idx}`} keyProp={`${keyPrefix}-sti-${idx++}`} />)
    } else if (token.startsWith('==') && token.endsWith('==') && token.length >= 5) {
      nodes.push(
        <mark
          key={`${keyPrefix}-hl-${idx++}`}
          className="rounded bg-yellow-300 px-1 py-0.5 font-semibold text-slate-950 shadow-xs"
        >
          {renderInlineMarkdown(token.slice(2, -2), `${keyPrefix}-hli-${idx}`, true)}
        </mark>,
      )
    } else if (token.startsWith('{red}') && token.endsWith('{/red}')) {
      nodes.push(
        <span
          key={`${keyPrefix}-red-${idx++}`}
          className={inHighlight ? 'font-bold text-red-600' : 'font-semibold text-red-400'}
        >
          {renderInlineMarkdown(token.slice(5, -6), `${keyPrefix}-redi-${idx}`, inHighlight)}
        </span>,
      )
    } else if (token.startsWith('{green}') && token.endsWith('{/green}')) {
      nodes.push(
        <span
          key={`${keyPrefix}-grn-${idx++}`}
          className={inHighlight ? 'font-bold text-emerald-800' : 'font-semibold text-emerald-400'}
        >
          {renderInlineMarkdown(token.slice(7, -8), `${keyPrefix}-grni-${idx}`, inHighlight)}
        </span>,
      )
    } else if (token.startsWith('{blue}') && token.endsWith('{/blue}')) {
      nodes.push(
        <span
          key={`${keyPrefix}-blu-${idx++}`}
          className={inHighlight ? 'font-bold text-blue-800' : 'font-semibold text-sky-400'}
        >
          {renderInlineMarkdown(token.slice(6, -7), `${keyPrefix}-blui-${idx}`, inHighlight)}
        </span>,
      )
    } else if (token.startsWith('{purple}') && token.endsWith('{/purple}')) {
      nodes.push(
        <span
          key={`${keyPrefix}-pur-${idx++}`}
          className={inHighlight ? 'font-bold text-purple-900' : 'font-semibold text-purple-300'}
        >
          {renderInlineMarkdown(token.slice(8, -9), `${keyPrefix}-puri-${idx}`, inHighlight)}
        </span>,
      )
    } else if (token.startsWith('{u}') && token.endsWith('{/u}')) {
      nodes.push(
        <span
          key={`${keyPrefix}-u-${idx++}`}
          className="underline underline-offset-2 decoration-current"
        >
          {renderInlineMarkdown(token.slice(3, -4), `${keyPrefix}-ui-${idx}`, inHighlight)}
        </span>,
      )
    } else if (token.startsWith('``') && token.endsWith('``') && token.length >= 4) {
      nodes.push(
        <code
          key={`${keyPrefix}-c2-${idx++}`}
          className="mx-0.5 rounded bg-slate-900/90 border border-slate-700/70 px-1.5 py-0.5 font-mono text-[0.86em] text-sky-200 break-words"
        >
          {token.slice(2, -2).trim()}
        </code>,
      )
    } else if (token.startsWith('`') && token.endsWith('`') && token.length >= 2) {
      nodes.push(
        <code
          key={`${keyPrefix}-c-${idx++}`}
          className="mx-0.5 rounded bg-slate-900/90 border border-slate-700/70 px-1.5 py-0.5 font-mono text-[0.86em] text-sky-200 break-words"
        >
          {token.slice(1, -1)}
        </code>,
      )
    } else if (token.startsWith('[')) {
      const linkMatch = token.match(/^\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)$/)
      const href = linkMatch ? safeHref(linkMatch[2]) : undefined
      if (linkMatch && href) {
        nodes.push(
          <a
            key={`${keyPrefix}-a-${idx++}`}
            href={href}
            target="_blank"
            rel="noopener noreferrer"
            className="text-sky-300 underline underline-offset-2 decoration-sky-500/50 hover:text-sky-200"
          >
            {linkMatch[1]}
          </a>,
        )
      } else {
        nodes.push(<span key={`${keyPrefix}-rl-${idx++}`}>{token}</span>)
      }
    } else if (token.startsWith('**') && token.endsWith('**') && token.length >= 4) {
      nodes.push(
        <strong
          key={`${keyPrefix}-b-${idx++}`}
          className={inHighlight ? 'font-bold text-slate-950' : 'font-semibold text-white'}
        >
          {renderInlineMarkdown(token.slice(2, -2), `${keyPrefix}-bi-${idx}`, inHighlight)}
        </strong>,
      )
    } else if (
      (token.startsWith('*') && token.endsWith('*') && token.length >= 3) ||
      (token.startsWith('_') && token.endsWith('_') && token.length >= 3)
    ) {
      nodes.push(
        <em
          key={`${keyPrefix}-i-${idx++}`}
          className={inHighlight ? 'italic text-slate-900' : 'italic text-slate-300'}
        >
          {renderInlineMarkdown(token.slice(1, -1), `${keyPrefix}-ii-${idx}`, inHighlight)}
        </em>,
      )
    } else {
      nodes.push(<span key={`${keyPrefix}-r-${idx++}`}>{token}</span>)
    }
    lastIdx = match.index + token.length
  }

  if (lastIdx < text.length) {
    nodes.push(<span key={`${keyPrefix}-e-${idx}`}>{text.slice(lastIdx)}</span>)
  }
  return nodes
}

function renderMarkdownProse(chunk: string, keyPrefix: string): ReactNode {
  const mediaParts = chunk.split(/(!\[[^\]]*\]\([^)]+\)|\[audio\]\([^)]+\))/g)
  return mediaParts.map((part, mIdx) => {
    const img = part.match(/^!\[([^\]]*)\]\(([^)]+)\)$/)
    if (img) {
      const alt = img[1]
      const src = safeMediaSrc(mediaUrl(img[2]))
      if (!src) return null
      return (
        <img
          key={`${keyPrefix}-img-${mIdx}`}
          src={src}
          alt={alt}
          className="my-2 max-h-96 w-auto rounded-lg border border-ink-line object-contain"
        />
      )
    }
    const audio = part.match(/^\[audio\]\(([^)]+)\)$/)
    if (audio) {
      const src = safeMediaSrc(mediaUrl(audio[1]))
      if (!src) return null
      return <audio key={`${keyPrefix}-aud-${mIdx}`} controls src={src} className="my-2 w-full" />
    }
    if (!part) return null

    const lines = part.split(/\r?\n/)
    return (
      <div key={`${keyPrefix}-p-${mIdx}`} className="space-y-1.5">
        {lines.map((line, lIdx) => {
          const trimmed = line.trim()
          if (!trimmed) {
            return <div key={lIdx} className="h-1" />
          }
          if (/^\s*(?:---+|\*\*\*+|___+)\s*$/.test(line)) {
            return <hr key={lIdx} className="my-2 border-ink-line/70" />
          }
          const quoteMatch = line.match(/^\s*>\s?(.*)$/)
          if (quoteMatch) {
            return (
              <blockquote
                key={lIdx}
                className="border-l-2 border-sky-500/40 pl-3 py-0.5 text-slate-300 italic whitespace-pre-wrap break-words"
              >
                {renderInlineMarkdown(quoteMatch[1], `${keyPrefix}-q-${mIdx}-${lIdx}`)}
              </blockquote>
            )
          }
          const headingMatch = line.match(/^\s*(#{1,4})\s+(.+)$/)
          if (headingMatch) {
            const level = headingMatch[1].length
            const cls =
              level === 1
                ? 'text-lg font-bold text-white pt-1.5'
                : level === 2
                ? 'text-base font-bold text-slate-100 pt-1.5'
                : level === 3
                ? 'text-sm font-bold text-sky-200 pt-1'
                : 'text-xs font-semibold uppercase tracking-wide text-sky-300/90 pt-0.5'
            return (
              <div key={lIdx} className={cls}>
                {renderInlineMarkdown(headingMatch[2], `${keyPrefix}-h-${mIdx}-${lIdx}`)}
              </div>
            )
          }
          const bulletMatch = line.match(/^\s*[-*•]\s+(.+)$/)
          if (bulletMatch) {
            return (
              <div key={lIdx} className="flex items-start gap-2 pl-2">
                <span className="text-sky-400 select-none mt-0.5 text-xs">•</span>
                <div className="min-w-0 flex-1">
                  {renderInlineMarkdown(bulletMatch[1], `${keyPrefix}-ul-${mIdx}-${lIdx}`)}
                </div>
              </div>
            )
          }
          const numMatch = line.match(/^\s*(\d+[.)])\s+(.+)$/)
          if (numMatch) {
            return (
              <div key={lIdx} className="flex items-start gap-2 pl-2">
                <span className="text-sky-300 font-semibold select-none shrink-0">{numMatch[1]}</span>
                <div className="min-w-0 flex-1">
                  {renderInlineMarkdown(numMatch[2], `${keyPrefix}-ol-${mIdx}-${lIdx}`)}
                </div>
              </div>
            )
          }
          return (
            <div key={lIdx} className="whitespace-pre-wrap break-words">
              {renderInlineMarkdown(line, `${keyPrefix}-ln-${mIdx}-${lIdx}`)}
            </div>
          )
        })}
      </div>
    )
  })
}

/** Renders markdown prose, inline code chips, media, and fenced code blocks (plain full-height `<pre>` or read-only IDE). */
export function RichText({
  text,
  className = '',
  codeLanguage,
  deckId,
  compactCode = false,
  codeBlockLabel = 'Question Code',
  inline = false,
  plainCodeBlocks = false,
}: {
  text: string
  className?: string
  codeLanguage?: string
  deckId?: string | null
  compactCode?: boolean
  codeBlockLabel?: string
  inline?: boolean
  plainCodeBlocks?: boolean
}) {
  if (!text) return null

  if (inline) {
    return <span className={`break-words ${className}`}>{renderInlineMarkdown(text, 'inline')}</span>
  }

  const segments = parseMarkdownSegments(text, codeLanguage)

  return (
    <div className={`min-w-0 space-y-2 break-words ${className}`}>
      {segments.map((seg, idx) =>
        seg.type === 'code' ? (
          plainCodeBlocks ? (
            <PlainCodeBlock
              key={`pre-${idx}`}
              code={seg.content}
              language={seg.lang}
              rawLang={seg.rawLang}
            />
          ) : (
            <QuestionCodeIdeBlock
              key={`ide-${idx}`}
              code={seg.content}
              language={seg.lang}
              deckId={deckId}
              fullContext={text}
              compact={compactCode}
              codeBlockLabel={codeBlockLabel}
            />
          )
        ) : (
          <div key={`prose-${idx}`}>{renderMarkdownProse(seg.content, `seg-${idx}`)}</div>
        ),
      )}
    </div>
  )
}
