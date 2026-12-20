import { MENTION } from './config'
import { TERMINAL, type FactoryEvent, type FactoryState, type LogSource } from './events'

// Made-up tickets that go through the factory's real steps, only much faster.
const TITLES = ["List a customer's invoices", 'Add a discount code', 'Round totals correctly', 'Refuse empty baskets', 'Show the newest order first']
const CHECKS = ['network cards: lo, and nothing else', 'kernel: gVisor', 'keys found: none']
const PEOPLE = ['Ann (architect)', 'Olu (product owner)']

const log = (taskId: string, ts: number, source: LogSource, text: string): FactoryEvent =>
  ({ type: 'log.line', taskId, source, text, ts })

/** Pure: given the current state and a random source, returns the events for one tick. */
export function tick(state: FactoryState, rand: () => number, now: number, seq: number): FactoryEvent[] {
  const events: FactoryEvent[] = []
  const pick = <T,>(xs: readonly T[]): T => xs[Math.floor(rand() * xs.length)]
  const tasks = Object.values(state.tasks)
  const active = tasks.filter((t) => !TERMINAL.has(t.stage))

  if (active.length < 9 && rand() < 0.6) {
    const key = `SHOP-${100 + seq}`
    events.push({ type: 'task.discovered', taskId: key, jiraKey: key, title: pick(TITLES), ts: now })
    events.push(log(key, now, 'jira', 'Label "ai" found; changed to "ai-routed"'))
  }

  for (const t of tasks) {
    if (t.stage !== 'pr_opened' || rand() > 0.1) continue
    const who = pick(PEOPLE)
    events.push({ type: 'pr.merged', taskId: t.id, actor: who, ts: now })
    events.push(log(t.id, now, 'jira', `Merged by ${who}`))
  }

  for (const t of active) {
    const id = t.id
    if (t.stage === 'running' && rand() < 0.3) events.push(log(id, now, 'sandbox', pick(CHECKS)))
    if (rand() > 0.35) continue
    const cost = () => events.push({ type: 'cost.updated', taskId: id, costUsd: +(t.costUsd + 0.01 + rand() * 0.02).toFixed(2), ts: now })
    switch (t.stage) {
      case 'discovered':
        events.push({ type: 'classify.started', taskId: id, ts: now })
        events.push(log(id, now, 'temporal', 'Workflow started; it survives restarts'))
        break
      case 'classifying':
        if (!t.classifications.plan) {
          events.push({ type: 'classify.result', taskId: id, classifier: 'plan', result: 'one story', ts: now })
          events.push(log(id, now, 'claude', 'Plan: one story, with acceptance criteria'))
          cost()
        } else if (!t.classifications.design) {
          events.push({ type: 'classify.result', taskId: id, classifier: 'design', result: 'one task', ts: now })
          events.push(log(id, now, 'claude', 'Design: one task, tests included'))
          cost()
        } else if (!t.classifications.approval) {
          events.push({ type: 'classify.result', taskId: id, classifier: 'approval', result: PEOPLE[0], ts: now })
          events.push(log(id, now, 'jira', `${PEOPLE[0]}: ${MENTION} approve`))
        } else {
          events.push({ type: 'repo.checked_out', taskId: id, ts: now })
          events.push(log(id, now, 'claude', 'Writing the change. No tools, only files in and files out'))
        }
        break
      case 'checked_out':
        cost()
        events.push({ type: 'context.started', taskId: id, ts: now })
        events.push(log(id, now, 'temporal', 'Checking the change before it may run'))
        break
      case 'context':
        events.push({ type: 'sandbox.created', taskId: id, ts: now })
        events.push(log(id, now, 'temporal', 'No keys, no edited tests. New sandbox started'))
        break
      case 'sandbox_created':
        events.push({ type: 'agent.running', taskId: id, ts: now })
        events.push(log(id, now, 'sandbox', 'pytest -q'))
        break
      case 'running':
        if (rand() < 0.25) {
          const text = `The tests failed twice, so I need help. Write ${MENTION} retry, or ${MENTION} cancel.`
          events.push(log(id, now, 'sandbox', 'pytest -q: 1 failed, 11 passed'))
          events.push(log(id, now, 'claude', 'Second try'))
          events.push(log(id, now, 'sandbox', 'pytest -q: 1 failed, 11 passed'))
          events.push({ type: 'agent.asked_question', taskId: id, text, reason: 'question', ts: now })
          events.push(log(id, now, 'jira', 'Asked a person for help'))
        } else {
          events.push(log(id, now, 'sandbox', 'pytest -q: 12 passed'))
          events.push({ type: 'publish.started', taskId: id, ts: now })
          events.push(log(id, now, 'temporal', 'Sandbox deleted. May this person change code?'))
        }
        break
      case 'publishing':
        events.push(log(id, now, 'gateway', 'Python: yes. Rattle: yes'))
        events.push({ type: 'pr.opened', taskId: id, prUrl: 'demo', ts: now })
        events.push(log(id, now, 'gateway', 'Pull request opened'))
        break
      case 'asking':
        if (rand() > 0.3) break // people take their time
        events.push({ type: 'agent.answered', taskId: id, text: `${MENTION} retry`, actor: PEOPLE[0], ts: now })
        events.push(log(id, now, 'jira', `${PEOPLE[0]}: ${MENTION} retry`))
        break
    }
  }
  return events
}
