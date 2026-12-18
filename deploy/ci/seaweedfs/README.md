# CI용 SeaweedFS 이미지

이 빌드는 SeaweedFS 4.53의 고정 OCI 인덱스에서 `weed-worker`와 `weed-vector`를 제외합니다. `weed`, `weed-volume`, 진입점, 작업 디렉터리, 기본 명령과 런타임 구성은 원본과 같습니다. 인증 파일과 S3 기동 옵션은 `deploy/compose.ci.yml`에서 제공됩니다.

## 빌드와 검증

저장소 루트에서 amd64 OCI 이미지를 빌드합니다.

```sh
docker buildx build --platform linux/amd64 --provenance=false \
  --output type=oci,dest=seaweedfs-ci.oci.tar deploy/ci/seaweedfs
```

원본 이미지와 파일·권한 및 런타임 설정을 비교하고, 두 PostgreSQL 샤드와 설치 wheel을 실행합니다. `result`에서 분할 전 수집 목록과 완료 ID의 합집합이 일치하는지 확인합니다. 기존 이미지와 같은 러너에서 콜드 pull, healthy 도달, 노출 대기와 잡 벽시계를 비교합니다.

## 게시와 갱신

이미지는 SeaweedFS 버전을 올릴 때 한 번 빌드합니다. 원본 이미지를 pull한 뒤 다시 패키징하는 비용은 테스트 잡마다 반복할 경우 그대로 남습니다.

소유자 승인 뒤 amd64 이미지를 전용 비공개 GHCR 패키지 `ghcr.io/jongseonkim/qarness-ci-seaweedfs`에 게시하고 패키지를 저장소에 연결합니다. 게시 작업에 패키지 쓰기 권한을, 시험 잡에 패키지 읽기 권한을 부여합니다.

레지스트리에서 조회한 amd64 매니페스트 digest로 후보 CI를 실행합니다. 레지스트리 로그인 시간이 포함된 잡 벽시계와 전체 완료 ID를 비교하고, 단축이 확인되면 CI 전용 Compose에서 태그와 digest를 함께 고정합니다.

다음 갱신 때 upstream 버전과 인덱스 digest를 바꾸고, 제외 경로와 런타임 구성을 다시 대조합니다. 같은 검증을 거쳐 새 패키지 digest를 고정합니다.
