# 🪙 바이낸스 알파코인 스크리너

바이낸스 알파(Binance Alpha)에 상장된 **활성 코인 전체**를 유통비율·1B 환산 가격·상장 경과일·거래량·이벤트로 점수화해 한 화면에서 보는 개인용 스크리너입니다.

- 사이트: **https://ljinseob-collab.github.io/alpha-coin-screener/**
- 주식 스크리너: https://ljinseob-collab.github.io/kr-stock-screener/

> 개인 기준으로 만든 화면이며 **투자 권유·매수 추천이 아닙니다.** 점수는 이 저장소의 기준을 그대로 계산한 값이고, 바이낸스의 공식 평가가 아닙니다.

## 무엇을 보나

| 항목 | 설명 |
| --- | --- |
| 기본 필터 프리셋 | **핵심 기준**(유통비율 ≤25% · 1B 환산가 ≤$0.20 · 실제 가격 제한 없음) / **그 언저리**(≤30% · 1B 환산가 ≤$0.25) / **전체 활성** |
| 조건 직접 조정 | 유통비율 상한, **1B 환산 가격 상한**, **실제 개당 가격 상한**(비우면 제한 없음), 최소 점수 |
| 체인 | 전체 · **BSC**(강조) · Ethereum · Solana · Base · 기타 |
| 검색 | 심볼·이름·컨트랙트 |
| 정렬 | 추천점수 · 최신 상장 · 저유통 · **1B 환산가** · 실제 가격 · 거래량 · 시총 |
| 실시간 | 헤더의 **🔄 실시간 새로고침** 버튼, **30초 자동** 토글(선택은 브라우저에 저장) |
| 상세 | 점수 breakdown, **1B 환산가·실제 개당 가격**, 총발행량(1B 기준 배수)·유통량·유통비율·시총·FDV·거래량·유동성·보유자수·거래건수, 컨트랙트 복사, 바이낸스 알파 / CoinGecko / DexScreener 바로가기 |

### 실제 개당 가격 vs 1B 환산 가격

- **실제 개당 가격** = `price` — 지갑에서 실제로 사는 1개 가격.
- **1B 환산 가격** = `eqPrice1B` = `price × totalSupply ÷ 1e9` (= `FDV ÷ 1e9`) — 총발행량 10억 개 기준으로 환산한 가격. 발행량이 적은 코인(예: 0.06B 발행 · $0.65 → 1B 환산 $0.039)이 개당 가격만 보고 걸러지지 않게 하려고 둘 다 보여주고, 기본 필터(핵심 기준)는 1B 환산 가격을 씁니다. 필요하면 **실제 개당 가격 상한**에 숫자를 넣어 둘 다 동시에 거를 수 있습니다.

## 실시간 시세

페이지를 열면 **① 6시간 스냅샷(`docs/data/alpha.json`)을 먼저 그려** 빈 화면이 없게 하고, **② 곧바로 브라우저에서 바이낸스 알파 공개 API를 직접 호출**해 최신 가격·24h 변동률·거래량·시총·FDV·유통량·보유자수로 다시 계산합니다. 서버를 거치지 않고(`CORS` 공개) 브라우저가 바로 받아오므로, 사이트를 열어 둔 채로도 시세가 최신입니다.

- 점수는 같은 공식(`docs/app.js`의 `computeToken`, `scripts/update_data.py`의 `build`)으로 실시간 값에 다시 매깁니다 — 1B 환산가·추천점수·호재 가점·순위가 함께 바뀝니다.
- 스냅샷에 있는 **백커/이벤트(`scripts/highlights.json`)와 로컬 아이콘은 그대로 유지**되고, 스냅샷 이후 새로 상장된 코인은 API의 `iconUrl`로 아이콘을 채워 `NEW` 표시와 함께 추가됩니다.
- 성공하면 헤더 배지가 `🟢 실시간 · YYYY-MM-DD HH:MM:SS` 로 바뀝니다. 네트워크·API 오류면 기존 스냅샷 화면을 그대로 두고 `🟡 스냅샷 유지 (실시간 연결 실패)` 만 조용히 표시합니다.
- 필터(프리셋·직접 조정·체인·검색·정렬)와 열려 있는 상세 창은 갱신 뒤에도 그대로 유지됩니다.
- 콘솔에서 `AlphaScreener.tokens`, `AlphaScreener.meta`, `AlphaScreener.liveAt` 으로 현재 상태를 확인할 수 있습니다(읽기용).

## 점수 (기본 100점 + 호재 가점)

1. **신규성 35점** — `listingTime` 기준 상장 경과일. 30일 이내 만점, 90일 25점, 180일 15점, 365일 5점, 730일 0점(구간 선형).
2. **저유통 35점** — `circulatingSupply / totalSupply`. 5% 이하 만점, 10% 30점, 15% 25점, 20% 18점, 30% 8점, 50% 이상 0점.
3. **저가격·가성비 30점** — **1B 환산 가격**(로그 스케일) 최대 18점 + 시총÷FDV 부담 최대 12점. 개당 가격이 아니라 1B 환산 가격을 쓰므로 총발행량이 적은 코인이 불리하지 않습니다.
4. **호재 가점** — 🐳 거래량÷시총(수급) 최대 +10 · 🎁 에어드랍 +4 · 🎉 TGE +4 · 🔥 핫태그 +2 · 🏢 백커/이벤트 +5.

총발행량은 1B로 고정하지 않고 API가 주는 **모든 발행량**을 그대로 쓰며, 유통비율은 항상 `유통량 ÷ 총발행량`, 가격 비교는 `1B 환산 가격`으로 계산합니다(둘 다 `price`는 그대로 `price`로 표시).

🏢 백커·이벤트는 `scripts/highlights.json`에서 관리합니다. 웹에서 확인된 사실만 넣고, 확인되지 않은 코인은 비워 둡니다.

## 구성

```
docs/                  GitHub Pages 배포 소스
  index.html, style.css, app.js
  data/alpha.json      활성 코인 목록 + 계산된 점수 (워크플로가 갱신)
  icons/               코인 아이콘 64px PNG 사본 (바이낸스 CDN이 외부 참조를 403으로 막아서 저장소에 둠)
scripts/
  update_data.py       데이터 수집·점수 계산 (표준 라이브러리 + Pillow)
  highlights.json      백커/이벤트 수기 큐레이션
.github/workflows/update.yml   6시간마다 + 수동 실행
```

### 데이터 소스

바이낸스 알파 공식 공개 API:
`https://www.binance.com/bapi/defi/v1/public/wallet-direct/buw/wallet/cex/alpha/all/token/list`

`offline`·`offsell`·`fullyDelisted`를 제외한 **활성 토큰**만 남깁니다(2026-11-30 기준 378종목).

### 로컬 실행

```bash
pip install pillow                               # 아이콘 변환용
python3 scripts/update_data.py                 # 실제 API 호출 → docs/data/alpha.json
python3 scripts/update_data.py --input raw.json # 저장된 응답으로 오프라인 생성
python3 -m http.server -d docs 8000            # http://localhost:8000
```

## 갱신

`.github/workflows/update.yml`이 **6시간마다**(UTC 00/06/12/18시) 돌면서 `docs/data/alpha.json`을 새로 만들고 커밋합니다. 수동 갱신은 Actions 탭에서 `Run workflow`. 화면에서는 **🔄 실시간 새로고침** 버튼이나 **30초 자동** 으로 언제든 최신 시세를 반영할 수 있습니다.
