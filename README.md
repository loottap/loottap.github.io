# 루트탭 (LootTap)

**https://loottap.github.io/** — 공식 공지와 당일 검증 목록에서 교차 확인한 유명 게임 리딤코드와 PC·콘솔 보상을 모아 복사·수령 체크까지 할 수 있는 정적 무료 코드 보드입니다. **게임 코드·PC/콘솔 보상 전용**이며, 경품·이벤트 응모 항목은 다루지 않습니다.

- 지원 게임(2027-01-01 기준, 14종): 원신, 붕괴: 스타레일, 젠레스 존 제로, 승리의 여신: 니케, 명조: 워더링 웨이브, 쿠키런: 킹덤, 에버소울, AFK: 새로운 여정, 프로야구GO, 로블록스, 발로란트, 버쳐히어로, 브롤스타즈, 클래시 로얄
- 가짜·만료·미확인 코드는 넣지 않습니다. 모든 항목에 `sourceUrl`, `verifiedAt`(2027-01-01), `status`가 기록됩니다.
- 개인정보 없음. 외부 유료 리소스 없이 무료 CDN(Pretendard Variable, JetBrains Mono)과 인라인 SVG만 사용합니다.

## 화면 기능

- **오늘 · 곧 마감 스트립**: D-0~D-3 안에 마감하는 코드를 상단 가로 스크롤 카드로 모아 보여줍니다(없으면 숨김).
- **게임별 원클릭 칩 바 + ★ 즐겨찾기**: 가로 스크롤 게임 칩으로 바로 전환하고, ★ 를 누르면 해당 게임이 맨 앞에 고정됩니다(`localStorage loottap:v1:fav_games`).
- **슬림 코드 카드**: 게임 배지·보상·D-day·코드 박스·`[복사]`·`[입력 ↗]`을 한눈에. 게임 헤더 아래 `입력 방법` 접이식 팁이 있습니다.
- **복사 = 수령 체크 + 되돌리기**: `[복사]`를 누르면 클립보드에 복사되며 자동으로 수령 완료(흐리게·취소선) 처리되고, 토스트의 `되돌리기`로 바로 취소할 수 있습니다.
- 검색, 카테고리 칩(전체 / 게임코드 / PC·콘솔), 게임별 접이식 묶음, `완료 숨기기 / 전체 / 완료만` 보기, 다크·라이트 테마(`loottap:v1:theme`)를 지원합니다.

## 구성

| 경로 | 역할 |
| --- | --- |
| `index.html` | 화면. `fetch('./data/items.json')`로 최신 데이터를 읽고, 실패하면 내장 fallback 데이터를 사용 |
| `data/items.json` | 모든 코드·보상 배열 (기존 카드 스키마와 호환 + `game`, `category`, `reward`, `sourceUrl`, `verifiedAt`, `verifiedDate`, `status`, `tags` 확장) |
| `data/meta.json` | 마지막 갱신 시각, 실행 모드(`rules`/`gemini`), 개수 등 |
| `scripts/update_codes.py` | 수집·검증·만료 정리 스크립트 (표준 라이브러리만 사용) |
| `.github/workflows/update-codes.yml` | 매일 KST 10:00 / 22:00 자동 실행 + 수동 실행(`workflow_dispatch`) |

## 자동 갱신 구조

1. `.github/workflows/update-codes.yml`이 `cron: '0 1,13 * * *'`(KST 10:00 / 22:00)로 `scripts/update_codes.py`를 실행합니다.
2. 스크립트는 게임별 신뢰 피드(게임당 2곳 이상)에서 코드 후보를 모아, **서로 다른 3개 이상 출처에서 같은 코드가 확인되고 어느 출처도 만료로 표시하지 않은 경우에만** 새 항목으로 추가합니다.
3. 마감일이 지난 항목은 자동 제거하고, 경품·이벤트(`category: "prize"`) 항목은 목록에서 제외해 다시 추가하지 않습니다. 중복 id·중복 코드를 정리한 뒤 JSON 검증을 거쳐 `data/items.json`·`data/meta.json`에 저장합니다. 네트워크 오류가 나도 기존 데이터를 절대 0건으로 덮어쓰지 않습니다.
4. 변경이 있으면 `contents: write` 권한으로 자동 커밋·푸시하고 GitHub Pages가 자동 재배포됩니다.

## Gemini LLM 추출 모드 (선택)

- 보호자 동의 후 저장소 **Settings → Secrets and variables → Actions**에 `GEMINI_API_KEY` Secret 1개만 추가하면 다음 실행부터 자동으로 Gemini `generateContent` 추출 모드가 켜집니다(키가 없으면 규칙 기반 파서로 동작).
- Gemini가 뽑은 코드도 **원문 텍스트에 그대로 등장하는 코드만** 채택하고, 규칙 기반과 같은 교차 검증(3개 이상 출처, 만료 표시 없음)을 통과해야 `data/items.json`에 들어갑니다.
- 비밀값은 저장소·코드·로그 어디에도 기록되지 않으며, 스크립트는 키가 있을 때만 API를 호출합니다.

## 로컬 검증

```bash
python3 scripts/update_codes.py --dry-run            # 저장 없이 수집·검증 결과 확인
python3 scripts/update_codes.py --dry-run --offline  # 네트워크 없이 검증·만료 정리만 확인
```
