import { act } from '@testing-library/react'
import { vi } from 'vitest'

/** 대역 시계를 흘린다. `vi.useFakeTimers`를 켠 시험에서 쓴다. */
export const wait = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms))

/**
 * 1초를 흘린 뒤의 확인 상한이다. 흘린 시간과 더해 `waitFor` 기본값(3초)을 넘지 않아야
 * 늦게 다시 읽는 결함이 드러난다.
 */
export const afterOneSecond = { timeout: 2_000 }
