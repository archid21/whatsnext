import type { On } from 'claude-code'
import { expect, mock, test } from 'claude-code/testing'

import { activeText, attentionText, paneView, parseStatus, shortTitle, type PlanStatus } from './panel'

const PANE = {
  plugin: 'whatsnext',
  component: 'Pane',
  requestId: 'whatsnext-plan',
  props: {
    title: 'Plan',
    isFocused: false,
    bodyColumns: 80,
    placement: 'dock',
    scroll: { offset: 0, bodyRows: 20 },
    view: {},
  },
} as const

const LINE = { plugin: 'whatsnext', component: 'StatusLine', surface: 'terminal', props: { text: null, isManaged: false, isWorking: false, maxRows: 5, columns: 100 } } as const
const TURN = { answer: 'ok', durationMs: 1, isAborted: false, turnId: 't', reason: 'end_turn' } as const

// The shape `status --json` prints: every open item has `blocked_on`, an empty list when it waits for nothing.
const STATUS = {
  current: {
    id: 'P-70', title: 'Plan side panel: the checklist, the current item and who has what', status: 'in progress', section: 'Now', blocked_on: [],
    step: 'Write the pane tests', step_number: 3, total_steps: 5, next_action: 'Something older', blockers: 'none',
  },
  recommended: 'P-70',
  open: [
    { id: 'P-70', title: 'Plan side panel', status: 'in progress', section: 'Now', blocked_on: [] },
    { id: 'P-71', title: 'Checkpoints', status: 'in progress', section: 'Now', blocked_on: [] },
    { id: 'P-89', title: 'Agent messages (idea from repo-context-skills): an agent leaves a question', status: 'open', section: 'Next', blocked_on: [] },
    { id: 'P-90', title: 'Install backups', status: 'awaiting review', section: 'Next', blocked_on: [] },
    { id: 'P-80', title: 'Cross-machine claims', status: 'open', section: 'Next', blocked_on: ['P-74'] },
    { id: 'P-84', title: 'Capture during work', status: 'open', section: 'Later', blocked_on: [] },
  ],
  claims: [
    { id: 'P-70', agent: 'claude-code', branch: 'p-70-panel', since_short: '19:29Z', stale: false },
    { id: 'P-71', agent: 'codex', branch: 'p-71', since_short: '09:10Z', stale: true },
  ],
}
const IDLE = { ...STATUS, current: null, recommended: 'P-89', claims: [], open: STATUS.open.slice(2) }

function engine(on: On, placed: boolean, status: unknown = STATUS) {
  mock.store(on)
  mock.clock(on, { now: 1_800_000_000_000 })
  const seen = { status: 0, lines: [] as (string | undefined)[], prompts: [] as string[], toasts: [] as string[] }
  on('command.register', () => ({ value: undefined }))
  on('ui.open', () => ({ value: { isPlaced: placed } }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('turn.complete', () => ({ text: 'ok' }))
  on('ui.status', (_, e) => {
    seen.lines.push(e.text)

    return { value: undefined }
  })
  on('ui.toast', (_, e) => {
    seen.toasts.push(e.text)

    return { value: undefined }
  })
  on('prompt.submit', (_, e) => {
    seen.prompts.push(e.text)

    return { text: 'ok' }
  })
  on('session.id', () => ({ value: 's1' }))
  on('session.cwd', () => ({ value: '/project' }))
  on('process.run', (_, e) => {
    if (e.argv.includes('status')) seen.status += 1

    return { value: { exitCode: 0, stdout: e.argv.includes('status') ? JSON.stringify(status) : '{}', stderr: '' } }
  })
  on('ui.render', ($, e) => {
    const { Text } = $.ui.resolve(e)

    return <Text dimColor>{(e.props as { text?: string | null }).text ?? 'engine'}</Text>
  })

  return seen
}

async function start($: any, surface: 'terminal' | 'desktop' = 'desktop') {
  await $.session.start({ cwd: '/', surface, isInteractive: true })
  await $.turn.complete(TURN) // the start does not wait for the status: a turn end does
}

const words = (s: unknown, room = 20) => paneView(parseStatus(JSON.stringify(s)) as PlanStatus, room)

for (const surface of ['terminal', 'desktop'] as const) {
  test(`the pane shows the active item, its step and next action, who else works and the open items (${surface})`, async ($, on) => {
    engine(on, true)
    await start($, surface)
    const ui = await $.ui.mount({ ...PANE, surface })
    expect((await ui.find({ type: 'Text', text: /^P-70/ }))?.text).toBe('P-70  Plan side panel')
    expect((await ui.find({ type: 'Text', text: /claude-code/ }))?.text).toBe('claude-code · p-70-panel · since 19:29Z')
    expect((await ui.find({ type: 'Text', text: /^Next:/ }))?.text).toBe('Next: Write the pane tests')
    expect((await ui.find({ type: 'Text', text: /^P-71/ }))?.text).toBe('P-71  codex · stale since 09:10Z')
    expect((await ui.find({ type: 'Text', text: /^P-89/ }))?.text).toBe('P-89  Agent messages')
    expect((await ui.find({ type: 'Text', text: /^P-80/ }))?.text).toBe('P-80  waits for P-74 · Cross-machine claims')
    await ui.unmount()
  })

  test(`the pane's buttons say the words for the person (${surface})`, async ($, on) => {
    const seen = engine(on, true)
    await start($, surface)
    const ui = await $.ui.mount({ ...PANE, surface })
    await $.ui.press({ plugin: 'whatsnext', key: 'plan-done', surface })
    await $.ui.press({ plugin: 'whatsnext', key: 'plan-wrap-up', surface })
    await ui.unmount()
    expect(seen.prompts).toEqual(['mark P-70 done', 'wrap up'])
  })
}

test('with no active item the pane offers to start the recommended one', async ($, on) => {
  const seen = engine(on, true, IDLE)
  await start($)
  const ui = await $.ui.mount({ ...PANE, surface: 'desktop' })
  expect(await ui.find({ type: 'Text', text: /^No active item$/ })).toBeDefined()
  await $.ui.press({ plugin: 'whatsnext', key: 'plan-start', surface: 'desktop' })
  await ui.unmount()
  expect(seen.prompts).toEqual(['start P-89'])
})

test('an item is blocked only when it waits for an open item', () => {
  // `blocked_on: []` is what the status sends for an item that waits for nothing.
  expect(words(STATUS).groups.map(g => [g.name, g.rows.map(r => r.id)])).toEqual([
    ['Ready', ['P-89']], ['To review', ['P-90']], ['Blocked', ['P-80']], ['Later', ['P-84']]])
})

test('a stale claim comes first, and the active item is not listed twice', () => {
  const claims = [{ id: 'P-1', agent: 'codex' }, { id: 'P-2', agent: 'gemini', since_short: '01:00Z', stale: true }, ...STATUS.claims]
  expect(words({ ...STATUS, claims }).working.map(w => w.id)).toEqual(['P-2', 'P-71', 'P-1'])
})

test('steps: some done, all done and none', () => {
  const at = (more: object) => words({ ...STATUS, current: { ...STATUS.current, ...more } }).active?.steps
  expect(at({})).toEqual({ done: 2, total: 5, text: 'step 3 of 5' })
  expect(at({ step_number: null })).toEqual({ done: 5, total: 5, text: 'all 5 steps done' })
  expect(at({ step_number: null, total_steps: 0 })).toBeUndefined()
})

test('the pane is drawn at the first render, before any status, and in its small form', async ($, on) => {
  engine(on, true)
  let ui = await $.ui.mount({ ...PANE, surface: 'desktop' })
  expect(await ui.find({ type: 'Text', text: /No plan status yet/ })).toBeDefined()
  await ui.unmount()
  await start($)
  ui = await $.ui.mount({ ...PANE, props: { ...PANE.props, placement: 'widget' }, surface: 'desktop' })
  expect((await ui.find({ type: 'Text' }))?.text).toBe('P-70 · step 3 of 5')
  expect(await ui.find({ type: 'Button' })).toBeUndefined()
  await ui.unmount()
})

test('the pane refreshes at each main-thread turn end, not after a subagent turn', async ($, on) => {
  const seen = engine(on, true)
  await start($)
  const before = seen.status
  await $.turn.complete(TURN)
  expect(seen.status).toBe(before + 1)
  await $.turn.complete({ ...TURN, agentId: 'sub-1' })
  expect(seen.status).toBe(before + 1)
})

test('the pane is not placed: the terminal status line names the active item, and only a warning goes in the status text', async ($, on) => {
  const seen = engine(on, false)
  await start($, 'terminal')
  const ui = await $.ui.mount(LINE)
  expect((await ui.find({ type: 'Text' }))?.text).toBe('whatsnext: P-70 · step 3 of 5')
  await ui.unmount()
  expect(seen.lines[seen.lines.length - 1]).toBe('P-71 stale')
})

test('the pane is placed: neither line shows', async ($, on) => {
  const seen = engine(on, true)
  await start($, 'terminal')
  const ui = await $.ui.mount(LINE)
  expect((await ui.find({ type: 'Text' }))?.text).toBe('engine')
  await ui.unmount()
  expect(seen.lines[seen.lines.length - 1]).toBeUndefined()
})

test('outside the terminal the status text carries both', async ($, on) => {
  const seen = engine(on, false)
  await start($, 'desktop')
  expect(seen.lines[seen.lines.length - 1]).toBe('P-70 · step 3 of 5 · P-71 stale')
})

test('an open message shows as one line with its sender and id, not its text', () => {
  const messages = [{ id: 'M-1', kind: 'question', text: 'secret words', from: { agent: 'codex', item: 'P-88' } }]
  const view = words({ ...STATUS, messages })
  expect(view.messages).toEqual(['Message: question from codex (P-88) · M-1'])
  expect(JSON.stringify(view).includes('secret words')).toBe(false)
})

test('a message to the user says it is for them, and counts as needing attention', () => {
  const from = { agent: 'codex', item: 'P-88' }
  const messages = [{ id: 'M-1', kind: 'question', to: 'user', from }, { id: 'M-2', kind: 'review', to: 'P-70', from }]
  expect(words({ ...STATUS, messages }).messages).toEqual([
    'Message for you: question from codex (P-88) · M-1',
    'Message: review from codex (P-88) · M-2',
  ])
  expect(attentionText({ messages })).toBe('2 open messages')
})

test('helpers: titles, one-line texts, missing fields and lists cut to the room', () => {
  expect(shortTitle('Capture during work, not only at wrap-up (idea from gemkeeper): a hook')).toBe('Capture during work, not only at wrap-up')
  expect(shortTitle('Fix: the banner')).toBe('Fix: the banner') // too little before the colon
  expect(shortTitle(undefined)).toBe('')
  expect(activeText(parseStatus('{"handoff": null}'))).toBeUndefined()
  expect(attentionText(parseStatus('{"handoff": null}'))).toBeUndefined()
  expect(parseStatus('not json')).toBeUndefined()
  expect(words({ current: null, open: [], claims: [] }).empty).toBe('No open items. Say "plan this: <goal>" to add some.')
  const many = Array.from({ length: 30 }, (_, i) => ({ id: `P-${i}`, title: 't', section: i < 20 ? 'Next' : 'Later', blocked_on: [] }))
  const view = words({ current: null, claims: [], open: many }, 12)
  expect(view.groups.map(g => [g.name, g.count, g.rows.length])).toEqual([['Ready', 20, 9], ['Later', 10, 1]])
  expect(view.start).toBe('P-0')
})
