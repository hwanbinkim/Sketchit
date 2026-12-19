# Sketchit

Windows에서 마우스로 화면에 자유롭게 필기할 수 있는 프로그램입니다.

**현재 배포 버전: v1.8**

## 설치 및 실행

1. [최신 설치 파일 (Sketchit v1.8) 다운로드](https://raw.githubusercontent.com/hwanbinkim/Sketchit/main/releases/sketchit-1.8.pyw)
2. 기존 Sketchit이 실행 중이면 작업표시줄 오른쪽 트레이에서 종료합니다.
3. 다운로드한 파일을 더블클릭합니다. 기존 고정 아이콘을 유지합니다.

Python 3.10 이상과 PySide6가 필요합니다. PySide6가 설치되지 않았다면 명령 프롬프트에서 `py -m pip install PySide6`를 실행하세요.

v1.7부터 활성화 및 펜 색상 전환 알림이 현재 모니터의 정중앙에 나타납니다. v1.8부터 업데이트 확인 시 새 버전 정보를 다시 조회하고 현재 버전을 표시합니다.

## 단축키

| 단축키 | 기능 |
| --- | --- |
| Ctrl+Shift+왼쪽 드래그 | 판서 |
| Ctrl+Shift+오른쪽 드래그 | 지우개 |
| Ctrl+Shift+Alt | 전체 지우기 |
| Ctrl+Shift+X | 빨간펜 |
| Ctrl+Shift+C | 파란펜 |
| Ctrl+Shift+Z | 펜 설정 |

## 자동 업데이트 (최초 한 번)

작업표시줄 오른쪽 트레이에서 Sketchit 아이콘을 우클릭하고 **자동 업데이트 → GitHub 저장소 연결**을 선택하세요.

저장소 주소는 `https://github.com/hwanbinkim/Sketchit` 입니다. v1.6 이상에서는 주소가 미리 채워집니다. 신뢰 확인을 한 번 하면 이후 시작할 때나 고정 아이콘을 누를 때 새 버전을 확인합니다. 인터넷 연결이 필요하며, 판서 중에는 업데이트 적용을 대기합니다.

v1.5를 사용 중이라면 위 저장소 주소를 직접 입력해 연결하면 최신 버전으로 갱신할 수 있습니다. 친구도 GitHub 계정 없이 공식 저장소를 연결할 수 있습니다. 프로그램은 화면 내용이나 키 입력 내역을 전송하지 않습니다.

## 배포 관리

- main 브랜치에 `releases/sketchit-버전.pyw` 및 `sketchit-update.json`을 배치합니다.
- 새 버전마다 APP_VERSION을 올리고 업데이트 프로토콜 상수를 유지합니다.
- 파일 크기와 SHA-256을 새 스크립트에서 계산하고 manifest에 넣습니다.
- 새 파일을 먼저 검증한 다음 manifest를 게시합니다.
- 편집 권한은 신뢰할 수 있는 관리자에게만 부여하세요. 개인 정보나 비밀키는 게시하지 마세요.
