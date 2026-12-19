import { tabUser } from '@/api/accounts'

interface Snapshot {
  userId: string | null
  pending: boolean
  missedSecret: boolean
}

let memory: Snapshot = { userId: null, pending: false, missedSecret: false }
let snapshot: Snapshot = { ...memory }
let lifecycle = 0
const listeners = new Set<() => void>()
const missedListeners = new Set<() => void>()

function emit() {
  snapshot = { ...memory }
  for (const listener of listeners) listener()
}

function reset() {
  lifecycle += 1
  memory = { userId: null, pending: false, missedSecret: false }
  emit()
}

function notifyMissed() {
  for (const listener of missedListeners) listener()
}

function ensureOwner(userId: string) {
  if (memory.userId !== null && (memory.userId !== userId || tabUser() !== userId)) reset()
  if (memory.userId === null) memory = { ...memory, userId }
}

export function resetAuthorKeyMemory() {
  if (memory.userId !== null || memory.pending || memory.missedSecret) reset()
  else lifecycle += 1
}

export function adoptAuthorKeyMemory(userId: string) {
  if (memory.userId !== null && (memory.userId !== userId || tabUser() !== userId)) reset()
}

export function beginAuthorKeyWrite(userId: string) {
  ensureOwner(userId)
  memory = { ...memory, pending: true }
  emit()
  return lifecycle
}

export function endAuthorKeyWrite(userId: string, token: number, missedSecret: boolean) {
  if (memory.userId !== userId || lifecycle !== token || tabUser() !== userId) {
    if (memory.userId !== null && tabUser() !== memory.userId) reset()
    return false
  }
  memory = { ...memory, pending: false, missedSecret: memory.missedSecret || missedSecret }
  emit()
  if (missedSecret) notifyMissed()
  return true
}

export function isAuthorKeyWritePending(userId: string) {
  return memory.userId === userId && tabUser() === userId && memory.pending
}

export function isAuthorKeyMemoryCurrent(token: number) {
  return lifecycle === token
}

export function consumeMissedAuthorKeySecret(userId: string) {
  if (memory.userId !== userId || tabUser() !== userId) {
    if (memory.userId !== null && tabUser() !== memory.userId) reset()
    return false
  }
  if (!memory.missedSecret) return false
  memory = { ...memory, missedSecret: false }
  emit()
  return true
}

export function subscribeAuthorKeyMemory(listener: () => void) {
  listeners.add(listener)
  return () => {
    listeners.delete(listener)
  }
}

export function subscribeMissedAuthorKeySecret(listener: () => void) {
  missedListeners.add(listener)
  if (memory.missedSecret) listener()
  return () => {
    missedListeners.delete(listener)
  }
}

export function getAuthorKeyMemorySnapshot() {
  return snapshot
}
