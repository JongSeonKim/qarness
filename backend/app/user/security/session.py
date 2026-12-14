"""라우트에서 쓰는 세션 인증과 요청 헤더 검사."""

from typing import TYPE_CHECKING, Annotated

from fastapi import Cookie, Depends, Request

from backend.app.user.domain.jwt_codec import AccessClaims, JwtCodec, has_legacy_claims
from backend.app.user.service.session_service import SessionRequiredError, current_actor, require_tab_user
from backend.common.authorization import HumanActor
from backend.common.errors import RequestError
from backend.core.conf import ACCESS_COOKIE, REFRESH_COOKIE

if TYPE_CHECKING:
    from backend.core.conf import Settings
    from backend.database.db import Database

_SAFE_METHODS = frozenset({'GET', 'HEAD', 'OPTIONS'})


def require_origin(request: Request) -> None:
    settings: Settings = request.app.state.settings
    if request.headers.getlist('origin') != [settings.PUBLIC_ORIGIN]:
        raise RequestError(403, 'ORIGIN_MISMATCH', '요청 출처가 설정된 Origin과 다릅니다.')


def access_claims(request: Request, access: Annotated[str | None, Cookie(alias=ACCESS_COOKIE)] = None) -> AccessClaims:
    codec: JwtCodec = request.app.state.jwt_codec
    claims = codec.decode(access)
    if claims is None:
        raise SessionRequiredError
    return claims


CurrentAccess = Annotated[AccessClaims, Depends(access_claims)]


async def authenticate(request: Request, claims: CurrentAccess) -> HumanActor:
    db: Database = request.app.state.db
    actor = await current_actor(db.sessions, claims)
    if request.method not in _SAFE_METHODS:
        require_origin(request)
        require_tab_user(actor.account_id, request.headers.getlist('X-QA-User'))
    return actor


CurrentUser = Annotated[HumanActor, Depends(authenticate)]


def has_legacy_credential(request: Request) -> bool:
    if {'qarness_access', 'qarness_refresh'} & request.cookies.keys():
        return True
    for value in request.headers.getlist('authorization'):
        scheme, _, secret = value.partition(' ')
        if scheme.lower() == 'bearer' and secret.lstrip().startswith('qtk_'):
            return True
    return any(has_legacy_claims(request.cookies.get(name)) for name in (ACCESS_COOKIE, REFRESH_COOKIE))
