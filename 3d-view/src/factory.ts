// The demo's tickets, all made up. They go through the factory's real steps, only much faster.

export const STAGES = {
  picked_up: { label: 'Picked up', color: '#7aa2f7' },
  planning: { label: 'Plan + design', color: '#73daca' },
  coding: { label: 'Coding', color: '#7dcfff' },
  rules: { label: 'Rule check', color: '#2ac3de' },
  sandbox: { label: 'Sandbox up', color: '#e0af68' },
  testing: { label: 'Testing', color: '#9ece6a' },
  stuck: { label: 'Needs help', color: '#ff9e64' },
  locks: { label: 'Two locks', color: '#c0caf5' },
  review: { label: 'In review', color: '#bb9af7' },
  merged: { label: 'Merged', color: '#9ece6a' },
  cancelled: { label: 'Cancelled', color: '#565f89' },
} as const
export type Stage = keyof typeof STAGES
export type Source = 'jira' | 'factory' | 'claude' | 'sandbox' | 'locks'

export interface Task {
  id: string
  title: string
  stage: Stage
  reached: Stage // how far it got, also when it was cancelled
  planned: number // planning steps done: plan, design, approval
  slot: number | null // its place in the sandbox block
  costUsd: number
  startedAt: number
  updatedAt: number
  log: { at: number; source: Source; text: string }[]
}
export type Tasks = Record<string, Task>

export const SLOTS = 12
export const PLAN_STEPS = 3
export const LIMIT_USD = 5 // the usual limit for one ticket
export const QUESTION = 'The tests failed twice, so I need help. Write @ai retry, or @ai cancel.'
export const isOver = (t: Task) => t.stage === 'merged' || t.stage === 'cancelled'

const MOST_AT_WORK = 9
const TITLES = ["List a customer's invoices", 'Add a discount code', 'Round totals correctly', 'Refuse empty baskets', 'Show the newest order first']
const CHECKS = ['network cards: lo, and nothing else', 'kernel: gVisor', 'keys found: none']
const ARCHITECT = 'Ann (architect)'
const PLANNING: [Source, string][] = [
  ['claude', 'Plan: one story, with acceptance criteria'],
  ['claude', 'Design: one task, tests included'],
  ['jira', `${ARCHITECT}: @ai approve`],
]

const note = (t: Task, at: number, source: Source, text: string): Task => ({ ...t, updatedAt: at, log: [...t.log, { at, source, text }] })
const move = (t: Task, stage: Stage, at: number, source: Source, text: string): Task => ({ ...note(t, at, source, text), stage, reached: stage })

export const answer = (t: Task, now: number, who: string, text: string) => move(t, 'testing', now, 'jira', `${who}: @ai ${text}`)
export const cancel = (t: Task, now: number): Task => ({ ...note(t, now, 'jira', 'Cancelled'), stage: 'cancelled', slot: null })

function freeSlot(tasks: Tasks): number | null {
  const used = new Set(Object.values(tasks).map((t) => t.slot))
  return Array.from({ length: SLOTS }, (_, i) => i).find((i) => !used.has(i)) ?? null
}

function step(t: Task, tasks: Tasks, now: number): Task {
  const chance = Math.random()
  const paid = { ...t, costUsd: t.costUsd + 0.01 + Math.random() * 0.02 }
  switch (t.stage) {
    case 'picked_up':
      return move(t, 'planning', now, 'factory', 'Workflow started; it survives restarts')
    case 'planning':
      if (t.planned === PLAN_STEPS) return move(t, 'coding', now, 'claude', 'Writing the change. No tools, only files in and files out')
      return { ...note(paid, now, ...PLANNING[t.planned]), planned: t.planned + 1 }
    case 'coding':
      return move(paid, 'rules', now, 'factory', 'Checking the change before it may run')
    case 'rules':
      return { ...move(t, 'sandbox', now, 'factory', 'No keys, no edited tests. New sandbox started'), slot: freeSlot(tasks) }
    case 'sandbox':
      return move(t, 'testing', now, 'sandbox', 'pytest -q')
    case 'testing': {
      if (chance > 0.25) {
        const passed = note(t, now, 'sandbox', 'pytest -q: 12 passed')
        return { ...move(passed, 'locks', now, 'factory', 'Sandbox deleted. May this person change code?'), slot: null }
      }
      const failed = 'pytest -q: 1 failed, 11 passed'
      const twice = note(note(note(t, now, 'sandbox', failed), now, 'claude', 'Second try'), now, 'sandbox', failed)
      return move(twice, 'stuck', now, 'jira', 'Asked a person for help')
    }
    case 'locks':
      return move(note(t, now, 'locks', 'Python: yes. Rattle: yes'), 'review', now, 'locks', 'Pull request opened')
    case 'stuck': // people take their time
      return chance < 0.3 ? answer(t, now, ARCHITECT, 'retry') : t
    case 'review':
      return chance < 0.3 ? move(t, 'merged', now, 'jira', `Merged by ${ARCHITECT}`) : t
    default:
      return t
  }
}

/** A moment later: some tickets moved on, and sometimes there is a new one. */
export function tick(before: Tasks, now: number): Tasks {
  const pick = (from: string[]) => from[Math.floor(Math.random() * from.length)]
  const tasks = { ...before }
  for (const t of Object.values(before)) {
    if (Math.random() < 0.35) tasks[t.id] = step(t, tasks, now)
    else if (t.stage === 'testing' && Math.random() < 0.3) tasks[t.id] = note(t, now, 'sandbox', pick(CHECKS))
  }
  const atWork = Object.values(tasks).filter((t) => !isOver(t) && t.stage !== 'review').length
  if (atWork < MOST_AT_WORK && Math.random() < 0.6) {
    const id = `SHOP-${100 + Object.keys(tasks).length}`
    const fresh: Task = { id, title: pick(TITLES), stage: 'picked_up', reached: 'picked_up', planned: 0, slot: null, costUsd: 0, startedAt: now, updatedAt: now, log: [] }
    tasks[id] = note(fresh, now, 'jira', 'Label "ai" found; changed to "ai-routed"')
  }
  return tasks
}
