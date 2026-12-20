import type { Stage } from './events'

export const LABEL: Record<Stage, string> = {
  discovered: 'Picked up', classifying: 'Plan + design', checked_out: 'Coding', context: 'Rule check', sandbox_created: 'Sandbox up',
  running: 'Testing', publishing: 'Two locks', asking: 'Needs help', pr_opened: 'In review', revising: 'Revising', merged: 'Merged',
  closed: 'Closed', left_open: 'Left open', split: 'Split', bounced: 'Sent back', timed_out: 'Expired', failed: 'Failed', killed: 'Cancelled',
}
