import { STAGES, type Task } from './factory'

const ago = (seconds: number) => (seconds < 10 ? 'just now' : seconds < 60 ? `${seconds} s ago` : `${Math.floor(seconds / 60)} min ago`)

/** Every task as a table: for screen readers and keyboards, and for browsers that can't draw the floor. */
export default function TaskList({ tasks, selected, onSelect, now, note }: {
  tasks: Task[]; selected: string | null; onSelect: (id: string) => void; now: number; note?: string
}) {
  return (
    <section className={`card list${selected ? '' : ' full'}`} aria-label="Tasks">
      {note && <p>{note}</p>}
      <table>
        <caption className="sr-only">Tasks, most recently updated first</caption>
        <thead><tr>{['Ticket', 'Title', 'Stage', 'Updated'].map((h) => <th key={h} scope="col">{h}</th>)}</tr></thead>
        <tbody>
          {tasks.toSorted((a, b) => b.updatedAt - a.updatedAt).map((t) => (
            <tr key={t.id} className={selected === t.id ? 'sel' : ''}>
              <td><button className="linkish" aria-pressed={selected === t.id} onClick={() => onSelect(t.id)}>{t.id}</button></td>
              <td>{t.title}</td>
              <td><span aria-hidden="true" style={{ color: STAGES[t.stage].color }}>● </span>{STAGES[t.stage].label}</td>
              <td>{ago(Math.round((now - t.updatedAt) / 1000))}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  )
}
