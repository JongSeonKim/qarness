"""실행 환경의 설정 없이 콘솔 OpenAPI 스키마를 표준 출력에 쓴다."""

import json

from backend.core.registrar import create_routed_app


def main() -> None:
    print(json.dumps(create_routed_app().openapi(), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
