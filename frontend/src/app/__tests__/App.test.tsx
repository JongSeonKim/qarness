import { render, screen } from '@testing-library/react'

import { App } from '@/app/App'

test('빈 앱이 제목을 그린다', () => {
  render(<App />)

  expect(screen.getByRole('heading', { name: 'qarness' })).toBeInTheDocument()
})
