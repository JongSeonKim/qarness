# 개발용 Docker 스택

저장소 루트에서 실행한다. 두 스택의 공개 포트는 모두 루프백에 바인딩하며 자격 증명은 로컬 전용이다.

## 로컬 개발

```sh
BUILD_COMMIT="$(git rev-parse HEAD)" docker compose -f deploy/compose.local.yml up -d --build --wait
docker compose -f deploy/compose.local.yml down
```

컨트롤러는 http://127.0.0.1:59010/health 에서 확인한다. 콘솔 빌드의 정적 자산은 `/assets/`에서 제공한다.
콘솔 페이지 진입은 E05 설치 게이트에서 연결한다.
PostgreSQL은 59011, SeaweedFS S3는 59012 포트를 사용한다. S3는 시작할 때 `qarness-web-evidence` 버킷을 만든다.
로컬 컨트롤러는 빈 DB에 `alembic upgrade head`를 실행하고 `0001` 파일의 SHA-256을 DB에 기록한 뒤 API를 띄운다.
다시 시작할 때 DB의 기록이 없거나 현재 파일의 SHA-256과 다르면 기동을 중단하고 재구축 명령을 출력한다.

출시 전 기준 리비전 `0001`을 수정한 뒤에는 아래 명령으로 로컬 스택을 재구축한다. DB와 S3 볼륨의 로컬 데이터가 삭제된다.

```sh
docker compose -p qarness-web-local -f deploy/compose.local.yml down -v && docker compose -p qarness-web-local -f deploy/compose.local.yml up -d --build --wait
```

`0001` 동결과 동결 이후 CI 대조는 첫 운영 배포 때 소유자가 승인한 서명 배포 기록을 기준으로 도입한다.

## PostgreSQL 테스트

```sh
docker compose -f deploy/compose.ci.yml up -d --wait
QARNESS_WEB_TEST_POSTGRES=1 uv run pytest
docker compose -f deploy/compose.ci.yml down -v
```

테스트용 PostgreSQL은 59432, S3는 59333 포트를 사용한다. 테스트 데이터는 컨테이너가 종료될 때 사라진다.
