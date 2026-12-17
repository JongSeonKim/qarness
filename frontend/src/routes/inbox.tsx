import { createFileRoute } from '@tanstack/react-router'

export const Route = createFileRoute('/inbox')({
  component: () => (
    <section className="stack">
      <h1>받은 일</h1>
      <p>아직 처리할 일이 없습니다.</p>
    </section>
  ),
})
