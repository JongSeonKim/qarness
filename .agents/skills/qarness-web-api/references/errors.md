# Business Errors

Use the owning contract's stable error codes. Services raise typed failures
and the HTTP boundary maps them to a status and body. Keep the mapping in
shared handling so routes and request gates serialize errors consistently.

## Failure body

The body is `{code, reason, retryable, target?}`. Use `code` for client
branching and keep `reason` safe to display or translate as the UX specifies.
Set `retryable` according to the contract and include `target` only for
documented, safe details. Clients branch on structured values. Keep rejected
input, credentials, prompt text, and internal exception detail out of errors.
For field validation, report safe locations and rules. Daemon-specific
structured targets and status codes come from E01 and E05.

| HTTP status | Meaning |
| --- | --- |
| 401 | Authentication is missing or invalid |
| 403 | An authenticated actor lacks permission for the operation |
| 404 | A resource is missing or outside the actor's scope |
| 409 | A state or idempotency conflict, including contract-defined compatibility conflicts |

A rejected write leaves the relevant business state unchanged. If the
contract requires recording a security or recovery outcome, model that
transaction explicitly so an exception cannot undo it.
