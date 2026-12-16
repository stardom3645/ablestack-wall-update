# ABLESTACK Wall Update

ABLESTACK Wall packaging and update tools.

Diplo CCVM 템플릿에서 Wall 배포 파일을 선별해 패키징하고, 기존 사이트에 Wall을 독립적으로 업데이트하기 위한 저장소입니다. 패키징 원본은 승인된 CCVM 템플릿의 실파일이며, 운영 사이트에는 기존 설정·포트·데이터를 우선 적용합니다.

- [docs/](docs/)에는 [설계 문서](docs/DIPLO_WALL_UPDATE_DESIGN.md)와 문서가 참조하는 포트 조사 자료가 있습니다.
- [packaging/](packaging/)은 템플릿에서 배포 번들을 생성하는 도구의 소스 경로입니다.
- [update/](update/)는 기존 사이트의 사전 점검, 적용, 검증, 롤백 도구의 소스 경로입니다.

현재는 저장소 구조와 설계 문서가 등록되어 있습니다. 배포 번들, 제품 바이너리, 운영 데이터, 인증서와 비밀 값은 저장소 밖에서 관리합니다.
