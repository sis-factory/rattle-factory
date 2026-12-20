import { useEffect, useState } from 'react'
import { STAGES, answer, cancel, isOver, tick, type Stage, type Task, type Tasks } from './factory'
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
  const [all, setAll] = useState<Tasks>({})
  const [selected, setSelected] = useState<string | null>(null)
  const [topDown, setTopDown] = useState(false)
  const [list, setList] = useState(!WEBGL)
  const [query, setQuery] = useState('')
  const [stopping, setStopping] = useState<string | null>(null)
  const [now, setNow] = useState(() => Date.now())

  useEffect(() => {
    const id = setInterval(() => setAll((before) => tick(before, Date.now())), TICK_MS)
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

  const change = (id: string, how: (t: Task) => Task) => setAll((before) => ({ ...before, [id]: how(before[id]) }))
  const tasks = Object.values(all)
    .filter((t) => `${t.id} ${t.title} ${STAGES[t.stage].label}`.toLowerCase().includes(query.toLowerCase()))
  const onFloor = tasks.filter((t) => !isOver(t) || now - t.updatedAt < LINGER_MS)
  const counts = (Object.keys(STAGES) as Stage[]).map((s) => [s, tasks.filter((t) => t.stage === s).length] as const).filter(([, n]) => n > 0)
  const spend = tasks.reduce((sum, t) => sum + t.costUsd, 0)
  const open = selected ? all[selected] : undefined
  const showStage = (stage: Stage) => { setQuery(STAGES[stage].label); setList(true) }

  return (
    <>
      <header className="topbar">
        <span className="brand">Rattle <span>Factory</span></span>
        <span className="env demo">Demo: made-up tickets</span>
        <span className="spacer" />
        <input className="search" type="search" value={query} placeholder="Find a ticket, title or stage" aria-label="Find tasks"
          onChange={(e) => setQuery(e.target.value)} />
      </header>
      <div className="toolbar">
        <div className="stats" aria-label="Tasks by stage">
          {counts.map(([s, n]) => (
            <button key={s} className="stat" onClick={() => showStage(s)}>
              <i className="dot" style={{ color: STAGES[s].color }} aria-hidden="true" />{STAGES[s].label}<b>{n}</b>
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
          onAnswer={(text) => change(open.id, (t) => answer(t, Date.now(), 'You', text))} />
      )}
      {list
        ? <TaskList tasks={tasks} selected={selected} onSelect={setSelected} now={now}
            note={WEBGL ? undefined : 'This browser cannot draw the 3D floor, so every task is listed here.'} />
        : <>
            <div className="card hint">Drag to orbit · right-drag to pan · scroll to zoom · click a robot · Esc closes</div>
            <div className="floor" aria-hidden="true"><Scene tasks={onFloor} selected={selected} onSelect={setSelected} onMore={showStage} topDown={topDown} /></div>
          </>}
      {stopping && (
        <Dialog title={`Cancel ${stopping}?`} danger confirm="Cancel the task" onCancel={() => setStopping(null)}
          onConfirm={() => { change(stopping, (t) => cancel(t, Date.now())); setStopping(null) }}>
          The work stops and its sandbox is deleted.
        </Dialog>
      )}
    </>
  )
}
