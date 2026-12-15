from typing import Any, Literal, TypeVar, overload

from pydantic import BaseModel, Field

from backend.common.response.response_code import CustomResponse, CustomResponseCode

SchemaT = TypeVar('SchemaT')


class ResponseModel(BaseModel):
    """
    Generic unified return model without return data schema

    Example::

        @router.get('/test', response_model=ResponseModel)
        def test():
            return ResponseModel(data={'test': 'test'})


        @router.get('/test')
        def test() -> ResponseModel:
            return ResponseModel(data={'test': 'test'})


        @router.get('/test')
        def test() -> ResponseModel:
            res = CustomResponseCode.HTTP_200
            return ResponseModel(code=res.code, msg=res.msg, data={'test': 'test'})
    """

    code: int = Field(CustomResponseCode.HTTP_200.code, description='응답 상태 코드')
    msg: str = Field(CustomResponseCode.HTTP_200.msg, description='응답 메시지')
    data: Any | None = Field(None, description='응답 데이터')


class ResponseSchemaModel[SchemaT](ResponseModel):
    """
    Generic unified return model with return data schema

    Example::

        @router.get('/test', response_model=ResponseSchemaModel[GetApiDetail])
        def test():
            return ResponseSchemaModel[GetApiDetail](data=GetApiDetail(...))


        @router.get('/test')
        def test() -> ResponseSchemaModel[GetApiDetail]:
            return ResponseSchemaModel[GetApiDetail](data=GetApiDetail(...))


        @router.get('/test')
        def test() -> ResponseSchemaModel[GetApiDetail]:
            res = CustomResponseCode.HTTP_200
            return ResponseSchemaModel[GetApiDetail](code=res.code, msg=res.msg, data=GetApiDetail(...))
    """

    data: SchemaT = Field(description='응답 데이터')  # ty: ignore[incompatible-mutable-override]


class RequestValidationErrorResponse(BaseModel):
    """HTTP 422 response for input validation failures."""

    code: int = Field(description='입력 검증 또는 업무 규칙 오류 코드')
    msg: str = Field(description='오류 메시지')
    success: Literal[False] = Field(description='요청 성공 여부')
    data: dict[str, Any] | None = Field(description='Optional error data')
    trace_id: str = Field(description='요청 추적 식별자')


class ErrorResponse[ErrorDataT = dict[str, Any]](BaseModel):
    """Failure envelope for every error status other than request validation.

    The HTTP status and the envelope ``code`` are separate contracts; clients branch on ``code``.
    """

    code: int = Field(description='Business error code, independent of the HTTP status')
    msg: str = Field(description='Error message')
    success: Literal[False] = Field(description='요청 성공 여부')
    data: ErrorDataT | None = Field(description='Optional business error data')
    trace_id: str | None = Field(
        default=None,
        description=('요청 컨텍스트에서 발급한 추적 식별자'),
    )


def error_envelope(*, code: int, msg: str, data: Any = None, trace_id: str | None = None) -> dict[str, Any]:
    """Build the failure body documented by `ErrorResponse` and `RequestValidationErrorResponse`.

    Every handler, middleware, and probe that answers a failure uses this one shape. It stays a
    plain dict because the body-limit middleware encodes it before any request context exists.

    :param code: Business error code, or the HTTP status when the failure has none
    :param msg: Message the client shows
    :param data: Optional business error data
    :param trace_id: The request's trace id; omitted, never a placeholder, when the request has no context
    :return: The JSON-ready failure body
    """
    body: dict[str, Any] = {'code': code, 'msg': msg, 'success': False, 'data': data}
    if trace_id is not None:
        body['trace_id'] = trace_id
    return body


class ResponseBase:
    """General return method"""

    @staticmethod
    def __response(
        *,
        res: CustomResponseCode | CustomResponse,
        data: Any | None,
    ) -> ResponseModel | ResponseSchemaModel:
        """
        General return method

        :param res: 응답 메시지
        :param data: Return data
        :return:
        """
        if data is None:
            return ResponseModel(code=res.code, msg=res.msg, data=data)
        return ResponseSchemaModel[Any](code=res.code, msg=res.msg, data=data)

    @overload
    def success(
        self,
        *,
        res: CustomResponseCode | CustomResponse = CustomResponseCode.HTTP_200,
        data: None = None,
    ) -> ResponseModel: ...

    @overload
    def success(
        self,
        *,
        res: CustomResponseCode | CustomResponse = CustomResponseCode.HTTP_200,
        data: SchemaT,
    ) -> ResponseSchemaModel[SchemaT]: ...

    def success(
        self,
        *,
        res: CustomResponseCode | CustomResponse = CustomResponseCode.HTTP_200,
        data: Any | None = None,
    ) -> ResponseModel | ResponseSchemaModel:
        """
        Successful response

        :param res: 응답 메시지
        :param data: Return data
        :return:
        """
        return self.__response(res=res, data=data)


response_base: ResponseBase = ResponseBase()
