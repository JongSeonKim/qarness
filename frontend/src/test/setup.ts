import '@testing-library/jest-dom/vitest'

import { configure } from '@testing-library/react'

// 개발 서버(`main.tsx`)처럼 모든 화면을 StrictMode로 그린다.
configure({ reactStrictMode: true })

vi.spyOn(window, 'scrollTo').mockImplementation(() => undefined)
