import { createFileRoute } from '@tanstack/react-router'

export const Route = createFileRoute('/proposals')({
  component: () => (
    <section className="stack">
      <h1>제안</h1>
      <p>아직 제안이 없습니다.</p>
    </section>
  ),
})
