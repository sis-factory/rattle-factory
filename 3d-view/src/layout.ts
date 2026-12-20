import type { Task } from './factory'

// With the system's "reduce motion" setting the scene's decoration holds still (robots still move to their stations: that is information).
export const CALM = typeof matchMedia !== 'undefined' && matchMedia('(prefers-reduced-motion: reduce)').matches
export const motionTime = (clock: { elapsedTime: number }) => (CALM ? 0 : clock.elapsedTime)
export const spin = (dt: number) => (CALM ? 0 : dt)

// A zigzag: stations alternate either side of the centre line (z), so the floor's depth is used and the line stays short enough to see
// whole. Neighbours are about 27 apart along the belt; the sandbox block (slots x 3 to 13.8, z -2.8 to 2.8) sits on the centre line.
const ZIG = 13
export const STATIONS = {
  inbox: [-22, 0, ZIG],
  planning: [-16, 0, -ZIG],
  coding: [-10, 0, ZIG],
  rules: [-4, 0, -ZIG],
  locks: [20, 0, -ZIG],
  review: [26, 0, ZIG],
} as const

/** The belt's route, inbox to pull requests, through every station and across the sandbox block. */
export const ROUTE: [number, number][] = [
  [STATIONS.inbox[0], STATIONS.inbox[2]], [STATIONS.planning[0], STATIONS.planning[2]], [STATIONS.coding[0], STATIONS.coding[2]],
  [STATIONS.rules[0], STATIONS.rules[2]], [1.2, 0], [15.6, 0], [STATIONS.locks[0], STATIONS.locks[2]], [STATIONS.review[0], STATIONS.review[2]],
]

export const slotPosition = (slot: number): [number, number, number] => [
  3 + (slot % 4) * 3.6,
  0,
  (Math.floor(slot / 4) - 1) * 2.8,
]

/** Where a robot stands: in its sandbox, or in a row at the station of its stage. */
export function taskPosition({ stage, slot }: Task, index: number): [number, number, number] {
  if (slot !== null) {
    const [x, , z] = slotPosition(slot)
    return [x, 0.9, z]
  }
  const along = (index % 4) * 0.6 - 0.9 + Math.floor(index / 4) * 0.8
  const at = (station: keyof typeof STATIONS, dx = 0, y = 0.5): [number, number, number] =>
    [STATIONS[station][0] + dx, y, STATIONS[station][2] + along]
  switch (stage) {
    case 'picked_up': return at('inbox')
    case 'planning': return at('planning', 0, 0.9)
    case 'coding': return at('coding')
    case 'rules': return at('rules', 1.6)
    case 'locks': return at('locks', 0, 0.9)
    case 'cancelled': return at('review', 3) // parked off to the side
    default: return at('review')
  }
}
