from typing import TYPE_CHECKING

from backend.common.response.contract_error import ContractError

if TYPE_CHECKING:
    from backend.common.response.openapi import OpenAPIResponses


def account_errors(*statuses: int) -> OpenAPIResponses:
    return {status: {'model': ContractError, 'description': '계정 요청 오류'} for status in statuses}
