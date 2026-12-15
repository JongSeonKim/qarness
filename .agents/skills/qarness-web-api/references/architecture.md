# Architecture

Read this when a change crosses a feature boundary or involves transaction
ownership. Module and epic ownership are listed in [AGENTS.md](../../../../AGENTS.md).

## Package boundaries

Feature dependencies run from `console` through `proposal`, `review`,
`execution`, and `catalog` to `guide`. `execution` never imports
`review`. A feature reads another feature's state through the owner's public
service. Keep model and CRUD imports within their feature and register model
metadata for Alembic at the infrastructure boundary.

`system` owns installation state, setup closure, and audit. `release` owns
signed manifests, release checks, and the allowlist. `user` owns identity,
sessions, project assignments, personal keys, and device state. The three
are independent of other features. `user` calls no other feature's domain.
Authentication dependencies are used at the API boundary. API composition
passes the authenticated actor and the same request session to the relevant
services. For example, first setup combines `user` administrator creation
with `system` setup closure and audit in one transaction.

`backend/core/` owns settings and assembly. `backend/database/` owns
engine, sessions, and persistence plumbing. `backend/common/` owns reusable
primitives such as error types and pure access evaluation. It never imports
`backend.app` or reaches back into feature policy. Import Linter checks these
boundaries including imports under `TYPE_CHECKING`.

## Layer responsibilities

| Layer | Owns |
| --- | --- |
| API | HTTP routes, declared dependencies, service calls, response contracts |
| Schema | Input validation, request and response shapes, serialization of service results |
| Domain | Pure state transitions, predicates, value types and calculations |
| Service | Use-case orchestration, applying domain policy, typed failures and coordination with adapters |
| CRUD | Model-specific queries and locks using the supplied session |
| Model | ORM mapping and persistence constraints |

Keep routes thin. Declare request schemas for body, path and query
validation. Route modules do not import `pydantic` or `pydantic_core`
directly. Put response mapping on the schema when reused. Lower layers do
not import routes.

## Rules with a single owner

Each business rule has one implementation. A domain function decides a
transition and its service applies it. A shared SQL filter lives in the
owning CRUD. When SQL expresses the same predicate as a domain rule, test
that they agree. Console, daemon and author requests compose the same
services where the contract shares a rule. Keep review selection, judgment,
and finalization eligibility with their respective owners.

Domain functions take explicit values or small immutable structures. Pass
time and settings in from the caller. A domain module has no session, ORM
object, HTTP type or external I/O. It does not depend on `schema/`,
`crud/`, `service/`, `model/`, or `api/`.

## Transaction ownership and locks

A request or work handler owns its session and transaction. Pass its session
through all services and CRUD operations in the workflow. Services may flush
to use intermediate state. The owner commits, rolls back, and closes.
Commit before returning a successful response or waking an SSE publisher.

Acquire only the required locks in the spine's order:

1. Human account
2. Personal account and device
3. Round
4. Per-project attachment lock
5. Round TC
6. Run
7. Job
8. Proposal
9. Catalog
10. Event

Lock rows of the same kind in ID order. Finalization takes an exclusive
round lock. Writes to records governed by finalization recheck under a shared
round lock. When submitting a modification to an existing TC, take the
exclusive project attachment lock. Finalization takes it in shared mode.
Apply the same rule to author submissions. Allocate event positions last and
lock multiple scopes in a fixed order.

Choose the weakest PostgreSQL lock that enforces the invariant. For an
ordinary update that preserves referenced keys, `FOR NO KEY UPDATE` can
serialize writers while allowing foreign-key checks. Refresh state after
taking a lock before relying on values already loaded in the session.

Release DB connections and locks before S3 operations, long-poll waits, SSE
waits, or model calls. Open a new short transaction to recheck conditions and
commit when work resumes. Order irreversible side effects so a retry can
distinguish completed work from pending work.
