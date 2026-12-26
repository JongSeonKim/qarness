from enum import Enum


class CustomCodeBase(Enum):
    @property
    def code(self) -> int:
        return self.value[0]

    @property
    def msg(self) -> str:
        return self.value[1]


class CustomResponseCode(CustomCodeBase):
    HTTP_400 = (400, 'Request error')
    HTTP_500 = (500, 'Internal server error')


class StandardResponseCode:
    """Standard response status code"""

    """
    HTTP codes
    See HTTP Status Code Registry:
    https://www.iana.org/assignments/http-status-codes/http-status-codes.xhtml

    And RFC 2324 - https://tools.ietf.org/html/rfc2324
    """
    HTTP_100 = 100
    HTTP_101 = 101
    HTTP_102 = 102
    HTTP_103 = 103
    HTTP_200 = 200
    HTTP_201 = 201
    HTTP_202 = 202
    HTTP_203 = 203
    HTTP_204 = 204
    HTTP_205 = 205
    HTTP_206 = 206
    HTTP_207 = 207
    HTTP_208 = 208
    HTTP_226 = 226
    HTTP_300 = 300
    HTTP_301 = 301
    HTTP_302 = 302
    HTTP_303 = 303
    HTTP_304 = 304
    HTTP_305 = 305
    HTTP_307 = 307
    HTTP_308 = 308
    HTTP_400 = 400
    HTTP_401 = 401
    HTTP_402 = 402
    HTTP_403 = 403
    HTTP_404 = 404
    HTTP_405 = 405
    HTTP_406 = 406
    HTTP_407 = 407
    HTTP_408 = 408
    HTTP_409 = 409
    HTTP_410 = 410
    HTTP_411 = 411
    HTTP_412 = 412
    HTTP_413 = 413
    HTTP_414 = 414
    HTTP_415 = 415
    HTTP_416 = 416
    HTTP_417 = 417
    HTTP_418 = 418
    HTTP_421 = 421
    HTTP_422 = 422
    HTTP_423 = 423
    HTTP_424 = 424
    HTTP_425 = 425
    HTTP_426 = 426
    HTTP_427 = 427
    HTTP_428 = 428
    HTTP_429 = 429
    HTTP_430 = 430
    HTTP_431 = 431
    HTTP_451 = 451
    HTTP_500 = 500
    HTTP_501 = 501
    HTTP_502 = 502
    HTTP_503 = 503
    HTTP_504 = 504
    HTTP_505 = 505
    HTTP_506 = 506
    HTTP_507 = 507
    HTTP_508 = 508
    HTTP_509 = 509
    HTTP_510 = 510
    HTTP_511 = 511

    """
    WebSocket codes
    https://www.iana.org/assignments/websocket/websocket.xml#close-code-number
    https://developer.mozilla.org/en-US/docs/Web/API/CloseEvent
    """
    WS_1000 = 1000
    WS_1001 = 1001
    WS_1002 = 1002
    WS_1003 = 1003
    WS_1005 = 1005
    WS_1006 = 1006
    WS_1007 = 1007
    WS_1008 = 1008
    WS_1009 = 1009
    WS_1010 = 1010
    WS_1011 = 1011
    WS_1012 = 1012
    WS_1013 = 1013
    WS_1014 = 1014
    WS_1015 = 1015
    WS_3000 = 3000
    WS_3003 = 3003
