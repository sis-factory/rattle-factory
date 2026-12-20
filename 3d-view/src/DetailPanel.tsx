import { useEffect, useRef, useState, type FormEvent } from 'react'
import { TERMINAL, type LogSource, type Stage, type Task } from './events'
import { STAGE_COLOR } from './layout'
import { LABEL } from './labels'
import { MENTION } from './config'

const STEPS: Stage[] = ['discovered', 'classifying', 'checked_out', 'context', 'running', 'publishing', 'pr_opened', 'merged']
const SOURCE_COLOR: Record<LogSource, string> = { temporal: '#7dcfff', jira: '#ff9e64', gateway: '#bb9af7', claude: '#9ece6a', sandbox: '#e0af68' }
const SOURCE_NAME: Record<LogSource, string> = { temporal: 'factory', jira: 'jira', gateway: 'locks', claude: 'claude', sandbox: 'sandbox' }
const time = (ts: number) => new Date(ts).toLocaleTimeString([], { hour12: false })

export default function DetailPanel({ task, now, onStop, onAnswer, onClose }: {
  task: Task; now: number; onStop: () => void; onAnswer: (text: string) => void; onClose: () => void
}) {
  const [text, setText] = useState('')
  const end = useRef<HTMLDivElement>(null)
  useEffect(() => { end.current?.scrollIntoView({ block: 'end' }) }, [task.logs.length])
  const at = STEPS.indexOf(task.reached === 'sandbox_created' || task.reached === 'asking' ? 'running' : task.reached)
  const over = TERMINAL.has(task.stage)
  const send = (e: FormEvent) => {
    e.preventDefault()
    if (!text.trim()) return
    onAnswer(text.trim())
    setText('')
  }
  return (
    <aside className="card panel" aria-label={`Task ${task.jiraKey}`}>
      <button className="close" onClick={onClose} aria-label="Close (Esc)">×</button>
      <h3>{task.jiraKey}</h3>
      <div className="sub">{task.title}</div>
      <div className="steps" style={{ color: STAGE_COLOR[task.stage] }}>
        {STEPS.map((s, i) => (
          <div key={s} className={`step${i <= at ? ' on' : ''}${i === at && !over ? ' now' : ''}`}><i /><small title={LABEL[s]}>{LABEL[s]}</small></div>
        ))}
      </div>
      <dl>
        <dt>Stage</dt><dd style={{ color: STAGE_COLOR[task.stage] }}>{LABEL[task.stage]}</dd>
        <dt>Sandbox</dt><dd>{task.slot !== null ? 'Running' : at > 4 || over ? 'Deleted' : 'Not started'}</dd>
        <dt>Spend</dt><dd>${task.costUsd.toFixed(2)} of at most ${task.budgetUsd.toFixed(2)}</dd>
        <dt>Started</dt><dd>{Math.round((now - task.startedAt) / 1000)} seconds ago</dd>
      </dl>
      <div className="logs" aria-label="Log">
        {task.logs.map((l, i) => (
          <div key={i}><span className="ts">{time(l.ts)}</span><span className="src" style={{ color: SOURCE_COLOR[l.source] }}>{SOURCE_NAME[l.source]}</span>{l.text}</div>
        ))}
        <div ref={end} />
      </div>
      {task.stage === 'asking' && (
        <form className="answer" onSubmit={send}>
          <div className="question">{task.conversation.at(-1)?.text}</div>
          <textarea value={text} rows={2} placeholder={`${MENTION} ...`} aria-label="Your answer" onChange={(e) => setText(e.target.value)} />
          <button className="btn primary" disabled={!text.trim()}>Answer</button>
        </form>
      )}
      {!over && <button className="btn primary danger wide" onClick={onStop}>Cancel this task</button>}
    </aside>
  )
}
