# ABLESTACK Wall Update

ABLESTACK Wall packaging and update tools.

Wall 공통 번들은 Europa CCVM 템플릿의 실파일과 승인된 `org`·`gfs` 제품 DB 한 쌍으로 생성합니다. 대상 Diplo·Europa CCVM의 설정·포트·프로토콜·데이터 경로는 보존합니다.

- [docs/](docs/)에는 [설계 문서](docs/DIPLO_WALL_UPDATE_DESIGN.md)와 문서가 참조하는 포트 조사 자료가 있습니다.
- [packaging/](packaging/)에는 [패키징 도구](packaging/package-wall.sh)가 있습니다. [CCVM 패키징 안내](docs/PACKAGING.md)와 [제품 기본값·Grafana 기본 콘텐츠](docs/PRODUCT-DEFAULTS.md)를 참고합니다.
- [update/](update/)의 `update-wall.sh apply`는 번들 검증, 사이트 포트 사전 점검, 백업, CCVM 제품 파일 교체를 수행합니다. `prepare`는 파일 교체 없이 포트 프로필만 저장합니다. [대상 CCVM 적용과 Cockpit 재구성](docs/SITE-PORT-PREFLIGHT.md)

공통 번들을 만들 때 `--release europa --profile wall-reconfigure --common-seed-dir PATH`를 사용합니다. 적용의 `--release`는 대상 CCVM에 맞춥니다. 기존 Cockpit 재구성이 제품 DB를 활성화할 때 Diplo는 `admin`, Europa는 `ablestack`을 사용합니다. 이전 릴리즈별 번들도 기존 적용 방식으로 사용할 수 있습니다.
