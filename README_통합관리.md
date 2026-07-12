# 온라인 출고 / POS 통합 관리

이 폴더를 기준으로 온라인 출고와 POS를 함께 관리합니다.

## Windows 배포 실행

- 일반 직원은 Windows PC에서 `GROW_ERP_시작.vbs`만 실행합니다.
- `GROW_ERP_시작.vbs`는 내부적으로 `START_WINDOWS.cmd`를 호출하고, 최신 업데이트 확인 후 `GROW_ERP.exe`를 실행합니다.
- `START_WINDOWS.cmd`는 내부 호출용 및 관리자 테스트용입니다.
- `GROW_ERP_강제업데이트.cmd`는 일반 실행 흐름에서 사용하지 않습니다. 자동 업데이트가 깨졌을 때 관리자 복구용으로만 실행합니다.
- 직원 PC 최초 설치는 `STORE-POS-Release`의 최신 `GROW_ERP_Windows.zip`만 다운로드한 뒤 압축을 풀고 `GROW_ERP_시작.vbs` 또는 `START_WINDOWS.cmd`를 실행합니다.
- 설치본은 `업데이트_확인.ps1`이 GitHub Release `ryangroe0618-maker/STORE-POS-Release`의 최신 `GROW_ERP_Windows.zip`을 받아 프로그램 파일만 교체합니다.
- Git pull 업데이트, manifest 업데이트, small update ZIP, legacy EXE ZIP은 사용하지 않습니다.
- GitHub에 업로드된 뒤에는 `.github/workflows/build-windows-exe.yml`이 Windows EXE를 빌드하고 최신 Release를 자동 생성합니다.
- 로그인 저장 파일, POS/출고 DB, 캐시 파일은 Release ZIP에 포함하지 않습니다. 각 PC에서 실행 중 생성된 데이터는 업데이트 시 유지됩니다.
- `.grow_erp_version`은 Safe Cleanup과 ZIP 복사에서는 보호되며, 업데이트 성공 후 최신 Release tag로만 갱신됩니다.
- 강제 업데이트 복구도 동일하게 최신 `GROW_ERP_Windows.zip`을 받아 프로그램 파일만 다시 적용하며, POS DB/캐시/로그/백업/export 데이터는 보호합니다.

- 통합 실행 파일: `실행.py`
- 출고 스캔 실행 파일: `출고 스캔.py`
- 출고 스캔 모듈: `shipping_scan/`
- POS: `pos/`
- 출고 스캔 DB: `출고_스캔.db`
- POS DB: `pos/pos_sales.db`
- POS 캐시: `pos/cache/`
- 기존 POS 데이터 폴더가 있는 설치본은 최초 실행 시 `pos/`로 DB/cache를 복사해 호환합니다.

업데이트에서 반드시 보호하는 데이터는 아래와 같습니다.

- 모든 `*.db`, `*.sqlite`, `*.sqlite3`
- `출고_스캔.db`
- `pos/pos_sales.db`
- `pos/pos_login_cache.json`
- 모든 `*_cache.json`
- `logs/`, `cache/`, `temp/`, `backup/`, `backups/`, `export/`

앞으로는 `실행.py`를 실행하면 로그인창이 먼저 열립니다.
매장 정보 시트의 `구분` 값이 `pos`이면 POS 창을 열고, `scan`이면 출고 스캔 파일을 실행합니다.
매장 정보 시트 머리글 순서는 `매장명 | 아이디 | 비밀 번호 | POS 번호 | 구분 | 마감 | 웹 앱 URL | 시트 ID | 마감 시트 | 결제 내역 시트 | 업로드 URL | 업로드 ID`입니다.
`마감` 값이 `Main`인 계정은 POS 화면에 별도 `마감` 버튼이 표시됩니다.
각 POS의 `POS 마감`은 해당 계정의 `마감 시트`에 업로드합니다.
출고 스캔의 `출고 확정`은 해당 계정의 `업로드 URL`과 `업로드 ID`를 사용해 `출고 내역` 시트에 이어서 업로드합니다.
Main POS의 `마감`은 같은 매장명의 POS 계정들이 올린 `마감 시트`에서 당일 날짜 행만 취합해 Main 계정의 시트 ID 안에 있는 `마감` 시트에 이어서 업로드합니다.
통합 실행에서는 POS 제품 정보, 매장별 할인율, 로그인한 매장의 현재고를 시작할 때 함께 준비합니다.
OT/KS 출고 예정 리스트는 각 출고 탭의 가져오기 버튼을 눌렀을 때 가져옵니다.

POS 폴더 안의 주요 파일은 아래처럼 나눠서 관리합니다.

- `pos.py`: POS 메인 화면과 업무 흐름
- `pos_google.py`: 구글 시트 제품/재고/매장 정보 가져오기
- `pos_config.py`: 경로, 업로드 URL, 시트 ID 같은 설정값
- `pos_models.py`: 장바구니, POS 세션, 출고 중복 방지 key 같은 공통 모델
- `pos_ui.py`: 로그인창, 로딩창, 제품 조회/선택창, 통계 카드
- `pos_history_windows.py`: 결제 내역, 출고 내역, 보관 내역 창
- `pos_upload.py`: 마감 업로드, 결제 내역 전송용 데이터 생성/업로드
- `pos_login_store.py`: POS 로그인 정보 저장/삭제

POS 실행 파일은 `pos/pos.py`입니다.
