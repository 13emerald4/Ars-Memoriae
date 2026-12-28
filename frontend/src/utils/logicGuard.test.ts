import { describe, expect, it } from 'vitest'
import { compareStatementLogic } from './logicGuard'

describe('logicGuard regex escaping', () => {
  it('handles $ and regex metacharacters safely in property names', () => {
    const warning = compareStatementLogic(
      'const total = price$ + 1',
      'const total = order.price$ + 1',
      12,
    )
    expect(warning?.reason).toBe('identifier_mismatch')
    expect(warning?.message).toContain('order.price$')

    expect(() =>
      compareStatementLogic('const val = $value + 1', 'const val = state.$value + 1', 5),
    ).not.toThrow()
  })
})
