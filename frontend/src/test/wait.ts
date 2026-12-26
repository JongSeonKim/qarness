import { act } from '@testing-library/react'
import { vi } from 'vitest'

export const wait = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms))

// 늦은 재조회를 놓치지 않도록 이미 흘린 1초와 합쳐 waitFor의 대기 한도를 넘지 않게 한다.
export const afterOneSecond = { timeout: 2_000 }
