from typing import TYPE_CHECKING

from backend.common.response.contract_error import ContractError

if TYPE_CHECKING:
    from backend.common.response.openapi import OpenAPIResponses


def console_errors(*statuses: int) -> OpenAPIResponses:
    return {status: {'model': ContractError, 'description': '콘솔 요청 오류'} for status in statuses}


CATALOG_ERRORS = console_errors(401, 403, 404, 409, 422, 503)


def catalog_edit_errors(content_conflict: str) -> OpenAPIResponses:
    return CATALOG_ERRORS | {
        409: {
            'model': ContractError,
            'description': f'PROPOSAL_PENDING, STALE_REVISION, {content_conflict}',
        }
    }
