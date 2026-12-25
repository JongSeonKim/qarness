import { expect, test } from 'vitest'

import contract from '@/test/contracts/workload.json'

import { applies } from '../workload'

test.each(contract.workload_responses)(
  '적용 %s, 필요 %s, 응답 %s, 같은 범위 %s면 반영 여부는 %s다',
  (applied, required, response, sameScope, expected) => {
    expect(applies(applied as number, required as number, response as number, sameScope as boolean)).toBe(expected)
  },
)
