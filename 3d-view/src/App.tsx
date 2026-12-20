import { useEffect, useReducer, useRef, useState } from 'react'
import { TERMINAL, emptyState, type Stage } from './events'
import { reduce } from './reducer'
import { tick } from './simulator'
import { STAGE_COLOR } from './layout'
import { LABEL } from './labels'
import { MENTION } from './config'
import DetailPanel from './DetailPanel'
import Dialog from './Dialog'
import Scene from './Scene'
import TaskList from './TaskList'

const LINGER_MS = 6000 // how long a finished task stays visible before leaving the floor
// ?tick=300 speeds it up.
const TICK_MS = Number(new URLSearchParams(location.search).get('tick')) || 1200
// Without WebGL the floor can't be drawn, and the list is all there is.
const WEBGL = (() => {
  try { const c = document.createElement('canvas'); return !!(c.getContext('webgl2') || c.getContext('webgl')) } catch { return false }
})()

/** A demo: every ticket in it is made up. It isn't connected to a running factory yet. */
export default function App() {
  const [state, dispatch] = useReducer(reduce, emptyState)
  const [selected, setSelected] = useState<string | null>(null)
  const [topDown, setTopDown] = useState(false)
  const [list, setList] = useState(!WEBGL)
  const [query, setQuery] = useState('')
  const [stopping, setStopping] = useState<string | null>(null)
  const [now, setNow] = useState(() => Date.now())
  const stateRef = useRef(state)
  useEffect(() => { stateRef.current = state }, [state])

  useEffect(() => {
    let seq = 0
    const id = setInterval(() => tick(stateRef.current, Math.random, Date.now(), seq++).forEach(dispatch), TICK_MS)
    return () => clearInterval(id)
  }, [])
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), 1000) // so finished tasks leave the floor
    return () => clearInterval(id)
  }, [])
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape' || e.target instanceof HTMLTextAreaElement) return
      setStopping(null)
      setSelected(null)
    }
    addEventListener('keydown', onKey)
    return () => removeEventListener('keydown', onKey)
  }, [])

  const tasks = Object.values(state.tasks)
    .filter((t) => `${t.jiraKey} ${t.title} ${LABEL[t.stage]}`.toLowerCase().includes(query.toLowerCase()))
  const onFloor = tasks.filter((t) => !TERMINAL.has(t.stage) || t.stage === 'pr_opened' || now - t.updatedAt < LINGER_MS)
  const counts = (Object.keys(LABEL) as Stage[]).map((s) => [s, tasks.filter((t) => t.stage === s).length] as const).filter(([, n]) => n > 0)
  const spend = tasks.reduce((sum, t) => sum + t.costUsd, 0)
  const open = selected ? state.tasks[selected] : undefined
  const showStage = (stage: Stage) => { setQuery(LABEL[stage]); setList(true) }

  return (
    <>
      <header className="topbar">
        <span className="brand">Software <span>Factory</span></span>
        <span className="env demo">Demo: made-up tickets</span>
        <span className="spacer" />
        <input className="search" type="search" value={query} placeholder="Find a ticket, title or stage" aria-label="Find tasks"
          onChange={(e) => setQuery(e.target.value)} />
      </header>
      <div className="toolbar">
        <div className="stats" aria-label="Tasks by stage">
          {counts.map(([s, n]) => (
            <button key={s} className="stat" onClick={() => showStage(s)}>
              <i className="dot" style={{ color: STAGE_COLOR[s] }} aria-hidden="true" />{LABEL[s]}<b>{n}</b>
            </button>
          ))}
          <span className="stat">Spend<b>${spend.toFixed(2)}</b></span>
          {query && <button className="stat clear" onClick={() => setQuery('')}>Clear “{query}” ×</button>}
        </div>
        <span className="spacer" />
        {WEBGL && <button className="btn" aria-pressed={list} onClick={() => setList((v) => !v)}>{list ? 'Floor view' : 'List view'}</button>}
        {WEBGL && !list && <button className="btn" aria-pressed={topDown} onClick={() => setTopDown((v) => !v)}>{topDown ? 'Perspective' : 'Top-down'}</button>}
      </div>
      {open && (
        <DetailPanel task={open} now={now} onStop={() => setStopping(open.id)} onClose={() => setSelected(null)}
          onAnswer={(text) => dispatch({ type: 'agent.answered', taskId: open.id, text: `${MENTION} ${text}`, actor: 'you', ts: Date.now() })} />
      )}
      {list
        ? <TaskList tasks={tasks} selected={selected} onSelect={setSelected} stageOf={(t) => LABEL[t.stage]} now={now} full={!open} beside={false}
            note={WEBGL ? undefined : 'This browser cannot draw the 3D floor, so every task is listed here.'} />
        : <>
            <div className="card hint">Drag to orbit · right-drag to pan · scroll to zoom · click a robot · Esc closes</div>
            <div className="floor" aria-hidden="true"><Scene tasks={onFloor} selected={selected} onSelect={setSelected} onMore={showStage} topDown={topDown} /></div>
          </>}
      {stopping && state.tasks[stopping] && (
        <Dialog title={`Cancel ${state.tasks[stopping].jiraKey}?`} danger confirm="Cancel the task" onCancel={() => setStopping(null)}
          onConfirm={() => { dispatch({ type: 'task.killed', taskId: stopping, ts: Date.now() }); setStopping(null) }}>
          The work stops and its sandbox is deleted.
        </Dialog>
      )}
    </>
  )
}
