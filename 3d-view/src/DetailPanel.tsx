import { useEffect, useRef, useState, type FormEvent } from 'react'
import { LIMIT_USD, QUESTION, STAGES, isOver, type Source, type Stage, type Task } from './factory'

const STEPS: Stage[] = ['picked_up', 'planning', 'coding', 'rules', 'testing', 'locks', 'review', 'merged']
const SOURCE_COLOR: Record<Source, string> = { factory: '#7dcfff', jira: '#ff9e64', locks: '#bb9af7', claude: '#9ece6a', sandbox: '#e0af68' }
const time = (ts: number) => new Date(ts).toLocaleTimeString([], { hour12: false })

export default function DetailPanel({ task, now, onStop, onAnswer, onClose }: {
  task: Task; now: number; onStop: () => void; onAnswer: (text: string) => void; onClose: () => void
}) {
  const [text, setText] = useState('')
  const end = useRef<HTMLDivElement>(null)
  useEffect(() => { end.current?.scrollIntoView({ block: 'end' }) }, [task.log.length])
  const at = STEPS.indexOf(task.reached === 'sandbox' || task.reached === 'stuck' ? 'testing' : task.reached)
  const over = isOver(task)
  const send = (e: FormEvent) => {
    e.preventDefault()
    if (!text.trim()) return
    onAnswer(text.trim())
    setText('')
  }
  return (
    <aside className="card panel" aria-label={`Task ${task.id}`}>
      <button className="close" onClick={onClose} aria-label="Close (Esc)">×</button>
      <h3>{task.id}</h3>
      <div className="sub">{task.title}</div>
      <div className="steps" style={{ color: STAGES[task.stage].color }}>
        {STEPS.map((s, i) => (
          <div key={s} className={`step${i <= at ? ' on' : ''}${i === at && !over ? ' now' : ''}`}><i /><small title={STAGES[s].label}>{STAGES[s].label}</small></div>
        ))}
      </div>
      <dl>
        <dt>Stage</dt><dd style={{ color: STAGES[task.stage].color }}>{STAGES[task.stage].label}</dd>
        <dt>Sandbox</dt><dd>{task.slot !== null ? 'Running' : at >= STEPS.indexOf('testing') ? 'Deleted' : 'Not started'}</dd>
        <dt>Spend</dt><dd>${task.costUsd.toFixed(2)} of at most ${LIMIT_USD.toFixed(2)}</dd>
        <dt>Started</dt><dd>{Math.round((now - task.startedAt) / 1000)} seconds ago</dd>
      </dl>
      <div className="logs" aria-label="Log">
        {task.log.map((l, i) => (
          <div key={i}><span className="ts">{time(l.at)}</span><span className="src" style={{ color: SOURCE_COLOR[l.source] }}>{l.source}</span>{l.text}</div>
        ))}
        <div ref={end} />
      </div>
      {task.stage === 'stuck' && (
        <form className="answer" onSubmit={send}>
          <div className="question">{QUESTION}</div>
          <textarea value={text} rows={2} placeholder="retry" aria-label="Your answer" onChange={(e) => setText(e.target.value)} />
          <button className="btn primary" disabled={!text.trim()}>Answer</button>
        </form>
      )}
      {!over && <button className="btn primary danger wide" onClick={onStop}>Cancel this task</button>}
    </aside>
  )
}
