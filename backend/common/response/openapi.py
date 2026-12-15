"""OpenAPI ``responses`` entries for the standard failure envelopes."""

from typing import TYPE_CHECKING, Any

from backend.common.response.response_schema import ErrorResponse, RequestValidationErrorResponse

if TYPE_CHECKING:
    from backend.common.response.response_code import CustomCodeBase

type OpenAPIResponses = dict[int | str, dict[str, Any]]


def error_response(
    description: str,
    *codes: CustomCodeBase,
    model: type[ErrorResponse[Any]] = ErrorResponse,
) -> dict[str, Any]:
    """Document one failure status with the shared error envelope.

    Business codes are rendered from the enum, so the published numbers follow any
    renumbering and name the code a client branches on. Specialize the envelope's
    data type when clients need a structured business-error payload.
    """
    if codes:
        description = f'{description} ({", ".join(f"{code.code} {code.name}" for code in codes)})'
    return {'model': model, 'description': description}


def validation_error_response(description: str) -> dict[str, Any]:
    """Document a route-specific 422 while keeping the validation envelope the app publishes."""
    return {'model': RequestValidationErrorResponse, 'description': description}
