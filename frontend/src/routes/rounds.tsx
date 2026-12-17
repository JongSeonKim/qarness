import { createFileRoute } from '@tanstack/react-router'

export const Route = createFileRoute('/rounds')({
  component: () => (
    <section className="stack">
      <h1>회차</h1>
      <p>아직 회차가 없습니다.</p>
    </section>
  ),
})
