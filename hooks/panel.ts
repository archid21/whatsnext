// Plan side panel (P-70, ADR-0033, ADR-0039). Pure helpers: turn `whatsnext status --json` into what the pane shows and
// the one-line fallbacks. register.tsx runs the command and draws; nothing here touches the engine.

export const PANE = 'whatsnext-plan'
export const PANE_TITLE = 'Plan'
export const PANE_COMMAND = 'whatsnext-plan'

type Claim = { id: string; agent?: string | null; branch?: string | null; since_short?: string | null; stale?: boolean }
type Item = { id: string; title?: string; section?: string; status?: string; blocked_on?: unknown }
type Current = Item & {
  step?: string | null
  step_number?: number | null
  total_steps?: number
  next_action?: string
  blockers?: string
}
type Message = { id: string; kind?: string; to?: string; from?: { agent?: string; item?: string | null } }
export type PlanStatus = { current?: Current | null; recommended?: string | null; open?: Item[]; claims?: Claim[]; messages?: Message[] }

export type Steps = { done: number; total: number; text: string }
export type Active = { id: string; title: string; holder?: string; isStale: boolean; steps?: Steps; next?: string; blockers?: string }
export type Working = { id: string; who: string; note: string; isStale: boolean }
export type Group = { name: 'Ready' | 'To review' | 'Blocked' | 'Later'; count: number; rows: { id: string; text: string }[] }
export type PaneView = { active?: Active; start?: string; working: Working[]; messages: string[]; groups: Group[]; empty?: string }

const TITLE_MIN = 8 // a title is not cut to fewer characters than this at its first colon or bracket
const NEXT_MAX = 200

// The status, read leniently: a missing or odd field reads as empty.
export function parseStatus(stdout: string): PlanStatus | undefined {
  try {
    const data = JSON.parse(stdout) as PlanStatus
    if (!data || typeof data !== 'object') return undefined

    return {
      current: data.current && typeof data.current.id === 'string' ? data.current : null,
      recommended: typeof data.recommended === 'string' ? data.recommended : null,
      open: Array.isArray(data.open) ? data.open.filter(v => v && typeof v.id === 'string') : [],
      claims: Array.isArray(data.claims) ? data.claims.filter(c => c && typeof c.id === 'string') : [],
      messages: Array.isArray(data.messages) ? data.messages.filter(m => m && typeof m.id === 'string') : [],
    }
  } catch {
    return undefined
  }
}

// The ids an item waits for. The status always sends a list, and an empty one means the item waits for nothing.
export function waitsFor(item: Item): string[] {
  return Array.isArray(item.blocked_on) ? item.blocked_on.filter((id): id is string => typeof id === 'string') : []
}

// The part of a title a person scans: up to the first `: ` or ` (`, where plan titles start to explain themselves.
export function shortTitle(title: string | undefined) {
  const text = (title ?? '').trim()
  const cut = [text.indexOf(': '), text.indexOf(' (')].filter(at => at >= TITLE_MIN)

  return cut.length ? text.slice(0, Math.min(...cut)) : text
}

function oneLine(text: string | null | undefined, max: number) {
  const t = (text ?? '').replace(/\s+/g, ' ').trim()

  return t.length > max ? `${t.slice(0, max - 1).trimEnd()}…` : t
}

// `step_number` is the first open step, so the ones before it are done; none open means all of them are.
export function steps(current: Current): Steps | undefined {
  const total = current.total_steps ?? 0
  if (total < 1) return undefined
  const at = current.step_number
  if (typeof at !== 'number') return { done: total, total, text: total === 1 ? '1 step done' : `all ${total} steps done` }

  return { done: Math.max(0, Math.min(at - 1, total)), total, text: `step ${at} of ${total}` }
}

function activeView(current: Current, claim: Claim | undefined): Active {
  const holder = claim
    ? [claim.agent, claim.branch, claim.since_short ? `since ${claim.since_short}` : ''].filter(Boolean).join(' · ')
    : ''
  const next = oneLine(current.step || current.next_action, NEXT_MAX)
  const blockers = oneLine(current.blockers, NEXT_MAX)

  return {
    id: current.id,
    title: shortTitle(current.title),
    holder: holder || undefined,
    isStale: claim?.stale === true,
    steps: steps(current),
    next: next || undefined,
    blockers: blockers && !/^none\.?$/i.test(blockers) ? blockers : undefined,
  }
}

function groupOf(item: Item): Group['name'] {
  if (item.status === 'awaiting review') return 'To review'
  if (item.status === 'blocked' || waitsFor(item).length > 0) return 'Blocked'

  return item.section === 'Later' ? 'Later' : 'Ready'
}

// What the pane shows: the active item, who else is working (stale first), open messages, then the other open items by
// what can be done with them. `room` is the rows there are: the lists are cut to it, each keeps its full count.
export function paneView(s: PlanStatus, room = 20): PaneView {
  const claims = s.claims ?? []
  const open = s.open ?? []
  const active = s.current ? activeView(s.current, claims.find(c => c.id === s.current?.id)) : undefined
  const working = claims
    .filter(c => c.id !== active?.id)
    .sort((a, b) => Number(b.stale === true) - Number(a.stale === true))
    .map(c => ({
      id: c.id,
      who: c.agent ?? 'unknown',
      note: c.stale ? `stale since ${c.since_short ?? 'unknown'}` : (c.branch ?? ''),
      isStale: c.stale === true,
    }))
  const messages = (s.messages ?? []).map(m => {
    // Who sent what kind, and whether it is for the user or for an agent; never the text itself (ADR-0034).
    const from = [m.from?.agent ?? 'unknown', m.from?.item ? `(${m.from.item})` : ''].filter(Boolean).join(' ')

    return `${m.to === 'user' ? 'Message for you' : 'Message'}: ${m.kind ?? 'note'} from ${from} · ${m.id}`
  })

  const taken = new Set([active?.id, ...working.map(w => w.id)])
  const rest = open.filter(v => !taken.has(v.id))
  const names = (['Ready', 'To review', 'Blocked', 'Later'] as const).filter(name => rest.some(v => groupOf(v) === name))
  // Rows already spoken for: the active block, the working list with its heading, the messages, and a heading and one
  // row for every group.
  const fixed = (active ? 6 : 0) + (working.length ? working.length + 1 : 0) + messages.length + names.length * 2
  let spare = Math.max(0, room - fixed)
  const groups = names.map(name => {
    const all = rest.filter(v => groupOf(v) === name)
    const extra = Math.min(all.length - 1, spare)
    spare -= extra

    return {
      name,
      count: all.length,
      rows: all.slice(0, 1 + extra).map(v => {
        const waits = waitsFor(v)

        return { id: v.id, text: waits.length ? `waits for ${waits.join(', ')} · ${shortTitle(v.title)}` : shortTitle(v.title) }
      }),
    }
  })
  const ready = groups.find(g => g.name === 'Ready')?.rows.map(r => r.id) ?? []
  const start = active ? undefined : rest.find(v => v.id === s.recommended && groupOf(v) === 'Ready')?.id ?? ready[0]

  return {
    active,
    start,
    working,
    messages,
    groups,
    empty: !active && open.length === 0 ? 'No open items. Say "plan this: <goal>" to add some.' : undefined,
  }
}

// The active item in one line, for the status line and the pane's small form: "P-70 · step 3 of 5".
export function activeText(s: PlanStatus | undefined) {
  if (!s?.current) return undefined

  return [s.current.id, steps(s.current)?.text ?? shortTitle(s.current.title)].filter(Boolean).join(' · ')
}

// What needs a person, or undefined: Claude Code draws a plugin's status text as a warning, so only a warning goes there.
export function attentionText(s: PlanStatus | undefined) {
  if (!s) return undefined
  const stale = (s.claims ?? []).filter(c => c.stale).map(c => c.id)
  const messages = (s.messages ?? []).length
  const parts = [
    stale.length ? `${stale.slice(0, 3).join(', ')}${stale.length > 3 ? ', …' : ''} stale` : '',
    messages ? `${messages} open message${messages === 1 ? '' : 's'}` : '',
  ].filter(Boolean)

  return parts.length ? parts.join(' · ') : undefined
}
