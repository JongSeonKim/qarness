import { act } from '@testing-library/react'
import { vi } from 'vitest'

/** 대역 시계를 흘린다. `vi.useFakeTimers`를 켠 시험에서 쓴다. */
export const wait = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms))
