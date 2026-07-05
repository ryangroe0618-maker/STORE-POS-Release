# 온라인 출고 / 스퀘어원 POS 통합 관리

이 폴더를 기준으로 온라인 출고와 스퀘어원 행사 POS를 함께 관리합니다.

## Windows 배포 실행

- Windows PC에서는 `START_WINDOWS.cmd`를 실행하면 최신 업데이트 확인 후 `GROW_ERP.exe`가 실행됩니다.
- ZIP으로 받은 설치본은 `업데이트_확인.ps1`이 GitHub Release `ryangroe0618-maker/STORE-POS-Release`의 최신 `GROW_ERP_Windows_EXE_*.zip`을 받아 자동 교체합니다.
- Git으로 받은 설치본은 `START_WINDOWS.cmd`가 `main` 브랜치를 확인한 뒤 최신 코드로 업데이트합니다.
- Python이 없는 PC에서는 `dist/GROW_ERP/GROW_ERP.exe`를 실행하면 됩니다.
- 다른 PC에 전달할 때는 `dist/GROW_ERP` 폴더 전체 또는 `GROW_ERP_Windows_EXE.zip`을 전달하세요. `_internal` 폴더 안에 실행에 필요한 라이브러리, DB, 캐시, 한글 파일명 POS 파일이 함께 들어 있습니다.
- 다시 빌드해야 할 때는 Python이 설치된 개발 PC에서 `build_windows.bat`를 실행하면 `dist/GROW_ERP/GROW_ERP.exe`, `GROW_ERP_Windows.zip`, `GROW_ERP_Windows_EXE.zip`이 새로 생성됩니다.
- GitHub에 업로드된 뒤에는 `.github/workflows/build-windows-exe.yml`이 Windows EXE를 빌드하고 최신 Release를 자동 생성합니다.
- 로그인 저장 파일, POS/출고 DB, 캐시 파일은 배포 저장소와 EXE 패키지에 포함하지 않습니다. 각 PC에서 실행 중 생성된 데이터는 업데이트 시 유지됩니다.

- 통합 실행 파일: `실행.py`
- 출고 스캔 실행 파일: `출고 스캔.py`
- 출고 스캔 모듈: `shipping_scan/`
- 스퀘어원 행사 POS: `스퀘어원 행사 pos/`
- 출고 스캔 DB: `출고_스캔.db`
- POS DB: `스퀘어원 행사 pos/pos_sales.db`
- POS 캐시: `스퀘어원 행사 pos/cache/`

앞으로는 `실행.py`를 실행하면 로그인창이 먼저 열립니다.
매장 정보 시트의 `구분` 값이 `pos`이면 POS 창을 열고, `scan`이면 출고 스캔 파일을 실행합니다.
매장 정보 시트 머리글 순서는 `매장명 | 아이디 | 비밀 번호 | POS 번호 | 구분 | 마감 | 웹 앱 URL | 시트 ID | 마감 시트 | 결제 내역 시트 | 업로드 URL | 업로드 ID`입니다.
`마감` 값이 `Main`인 계정은 POS 화면에 별도 `마감` 버튼이 표시됩니다.
각 POS의 `POS 마감`은 해당 계정의 `마감 시트`에 업로드합니다.
출고 스캔의 `출고 확정`은 해당 계정의 `업로드 URL`과 `업로드 ID`를 사용해 `출고 내역` 시트에 이어서 업로드합니다.
Main POS의 `마감`은 같은 매장명의 POS 계정들이 올린 `마감 시트`에서 당일 날짜 행만 취합해 Main 계정의 시트 ID 안에 있는 `마감` 시트에 이어서 업로드합니다.
통합 실행에서는 POS 제품 정보, 노스페이스 할인율, 스퀘어원 현재고를 시작할 때 함께 준비합니다.
OT/KS 출고 예정 리스트는 각 출고 탭의 가져오기 버튼을 눌렀을 때 가져옵니다.

POS 폴더 안의 주요 파일은 아래처럼 나눠서 관리합니다.

- `스퀘어원 행사 pos.py`: POS 메인 화면과 업무 흐름
- `스퀘어원 행사 pos_google.py`: 구글 시트 제품/재고/매장 정보 가져오기
- `pos_config.py`: 경로, 업로드 URL, 시트 ID 같은 설정값
- `pos_models.py`: 장바구니, POS 세션, 출고 중복 방지 key 같은 공통 모델
- `pos_ui.py`: 로그인창, 로딩창, 제품 조회/선택창, 통계 카드
- `pos_history_windows.py`: 결제 내역, 출고 내역, 보관 내역 창
- `pos_upload.py`: 마감 업로드, 결제 내역 전송용 데이터 생성/업로드
- `pos_login_store.py`: POS 로그인 정보 저장/삭제

기존 루트의 `스퀘어원 행사 pos/스퀘어원 행사 pos.py`는 호환용 실행 파일입니다.
실제로는 이 폴더 안의 `스퀘어원 행사 pos/스퀘어원 행사 pos.py`를 실행합니다.
