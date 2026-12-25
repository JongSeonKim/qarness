import { type CellKind, cellShapes } from './grid-cell'

/** 칸 안의 아이콘이다. */
export function CellIcon({ kind }: { kind: CellKind }) {
  const { icon: Icon, filled } = cellShapes[kind]
  return Icon ? <Icon className="size-3.5" aria-hidden="true" fill={filled ? 'currentColor' : 'none'} /> : null
}
