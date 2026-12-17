# 개발용 Docker 스택

저장소 루트에서 실행한다. 두 스택의 공개 포트는 모두 루프백에 바인딩하며 자격 증명은 로컬 전용이다.

## 로컬 개발

```sh
BUILD_COMMIT="$(git rev-parse HEAD)" docker compose -f deploy/compose.local.yml up -d --build --wait
docker compose -f deploy/compose.local.yml down
```

브라우저에서는 http://qarness.localhost:59010 에서 콘솔을 연다. 컨테이너 생존과 웹 진입 상태는 각각 `/health`와 `/ready`에서 확인한다.
새 설치에서 `/ready`가 `admin_required`를 반환하면 컨트롤러에서 첫 관리자를 만든다.

```sh
docker compose -f deploy/compose.local.yml exec controller qarness users create --role admin --email owner@example.org
```

암호는 터미널의 비표시 프롬프트에 입력한다. 로그인 쿠키의 서명키는 로컬 컨트롤러 컨테이너가 생성하고, 컨테이너를 재생성하면 다시 로그인한다.

마지막 관리자 암호를 복구하려면 출력이 기록되지 않는 전용 터미널에서 다음 명령을 실행한다. CLI는 재설정이 커밋된 뒤에만 임시 암호를 표시한다.

```sh
docker compose -f deploy/compose.local.yml exec controller qarness users reset-password --email owner@example.org
```
PostgreSQL은 59011, SeaweedFS S3는 59012 포트를 사용한다. S3는 시작할 때 `qarness-web-evidence` 버킷을 만든다.
로컬 컨트롤러는 빈 DB에 `alembic upgrade head`를 실행하고 `0001` 파일의 SHA-256을 DB에 기록한 뒤 API를 띄운다.
다시 시작할 때 DB의 기록이 없거나 현재 파일의 SHA-256과 다르면 기동을 중단하고 재구축 명령을 출력한다.

출시 전 기준 리비전 `0001`을 수정한 뒤에는 아래 명령으로 로컬 스택을 재구축한다. DB, S3, 배포 저널 볼륨의 로컬 데이터가 삭제된다.

```sh
docker compose -p qarness-web-local -f deploy/compose.local.yml down -v && docker compose -p qarness-web-local -f deploy/compose.local.yml up -d --build --wait
```

`0001` 동결과 동결 이후 CI 대조는 첫 운영 배포 때 소유자가 승인한 서명 배포 기록을 기준으로 도입한다.

## 공개 설치 안내

`QARNESS_INSTALL_GUIDE_URL`에 공개 HTTPS 주소를 설정하고 컨트롤러를 재시작하면 `/settings/help#s-install`에 링크와 호스트가 표시된다. 설정을 삭제하면 링크가 사라진다. 배포 환경에서 `QARNESS_INSTALL_GUIDE_OPERATOR`와 `QARNESS_INSTALL_GUIDE_CHANGE_ID`로 운영자 이름과 변경 요청 UUID를 전달할 수 있다.

컨트롤러는 참조용 지문과 변경 결과를 `QARNESS_INSTALL_GUIDE_AUDIT_FILE`에 추가하고 DB가 준비되면 S13 감사에 반영한다. 로컬 Compose는 `controller_state` 볼륨에 파일을 보관한다. 배포에서 컨트롤러를 교체하더라도 재시도할 수 있도록 해당 경로를 쓰기 가능한 영속 저장소에 유지한다.

## PostgreSQL 테스트

```sh
docker compose -f deploy/compose.ci.yml up -d --wait
QARNESS_WEB_TEST_POSTGRES=1 uv run pytest
docker compose -f deploy/compose.ci.yml down -v
```

테스트용 PostgreSQL은 59432, S3는 59333 포트를 사용한다. 테스트 데이터는 컨테이너가 종료될 때 사라진다.
