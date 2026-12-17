import { createFileRoute } from '@tanstack/react-router'

import { useSession } from '@/app/session'

export const Route = createFileRoute('/')({
  component: function Home() {
    const {
      query: { data },
    } = useSession()
    if (data?.state !== 'full') return null
    return (
      <section className="stack">
        <h1>홈</h1>
        {!data.user.isAdmin &&
          (data.user.accessibleProjects.length > 0 ? (
            <ul>
              {data.user.accessibleProjects.map((project) => (
                <li key={project.id}>{project.name}</li>
              ))}
            </ul>
          ) : (
            <p>할당된 프로젝트가 없습니다.</p>
          ))}
      </section>
    )
  },
})
