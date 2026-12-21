#!/usr/bin/env python3
"""바이낸스 알파코인 스크리너 데이터 수집기.

바이낸스 알파 공개 API에서 토큰 목록을 받아
  - 유통비율(circulatingSupply / totalSupply), 상장 경과일, 개당 가격, 거래량/시총
  - 상장 거래소(CoinMarketCap 마켓 페어 · 컨트랙트 주소로 확인)
으로 필터·점수를 계산해 docs/data/alpha.json 을 만든다.
점수 로직은 docs/app.js 의 computeToken 과 같은 공식이며, 이 파일이 단일 소스다.

사용:
  python scripts/update_data.py            # 실제 API 호출
  python scripts/update_data.py --input raw.json   # 저장된 응답으로 오프라인 생성
  python scripts/update_data.py --no-info-lookup   # 신규 코인 프로젝트 정보 조회 생략
  python scripts/update_data.py --no-exchanges     # 상장 거래소(CMC) 조회 생략
프로젝트 정보(목적·서비스 설명)는 scripts/coin_info_cache.json 에 사람이 확인한 한국어
요약으로 쌓인다. 캐시에 있는 코인은 다시 조회하지 않고, 신규 상장 코인만 외부에서
확인 가능한 범위(공식 홈페이지·분류)를 조회해 캐시에 추가한다.
"""
from __future__ import annotations

import argparse
import bisect
import io
import json
import math
import os
import re
import statistics
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

API_URL = ("https://www.binance.com/bapi/defi/v1/public/wallet-direct/buw/wallet/"
           "cex/alpha/all/token/list")
ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "data" / "alpha.json"
CHANGES = ROOT / "docs" / "data" / "changes.json"
HISTORY = ROOT / "docs" / "data" / "history.json"
PERF = ROOT / "docs" / "data" / "performance.json"
ICON_DIR = ROOT / "docs" / "icons"
ICON_SIZE = 64
HIGHLIGHTS = ROOT / "scripts" / "highlights.json"
INFO_CACHE = ROOT / "scripts" / "coin_info_cache.json"
KST = timezone(timedelta(hours=9))

# ---------- 바이낸스 공식 공지 (코인별 매칭) ----------
# 공개 CMS API. 응답 헤더에 access-control-allow-origin: * 가 있어 브라우저에서도
# 직접 부를 수 있으므로, 같은 규칙을 docs/app.js 에도 두고 실시간으로 다시 매칭한다.
ANN_API = ("https://www.binance.com/bapi/composite/v1/public/cms/article/list/query"
           "?type=1&catalogId={cid}&pageNo={page}&pageSize=50")
ANN_DETAIL = "https://www.binance.com/en/support/announcement/detail/{code}"
# (catalogId, 공지 유형, 가져올 페이지 수)
#   48 = New Cryptocurrency Listing, 93 = Latest Activities, 161 = Delisting
ANN_CATALOGS = ((48, "listing", 2), (93, "event", 2), (161, "delist", 2))
# 코인별로 보여 줄 기간(일). 제거 예고는 예고~실행까지 오래 유효하다.
ANN_WINDOW_DAYS = {"listing": 60, "event": 60, "delist": 180}
ANN_MAX = 6

# 캐시에 설명이 아직 없는 코인에 쓰는 안내 문구 (확인된 정보만 노출)
INFO_PENDING = ""
PLACEHOLDER_DETAIL = "확인된 프로젝트 설명이 없습니다. 발행 체인과 분류만 확인되었으니 공식 채널을 직접 확인하세요."
MAX_DESC_EN = 600

# ---------- 손으로 바로잡은 프로젝트 정보 ----------
# 캐시(coin_info_cache.json)에 붙은 설명이 실제 프로젝트와 어긋나면 여기서 덮어쓴다.
# 티커만 보고 붙인 설명(예: FIGHT → 트럼프 'FIGHT' 구호 밈코인)은 다른 코인을 가리키는
# 경우가 있으므로, 공식 사이트·화이트페이퍼로 확인한 값만 적는다. 키는 컨트랙트 주소(소문자).
INFO_CORRECTIONS: dict[str, dict] = {
    # FIGHT: 2026-12-13 사용자 지시("트럼프 연설 밈코인" → 실제 프로젝트로).
    # BSC 0xB2D97C4ed2d0Ef452654F5CAB3da3735B5e6F3ab = Fight.ID(전투 스포츠 웹3 생태계)의
    # FIGHT. UFC와 다년 협업(로열티 레이어·Prize$Fight·FightGear)하고, 개발사는 UFC Strike를
    # 만든 Concept Labs. 근거: read.fight.foundation(화이트페이퍼·UFC 파트너십), coingecko
    # fight-2, 바이낸스 알파 상장 공지(2026-01-22). 티커가 같다는 이유로 트럼프 총격 사건 당시의
    # 'FIGHT' 구호 밈코인 설명이 붙어 있었다.
    "0xb2d97c4ed2d0ef452654f5cab3da3735b5e6f3ab": {
        "symbol": "FIGHT",
        "purposeShort": "UFC 공식 웹3 팬·로열티 플랫폼",
        "purposeDetail": ("UFC와 다년 협업한 Fight.ID가 만든 전투 스포츠 웹3 생태계의 토큰입니다. "
                          "체인상 팬 아이덴티티(FightID)와 평판 포인트(FP)로 프리미엄 경험·파이터 "
                          "커뮤니티·굿즈에 접근하고, UFC Strike 라이선스 수집품 판매·로열티가 수익 기반입니다."),
        "category": "엔터테인먼트",
        "website": "https://fight.id",
        "note": "2026-12-13 정정 — 직전 설명이 트럼프 밈코인으로 잘못 붙어 있었음",
    },
}


def apply_info_correction(tok: dict) -> bool:
    """확인된 정정 표에 있으면 설명 필드를 덮어쓴다(정정했으면 True)."""
    contract = (tok.get("contract") or tok.get("contractAddress") or "").strip().lower()
    fix = INFO_CORRECTIONS.get(contract)
    if not fix:
        return False
    for field in ("purposeShort", "purposeDetail", "category", "website"):
        if fix.get(field):
            tok[field] = fix[field]
    return True

HEADERS = {
    "accept": "*/*",
    "accept-language": "en-US,en;q=0.9",
    "user-agent": ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                   "AppleWebKit/537.36 (KHTML, like Gecko) "
                   "Chrome/124.0.0.0 Safari/537.36"),
    "origin": "https://www.binance.com",
    "referer": "https://www.binance.com/en/alpha",
}


def num(v) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def icon_name(symbol: str, contract: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "", (symbol or "").lower())[:20] or "tok"
    tail = (contract or "")[-6:].lower() or "000000"
    return f"{base}-{tail}.png"


def ensure_icon(symbol: str, contract: str, url: str) -> str:
    """아이콘을 저장소에 내려받아 64px PNG로 보관한다.

    바이낸스 CDN은 다른 사이트에서의 참조(Referer)를 403으로 거부하므로
    외부 URL을 그대로 쓰면 아이콘이 깨진다. 그래서 저장소에 사본을 둔다.
    이미 받아 둔 파일은 다시 받지 않는다.
    """
    if not url:
        return ""
    name = icon_name(symbol, contract)
    path = ICON_DIR / name
    rel = f"icons/{name}"
    if path.exists() and path.stat().st_size > 0:
        return rel
    try:
        from PIL import Image  # noqa: PLC0415
        req = urllib.request.Request(url, headers={"user-agent": HEADERS["user-agent"]})
        with urllib.request.urlopen(req, timeout=30) as r:
            raw = r.read()
        if len(raw) < 100:
            raise RuntimeError("empty image")
        img = Image.open(io.BytesIO(raw)).convert("RGBA")
        img.thumbnail((ICON_SIZE, ICON_SIZE), Image.LANCZOS)
        ICON_DIR.mkdir(parents=True, exist_ok=True)
        img.save(path, "PNG", optimize=True)
        return rel
    except Exception as exc:  # noqa: BLE001
        print(f"  아이콘 실패 {symbol}: {exc}", file=sys.stderr)
        return ""


def fetch(retries: int = 3) -> list[dict]:
    last = None
    for i in range(retries):
        try:
            req = urllib.request.Request(API_URL, headers=HEADERS)
            with urllib.request.urlopen(req, timeout=45) as r:
                body = json.loads(r.read().decode("utf-8"))
            data = body.get("data")
            if isinstance(data, list) and data:
                return data
            last = RuntimeError(f"unexpected payload: {str(body)[:200]}")
        except Exception as exc:  # noqa: BLE001
            last = exc
            print(f"  시도 {i + 1}/{retries} 실패: {exc}", file=sys.stderr)
            time.sleep(3 * (i + 1))
    raise RuntimeError(f"바이낸스 알파 API 호출 실패: {last}")


# ---------- 시장 컨텍스트 (비트코인·공포탐욕지수) ----------
# 갱신 시점의 시장 분위기를 스냅샷에 함께 남긴다. 무료 공개 API만 쓰고,
# 한 곳이 막히면 다른 곳으로 넘어가며, 모두 실패해도 본 작업(코인 목록)은 그대로 진행한다.
CG_BTC_URL = ("https://api.coingecko.com/api/v3/simple/price"
              "?ids=bitcoin&vs_currencies=usd&include_24hr_change=true")
COINBASE_BTC_URL = "https://api.coinbase.com/v2/prices/BTC-USD/spot"
UPBIT_BTC_URL = "https://api.upbit.com/v1/ticker?markets=KRW-BTC"
FNG_URL = "https://api.alternative.me/fng/?limit=1"
FNG_LABEL_KO = {
    "Extreme Fear": "극단적 공포", "Fear": "공포", "Neutral": "중립",
    "Greed": "탐욕", "Extreme Greed": "극단적 탐욕",
}


def get_json(url: str, timeout: int = 15, retries: int = 2):
    """공개 API 한 번 호출 — 실패하면 예외를 던진다(호출한 쪽에서 항목별로 처리)."""
    last = None
    for i in range(retries):
        try:
            req = urllib.request.Request(url, headers={
                "accept": "application/json", "user-agent": HEADERS["user-agent"]})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except Exception as exc:  # noqa: BLE001
            last = exc
            time.sleep(2 * (i + 1))
    raise RuntimeError(f"{url.split('?')[0]} 실패: {last}")


def fetch_market_context() -> dict | None:
    """갱신 시점 시장 지표 — 비트코인 현재가·24h 등락률·공포탐욕지수.

    비트코인은 CoinGecko(가격+24h 등락) → Coinbase(가격)+Upbit(등락) 순서로 시도하고,
    공포탐욕지수는 alternative.me 를 쓴다. 값마다 실패하면 null 로 둔다.
    """
    out: dict = {
        "btcPrice": None, "btcChange24h": None,
        "fngValue": None, "fngLabel": None,
        "asOf": datetime.now(tz=KST).isoformat(timespec="seconds"),
        "src": [],
    }
    try:
        d = get_json(CG_BTC_URL)
        b = (d or {}).get("bitcoin") or {}
        if b.get("usd"):
            out["btcPrice"] = round(float(b["usd"]), 2)
            chg = b.get("usd_24h_change")
            out["btcChange24h"] = round(float(chg), 2) if chg is not None else None
            out["src"].append("coingecko")
    except Exception as exc:  # noqa: BLE001
        print(f"  비트코인 시세(CoinGecko) 실패: {exc}", file=sys.stderr)
    if out["btcPrice"] is None:
        try:
            d = get_json(COINBASE_BTC_URL)
            out["btcPrice"] = round(float((d.get("data") or {}).get("amount")), 2)
            out["src"].append("coinbase")
        except Exception as exc:  # noqa: BLE001
            print(f"  비트코인 시세(Coinbase) 실패: {exc}", file=sys.stderr)
    if out["btcChange24h"] is None:
        try:
            d = get_json(UPBIT_BTC_URL)
            row = (d or [{}])[0]
            rate = row.get("signed_change_rate")
            if out["btcPrice"] is None and row.get("trade_price"):
                out["btcPrice"] = round(float(row["trade_price"]) / 1380.0, 2)  # 참고 환산
                out["src"].append("upbit-krw")
            if rate is not None:
                out["btcChange24h"] = round(float(rate) * 100, 2)
                out["src"].append("upbit")
        except Exception as exc:  # noqa: BLE001
            print(f"  비트코인 등락률(Upbit) 실패: {exc}", file=sys.stderr)
    try:
        d = get_json(FNG_URL)
        row = ((d or {}).get("data") or [{}])[0]
        val = row.get("value")
        if val is not None:
            out["fngValue"] = int(val)
            cls = str(row.get("value_classification") or "")
            out["fngLabel"] = FNG_LABEL_KO.get(cls, cls)
            out["src"].append("alternative.me")
    except Exception as exc:  # noqa: BLE001
        print(f"  공포탐욕지수 실패: {exc}", file=sys.stderr)
    if out["btcPrice"] is None and out["fngValue"] is None:
        return None
    return out


def lerp(x, x0, x1, y0, y1):
    if x1 == x0:
        return y1
    t = (x - x0) / (x1 - x0)
    t = max(0.0, min(1.0, t))
    return y0 + (y1 - y0) * t


def piecewise(x, anchors):
    """anchors: [(x, y), ...] x 오름차순. 구간 사이 선형 보간."""
    if x <= anchors[0][0]:
        return anchors[0][1]
    if x >= anchors[-1][0]:
        return anchors[-1][1]
    for (xa, ya), (xb, yb) in zip(anchors, anchors[1:]):
        if xa <= x <= xb:
            return lerp(x, xa, xb, ya, yb)
    return anchors[-1][1]


def piecewise_log_price(p):
    """가격은 자릿수 차이가 크므로 log10 기준 보간."""
    if p <= 0:
        return 0.0
    lg = math.log10(p)
    return piecewise(lg, [
        (-4.0, 18.0),   # $0.0001
        (-3.0, 18.0),   # $0.001
        (-2.0, 14.0),   # $0.01
        (-1.301, 10.0),  # $0.05
        (-1.0, 7.0),    # $0.10
        (-0.699, 4.0),  # $0.20
        (-0.301, 1.5),  # $0.50
        (0.0, 0.0),     # $1
    ])


def score_new(days: float) -> float:
    if days is None:
        return 0.0
    if days <= 30:
        return 35.0
    if days <= 90:
        return lerp(days, 30, 90, 35, 25)
    if days <= 180:
        return lerp(days, 90, 180, 25, 15)
    if days <= 365:
        return lerp(days, 180, 365, 15, 5)
    if days <= 730:
        return lerp(days, 365, 730, 5, 0)
    return 0.0


def score_float(ratio: float) -> float:
    if ratio is None:
        return 0.0
    return piecewise(ratio, [
        (0.0, 35.0), (0.05, 35.0), (0.10, 30.0), (0.15, 25.0),
        (0.20, 18.0), (0.30, 8.0), (0.50, 0.0), (1.0, 0.0),
    ])


def equiv_price_1b(price: float, total: float):
    """1B(10억 개) 기준 환산 가격 = price * totalSupply / 1e9 = FDV / 1e9.

    총발행량이 적은 코인이 개당 가격 때문에 불리해지지 않도록 비교하는 값.
    예: 0.1B 발행 · $1.00 → 1B 환산 $0.10
    """
    if total <= 0:
        return None
    return price * (total / 1e9)


def score_price(eq_price: float, mcap_ratio: float) -> tuple[float, float, float]:
    """저가격·가성비 30점 — 개당 가격이 아니라 1B 환산 가격 기준."""
    price_pts = piecewise_log_price(eq_price or 0.0)
    burden_pts = piecewise(mcap_ratio if mcap_ratio is not None else 1.0, [
        (0.0, 12.0), (0.05, 12.0), (0.10, 10.0), (0.20, 7.0),
        (0.30, 4.0), (0.50, 1.0), (0.80, 0.0), (1.0, 0.0),
    ])
    return price_pts, burden_pts, min(18.0, price_pts) + min(12.0, burden_pts)


# ---------- 🧟 좀비 코인 감점 — 최초 상장 1년 경과 + 거래량 극저 (2026-12-12) ----------
# 오래전에 상장돼 신규성 점수가 이미 0에 가까운데 거래가 끊긴 '좀비 코인'이 유통·가격 점수만으로
# 상위에 남는 것을 막는다. 실측(2026-12-12 활성 380종목 중 최초 상장 1년 경과 243종목):
# 24h 거래량 중앙값 약 $2.9만 · 하위 25% 약 $2.8천 · $1천 미만 약 50종목 · $1천~$5천 약 25종목
# · $5천~$1만 약 12종목.
#   · 최초 상장 365일 이상 + 24h 거래량 $1천 미만   → -20점 (사실상 죽은 코인)
#   · 최초 상장 365일 이상 + 24h 거래량 $1천~$5천  → -12점
#   · 최초 상장 365일 이상 + 24h 거래량 $5천~$1만  → -6점  (거래 부진)
#   · 24h 거래량 $1만 이상이거나 상장 1년 미만이면 감점 없음 — 매집 후보를 살린다
#     (예: TMX 상장 109일 · 24h $3천 → 그대로 유지, 사용자 지시)
# 감점은 기본점(신규성+저유통+저가격)에 적용하고 기본점은 0 아래로 내리지 않는다(클램프).
ZOMBIE_DAYS = 365
ZOMBIE_VOL_DEAD = 1_000    # 이 아래는 -20점
ZOMBIE_VOL_MID = 5_000     # 이 아래는 -12점
ZOMBIE_VOL_WEAK = 10_000   # 이 아래는 -6점


def zombie_cut(days, vol) -> float:
    """최초 상장 1년 경과 + 저거래량 감점(0 / 6 / 12 / 20점). 1년 미만이면 항상 0점."""
    if days is None or days < ZOMBIE_DAYS:
        return 0.0
    v = vol or 0.0
    if v < ZOMBIE_VOL_DEAD:
        return 20.0
    if v < ZOMBIE_VOL_MID:
        return 12.0
    if v < ZOMBIE_VOL_WEAK:
        return 6.0
    return 0.0


def zombie_tag(token: dict) -> str:
    """로그 표시용 — 감점이 있을 때만 ' 좀비-15' 처럼 붙인다."""
    z = (token.get("score") or {}).get("zombieCut") or 0
    return f" 좀비-{z:.0f}" if z else ""


def gap_tag(token: dict) -> str:
    """로그 표시용 — '괴리 42.1%' 또는 감점 없는 '보수적'(바이낸스가 더 큼)."""
    gap = token.get("gapRatio")
    if gap is None:
        return "괴리 –"
    if num(token.get("circulatingSupply")) >= num(token.get("cgSupply")):
        return "보수적"
    return f"괴리 {gap * 100:.1f}%"


def whale_bonus(vr: float) -> int:
    if vr >= 1.0:
        return 10
    if vr >= 0.5:
        return 8
    if vr >= 0.2:
        return 6
    if vr >= 0.1:
        return 4
    if vr >= 0.05:
        return 2
    return 0


def info_key(chain: str, contract: str, symbol: str) -> str:
    """프로젝트 정보 캐시 키 — 컨트랙트 주소 기준(없으면 심볼)."""
    chain = (chain or "").lower()
    contract = (contract or "").lower()
    if contract:
        return f"{chain}:{contract}"
    return f"sym:{(symbol or '').upper()}"


def load_info_cache() -> dict:
    if not INFO_CACHE.exists():
        return {}
    try:
        return json.loads(INFO_CACHE.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        print(f"  coin_info_cache.json 읽기 실패(무시): {exc}", file=sys.stderr)
        return {}


CATEGORY_BY_TAG = [
    ("Meme", "밈"), ("Artificial Intelligence", "AI"), ("AI", "AI"), ("DeFAI", "AI"),
    ("Agent", "AI"), ("Tokenized", "RWA"), ("Real World Assets", "RWA"), ("RWA", "RWA"),
    ("DePIN", "DePIN"), ("Gaming", "게임"), ("GameFi", "게임"),
    ("Collectibles", "NFT"), ("Non-Fungible", "NFT"), ("Stablecoin", "스테이블코인"),
    ("Payment", "결제"), ("Decentralized Exchange", "DEX"), ("Exchange-based", "DEX"),
    ("Layer 2", "L2"), ("Layer 1", "인프라"), ("Infrastructure", "인프라"),
    ("Launchpad", "런치패드"), ("Identity", "신원"), ("Privacy", "프라이버시"),
    ("DeFi", "DeFi"), ("Interoperability", "크로스체인"), ("Bridge", "크로스체인"),
]

# 바이낸스 체인 id/이름 → CoinGecko 자산 플랫폼 (컨트랙트 조회용)
CG_PLATFORM = {
    "56": "binance-smart-chain", "bsc": "binance-smart-chain",
    "1": "ethereum", "ethereum": "ethereum", "eth": "ethereum",
    "solana": "solana", "base": "base", "sui": "sui",
    "42161": "arbitrum-one", "arbitrum": "arbitrum-one",
    "tron": "tron", "linea": "linea", "sonic": "sonic",
    "robinhood": "robinhood",
}

# ---------- 다른 출처(CoinGecko) 유통량 — 유통량 착시 보정 (2026-12-11, 2026-12-13 수정) ----------
# 바이낸스/CMC가 신고한 유통량(circulatingSupply)과 CoinGecko가 보는 유통량이 다를 때
# 쓰는 보정. 감점은 'CoinGecko가 더 크게 볼 때'만 한다(2026-12-13).
#   CoinGecko > 바이낸스(CMC):  gapRatio = (cgSupply - cmcSupply) / cgSupply   (0~1)
#   바이낸스(CMC) >= CoinGecko:  gapRatio = 0 — 보수적 집계라 감점 없음
#   5% 이내 차이는 같은 값으로 보고 유통량 점수 100% 반영(감점 없음)
#   그보다 벌어지면 유통량 점수 = 원점수 × (1 - gapRatio)
# 화면 표기용 차이(gapDiff)는 |cgSupply - cmcSupply| / max(cgSupply, cmcSupply) 로,
# CoinGecko 쪽이 작을 때도 25% 이상이면 상세 창에 참고로 보여 주기만 한다.
# 매칭은 컨트랙트 주소가 정확히 같고 심볼도 같은(영숫자만 남겨 비교) 코인만 채택한다.
# 호출은 코인 목록 1회 + 유통량 1~2회(250개씩)뿐 — 무료 API 호출 한도를 지킨다.
CG_LIST_URL = "https://api.coingecko.com/api/v3/coins/list?include_platform=true"
CG_MARKETS_URL = "https://api.coingecko.com/api/v3/coins/markets"
CG_SUPPLY_CACHE = ROOT / "scripts" / "cg_supply_cache.json"
GAP_TOLERANCE = 0.05     # 이 안의 차이는 같은 값으로 본다(감점 없음)
GAP_BADGE_RATIO = 0.25   # 이 이상 벌어지면 목록·카드에 ⚠️ 유통량 괴리 배지



def category_from_tags(tags: list[str]) -> str:
    """태그·카테고리 목록에서 서비스 분류를 하나 고른다.

    목록 앞쪽이 더 구체적인 분류다. 여러 태그가 걸리면 가장 앞(구체적)인 분류를
    고르고, 짧은 약어(AI, RWA 등)는 단어 경계로만 맞춘다.
    """
    best: tuple[int, str] | None = None
    for tag in tags or []:
        text = str(tag)
        for rank, (needle, label) in enumerate(CATEGORY_BY_TAG):
            hit = (re.search(rf"\b{re.escape(needle)}\b", text, re.IGNORECASE)
                   if len(needle) <= 3 else needle.lower() in text.lower())
            if hit and (best is None or rank < best[0]):
                best = (rank, label)
    return best[1] if best else ""


def usable_site(url: str) -> bool:
    """공식 사이트로 보여 줄 수 있는 URL 인지 — 블록 탐색기·SNS 주소는 제외."""
    u = (url or "").lower()
    if not u.startswith("http"):
        return False
    bad = ("bscscan.com", "etherscan.io", "basescan.org", "solscan.io", "tronscan.org",
           "arbiscan.io", "twitter.com", "x.com", "t.me", "discord", "medium.com/@",
           "coinmarketcap.com", "coingecko.com")
    return not any(b in u for b in bad)


def clean_text(raw: str) -> str:
    """설명 HTML을 화면에 넣을 수 있는 평문으로 바꾼다."""
    text = re.sub(r"<[^>]+>", " ", raw or "")
    text = (text.replace("&nbsp;", " ").replace("&amp;", "&")
                .replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", '"'))
    return re.sub(r"\s+", " ", text).strip()


def slug_variants(name: str, symbol: str) -> list[str]:
    """CoinMarketCap slug 후보 — 이름·심볼과 흔한 접미사 제거본을 함께 시도한다."""
    def slugify(s: str) -> str:
        return re.sub(r"[^a-z0-9]+", "-", (s or "").lower()).strip("-")

    base = slugify(name)
    sym = slugify(symbol)
    out: list[str] = []
    for b in (base, sym):
        if not b:
            continue
        out.append(b)
        out += [f"{b}-{i}" for i in range(2, 6)]
        for suffix in ("-token", "-coin", "-finance", "-network", "-protocol", "-labs"):
            out.append(b + suffix)
    # 이름에서 흔한 수식어를 떼어낸 변형 (예: "NeoSoul Token" → "neosoul")
    words = [w for w in re.split(r"[-\s]+", base) if w]
    for drop in ("token", "coin", "finance", "network", "protocol", "labs", "dao" ): 
        if words and words[-1] == drop and len(words) > 1:
            out.append("-".join(words[:-1]))
    return [c for c in dict.fromkeys(out) if c]


def fetch_cg_by_contract(t: dict) -> dict | None:
    """CoinGecko 컨트랙트 주소 조회 — 주소가 정확히 일치하는 코인만 나온다."""
    contract = (t.get("contractAddress") or "").strip().lower()
    chain_key = str(t.get("chainId") or "").lower()
    platform = (CG_PLATFORM.get(chain_key)
                or CG_PLATFORM.get((t.get("chainName") or "").lower()))
    if not contract or not platform:
        return None
    url = (f"https://api.coingecko.com/api/v3/coins/{platform}/contract/{contract}"
           "?localization=false&tickers=false&market_data=false"
           "&community_data=false&developer_data=false&sparkline=false")
    data = None
    for k in range(3):
        try:
            req = urllib.request.Request(url, headers={
                "accept": "application/json", "user-agent": HEADERS["user-agent"]})
            with urllib.request.urlopen(req, timeout=15) as r:
                data = json.loads(r.read().decode())
            break
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            time.sleep(3 * (k + 1))
        except Exception:  # noqa: BLE001
            time.sleep(2 * (k + 1))
    if not data:
        return None
    category = category_from_tags(data.get("categories") or [])
    desc_en = clean_text((data.get("description") or {}).get("en") or "")
    if "is a cryptocurrency and operates on" in desc_en or len(desc_en) < 60:
        desc_en = ""
    homepages = [u for u in (data.get("links") or {}).get("homepage") or [] if usable_site(u)]
    return {
        "purposeShort": f"신규 {category} 프로젝트" if category else "",
        "purposeDetail": INFO_PENDING,
        "descriptionEn": desc_en[:MAX_DESC_EN],
        "category": category,
        "website": homepages[0] if homepages else "",
        "src": "coingecko-auto",
        "pending": True,
        "checked": datetime.now(tz=KST).strftime("%Y-%m-%d"),
    }


def norm_symbol(s) -> str:
    """심볼 비교용 — 영소문자·숫자만 남긴다($PAAL = paal, PePe = pepe)."""
    return re.sub(r"[^a-z0-9]+", "", str(s or "").lower())


def cg_platform(t: dict) -> str:
    """바이낸스 체인 → CoinGecko 자산 플랫폼 id (모르는 체인은 빈 문자열)."""
    for key in (t.get("chainId"), t.get("chainName")):
        platform = CG_PLATFORM.get(str(key or "").lower())
        if platform:
            return platform
    return ""


def cg_get_json(url: str, timeout: int = 60, retries: int = 5):
    """CoinGecko 공개 API 호출 — 429(호출 한도)면 Retry-After 만큼 쉬었다 다시 시도."""
    last = None
    for i in range(retries):
        try:
            req = urllib.request.Request(url, headers={
                "accept": "application/json", "user-agent": HEADERS["user-agent"]})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            last = e
            if e.code == 404:
                return None
            if e.code in (429, 500, 502, 503, 504) and i < retries - 1:
                try:
                    wait = int(e.headers.get("retry-after") or 0)
                except (TypeError, ValueError):
                    wait = 0
                time.sleep(wait or 20 * (i + 1))
                continue
            break
        except Exception as exc:  # noqa: BLE001
            last = exc
            time.sleep(3 * (i + 1))
    print(f"  CoinGecko 실패: {str(url).split('?')[0]} — {last}", file=sys.stderr)
    return None


def fetch_cg_contract_ids() -> dict[str, dict[str, str]] | None:
    """CoinGecko 코인 목록 1회 호출 → {플랫폼: {컨트랙트 주소: 코인 id}}.

    실패하면 None. 코인마다 따로 부르지 않으므로 2만여 종목도 호출 1회로 끝난다.
    """
    data = cg_get_json(CG_LIST_URL, timeout=120)
    if not isinstance(data, list) or not data:
        return None
    out: dict[str, dict[str, str]] = {}
    for row in data:
        coin_id = row.get("id")
        for platform, addr in (row.get("platforms") or {}).items():
            if coin_id and addr:
                out.setdefault(platform, {})[str(addr).lower()] = coin_id
    return out


def fetch_cg_market_rows(ids: list[str]) -> dict[str, dict] | None:
    """CoinGecko 시세·유통량 조회(ids 로 250개씩) → {코인 id: 행}.

    한 번이라도 실패하면 None — 호출한 쪽에서 직전 캐시로 대체한다.
    """
    if not ids:
        return {}
    rows: dict[str, dict] = {}
    for i in range(0, len(ids), 250):
        chunk = ids[i:i + 250]
        url = (f"{CG_MARKETS_URL}?vs_currency=usd&ids={','.join(chunk)}"
               "&per_page=250&page=1")
        data = cg_get_json(url)
        if not isinstance(data, list):
            return None
        for row in data:
            if row.get("id"):
                rows[row["id"]] = row
        time.sleep(2)
    return rows


def attach_cg_supply(tokens: list[dict], lookup: bool = True) -> tuple[dict, dict]:
    """코인별 CoinGecko 유통량 표를 만든다 — {(플랫폼, 컨트랙트): 정보}.

    - 목록 조회 1회 + 유통량 조회 1~2회(250개씩)로 끝내 호출 한도를 지킨다.
    - 받아 오지 못한 회차는 직전 캐시(scripts/cg_supply_cache.json)를 그대로 쓴다.
    - 같은 주소인데 심볼이 다른 코인(주소가 겹칩니다)은 붙이지 않는다(100% 반영 유지).
    - 스냅샷에 쌓이는 값: cgSupply · cgTotal · cgMarketCap · cgId · checked
    """
    stats = {"asked": 0, "matched": 0, "skipped": 0, "cached": 0, "source": "none"}
    cache: dict = {}
    if CG_SUPPLY_CACHE.exists():
        try:
            cache = json.loads(CG_SUPPLY_CACHE.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            cache = {}

    want: dict[tuple[str, str], dict] = {}
    for t in tokens:
        platform = cg_platform(t)
        contract = str(t.get("contractAddress") or t.get("contract") or "").lower()
        sym = norm_symbol(t.get("symbol"))
        if platform and contract and sym:
            want[(platform, contract)] = t
    stats["asked"] = len(want)
    if not want:
        return {}, stats

    out: dict[tuple[str, str], dict] = {}
    today = datetime.now(tz=KST).strftime("%Y-%m-%d")

    def take_from_cache() -> None:
        for key in want:
            row = cache.get(f"{key[0]}:{key[1]}")
            if row and row.get("cgSupply"):
                out[key] = dict(row)
                stats["cached"] += 1
        stats["source"] = "cache"

    if not lookup:
        take_from_cache()
        return out, stats

    ids_by_contract = fetch_cg_contract_ids()
    if ids_by_contract is None:
        take_from_cache()
        print("  CoinGecko 코인 목록을 받지 못해 직전 캐시를 사용합니다.", file=sys.stderr)
        return out, stats

    id_map: dict[tuple[str, str], str] = {}
    for key in want:
        coin_id = (ids_by_contract.get(key[0]) or {}).get(key[1])
        if coin_id:
            id_map[key] = coin_id
    rows = fetch_cg_market_rows(sorted(set(id_map.values())))
    if rows is None:
        take_from_cache()
        print("  CoinGecko 유통량을 받지 못해 직전 캐시를 사용합니다.", file=sys.stderr)
        return out, stats

    stats["source"] = "live"
    new_cache: dict = {}
    for key, tok in want.items():
        coin_id = id_map.get(key)
        row = rows.get(coin_id) if coin_id else None
        supply = num((row or {}).get("circulating_supply")) or None
        if not row or not supply:
            # CoinGecko에 없거나 시장 데이터가 없는 코인 — 괴리 계산에서 뺀다(100% 반영 유지)
            continue
        if norm_symbol(row.get("symbol")) != norm_symbol(tok.get("symbol")):
            stats["skipped"] += 1
            continue
        # CoinGecko 시장 데이터의 가장 이른 기록일 — 재상장(마이그레이션) 보정에 쓴다.
        ath = str(row.get("ath_date") or "")[:10]
        atl = str(row.get("atl_date") or "")[:10]
        cg_first = min([d for d in (ath, atl) if len(d) == 10], default="")
        info = {
            "cgId": coin_id,
            "cgSupply": supply,
            "cgTotal": num(row.get("total_supply")) or None,
            "cgMarketCap": num(row.get("market_cap")) or None,
            "cgAth": ath,
            "cgAtl": atl,
            "cgFirst": cg_first,
            "checked": today,
        }
        out[key] = info
        new_cache[f"{key[0]}:{key[1]}"] = info
        stats["matched"] += 1

    try:
        payload = json.dumps(new_cache, ensure_ascii=False, indent=0, sort_keys=True)
        if not CG_SUPPLY_CACHE.exists() or CG_SUPPLY_CACHE.read_text(encoding="utf-8") != payload:
            CG_SUPPLY_CACHE.write_text(payload, encoding="utf-8")
    except Exception as exc:  # noqa: BLE001
        print(f"  CoinGecko 유통량 캐시 저장 실패(무시): {exc}", file=sys.stderr)
    return out, stats


def float_gap(cg_supply, cmc_supply):
    """유통량 괴리율(0~1) — 한쪽이라도 없으면 None(비교하지 않음).

    CoinGecko 가 바이낸스(CMC)보다 크게 볼 때만 (cg - cmc) / cg 로 계산한다.
    바이낸스가 같거나 더 크게 집계하면 실제 매물 압력이 과소평가되지 않으므로(보수적)
    0 을 돌려주고 감점하지 않는다. 배지·상세 창에서도 '괴리'로 보지 않는다.
    """
    if not cg_supply or not cmc_supply or cg_supply <= 0 or cmc_supply <= 0:
        return None
    if cg_supply <= cmc_supply:
        return 0.0
    return (cg_supply - cmc_supply) / cg_supply


def float_gap_diff(cg_supply, cmc_supply):
    """두 출처 차이의 크기(0~1) — 화면 표기용. 둘 중 큰 값 대비라 방향과 무관하다."""
    if not cg_supply or not cmc_supply or cg_supply <= 0 or cmc_supply <= 0:
        return None
    return abs(cg_supply - cmc_supply) / max(cg_supply, cmc_supply)


def adjust_float_score(s_float_raw: float, gap) -> tuple[float, float]:
    """괴리율만큼 유통량 점수를 깎는다 — 5% 이내는 감점 없음. (점수, 감점)"""
    if gap is None or gap <= GAP_TOLERANCE:
        return s_float_raw, 0.0
    cut = s_float_raw * gap
    return s_float_raw - cut, cut


# ---------- 재상장(체인 마이그레이션) 보정 — 신규성 착시 제거 (2026-12-12) ----------
# 바이낸스 알파 API 의 listingTime 은 '지금 상장된 회차'의 시각이다. 그래서 WARD 처럼
# 체인 마이그레이션·컨트랙트 교체로 알파에 다시 올라온 코인은 실제보다 훨씬 새 코인으로
# 보인다(2026-02 첫 상장 → 2026-10 재상장인데 '43일' → 신규성 32.7점, 목록 1위).
# 최초 상장일 = 아래 셋 중 가장 이른 날로 본다.
#   1) 지금 회차의 바이낸스 listingTime
#   2) 같은 코인의 이전 알파 회차 — 전체 목록(690개, 상장폐지·offline 포함)에서
#      컨트랙트가 같거나 (심볼 같고 이름이 같거나 앞부분이 겹치고) 그 회차가 retire 된 경우
#   3) CoinGecko 시장 데이터의 가장 이른 기록일 — 이미 받는 markets 행의 ath_date·atl_date
#      중 이른 쪽(컨트랙트 주소가 정확히 맞고 심볼이 같은 코인만)
# 신규성 35점은 이 최초 상장일 기준 경과일로 계산하고, 알파 재상장과 차이가 크면 화면에
# '최초 상장 311일 (알파 재상장 43일)' 처럼 함께 보여 준다. 추가 API 호출은 없다.
RELIST_MIN_DAYS = 7      # 이보다 짧은 차이는 데이터 시점 차이로 보고 보정하지 않는다
RELIST_LABEL_DAYS = 30   # 이만큼 벌어지면 화면에 최초 상장일을 함께 표기


# ---------- 리브랜딩(이름·티커·컨트랙트 교체) 보정 — 수동 확인 목록 (2026-12-12) ----------
# 위 자동 감지는 '컨트랙트가 같거나 이름이 겹치는' 경우만 잡는다. 그래서 구형 코인을
# 종료하고 새 이름·티커·새 컨트랙트로 다시 올린 '리브랜딩'은 자동으로 걸리지 않는다.
# 아래 표에 **사람이 확인한 것만** 적는다 — 기준(2026-12-12 사용자 지시):
#   · 넣는 것 = 이미지 세탁형. 기술/생태계 도약이나 메이저 자금 유입 없이 이름·티커·체인만
#     바꾸고 발행량을 늘려 신상처럼 다시 올린 구형 코인(예: APM).
#   · 빼는 것 = 실질 업그레이드형. 대형 VC·메이저 생태계 확장·실제 기술/메인넷 도약이
#     유동성·거래량과 함께 확인되는 정상 리브랜딩(예: CLEAR ← CPOOL, XDP ← Lotus Protocol,
#     TMX ← Term Structure, ARX ← Elusiv, DOS ← dappOS 인텐트 네트워크).
#   · '이름만 바뀌고 토큰은 처음 발행'인 경우(대부분)는 보정 대상이 아니다 — 토큰 자체가
#     새것이므로 신규성 점수가 맞다.
# 키: 컨트랙트 주소(소문자). 심볼 키도 허용하지만 컨트랙트를 먼저 본다(같은 심볼이 여럿).
REBRAND_FIRST_LISTED: dict[str, dict] = {
    # apM: 2020-03 상장한 구 ERC-20 apM Coin(CMC 최초 기록 2020-03-04)을 2026-09-07 계약 종료 후
    # BEP-20 apM Fashion 으로 교체(1:2 스냅샷, 발행량 1.8B → 10B). 신규 투자·기술 도약 없이
    # 이름·체인·발행량만 바꿔 2026-09-17 알파에 새 코인처럼 올렸고 24h 거래량은 $1.4K 수준.
    "0x72a22faa6a522c81a8f5d508381e18af3da0921e": {
        "symbol": "APM",
        "first_listed_at": "2020-03-04",
        "was": "apM Coin (ERC-20)",
        "note": "구 apM Coin(ERC-20, 2020-03) 계약 종료 → BEP-20 apM Fashion 교체(2026-09-17 TGE)",
    },
    # THORWallet: 2021-12 상장한 TGT 를 2025-07-25 TITN 으로 1:2.66 합병. 공지 스스로
    # '새 차트가 최고의 마케팅', '새 토큰이 CEX 상장 기회를 연다'고 밝혔고 메이저 자금 유입·
    # 기술 도약 없이 티커·체인(Arbitrum → Base)만 바꿨다. 현재 24h 거래량 $5.6K.
    "0xe62bfbe57763ec24c0f130426f34dbce11fc5b06": {
        "symbol": "TITN",
        "first_listed_at": "2021-12-21",
        "was": "THORWallet TGT",
        "note": "구 TGT(2021-12) → TITN 합병(2025-07-25, 1:2.66)",
    },
}


def rebrand_entry(t: dict) -> dict | None:
    """수동 리브랜딩 표에서 이 코인의 항목을 찾는다(컨트랙트 우선, 없으면 심볼)."""
    contract = (t.get("contractAddress") or "").strip().lower()
    if contract and contract in REBRAND_FIRST_LISTED:
        return REBRAND_FIRST_LISTED[contract]
    symbol = str(t.get("symbol") or "").strip().upper()
    if symbol:
        for key, val in REBRAND_FIRST_LISTED.items():
            if not key.startswith("0x") and key.upper() == symbol:
                return val
    return None


def norm_coin(s) -> str:
    """심볼·이름 대조용 — 소문자 영숫자만 남긴다(한자·한글 이름은 빈 값이 되어 대조에서 빠진다)."""
    return re.sub(r"[^a-z0-9]+", "", str(s or "").lower())


def names_alike(a: str, b: str) -> bool:
    """'Warden' ↔ 'Warden Protocol', 'Griffin AI' ↔ 'GriffinAI' 처럼 같은 코인의 이름."""
    if not a or not b:
        return False
    if a == b:
        return True
    return min(len(a), len(b)) >= 4 and (a.startswith(b) or b.startswith(a))


def listing_index(raw: list[dict]) -> list[dict]:
    """전체 알파 토큰 목록(상장폐지·offline 포함)을 '이전 회차 찾기'용으로 편다."""
    rows = []
    for t in raw:
        ts = num(t.get("listingTime"))
        if not ts:
            continue
        rows.append({
            "at": datetime.fromtimestamp(ts / 1000, tz=timezone.utc),
            "contract": (t.get("contractAddress") or "").strip().lower(),
            "sym": norm_coin(t.get("symbol")),
            "name": norm_coin(t.get("name")),
            "retired": bool(t.get("offline") or t.get("offsell") or t.get("fullyDelisted")),
        })
    return rows


def parse_cg_date(value) -> datetime | None:
    """CoinGecko 날짜 문자열(YYYY-MM-DD 또는 ISO) → UTC datetime. 못 읽으면 None."""
    text = str(value or "")
    if len(text) < 10:
        return None
    try:
        return datetime.fromisoformat(text[:10]).replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def first_listed(t: dict, listed: datetime | None, rows: list[dict],
                 cg_first: datetime | None,
                 rebrand: dict | None = None) -> tuple[datetime | None, str]:
    """최초 상장일 추정 — 후보 중 가장 이른 날과 그 근거.

    근거(src)는 alpha·binance-prev·coingecko·rebrand 를 '+' 로 이어 붙인다. 리브랜딩 표에
    있는 코인은 그 날짜가 가장 이르면 src 가 'rebrand'(다른 근거가 더 이르면 '... +rebrand')가
    되어 화면에서 '리브랜딩' 코인으로 구분해 보여 준다.
    """
    best = listed
    src = "alpha" if listed else ""
    contract = (t.get("contractAddress") or "").strip().lower()
    sym = norm_coin(t.get("symbol"))
    name = norm_coin(t.get("name"))
    prev_src = ""
    for r in rows:
        same = (r["contract"] and r["contract"] == contract) or (
            sym and r["sym"] == sym and names_alike(name, r["name"]) and r["retired"])
        if not same:
            continue
        if best is None or r["at"] < best:
            best, prev_src = r["at"], "binance-prev"
    if cg_first and (best is None or cg_first < best):
        best = cg_first
        src = "coingecko" if not prev_src else "binance-prev+coingecko"
    elif prev_src:
        src = prev_src
    rebrand_at = parse_cg_date((rebrand or {}).get("first_listed_at"))
    if rebrand_at:
        if best is None or rebrand_at < best:
            best, src = rebrand_at, "rebrand"
        elif rebrand_at == best and "rebrand" not in src:
            src = f"{src}+rebrand" if src else "rebrand"
    return best, src


def fetch_new_info(t: dict) -> dict | None:
    """신규 상장 코인 1건의 프로젝트 정보를 공개 소스에서 확인한다.

    1순위 CoinGecko 컨트랙트 주소 조회(주소가 정확히 일치), 2순위 CoinMarketCap
    상세를 이름 기반 slug 로 찾아 **컨트랙트 주소나 심볼·이름이 둘 다 일치할 때만**
    채택한다(다른 동명 코인을 붙이지 않기 위해). 한쪽이 분류만 있고 설명·사이트가
    비면, 다른 쪽 결과로 빈 항목을 채운다.
    한국어 요약은 사람이 확인해 캐시에 넣기 전까지 비워 두고, 분류·공식 홈페이지·
    영문 원문 설명을 채운다. 실패해도 예외를 던리지 않고 None 을 돌려준다.
    """
    cg = fetch_cg_by_contract(t)
    if cg and cg.get("descriptionEn") and cg.get("website"):
        return cg
    cmc = fetch_cmc_by_slug(t)
    if cg and cmc:
        merged = dict(cg)
        for field in ("purposeShort", "descriptionEn", "category", "website"):
            if not merged.get(field) and cmc.get(field):
                merged[field] = cmc[field]
        if cg.get("website") and not merged.get("website"):
            merged["website"] = cg["website"]
        return merged
    return cg or cmc


def fetch_cmc_by_slug(t: dict) -> dict | None:
    """CoinMarketCap 상세를 이름 기반 slug 로 찾고 컨트랙트/이름으로 검증한다."""
    name = (t.get("name") or "").strip()
    sym = (t.get("symbol") or "").strip()
    contract = (t.get("contractAddress") or "").lower()
    if not name and not sym:
        return None
    for slug in slug_variants(name, sym):
        url = ("https://api.coinmarketcap.com/data-api/v3/cryptocurrency/detail?slug="
               + urllib.parse.quote(slug))
        try:
            req = urllib.request.Request(url, headers={
                "accept": "application/json",
                "user-agent": HEADERS["user-agent"],
            })
            with urllib.request.urlopen(req, timeout=12) as r:
                data = (json.loads(r.read().decode()).get("data") or {})
        except Exception:  # noqa: BLE001
            continue
        if not data.get("name"):
            continue
        addr_ok = any((p.get("contractAddress") or "").lower() == contract
                      for p in (data.get("platforms") or [])) if contract else False
        name_ok = ((data.get("symbol") or "").upper() == sym.upper()
                   and (data.get("name") or "").lower() == name.lower())
        if not (addr_ok or name_ok):
            continue
        tags = [g.get("name") for g in data.get("tags") or []]
        websites = [u for u in (data.get("urls") or {}).get("website") or [] if usable_site(u)]
        category = category_from_tags(tags)
        desc_en = clean_text(data.get("description") or "")
        # CMC가 자동 생성한 보일러플레이트("... is a cryptocurrency and operates on ...")는
        # 프로젝트 설명으로 쓰지 않는다.
        if "is a cryptocurrency and operates on" in desc_en or len(desc_en) < 60:
            desc_en = ""
        return {
            "purposeShort": f"신규 {category} 프로젝트" if category else "",
            "purposeDetail": INFO_PENDING,
            "descriptionEn": desc_en[:MAX_DESC_EN],
            "category": category,
            "website": websites[0] if websites else "",
            "src": "cmc-auto",
            "pending": True,
            "checked": datetime.now(tz=KST).strftime("%Y-%m-%d"),
        }
    return None


def fetch_announcements(retries: int = 2) -> list[dict]:
    """바이낸스 공식 공지를 받아 온다(제목·날짜·유형·원문 코드).

    같은 글이 여러 카탈로그에 걸리면 하나로 합치고, 상장폐지 공지가 이긴다.
    일부 페이지가 실패해도 받은 것만 돌려주고, 전부 실패하면 예외를 던진다
    (호출한 쪽이 이전 스냅샷의 코인별 공지를 그대로 유지한다).
    """
    found: dict[str, dict] = {}
    errors: list[str] = []
    for cid, kind, pages in ANN_CATALOGS:
        for page in range(1, pages + 1):
            url = ANN_API.format(cid=cid, page=page)
            body = None
            for i in range(retries):
                try:
                    req = urllib.request.Request(url, headers={
                        "accept": "application/json",
                        "user-agent": HEADERS["user-agent"],
                    })
                    with urllib.request.urlopen(req, timeout=30) as r:
                        body = json.loads(r.read().decode("utf-8"))
                    break
                except Exception as exc:  # noqa: BLE001
                    errors.append(f"catalog {cid} p{page}: {exc}")
                    time.sleep(2 * (i + 1))
            if not body:
                print(f"  공지 목록 실패 catalog {cid} page {page}", file=sys.stderr)
                continue
            catalogs = (body.get("data") or {}).get("catalogs") or []
            if not catalogs:
                continue
            for a in catalogs[0].get("articles") or []:
                code = (a.get("code") or "").strip()
                title = (a.get("title") or "").strip()
                if not code or not title:
                    continue
                ts = int(a.get("releaseDate") or 0)
                kind2 = "delist" if DELIST_WORD.search(title) else kind
                prev = found.get(code)
                if prev and prev["type"] == "delist":
                    continue
                found[code] = {
                    "code": code,
                    "title": title,
                    "date": datetime.fromtimestamp(ts / 1000, KST).strftime("%Y-%m-%d"),
                    "type": kind2,
                    "url": ANN_DETAIL.format(code=code),
                    "_ts": ts,
                }
    if not found:
        raise RuntimeError("공지를 한 건도 받지 못했습니다: " + "; ".join(errors[:3]))
    return sorted(found.values(), key=lambda a: -a["_ts"])


CJK = "\u4e00-\u9fff"
# 괄호 안 티커: (CT) (RIVER) (SHARE) — 날짜 괄호 (2026-11-27)는 하이픈 때문에 걸리지 않는다
PAREN_SYM = re.compile(r"\(([A-Z0-9]{1,12})\)")
# 선물 계약 표기: CTUSDT → CT, HYPEUSDC → HYPE
PERP_SYM = re.compile(r"(?<![A-Z0-9])([A-Z0-9]{1,10})(?:USDT|USDC|FDUSD)(?![A-Z0-9])")
PERP_SUFFIX = re.compile(r"(?:USDT|USDC|FDUSD)$")
DELIST_WORD = re.compile(r"\b(?:Delist|Delisting|Delists|Remove|Removal|Removes|Removing)\b", re.I)
# 제거·상장폐지 문구 뒤의 대문자 토큰 목록: "Will Remove PTB, AA, OWL, DORA".
# 한 글자 토큰은 쉼표 목록에서도 잡지 않는다(일반 단어 첫 글자와 구분이 안 되므로).
TICKER_SEQ = re.compile(rf"[A-Z0-9{CJK}]{{2,12}}(?:\s*(?:,|&|and)\s*[A-Z0-9{CJK}]{{1,12}})+")
# 코인 풀네임으로 맞출 때 제외할 일반 단어(공지 제목에 흔히 나오는 말)
NAME_STOP = set("""
binance alpha spot futures margin contract contracts perpetual trading trade trader
notice removal delist delisting listing listed new update announcement article
reward rewards voucher vouchers competition campaign program activity activities
share shares earn simple convert deposit withdraw withdrawal wallet market markets
price prices global community season series exclusive limited special bonus task tasks
leaderboard prize pool user users hour hours daily weekly month monthly year years
based total support supports close closes closure launch launches addition remains remain
crypto token tokens will with from your this that have been more than on in
""".split())
NAME_OK = re.compile(r"[A-Za-z0-9][A-Za-z0-9 .\-'&]*")


def title_symbols(title: str) -> set[str]:
    """공지 제목이 '이 코인'이라고 명시한 티커만 뽑는다.

    (1) 괄호 안 심볼, (2) CTUSDT 같은 계약 표기, (3) 제거·상장폐지 문구 뒤의
    쉼표 목록만 인정한다. 짧은 심볼(P, H, 4, AI, UP, CT …)이 일반 영단어에
    우연히 걸리지 않도록 제목 전체 단어 매칭은 하지 않는다.
    """
    out: set[str] = set()
    for m in PAREN_SYM.finditer(title):
        out.add(m.group(1).upper())
    for m in PERP_SYM.finditer(title):
        out.add(m.group(1).upper())
    if DELIST_WORD.search(title):
        for m in TICKER_SEQ.finditer(title):
            for part in re.split(r"\s*(?:,|&|and)\s*", m.group(0)):
                part = part.strip()
                if not part or part.upper() != part:
                    continue
                out.add(part.upper())
                base = PERP_SUFFIX.sub("", part)
                if base and base != part and len(base) >= 2:
                    out.add(base)
    return out


def name_index(tokens: list[dict]) -> dict[str, set[str]]:
    """코인 풀네임 → 심볼. 5글자 이상·일반 단어 제외만 이름 매칭에 쓴다."""
    idx: dict[str, set[str]] = {}
    for t in tokens:
        name = (t.get("name") or "").strip()
        if (len(name) < 5 or name.lower() in NAME_STOP
                or not NAME_OK.fullmatch(name) or name.lower() == (t.get("symbol") or "").lower()):
            continue
        idx.setdefault(name, set()).add((t.get("symbol") or "").upper())
    return idx


def name_hits(title: str, idx: dict[str, set[str]]) -> set[str]:
    hit: set[str] = set()
    for name, syms in idx.items():
        if re.search(rf"(?<![A-Za-z0-9]){re.escape(name)}(?![A-Za-z0-9])", title):
            hit |= syms
    return hit


def match_announcements(tokens: list[dict], articles: list[dict], now: datetime) -> dict[str, list]:
    """공지를 코인별로 매칭한다. 유형별 기간(ANN_WINDOW_DAYS)이 지난 공지는 뺀다."""
    alive = {(t.get("symbol") or "").upper(): t for t in tokens}
    names = name_index(tokens)
    out: dict[str, list] = {}
    for a in articles:
        kind = a.get("type") or "event"
        try:
            when = datetime.strptime(a["date"], "%Y-%m-%d").replace(tzinfo=KST)
        except Exception:  # noqa: BLE001
            continue
        if (now - when) > timedelta(days=ANN_WINDOW_DAYS.get(kind, 60)):
            continue
        title = a.get("title") or ""
        hit = title_symbols(title) & set(alive)
        hit |= name_hits(title, names) & set(alive)
        if not hit:
            continue
        item = {k: a[k] for k in ("title", "date", "type", "code", "url")}
        for sym in hit:
            out.setdefault(sym, []).append(dict(item))
    for sym, items in out.items():
        # 최신순. 같은 날이면 제거 예고를 먼저 보여 준다.
        items.sort(key=lambda x: (x["date"], x["type"] == "delist"), reverse=True)
        del items[ANN_MAX:]
    return out


def load_prev_announcements() -> dict[str, list]:
    """이전 스냅샷에 실려 있던 코인별 공지 — 이번 수집이 실패하면 그대로 쓴다."""
    if not OUT.exists():
        return {}
    try:
        prev = json.loads(OUT.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}
    out: dict[str, list] = {}
    for tok in prev.get("tokens") or []:
        rows = tok.get("announcements") or []
        if rows:
            out[(tok.get("symbol") or "").upper()] = rows
    return out


def seed_cache_from_snapshot(cache: dict) -> int:
    """이전 스냅샷(docs/data/alpha.json)에 실려 있던 프로젝트 정보를 캐시로 되살린다.

    GitHub Actions 워크플로는 alpha.json·icons 만 커밋하므로, 자동 조회로 채운
    신규 코인 정보는 다음 실행에서 캐시에 없다. 캐시가 아니라 커밋되는
    alpha.json 을 원본으로 삼아 그 정보를 다시 캐시에 넣어, 매 실행마다 같은
    코인을 재조회하거나 설명을 잃지 않게 한다.
    """
    if not OUT.exists():
        return 0
    try:
        prev = json.loads(OUT.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return 0
    restored = 0
    for tok in prev.get("tokens") or []:
        if not (tok.get("purposeShort") or tok.get("purposeDetail")
                or tok.get("descriptionEn") or tok.get("website") or tok.get("cmcSlug")):
            continue
        key = info_key(tok.get("chain", ""), tok.get("contract", ""), tok.get("symbol", ""))
        if key in cache:
            # 프로젝트 정보는 이미 있는데 CMC slug 만 스냅샷에 있는 경우(자동 갱신) — slug 만 채운다
            if tok.get("cmcSlug") and not cache[key].get("cmcSlug"):
                cache[key]["cmcSlug"] = tok["cmcSlug"]
                cache[key]["cmcContract"] = (tok.get("contract") or "").lower()
                restored += 1
            continue
        cache[key] = {
            "symbol": tok.get("symbol", ""),
            "name": tok.get("name", ""),
            "chain": tok.get("chain", ""),
            "contract": tok.get("contract", ""),
            "purposeShort": tok.get("purposeShort", ""),
            "purposeDetail": tok.get("purposeDetail", ""),
            "descriptionEn": tok.get("descriptionEn", ""),
            "category": tok.get("category", ""),
            "website": tok.get("website", ""),
            "src": tok.get("infoSrc", "snapshot"),
            "checked": tok.get("checked", ""),
            "cmcSlug": tok.get("cmcSlug", ""),
            "cmcContract": (tok.get("contract") or "").lower() if tok.get("cmcSlug") else "",
        }
        restored += 1
    return restored


def attach_info(tokens: list[dict], cache: dict, lookup: bool) -> int:
    """캐시의 프로젝트 설명을 붙이고, 캐시에 없는 신규 코인만 조회해 캐시에 추가한다."""
    added = 0
    for tok in tokens:
        key = info_key(tok["chain"], tok["contract"], tok["symbol"])
        info = cache.get(key)
        if info is None:
            info = cache.get(f"sym:{tok['symbol'].upper()}")
        if info is None and lookup:
            info = fetch_new_info({
                "name": tok["name"], "symbol": tok["symbol"],
                "chainName": tok["chain"], "contractAddress": tok["contract"],
            })
            if info is not None:
                cache[key] = {"symbol": tok["symbol"], "name": tok["name"],
                              "chain": tok["chain"], "contract": tok["contract"], **info}
                added += 1
        if info:
            tok["purposeShort"] = info.get("purposeShort", "")
            tok["purposeDetail"] = info.get("purposeDetail", "")
            tok["descriptionEn"] = info.get("descriptionEn", "")
            tok["website"] = info.get("website", "")
            tok["category"] = info.get("category", "")
            tok["infoSrc"] = info.get("src", "")
            tok["checked"] = info.get("checked", "")
            # 손으로 확인한 정정(INFO_CORRECTIONS)이 있으면 캐시보다 우선한다
            if apply_info_correction(tok):
                tok["infoSrc"] = "manual"
                tok["checked"] = datetime.now(tz=KST).strftime("%Y-%m-%d")
        else:
            tok["purposeShort"] = ""
            tok["purposeDetail"] = ""
            tok["descriptionEn"] = ""
            tok["website"] = ""
            tok["category"] = ""
            tok["infoSrc"] = ""
            tok["checked"] = ""
            tok["website"] = ""
            tok["category"] = ""
    return added


# ======================= 상장 거래소(CEX) =======================
#
# 알파코인이 "지금 어느 거래소에 상장돼 있는지"를 CoinMarketCap 마켓 페어로 확인한다.
#   - 국내(김치) 거래소: 업비트 · 빗썸 · 코인원
#   - 글로벌: 바이낸스(현물/선물) · OKX · 바이비트 · 비트겟 · 코인베이스 · 게이트 · MEXC
# 바이낸스 알파는 이 사이트의 기본 플랫폼이라 '상장 거래소'에서 제외한다.
#
# 동명이인 오매칭 방지: 티커만 같은 다른 코인이 알파에 매우 많으므로(AI, DNA, H, LIGHT …)
# 심볼로 바로 붙이지 않고 **컨트랙트 주소가 일치하는 CMC 코인만** 채택한다.
# CMC 코인을 찾는 순서: 심볼 후보 → 상세의 platforms 에 컨트랙트가 있는지 확인.
# 찾은 slug 는 coin_info_cache.json 에 저장해 두고, 다음 갱신 때는 신규 상장 코인만 찾는다.
CMC_BASE = "https://api.coinmarketcap.com/data-api/v3"
CMC_MAP_URL = (CMC_BASE + "/map/all?listing_status=active,inactive,untracked"
               "&start={start}&limit=5000&sort=cmc_rank")
CMC_DETAIL_URL = CMC_BASE + "/cryptocurrency/detail?slug={slug}"
CMC_PAIRS_URL = (CMC_BASE + "/cryptocurrency/market-pairs/latest"
                  "?slug={slug}&start={start}&limit=200&category=all&centerType=cex"
                  "&sort=cmc_rank_advanced")

# (화면 키, CMC exchangeSlug, 한국어 이름) — 화면 표시 순서이기도 하다
CEX_DEFS = (
    ("upbit", ("upbit",), "업비트"),
    ("bithumb", ("bithumb",), "빗썸"),
    ("coinone", ("coinone",), "코인원"),
    ("binance", ("binance",), "바이낸스"),
    ("okx", ("okx",), "OKX"),
    ("bybit", ("bybit",), "바이비트"),
    ("bitget", ("bitget",), "비트겟"),
    ("coinbase", ("coinbase-exchange", "coinbase"), "코인베이스"),
    ("gate", ("gate",), "게이트"),
    ("mexc", ("mexc",), "MEXC"),
)
CEX_BY_SLUG = {slug: key for key, slugs, _ in CEX_DEFS for slug in slugs}
CEX_ORDER = {key: i for i, (key, _, _) in enumerate(CEX_DEFS)}
# CMC market-category → 화면 모드. 선물은 퍼페추얼만 인정한다(만기 있는 futures 제외).
CEX_MODE = {"spot": "spot", "perpetual": "perp"}
CEX_WORKERS = 8
# 심볼 후보를 확인할 때 상세를 조회할 최대 개수(티커 하나에 동명 코인이 수십 개인 경우 대비)
CEX_CAND_MAX = 10


def _cmc_json(url: str, timeout: int = 20, tries: int = 2) -> dict:
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={
                "accept": "application/json", "user-agent": HEADERS["user-agent"]})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except Exception as exc:  # noqa: BLE001
            last = exc
            time.sleep(1.2 * (i + 1))
    raise RuntimeError(f"CMC 요청 실패: {url.split('?')[0]} — {last}")


def norm_symbol(sym: str) -> str:
    """심볼 비교용 — '$PAAL' 같은 표기와 공백·기호를 걷어낸다."""
    return re.sub(r"[^A-Z0-9]", "", (sym or "").upper())


def norm_name(name: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s.\-]", " ", (name or "").lower())).strip()


def load_cmc_index() -> tuple[dict[str, list[dict]], dict[str, list[dict]]]:
    """CMC 코인 목록(심볼·이름 → 후보)을 한 번에 받아 둔다.

    map/all 은 5,000개씩만 주므로 끝까지 페이지를 넘긴다(전체 약 4만 개, 1~2초).
    여기에는 컨트랙트 주소가 없어서, 실제 채택은 상세 조회의 platforms 로 검증한다.
    """
    by_sym: dict[str, list[dict]] = {}
    by_name: dict[str, list[dict]] = {}
    start = 1
    while start <= 60001:
        body = _cmc_json(CMC_MAP_URL.format(start=start))
        rows = (body.get("data") or {}).get("cryptoCurrencyMap") or []
        if not rows:
            break
        for c in rows:
            slug = (c.get("slug") or "").strip()
            if not slug:
                continue
            row = {"slug": slug, "name": c.get("name") or "", "symbol": c.get("symbol") or ""}
            by_sym.setdefault(norm_symbol(row["symbol"]), []).append(row)
            nk = norm_name(row["name"])
            if nk:
                by_name.setdefault(nk, []).append(row)
        if len(rows) < 5000:
            break
        start += 5000
    return by_sym, by_name


def find_cmc_slug(tok: dict, by_sym, by_name) -> str | None:
    """컨트랙트 주소가 정확히 일치하는 CMC 코인의 slug 만 돌려준다.

    심볼 후보를 먼저 보고, 없으면 이름 후보를 본다. 각 후보는 상세(platforms)에서
    컨트랙트 주소가 같아야 채택하므로, 티커만 같은 다른 코인은 절대 붙지 않는다.
    """
    contract = (tok.get("contract") or "").strip().lower()
    if not contract:
        return None
    cands: list[dict] = []
    cands += by_sym.get(norm_symbol(tok.get("symbol") or ""), [])[:CEX_CAND_MAX]
    nk = norm_name(tok.get("name") or "")
    if nk:
        cands += by_name.get(nk, [])[:4]
    seen: set[str] = set()
    for c in cands[:CEX_CAND_MAX + 4]:
        slug = c["slug"]
        if slug in seen:
            continue
        seen.add(slug)
        try:
            data = (_cmc_json(CMC_DETAIL_URL.format(slug=urllib.parse.quote(slug))).get("data") or {})
        except Exception:  # noqa: BLE001
            continue
        plats = {(p.get("contractAddress") or "").strip().lower()
                 for p in data.get("platforms") or []}
        if contract in plats:
            return slug
    return None


def fetch_market_pairs(slug: str) -> list[dict]:
    """CMC 마켓 페어 — CEX 만(centerType=cex), 현물·퍼페추얼 포함."""
    out: list[dict] = []
    start = 1
    while start <= 801:
        body = _cmc_json(CMC_PAIRS_URL.format(slug=urllib.parse.quote(slug), start=start))
        data = body.get("data") or {}
        rows = data.get("marketPairs") or []
        out += rows
        total = int(num(data.get("numMarketPairs")))
        start += 200
        if len(out) >= total or not rows:
            break
    return out


def exchanges_from_pairs(pairs: list[dict]) -> dict[str, list[str]]:
    """마켓 페어 → {거래소 키: [spot, perp]} (화면 표시 순서대로)."""
    found: dict[str, set[str]] = {}
    for p in pairs:
        key = CEX_BY_SLUG.get((p.get("exchangeSlug") or "").lower())
        if not key:
            continue
        mode = CEX_MODE.get((p.get("category") or "").lower())
        if not mode:
            continue
        found.setdefault(key, set()).add(mode)
    out: dict[str, list[str]] = {}
    for key in sorted(found, key=lambda k: CEX_ORDER.get(k, 99)):
        modes = found[key]
        out[key] = [m for m in ("spot", "perp") if m in modes]
    return out


def load_prev_exchanges() -> dict[str, dict | None]:
    """직전 스냅샷의 코인별 상장 거래소 — 조회가 실패한 코인은 이 값을 그대로 유지한다."""
    if not OUT.exists():
        return {}
    try:
        prev = json.loads(OUT.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}
    out: dict[str, dict | None] = {}
    for tok in prev.get("tokens") or []:
        if "exchanges" in tok:
            out[token_key(tok.get("symbol") or "", tok.get("contract") or "")] = tok.get("exchanges")
    return out


def attach_exchanges(tokens: list[dict], cache: dict, prev_map: dict, lookup: bool = True) -> dict:
    """코인마다 상장 거래소(exchanges)와 CMC slug 를 붙인다.

    - 캐시에 slug 가 있고 컨트랙트가 그대로면 상세 조회를 건너뛴다(신규 상장 코인만 slug 탐색).
    - 마켓 페어 조회는 ThreadPoolExecutor(6~8 workers)로 병렬 — 300종목 20~30초.
    - 토큰화 주식(Ondo)은 CEX 상장 확인 대상에서 뺀다(exchanges=None → 화면에 표시 안 함).
    - 실패한 코인은 직전 스냅샷 값을 유지한다(데이터가 사라지지 않게).
    """
    stats = {"known": 0, "with_cex": 0, "none": 0, "unknown": 0, "failed": 0, "skipped": 0,
             "resolved": 0, "cached": 0}
    jobs: list[tuple[dict, dict, str | None]] = []
    for tok in tokens:
        if is_stock_coin(tok):
            tok["exchanges"] = None
            tok["cmcSlug"] = ""
            stats["skipped"] += 1
            continue
        key = info_key(tok["chain"], tok["contract"], tok["symbol"])
        entry = cache.get(key)
        if entry is None:
            entry = {"symbol": tok["symbol"], "name": tok["name"], "chain": tok["chain"],
                     "contract": tok["contract"]}
            cache[key] = entry
        contract = (tok.get("contract") or "").strip().lower()
        slug = entry.get("cmcSlug") or ""
        if slug and (entry.get("cmcContract") or "").lower() != contract:
            slug = ""  # 같은 키라도 컨트랙트가 바뀌었으면 다시 찾는다
        if slug:
            stats["cached"] += 1
        jobs.append((tok, entry, slug or None))

    if not jobs:
        return stats

    by_sym: dict[str, list[dict]] = {}
    by_name: dict[str, list[dict]] = {}
    if lookup and any(slug is None for _, _, slug in jobs):
        try:
            by_sym, by_name = load_cmc_index()
        except Exception as exc:  # noqa: BLE001
            print(f"  CMC 코인 목록 조회 실패 — slug 탐색을 건너뜁니다: {exc}", file=sys.stderr)

    def work(job):
        tok, entry, slug = job
        key = token_key(tok["symbol"], tok["contract"])
        prev = prev_map.get(key)
        if slug is None:
            if not lookup:
                return tok, entry, None, None
            try:
                slug = find_cmc_slug(tok, by_sym, by_name)
            except Exception:  # noqa: BLE001
                slug = None
        if not slug:
            return tok, entry, prev, "unknown"
        try:
            pairs = fetch_market_pairs(slug)
        except Exception as exc:  # noqa: BLE001
            print(f"  거래소 조회 실패 {tok['symbol']}: {exc}", file=sys.stderr)
            return tok, entry, prev, "failed"
        return tok, entry, exchanges_from_pairs(pairs), slug

    with ThreadPoolExecutor(max_workers=CEX_WORKERS) as ex:
        results = list(ex.map(work, jobs))

    for tok, entry, value, extra in results:
        key = info_key(tok["chain"], tok["contract"], tok["symbol"])
        if extra == "failed":
            tok["exchanges"] = value
            stats["failed"] += 1
            if value is not None:
                stats["known"] += 1
        elif extra == "unknown":
            tok["exchanges"] = value
            stats["unknown"] += 1
            if value is not None:
                stats["known"] += 1
            slug = entry.get("cmcSlug") or ""
            tok["cmcSlug"] = slug
        else:
            tok["exchanges"] = value
            tok["cmcSlug"] = extra or ""
            if extra:
                had = bool(entry.get("cmcSlug"))
                entry["cmcSlug"] = extra
                entry["cmcContract"] = (tok.get("contract") or "").strip().lower()
                entry["cmcChecked"] = datetime.now(tz=KST).strftime("%Y-%m-%d")
                if not had:
                    stats["resolved"] += 1
            stats["known"] += 1
            if value:
                stats["with_cex"] += 1
            else:
                stats["none"] += 1
    return stats


def build(raw: list[dict], now: datetime, fetch_icons: bool = True, info_lookup: bool = True,
          announcements: list[dict] | None = None, baseline: dict | None = None,
          market: dict | None = None, fetch_exchanges: bool = True,
          fetch_cg: bool = True, futures_enabled: bool = True) -> dict:
    highlights = {}
    if HIGHLIGHTS.exists():
        try:
            for row in json.loads(HIGHLIGHTS.read_text(encoding="utf-8")).get("tokens", []):
                highlights[str(row.get("symbol", "")).upper()] = row
        except Exception as exc:  # noqa: BLE001
            print(f"  highlights.json 읽기 실패(무시): {exc}", file=sys.stderr)

    # 다른 출처(CoinGecko) 유통량 — 점수 감점과 화면 표기에 함께 쓴다
    cg_map, cg_stats = attach_cg_supply(raw, lookup=fetch_cg)
    print(f"CoinGecko 유통량: 대조 {cg_stats['asked']}종목 · 확인 {cg_stats['matched']}종목"
          f" · 심볼 불일치 제외 {cg_stats['skipped']} · 캐시 재사용 {cg_stats['cached']}"
          f" (출처 {cg_stats['source']})")

    # 재상장(체인 마이그레이션) 보정 — 전체 목록의 이전 회차를 찾을 색인을 만든다
    prev_listings = listing_index(raw)
    relist_stats = {"count": 0, "binance": 0, "coingecko": 0, "both": 0, "rebrand": 0}
    zombie_stats = {"dead": 0, "strong": 0, "weak": 0}

    tokens = []
    for t in raw:
        if t.get("offline") or t.get("offsell") or t.get("fullyDelisted"):
            continue
        price = num(t.get("price"))
        total = num(t.get("totalSupply"))
        circ = num(t.get("circulatingSupply"))
        mcap = num(t.get("marketCap")) or price * circ
        fdv = num(t.get("fdv")) or price * total
        vol = num(t.get("volume24h"))
        ratio = (circ / total) if total > 0 else None
        mcap_ratio = (mcap / fdv) if fdv > 0 else None
        eq1b = equiv_price_1b(price, total)
        lt = t.get("listingTime")
        if lt:
            listed = datetime.fromtimestamp(lt / 1000, tz=timezone.utc)
            days = max(0, (now - listed).total_seconds() / 86400)
        else:
            listed = None
            days = None

        # 최초 상장일 기준 경과일 — 재상장(마이그레이션) 코인의 신규성 착시 보정
        cg = cg_map.get((cg_platform(t), str(t.get("contractAddress") or "").lower()))
        rb = rebrand_entry(t)
        first_at, first_src = first_listed(t, listed, prev_listings,
                                           parse_cg_date((cg or {}).get("cgFirst")), rb)
        first_days = (max(0, (now - first_at).total_seconds() / 86400)
                      if first_at else days)
        relist_days = None
        if days is not None and first_days is not None and first_days - days >= RELIST_MIN_DAYS:
            relist_days = first_days - days
            relist_stats["count"] += 1
            for key, tag in (("binance", "binance-prev"), ("coingecko", "coingecko"),
                             ("rebrand", "rebrand")):
                if tag in (first_src or ""):
                    relist_stats[key] += 1
            if "+" in (first_src or ""):
                relist_stats["both"] += 1
        eff_days = first_days if relist_days is not None else days

        s_new = score_new(eff_days)
        s_float_raw = score_float(ratio)
        cg_supply = (cg or {}).get("cgSupply")
        gap = float_gap(cg_supply, circ)
        gap_diff = float_gap_diff(cg_supply, circ)
        s_float, gap_cut = adjust_float_score(s_float_raw, gap)
        p_pts, b_pts, s_price = score_price(eq1b, mcap_ratio)
        # 🧟 1년 경과 + 저거래량 감점 — 기본점에서 빼고 0점 아래로는 내리지 않는다
        z_cut = zombie_cut(eff_days, vol)
        base = max(0.0, s_new + s_float + s_price - z_cut)
        if z_cut > 0:
            zombie_stats["dead" if z_cut >= 20 else "strong" if z_cut >= 12 else "weak"] += 1

        vr = (vol / mcap) if mcap > 0 else 0.0
        wh = whale_bonus(vr)
        ev = 0
        badges = []
        if t.get("onlineAirdrop"):
            ev += 4
            badges.append({"k": "airdrop", "t": "🎁 에어드랍", "w": 4})
        if t.get("onlineTge"):
            ev += 4
            badges.append({"k": "tge", "t": "🎉 TGE", "w": 4})
        if t.get("hotTag"):
            ev += 2
            badges.append({"k": "hot", "t": "🔥 핫태그", "w": 2})
        if wh:
            badges.append({"k": "whale", "t": "🐳 수급", "w": wh})

        hl = highlights.get(str(t.get("symbol", "")).upper())
        bk = 0
        if hl:
            bk = 5
            badges.append({"k": "backer", "t": "🏢 백커/이벤트", "w": 5})

        bonus = wh + ev + bk
        total_score = base + bonus

        chain = t.get("chainName") or "기타"
        tokens.append({
            "symbol": t.get("symbol") or "",
            "name": t.get("name") or "",
            "chain": chain,
            "chainGroup": chain if chain in ("BSC", "Ethereum", "Solana", "Base") else "기타",
            "contract": t.get("contractAddress") or "",
            "alphaId": t.get("alphaId") or "",
            "icon": (ensure_icon(t.get("symbol") or "", t.get("contractAddress") or "",
                                 t.get("iconUrl") or "") if fetch_icons else ""),
            "price": price,
            "eqPrice1B": round(eq1b, 10) if eq1b is not None else None,
            "change24h": num(t.get("percentChange24h")),
            "marketCap": mcap,
            "fdv": fdv,
            "volume24h": vol,
            "liquidity": num(t.get("liquidity")),
            "totalSupply": total,
            "supplyB": round(total / 1e9, 4) if total > 0 else None,
            "circulatingSupply": circ,
            # 다른 출처(CoinGecko) 유통량 — 괴리 계산·표기용
            "cgSupply": cg_supply,
            "cgRatio": (round(cg_supply / total, 6)
                        if cg_supply and total > 0 else None),
            "cgId": (cg or {}).get("cgId") or "",
            "gapRatio": round(gap, 4) if gap is not None else None,
            # 화면 표기용 차이(방향 무관) — CoinGecko가 작을 때는 참고용으로만 쓴다(2026-12-13)
            "gapDiff": round(gap_diff, 4) if gap_diff is not None else None,
            "holders": int(num(t.get("holders"))),
            "count24h": int(num(t.get("count24h"))),
            "listedAt": listed.isoformat().replace("+00:00", "Z") if listed else None,
            "days": round(days, 1) if days is not None else None,
            # 최초 상장일 기준 — 재상장 코인은 알파 listingTime 보다 훨씬 이르다(2026-12-12)
            "firstListedAt": (first_at.isoformat().replace("+00:00", "Z")
                              if first_at else None),
            "firstDays": round(first_days, 1) if first_days is not None else None,
            "relistDays": round(relist_days, 1) if relist_days is not None else None,
            "relistSrc": (first_src or "alpha") if relist_days is not None else None,
            # 리브랜딩(구형 코인 교체)으로 최초 상장일을 내린 경우 — 화면에 '구 apM Coin' 처럼 표기
            "rebrandFrom": (rb or {}).get("was") if (rb and relist_days is not None) else None,
            "rebrandNote": (rb or {}).get("note") if (rb and relist_days is not None) else None,
            "ratio": round(ratio, 6) if ratio is not None else None,
            "volMcap": round(vr, 4),
            "score": {
                "new": round(s_new, 1),
                "floatRaw": round(s_float_raw, 1),
                "float": round(s_float, 1),
                "gapCut": round(gap_cut, 1),
                "price": round(s_price, 1),
                "priceLow": round(min(18.0, p_pts), 1),
                "burden": round(min(12.0, b_pts), 1),
                "zombieCut": round(z_cut, 1),
                "base": round(base, 1),
                "bonus": bonus,
                "total": round(total_score, 1),
            },
            "badges": badges,
            "highlight": ({
                "backer": hl.get("backer", ""),
                "note": hl.get("note", ""),
                "link": hl.get("link", ""),
                "checked": hl.get("checked", ""),
            } if hl else None),
        })

    print(f"재상장 보정: {relist_stats['count']}종목이 최초 상장일 기준으로 내려감 "
          f"(알파 이전 회차 {relist_stats['binance']} · CoinGecko 기록 {relist_stats['coingecko']}"
          f" · 둘 다 {relist_stats['both']} · 리브랜딩 표 {relist_stats['rebrand']})")
    print(f"🧟 좀비 감점(1년+ 저거래량): "
          f"{zombie_stats['dead'] + zombie_stats['strong'] + zombie_stats['weak']}종목 "
          f"(-20점 {zombie_stats['dead']} · -12점 {zombie_stats['strong']}"
          f" · -6점 {zombie_stats['weak']})")

    info_cache = load_info_cache()
    seeded = seed_cache_from_snapshot(info_cache)
    if seeded:
        print(f"이전 스냅샷에서 프로젝트 정보 {seeded}건을 캐시로 복원했습니다.")
    added = attach_info(tokens, info_cache, info_lookup)

    # ---------- 상장 거래소(CEX) ----------
    # 직전 스냅샷은 어떤 경우에도 기준으로 쓴다 — 조회가 실패한 코인은 그 값을 유지한다.
    prev_ex = load_prev_exchanges()
    ex_stats = {"known": 0, "with_cex": 0, "none": 0, "unknown": 0,
                "failed": 0, "skipped": 0, "resolved": 0, "cached": 0}
    if fetch_exchanges:
        try:
            ex_stats = attach_exchanges(tokens, info_cache, prev_ex, info_lookup)
            print(f"상장 거래소: 확인 {ex_stats['known']}종목 "
                  f"(주요 CEX 상장 {ex_stats['with_cex']} · 미상장 {ex_stats['none']}) · "
                  f"slug 신규 {ex_stats['resolved']}/캐시 {ex_stats['cached']} · "
                  f"주식 코인 제외 {ex_stats['skipped']} · 실패 {ex_stats['failed']}")
        except Exception as exc:  # noqa: BLE001
            print(f"  상장 거래소 조회 실패(직전 스냅샷 유지): {exc}", file=sys.stderr)
    for tok in tokens:
        if "exchanges" not in tok:
            tok["exchanges"] = prev_ex.get(token_key(tok["symbol"], tok["contract"]))
            tok["cmcSlug"] = ""

    if added or seeded or ex_stats["resolved"]:
        INFO_CACHE.write_text(json.dumps(info_cache, ensure_ascii=False, indent=1), encoding="utf-8")
    if added:
        print(f"신규 코인 프로젝트 정보 {added}건을 캐시에 추가했습니다.")

    # 코인별 공지 — 수집에 실패했으면(announcements is None) 이전 스냅샷의 공지를 유지한다
    ann_map = None
    if announcements is not None:
        try:
            ann_map = match_announcements(tokens, announcements, now)
        except Exception as exc:  # noqa: BLE001
            print(f"  공지 매칭 실패(이전 스냅샷 유지): {exc}", file=sys.stderr)
    prev_ann = load_prev_announcements()
    for tok in tokens:
        sym = (tok.get("symbol") or "").upper()
        rows = ann_map.get(sym) if ann_map is not None else prev_ann.get(sym)
        tok["announcements"] = rows or []
    if ann_map is not None:
        print(f"코인별 공지 매칭 {len(ann_map)}종목 · 공지 {sum(len(v) for v in ann_map.values())}건"
              f" (받은 공지 {len(announcements)}건 중)")

    # ---------- 전일(직전 스냅샷) 대비 변화율 · 회전율 ----------
    # 기준은 '지금에서 24시간 전과 가장 가까운 스냅샷'(없으면 2시간 이상 지난 가장 최근것).
    base_map: dict[str, tuple] = {}
    if baseline:
        for sym, h, v in zip(baseline.get("sym") or [], baseline.get("hld") or [],
                             baseline.get("vl") or []):
            base_map[sym] = (h, v)
    changed_h = changed_v = 0
    for tok in tokens:
        key = token_key(tok["symbol"], tok["contract"])
        ph, pv = base_map.get(key, (None, None))
        tok["prevHolders"] = int(ph) if ph else None
        tok["prevVolume24h"] = float(pv) if pv else None
        if ph and tok["holders"]:
            tok["holderChangePct"] = round((tok["holders"] / float(ph) - 1) * 100, 2)
            changed_h += 1
        else:
            tok["holderChangePct"] = None
        if pv and pv > 0:
            tok["volChangePct"] = round((tok["volume24h"] / float(pv) - 1) * 100, 2)
            changed_v += 1
        else:
            tok["volChangePct"] = None
        liq = num(tok["liquidity"])
        tok["turnoverRatio"] = round(tok["volume24h"] / liq, 4) if liq > 0 else None
    if baseline:
        print(f"전일 대비 변화율: 홀더 {changed_h}종목 · 거래량 {changed_v}종목"
              f" (기준 {baseline.get('t')})")

    # ---------- ⚡ 선물 숏 스퀴즈 징후 (Gate·Bitget·OKX 펀딩비·미결제약정) ----------
    # 선물 공개 API 가 막히거나 느려도 사이트 데이터는 그대로 나가야 하므로 통째로 try 안에서 돈다.
    fut_stats = {"venues": {}, "matched": {}, "futures_tokens": 0, "squeeze": 0, "caught": []}
    if futures_enabled:
        try:
            import futures_data
            fut_stats = futures_data.attach(tokens, now)
            venue_txt = " · ".join(f"{k} {v}종목" for k, v in fut_stats["venues"].items())
            mat = fut_stats.get("matched") or {}
            print(f"선물 펀딩·OI: {venue_txt} → 알파코인 매칭 {fut_stats['futures_tokens']}종목"
                  f" (Gate {mat.get('gate', 0)} · Bitget {mat.get('bitget', 0)} ·"
                  f" OKX {mat.get('okx', 0)})"
                  f" · ⚡ 스퀴즈 {fut_stats['squeeze']}")
            for c in fut_stats.get("caught") or []:
                print(f"  ⚡ {c['symbol']:<9} {c['src']:<6} 펀딩 {c['funding8h']:+.4f}% · "
                      f"OI 24h {c['oiChg24h']:+.2f}% · OI ${c['oiUsd']/1e6:.1f}M")
            for sym, info in sorted((fut_stats.get("dups") or {}).items()):
                picked = " · ".join(f"{k.split('|')[0]}({n})"
                                   for k, n in info["picked"].items()) or "매칭 없음"
                skip = f" · 가르지 못해 건넌 계약 {len(info['skipped'])}개" if info["skipped"] else ""
                print(f"  동명 티커 {sym}: {picked}{skip}")
        except Exception as exc:  # noqa: BLE001
            print(f"  선물 펀딩·OI 수집 실패(화면은 스퀴즈 없이 정상): {exc}", file=sys.stderr)

    tokens.sort(key=lambda x: -x["score"]["total"])
    for i, t in enumerate(tokens, 1):
        t["rank"] = i

    def eq_ok(t, cap: float) -> bool:
        e = t["eqPrice1B"]
        return e is not None and e <= cap

    core = sum(1 for t in tokens if (t["ratio"] or 1) <= 0.25 and eq_ok(t, 0.20))
    loose = sum(1 for t in tokens if (t["ratio"] or 1) <= 0.30 and eq_ok(t, 0.25))
    core_both = sum(1 for t in tokens
                    if (t["ratio"] or 1) <= 0.25 and eq_ok(t, 0.20) and t["price"] <= 0.20)
    core_real = sum(1 for t in tokens
                    if (t["ratio"] or 1) <= 0.25 and t["price"] <= 0.20)
    ratios = [t["ratio"] for t in tokens if t["ratio"] is not None]
    gaps = [t["gapRatio"] for t in tokens if t.get("gapRatio") is not None]
    # 바이낸스(CMC)가 CoinGecko보다 크게 집계해 감점하지 않은 종목(보수적)
    gap_conservative = sum(1 for t in tokens
                           if t.get("gapRatio") == 0
                           and num(t.get("circulatingSupply")) > num(t.get("cgSupply")))

    return {
        "meta": {
            "as_of": now.astimezone(KST).isoformat(timespec="seconds"),
            "as_of_kst": now.astimezone(KST).strftime("%Y-%m-%d %H:%M KST"),
            "count": len(tokens),
            "core": core,
            "core_both": core_both,
            "core_real": core_real,
            "loose": loose,
            "bsc": sum(1 for t in tokens if t["chainGroup"] == "BSC"),
            "avg_ratio": round(sum(ratios) / len(ratios), 4) if ratios else None,
            "source": API_URL,
            "highlights_count": sum(1 for t in tokens if t["highlight"]),
            "purpose_count": sum(1 for t in tokens if t["purposeShort"]),
            "purpose_detail_count": sum(
                1 for t in tokens
                if t["purposeDetail"] and t["purposeDetail"] != PLACEHOLDER_DETAIL),
            "website_count": sum(1 for t in tokens if t["website"]),
            "notice_count": sum(1 for t in tokens if t["announcements"]),
            "cg_matched": len(gaps),
            "gap_count": sum(1 for g in gaps if g > GAP_TOLERANCE),
            "gap_badge": sum(1 for g in gaps if g >= GAP_BADGE_RATIO),
            "gap_conservative": gap_conservative,
            "relist_count": relist_stats["count"],
            "relist_rebrand": relist_stats["rebrand"],
            "relist_binance": relist_stats["binance"],
            "relist_coingecko": relist_stats["coingecko"],
            "relist_both": relist_stats["both"],
            # 선물 펀딩·OI (⚡ 스퀴즈) — 화면 필터 옆 개수·모달 표기용
            "futures_count": fut_stats.get("futures_tokens", 0),
            "futures_matched": fut_stats.get("matched", {}),
            "futures_venues": fut_stats.get("venues", {}),
            "squeeze_count": fut_stats.get("squeeze", 0),
            "squeeze_coins": [c["symbol"] for c in (fut_stats.get("caught") or [])],
            "exchanges_with": sum(1 for t in tokens if t.get("exchanges")),
            "exchanges_known": sum(1 for t in tokens if t.get("exchanges") is not None),
            "cex_as_of": now.astimezone(KST).isoformat(timespec="seconds"),
            "marketContext": market,
            "prev_as_of": baseline.get("t") if baseline else None,
            "prev_age_h": (round((now.timestamp() - baseline["ts"]) / 3600, 1)
                           if baseline and baseline.get("ts") else None),
        },
        "tokens": tokens,
    }


# ======================= 성과 검증(신호·점수 백테스트) =======================
#
# 화면의 진입 신호·핵심 기준·이벤트가 '그때' 떴다는 사실을 가격과 함께 기록해 두고,
# 그 뒤 +1·3·7·14·30일과 최신 시점의 수익률·승률을 계산한다.
#
# 저장 구조(파일이 몇 년 쌓여도 브라우저가 가볍게 동작하도록 분리):
#   docs/data/performance.json        집계만 (표·차트가 바로 쓰는 요약, 수십 KB)
#   docs/data/history/index.json      회차 목록(시각·종목수·신호별 개수) — 시기 선택용
#   docs/data/history/YYYY-MM.json    그 달의 원본 기록(설명문 제외, 숫자·플래그만)
#
# 원본 기록은 코인마다 다음만 담는다(화면에 쓰는 설명·아이콘·공지 제목 등은 뺀다):
#   px 가격 · sg 신호 · sc 점수[총점, 신규, 유통, 가격, 가점] · fl 플래그(핵심/언저리/주식/이벤트)
#   rt 유통비율(%) · eq 1B 환산가 · lq 유동성 · ch 24h 변동(%) · vm 거래량/시총
#   hc 홀더 증감률(%) · vc 24h 거래량 증감률(%) · tr 회전율(거래량÷유동성) — v2 지표부터 추가(2026-12-07)
#   sq ⚡ 스퀴즈 포착 여부(1/0) — 2026-12-12 추가. 그 전 회차에는 필드가 없어 0으로 본다.
# 앞으로 점수 가중치를 바꿔도 이 기록이 있으면 "어떤 점수대가 실제로 더 맞았는지"를 다시 계산할 수 있다.

HISTORY_DIR = ROOT / "docs" / "data" / "history"
HISTORY_INDEX = HISTORY_DIR / "index.json"
HISTORY_VERSION = 3
HISTORY_KEEP_DAYS = 1        # 최근 하루는 6시간 스냅샷을 모두 보관(오늘 안의 변화)
HISTORY_DAILY_DAYS = 180     # 그 뒤 180일은 하루 1회(그날 마지막), 이후는 주 1회
HISTORY_MAX = 2000           # 회차 상한(넘으면 오래된 것부터 정리)
HORIZONS = (("1d", 1), ("3d", 3), ("7d", 7), ("14d", 14), ("30d", 30))

# 신호 코드(한 글자) — 파일 크기를 줄이면서도 읽을 수 있게
SIG_CODE = {"buy": "b", "watch": "w", "chase": "c", "careful": "x"}
SIG_FROM_CODE = {v: k for k, v in SIG_CODE.items()}
SIG_LABEL = {"buy": "🟢 매수검토", "watch": "🟡 관망", "chase": "🔥 추격금지", "careful": "⛔ 주의"}

# 플래그 비트 — 한 정수에 조건·이벤트를 모두 담는다
F_CORE, F_LOOSE, F_STOCK = 1, 2, 4
F_NOTICE, F_DELIST, F_WHALE, F_TGE = 8, 16, 32, 64
F_AIRDROP, F_HOT, F_BACKER = 128, 256, 512

# 성과 표에 보여 줄 그룹(순서 고정)
#   v2(2026-12-07 사용자 요청): 홀더 증가·거래량 급증·고회전·통합 추천 기준의 승률/수익률 행.
#   기존 백필 기록에는 hc/vc/tr 이 없어 null 이므로, 기록이 있는 회차부터 모수에 들어간다.
GROUP_DEFS = (
    ("all", "base", "전체 (기준선)"),
    ("buy", "signal", SIG_LABEL["buy"]),
    ("watch", "signal", SIG_LABEL["watch"]),
    ("chase", "signal", SIG_LABEL["chase"]),
    ("careful", "signal", SIG_LABEL["careful"]),
    ("core", "criteria", "핵심 기준 통과"),
    ("loose", "criteria", "그 언저리"),
    ("holderup", "v2", "👥 홀더 증가 (+1%↑)"),
    ("volsurge", "v2", "📊 거래량 급증 (+50%↑)"),
    ("highturn", "v2", "🔄 고회전 (1x↑)"),
    ("combo", "v2", "✨ 통합 추천 기준"),
    ("squeeze", "squeeze", "⚡ 스퀴즈 포착"),
    ("notice", "event", "📢 공지"),
    ("delist", "event", "⚠️ 제거예고"),
    ("whale", "event", "🐳 거래량 급증"),
    ("tge", "event", "🎉 TGE"),
    ("airdrop", "event", "🎁 에어드랍"),
    ("hot", "event", "🔥 핫"),
    ("backer", "event", "🏢 백커"),
)
# ✨ 통합 추천 기준 — 화면의 '통합 추천' 프리셋과 같은 조건(일반 코인 · 추격 제외 등)
COMBO_MIN_LIQ = 100_000
COMBO_MIN_VOL = 50_000
COMBO_MIN_TURN = 0.2
COMBO_MAX_CHG = 25
# 2026-12-06 사용자 지시: 성과 측정은 토큰화 주식(Ondo)을 빼고 일반 코인만 한다.
# (스크리너 목록의 주식 코인 탭은 그대로 두고, 기록·집계에서만 제외)
CLASS_DEFS = (("coin", "일반 코인"),)

STOCK_RE = re.compile(r"\(\s*Ondo\b[^)]*\)", re.I)


def is_stock_coin(tok: dict) -> bool:
    """Ondo가 발행한 토큰화 주식·ETF — 이름에 '(Ondo)'가 붙는다(docs/app.js 와 같은 규칙)."""
    return bool(STOCK_RE.search(str(tok.get("name") or "")))


def signal_key(tok: dict) -> str:
    """진입 신호 — docs/app.js 의 getTradePlan 과 같은 순서·같은 조건.

    주의 > 추격금지 > 매수검토 > 관망. 토큰화 주식은 유동성이 $0으로 내려오므로
    유동성 조건을 건너뛴다(2026-12-04 사용자 요청). 조용한 매집/조정의 유통비율은
    바이낸스(CMC) ratio 와 CoinGecko cgRatio 중 큰 값으로 본다(2026-12-11 사용자 지시).
    """
    liq = num(tok.get("liquidity"))
    chg = num(tok.get("change24h"))
    mcap = num(tok.get("marketCap"))
    ratio = tok.get("ratio")
    cg_ratio = tok.get("cgRatio")
    ratio_pct = None if ratio is None else num(ratio) * 100
    cg_ratio_pct = None if cg_ratio is None else num(cg_ratio) * 100
    # 2026-12-11 사용자 지시("유통비율은 전체를 다 봐야할것같아") — 신호 판정은 CMC·CoinGecko 중 큰 값
    eff_ratio_pct = max([v for v in (ratio_pct, cg_ratio_pct) if v is not None], default=None)
    eq = tok.get("eqPrice1B")
    vm = num(tok.get("volMcap"))
    if not vm and mcap > 0:
        vm = num(tok.get("volume24h")) / mcap
    delist = any((a or {}).get("type") == "delist" for a in tok.get("announcements") or [])
    stock = is_stock_coin(tok)

    if delist or (not stock and liq < 100000):
        return "careful"
    if chg >= 25:
        return "chase"
    if stock or liq >= 300000:
        hit = False
        if vm >= 0.3 and -5 <= chg < 20:
            hit = True
        if (-15 <= chg < 10 and eff_ratio_pct is not None and eff_ratio_pct <= 30
                and eq is not None and eq <= 0.2):
            hit = True
        if chg <= -15 and (stock or liq >= 500000):
            hit = True
        return "buy" if hit else "watch"
    return "watch"


def flags_for(tok: dict) -> int:
    f = 0
    ratio = tok.get("ratio")
    eq = tok.get("eqPrice1B")
    if ratio is not None and eq is not None:
        if ratio <= 0.25 and eq <= 0.20:
            f |= F_CORE
        if ratio <= 0.30 and eq <= 0.25:
            f |= F_LOOSE
    if is_stock_coin(tok):
        f |= F_STOCK
    if tok.get("announcements"):
        f |= F_NOTICE
        if any((a or {}).get("type") == "delist" for a in tok["announcements"]):
            f |= F_DELIST
    for b in tok.get("badges") or []:
        k = (b or {}).get("k")
        f |= {"whale": F_WHALE, "tge": F_TGE, "airdrop": F_AIRDROP,
              "hot": F_HOT, "backer": F_BACKER}.get(k, 0)
    return f


def parse_as_of(text) -> int | None:
    """meta.as_of(KST ISO) → epoch 초. 파싱이 안 되면 None."""
    if not text:
        return None
    try:
        d = datetime.fromisoformat(str(text))
        if d.tzinfo is None:
            d = d.replace(tzinfo=KST)
        return int(d.timestamp())
    except Exception:  # noqa: BLE001
        return None


def token_key(sym: str, contract: str) -> str:
    """이력에서 코인을 구분하는 키 — 심볼이 같은 코인이 둘 이상 있어서(BOB 등)
    컨트랙트 주소 끝 6자리를 붙인다. 주소가 없으면 심볼만 쓴다.
    (docs/app.js 의 tokenKey 와 같은 규칙)
    """
    sym = str(sym or "").upper()
    tail = re.sub(r"[^a-z0-9]", "", str(contract or "").lower())[-6:]
    return f"{sym}·{tail}" if tail else sym


def r_sig(x, digits=8):
    """파일에 넣을 숫자 — 유효숫자로 줄여 크기를 아낀다(가격 자릿수가 제각각이라)."""
    try:
        return float(f"{float(x):.{digits}g}")
    except (TypeError, ValueError):
        return None


def snapshot_from_data(data: dict, src: str = "ci") -> dict | None:
    """alpha.json 한 벌에서 성과 기록용 스냅샷을 만든다(설명문·아이콘·공지 제목 제외)."""
    meta = data.get("meta") or {}
    ts = parse_as_of(meta.get("as_of"))
    if ts is None:
        return None
    (syms, px, sg, sc, fl, rt, eqs, lq, chs) = ([], [], [], [], [], [], [], [], [])
    (mcs, fds, vls, hlds, dss, ans, hbs) = ([], [], [], [], [], [], [])
    (hcs, vcs, trs, sqs) = ([], [], [], [])
    seen: set[str] = set()
    for t in data.get("tokens") or []:
        sym = str(t.get("symbol") or "").upper()
        price = num(t.get("price"))
        if not sym or price <= 0:
            continue
        key = token_key(sym, t.get("contract") or t.get("contractAddress") or "")
        if key in seen:          # 같은 키(심볼+주소)가 두 번 나오면 첫 것만
            continue
        seen.add(key)
        ratio = t.get("ratio")
        if ratio is None:
            total = num(t.get("totalSupply"))
            circ = num(t.get("circulatingSupply"))
            ratio = (circ / total) if total > 0 else None
        eq = t.get("eqPrice1B")
        if eq is None:
            total = num(t.get("totalSupply"))
            eq = (price * total / 1e9) if total > 0 else None
        tok = {
            "name": t.get("name"), "liquidity": t.get("liquidity"),
            "change24h": t.get("change24h"), "marketCap": t.get("marketCap"),
            "volume24h": t.get("volume24h"), "volMcap": t.get("volMcap"),
            "ratio": ratio, "eqPrice1B": eq,
            "announcements": t.get("announcements") or [], "badges": t.get("badges") or [],
        }
        score = t.get("score") or {}
        syms.append(key)
        px.append(r_sig(price, 10))
        sg.append(SIG_CODE.get(signal_key(tok), "w"))
        sc.append([round(num(score.get("total"))), round(num(score.get("new"))),
                   round(num(score.get("float"))), round(num(score.get("price"))),
                   round(num(score.get("bonus")))])
        fl.append(flags_for(tok))
        rt.append(r_sig(num(ratio) * 100, 4) if ratio is not None else None)
        eqs.append(r_sig(eq, 8) if eq is not None else None)
        lq.append(round(num(t.get("liquidity"))))
        chs.append(r_sig(num(t.get("change24h")), 4))
        # 화면에서 보던 핵심 지표를 빠짐없이 — 긴 설명문만 뺀다
        mcs.append(round(num(t.get("marketCap"))))
        fds.append(round(num(t.get("fdv"))))
        vls.append(round(num(t.get("volume24h"))))
        hlds.append(int(num(t.get("holders"))))
        dss.append(r_sig(t.get("days"), 4) if t.get("days") is not None else None)
        ans.append(len(t.get("announcements") or []))
        hbs.append(1 if t.get("highlight") else 0)
        # v2 지표(2026-12-07 추가) — 없는 회차는 null 로 둔다(모수에서 제외)
        hc = t.get("holderChangePct")
        vc = t.get("volChangePct")
        tr = t.get("turnoverRatio")
        if tr is None:
            liq_v = num(t.get("liquidity"))
            tr = (num(t.get("volume24h")) / liq_v) if liq_v > 0 else None
        hcs.append(r_sig(hc, 5) if hc is not None else None)
        vcs.append(r_sig(vc, 5) if vc is not None else None)
        trs.append(r_sig(tr, 5) if tr is not None else None)
        # ⚡ 스퀴즈(2026-12-12 추가) — 선물 펀딩비·OI 판정에서 포착된 코인만 1.
        # 수집을 시작하기 전 회차는 sq 필드가 없고, 없는 값은 0 과 같게 본다.
        sq = t.get("squeeze")
        sqs.append(1 if isinstance(sq, dict) and sq.get("hit") else 0)
    if not syms:
        return None
    mk = meta.get("marketContext") or None
    return {
        "t": datetime.fromtimestamp(ts, KST).isoformat(timespec="seconds"),
        "ts": ts, "src": src, "n": len(syms),
        "mk": mk,
        "sym": syms, "px": px, "sg": sg, "sc": sc, "fl": fl,
        "rt": rt, "eq": eqs, "lq": lq, "ch": chs,
        "mc": mcs, "fd": fds, "vl": vls, "hld": hlds, "ds": dss,
        "an": ans, "hb": hbs,
        "hc": hcs, "vc": vcs, "tr": trs, "sq": sqs,
    }


def baseline_snapshot(now_ts: int) -> tuple[dict | None, float | None]:
    """전일 대비 변화율의 기준이 될 스냅샷 — 지금에서 24시간 전과 가장 가까운 것.

    같은 실행분이나 방금 쌓인 스냅샷을 쓰지 않도록 2시간 이상 지난 것만 후보로 본다.
    후보가 없으면 (None, None). 두 번째 값은 기준 시점이 몇 시간 전인지(시간).
    """
    months = load_all_snapshots()
    snaps = [s for m in sorted(months) for s in months[m] if s.get("ts")]
    older = [s for s in snaps if (now_ts - s["ts"]) >= 2 * 3600]
    if not older:
        return None, None
    target = now_ts - 86400
    best = min(older, key=lambda s: abs(s["ts"] - target))
    return best, (now_ts - best["ts"]) / 3600


def month_key(ts: int) -> str:
    return datetime.fromtimestamp(ts, KST).strftime("%Y-%m")


def load_json(path: Path, default):
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        print(f"  {path.name} 읽기 실패(무시): {exc}", file=sys.stderr)
        return default


def load_all_snapshots() -> dict[str, list[dict]]:
    """월 파일(history/YYYY-MM.json)을 모두 읽어 {월: [스냅샷]} 로 돌려준다."""
    months: dict[str, list[dict]] = {}
    if not HISTORY_DIR.exists():
        return months
    for path in sorted(HISTORY_DIR.glob("*.json")):
        if path.name == "index.json":
            continue
        obj = load_json(path, {})
        snaps = obj.get("snaps") if isinstance(obj, dict) else None
        if isinstance(snaps, list):
            months[path.stem] = snaps
    return months


def prune_snapshots(snaps: list[dict], now_ts: int) -> list[dict]:
    """용량 관리 — 최근 하루는 6시간 스냅샷을 모두, 180일까지 하루 1회, 그 뒤는 주 1회만 남긴다.

    '그날 마지막' 스냅샷을 남겨 하루를 대표하게 한다(가격은 그날 종가에 가깝다).
    """
    snaps = sorted(snaps, key=lambda s: s.get("ts") or 0)
    out: list[dict] = []
    seen: set[str] = set()
    for s in snaps:
        ts = s.get("ts") or 0
        age_days = (now_ts - ts) / 86400
        if age_days <= HISTORY_KEEP_DAYS:
            key = f"{ts // 60}"          # 1분 단위 중복 제거
        elif age_days <= HISTORY_DAILY_DAYS:
            key = f"d{datetime.fromtimestamp(ts, KST).strftime('%Y-%m-%d')}"
        else:
            iso = datetime.fromtimestamp(ts, KST).isocalendar()
            key = f"w{iso[0]}-{iso[1]}"
        if key in seen:
            out[-1] = s                 # 같은 구간이면 더 나중 것(그날 마지막)으로 교체
            continue
        seen.add(key)
        out.append(s)
    if len(out) > HISTORY_MAX:
        out = out[-HISTORY_MAX:]
    return out


def timeline_row(snap: dict) -> dict:
    sg = snap.get("sg") or []
    fl = snap.get("fl") or []
    return {
        "m": month_key(snap.get("ts") or 0),
        "t": snap.get("t"), "ts": snap.get("ts"), "n": snap.get("n") or len(sg),
        "b": sg.count("b"), "w": sg.count("w"),
        "c": sg.count("c"), "x": sg.count("x"),
        "core": sum(1 for f in fl if f & F_CORE),
        "ev": sum(1 for f in fl if f & (F_NOTICE | F_WHALE | F_TGE | F_AIRDROP | F_HOT | F_BACKER)),
        "stock": sum(1 for f in fl if f & F_STOCK),
    }


def save_history(months: dict[str, list[dict]], now_ts: int) -> None:
    """바뀐 월 파일만 다시 쓰고, index.json(회차 목록)을 갱신한다."""
    HISTORY_DIR.mkdir(parents=True, exist_ok=True)
    all_snaps: list[dict] = []
    for m in sorted(months):
        snaps = prune_snapshots(months[m], now_ts)
        months[m] = snaps
        if not snaps:
            continue
        path = HISTORY_DIR / f"{m}.json"
        payload = json.dumps({"v": HISTORY_VERSION, "m": m, "snaps": snaps},
                             ensure_ascii=False, separators=(",", ":"))
        if not path.exists() or path.read_text(encoding="utf-8") != payload:
            path.write_text(payload, encoding="utf-8")
            try:
                shown = path.relative_to(ROOT)
            except ValueError:
                shown = path.name
            print(f"  이력 저장: {shown} ({path.stat().st_size / 1024:.1f} KB)")
        all_snaps.extend(snaps)
    all_snaps.sort(key=lambda s: s.get("ts") or 0)
    rows = [timeline_row(s) for s in all_snaps]
    idx = {
        "v": HISTORY_VERSION,
        "updated": datetime.fromtimestamp(now_ts, KST).isoformat(timespec="seconds"),
        "months": [{"m": m, "n": len(months[m]),
                    "first": months[m][0]["t"], "last": months[m][-1]["t"]}
                   for m in sorted(months) if months[m]],
        "snaps": rows,
    }
    payload = json.dumps(idx, ensure_ascii=False, separators=(",", ":"))
    if not HISTORY_INDEX.exists() or HISTORY_INDEX.read_text(encoding="utf-8") != payload:
        HISTORY_INDEX.write_text(payload, encoding="utf-8")


def add_snapshot(snap: dict, now_ts: int) -> bool:
    """현재 스냅샷을 이력에 누적한다. 같은 시각(3분 이내)이면 건너뛴다."""
    months = load_all_snapshots()
    m = month_key(snap["ts"])
    bucket = months.setdefault(m, [])
    for prev in bucket:
        if abs((prev.get("ts") or 0) - snap["ts"]) < 180:
            return False
    bucket.append(snap)
    save_history(months, now_ts)
    return True


def rebuild_from_git() -> int:
    """저장소 전체 이력에서 docs/data/alpha.json 커밋을 모두 꺼내 초기 이력을 만든다.

    GitHub Actions 체크아웃은 보통 depth 1이라 실행 중에는 쓸 수 없고,
    로컬에서 `--rebuild-history` 로 한 번 돌려 history/ 폴더를 커밋해 두면 된다.
    """
    try:
        log = subprocess.run(
            ["git", "log", "--reverse", "--format=%H"], cwd=str(ROOT),
            capture_output=True, text=True, check=True).stdout.split()
    except Exception as exc:  # noqa: BLE001
        print(f"git 이력도 읽지 못했습니다: {exc}", file=sys.stderr)
        return 0
    months = load_all_snapshots()
    existing = {(s.get("ts") or 0) for snaps in months.values() for s in snaps}
    added = 0
    for sha in log:
        r = subprocess.run(["git", "show", f"{sha}:docs/data/alpha.json"], cwd=str(ROOT),
                           capture_output=True, text=True)
        if r.returncode != 0 or not r.stdout.strip():
            continue
        try:
            data = json.loads(r.stdout)
        except Exception:  # noqa: BLE001
            continue
        snap = snapshot_from_data(data, src=f"git:{sha[:7]}")
        if not snap or snap["ts"] in existing:
            continue
        months.setdefault(month_key(snap["ts"]), []).append(snap)
        existing.add(snap["ts"])
        added += 1
    now_ts = int(time.time())
    save_history(months, now_ts)
    return added


def _pct(v):
    return None if v is None else round(v, 5)


# ---------- 벤치마크(비트코인) — 성과 검증 '시장 대비' 비교 ----------
# 성과 검증 탭은 "신호가 시장보다 나았는가"를 보여 줘야 한다. 기준선은 비트코인 하나만 쓰고,
# CoinGecko 공개 API의 **시간별** 시세(최근 90일 구간)를 회차 시각에 붙여 코인과 같은 방식으로
# +1·3·7·14·30일·최신 수익률을 낸다. 받은 시세는 scripts/btc_history.json 에 쌓아 두고
# 다음 실행에는 비어 있는 뒷부분만 받는다(한 번에 1회 호출). 시세를 못 받으면 저장본으로 계산하고,
# 저장본도 없으면 비교 칸만 비운다 — 나머지 갱신은 그대로 진행한다.
BTC_SERIES = ROOT / "scripts" / "btc_history.json"
BTC_RANGE_URL = ("https://api.coingecko.com/api/v3/coins/bitcoin/market_chart/range"
                 "?vs_currency=usd&from={frm}&to={to}")
BTC_KEEP_DAYS = 400          # 이보다 오래된 시세는 버린다(이력은 최대 2000회차 = 1년 남짓)
BTC_LABEL = "₿ BTC (CoinGecko)"


def load_btc_series(snaps: list[dict]) -> dict[int, float]:
    """시간별 BTC 시세 {유닉스초: 달러} — 저장본을 읽고 비어 있는 구간만 받아 채운다."""
    stored = load_json(BTC_SERIES, {})
    series: dict[int, float] = {}
    if isinstance(stored, dict):
        for k, v in (stored.get("px") or {}).items():
            try:
                ts, price = int(k), float(v)
            except (TypeError, ValueError):
                continue
            if price > 0:
                series[ts] = price
    now = int(time.time())
    ts_list = [s.get("ts") or 0 for s in snaps if s.get("ts")]
    need_from = (min(ts_list) if ts_list else now) - 3600
    covered = bool(series) and min(series) <= need_from + 3600 and max(series) >= now - 3 * 3600
    if not covered:
        start = need_from if (not series or min(series) > need_from + 86400) else max(series) - 2 * 3600
        data = cg_get_json(BTC_RANGE_URL.format(frm=int(start), to=now), timeout=60)
        prices = (data or {}).get("prices") or []
        for row in prices:
            try:
                ts, price = int(row[0] // 1000), float(row[1])
            except (TypeError, ValueError, IndexError):
                continue
            if price > 0:
                series[ts] = price
        if prices:
            print(f"  BTC 시세 {len(prices)}개 수집(CoinGecko)")
    # 오래된 시세는 버리고, 바뀌었을 때만 저장한다
    floor = max(need_from - 30 * 86400, now - BTC_KEEP_DAYS * 86400)
    series = {t: p for t, p in series.items() if t >= floor}
    if not series:
        return {}
    ts_sorted = sorted(series)
    step = (ts_sorted[1] - ts_sorted[0]) if len(ts_sorted) > 1 else 3600
    payload = {
        "v": 1, "src": "coingecko", "updated": datetime.now(tz=KST).isoformat(timespec="seconds"),
        "step_h": round(step / 3600, 0),
        "px": {str(t): round(series[t], 2) for t in ts_sorted},
    }
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    try:
        if not BTC_SERIES.exists() or BTC_SERIES.read_text(encoding="utf-8") != body:
            BTC_SERIES.write_text(body, encoding="utf-8")
    except Exception as exc:  # noqa: BLE001
        print(f"  BTC 시세 저장 실패(무시): {exc}", file=sys.stderr)
    return series


def btc_benchmark(snaps: list[dict], series: dict[int, float]) -> dict:
    """회차 시각마다 BTC의 +1·3·7·14·30일·최신 수익률 → 평균·중앙값·승률.

    코인과 같은 방식(회차 시각 대비 가장 가까운 시세)으로 재서 비교선이 된다.
    회차가 적으면 표본 n 이 그대로 회차 수다.
    """
    out: dict = {"ok": False, "label": BTC_LABEL, "symbol": "BTC", "src": "coingecko",
                  "stats": {}}
    if not series:
        return out
    tsl = sorted(series)
    pxl = [series[t] for t in tsl]
    ordered = sorted([s for s in snaps if s.get("ts")], key=lambda s: s["ts"])
    if not ordered:
        return out
    last_ts = ordered[-1]["ts"]

    def price_at(target: int, tol_days: float):
        pos = bisect.bisect_left(tsl, target)
        cand = [q for q in (pos, pos - 1) if 0 <= q < len(tsl)]
        if not cand:
            return None
        q = min(cand, key=lambda x: abs(tsl[x] - target))
        if abs(tsl[q] - target) > tol_days * 86400:
            return None
        return pxl[q]

    vals: dict[str, list[float]] = {hk: [] for hk, _ in HORIZONS}
    vals["latest"] = []
    days: dict[str, list[float]] = {k: [] for k in vals}
    for s in ordered:
        t0 = s["ts"]
        p0 = price_at(t0, 0.25)          # 회차 시각 ±6시간 안의 시세
        if not p0:
            continue
        for hk, d in HORIZONS:
            p1 = price_at(t0 + d * 86400, 0.75 if d <= 3 else 0.35 * d)
            if p1:
                vals[hk].append(p1 / p0 - 1)
                days[hk].append(float(d))
        if last_ts > t0 and (last_ts - t0) >= 21600:
            p1 = price_at(last_ts, 0.25)
            if p1:
                vals["latest"].append(p1 / p0 - 1)
                days["latest"].append((last_ts - t0) / 86400)
    steps = [(tsl[i + 1] - tsl[i]) for i in range(len(tsl) - 1)]
    step = statistics.median(steps) if steps else 3600
    out.update({
        "ok": any(vals[k] for k in vals),
        "gran": "hourly" if step <= 2 * 3600 else ("daily" if step >= 20 * 3600 else "mixed"),
        "quotes": len(tsl),
        "from": datetime.fromtimestamp(tsl[0], KST).isoformat(timespec="seconds"),
        "to": datetime.fromtimestamp(tsl[-1], KST).isoformat(timespec="seconds"),
        "stats": {k: _stats(vals[k], days[k]) for k in vals},
    })
    return out


def _stats(vals: list[float], days: list[float]) -> dict | None:
    if not vals:
        return None
    return {
        "n": len(vals),
        "win": round(sum(1 for v in vals if v > 0) / len(vals), 4),
        "avg": _pct(sum(vals) / len(vals)),
        "med": _pct(statistics.median(vals)),
        "max": _pct(max(vals)),
        "min": _pct(min(vals)),
        "days": round(sum(days) / len(days), 2) if days else None,
    }


def compute_performance(snaps: list[dict], btc: dict[int, float] | None = None) -> dict:
    """스냅샷 이력 → 표·차트용 집계(performance.json).

    각 회차의 코인 하나하나를 '추적 포인트'로 보고, 그 시점 가격 대비
    +1·3·7·14·30일 뒤(가장 가까운 스냅샷)와 최신 스냅샷의 수익률을 낸다.
    같은 코인이 여러 회차에 잡히면 회차마다 따로 센다(그때마다 신호가 새로 뜬 것).
    btc 는 시간별 비트코인 시세 — "시장 대비 초과 수익" 비교용 벤치마크를 함께 낸다.
    """
    snaps = sorted([s for s in snaps if s.get("px") and s.get("ts")], key=lambda s: s["ts"])
    ts_all = [s["ts"] for s in snaps]
    # 코인별 가격 시계열(빠른 조회용)
    series: dict[str, tuple[list[int], list[float]]] = {}
    for s in snaps:
        for sym, p in zip(s.get("sym") or [], s.get("px") or []):
            if p is None or p <= 0:
                continue
            entry = series.setdefault(sym, ([], []))
            entry[0].append(s["ts"])
            entry[1].append(p)

    last_ts = ts_all[-1]
    # 집계 버킷: class → group → horizon → [수익률], days, symbols
    bucket = {c: {g: {} for g, _, _ in GROUP_DEFS} for c, _ in CLASS_DEFS}
    # 그룹 조건을 만족한 기록 수(앞으로의 수익률이 아직 없는 v2 그룹도 '수집 중'으로 보여 주려고 센다)
    counts = {c: {g: 0 for g, _, _ in GROUP_DEFS} for c, _ in CLASS_DEFS}
    for c, _ in CLASS_DEFS:
        for g, _, _ in GROUP_DEFS:
            for hk, _ in HORIZONS:
                bucket[c][g][hk] = ([], [], set())
            bucket[c][g]["latest"] = ([], [], set())

    def add(cls: str, group: str, hk: str, ret: float, elapsed_days: float, sym: str):
        vals, days, syms = bucket[cls][group][hk]
        vals.append(ret)
        days.append(elapsed_days)
        syms.add(sym)

    for s in snaps:
        t0 = s["ts"]
        fl = s.get("fl") or []
        sg = s.get("sg") or []
        syms = s.get("sym") or []
        px = s.get("px") or []
        # v2 지표 — 이 필드가 없는 예전 회차는 None(모수 제외)
        hc = s.get("hc") or []
        vc = s.get("vc") or []
        tr = s.get("tr") or []
        sq = s.get("sq") or []           # ⚡ 스퀴즈 — 2026-12-12 이전 회차는 없음(0)
        lq = s.get("lq") or []
        vl = s.get("vl") or []
        chg = s.get("ch") or []
        for i, sym in enumerate(syms):
            p0 = px[i] if i < len(px) else None
            if not p0 or p0 <= 0:
                continue
            flags = fl[i] if i < len(fl) else 0
            code = sg[i] if i < len(sg) else "w"
            groups = ["all", SIG_FROM_CODE.get(code, "watch")]
            if flags & F_CORE:
                groups.append("core")
            if flags & F_LOOSE:
                groups.append("loose")
            for key, bit in (("notice", F_NOTICE), ("delist", F_DELIST), ("whale", F_WHALE),
                             ("tge", F_TGE), ("airdrop", F_AIRDROP), ("hot", F_HOT),
                             ("backer", F_BACKER)):
                if flags & bit:
                    groups.append(key)
            # v2 지표 그룹 — 값이 기록된 회차만 본다
            hv = hc[i] if i < len(hc) else None
            vv = vc[i] if i < len(vc) else None
            tv = tr[i] if i < len(tr) else None
            if hv is not None and hv >= 1:
                groups.append("holderup")
            if vv is not None and vv >= 50:
                groups.append("volsurge")
            if tv is not None and tv >= 1:
                groups.append("highturn")
            sqv = sq[i] if i < len(sq) else 0
            if sqv:
                groups.append("squeeze")
            liq_i = lq[i] if i < len(lq) else None
            vol_i = vl[i] if i < len(vl) else None
            chg_i = chg[i] if i < len(chg) else None
            if (not flags & (F_STOCK | F_DELIST) and liq_i is not None and vol_i is not None
                    and tv is not None and chg_i is not None
                    and liq_i >= COMBO_MIN_LIQ and vol_i >= COMBO_MIN_VOL
                    and tv >= COMBO_MIN_TURN and chg_i < COMBO_MAX_CHG):
                groups.append("combo")
            # 토큰화 주식(Ondo)은 성과 측정에서 제외 — 일반 코인만 집계한다
            if flags & F_STOCK:
                continue
            classes = ["coin"]
            for cls in classes:
                for g in groups:
                    counts[cls][g] += 1

            tsl, pxl = series[sym]
            lo = bisect.bisect_right(tsl, t0 + 3600)   # 최소 1시간 뒤부터
            for hk, d in HORIZONS:
                if lo >= len(tsl):
                    continue
                target = t0 + d * 86400
                pos = bisect.bisect_left(tsl, target, lo)
                cand = [q for q in (pos, pos - 1) if lo <= q < len(tsl)]
                if not cand:
                    continue
                q = min(cand, key=lambda x: abs(tsl[x] - target))
                elapsed = (tsl[q] - t0) / 86400
                tol = 0.75 if d <= 3 else 0.35 * d
                if abs(tsl[q] - target) > tol * 86400:
                    continue
                ret = pxl[q] / p0 - 1
                for cls in classes:
                    for g in groups:
                        add(cls, g, hk, ret, elapsed, sym)
            # 최신 시점(마지막 스냅샷) 수익률
            if last_ts > t0 and (last_ts - t0) >= 21600 and tsl and tsl[-1] == last_ts:
                ret = pxl[-1] / p0 - 1
                elapsed = (last_ts - t0) / 86400
                for cls in classes:
                    for g in groups:
                        add(cls, g, "latest", ret, elapsed, sym)

    out_horizons = [{"k": hk, "d": d, "label": f"+{d}일"} for hk, d in HORIZONS]
    out_horizons.append({"k": "latest", "d": None, "label": "최신"})
    classes = {}
    for c, clabel in CLASS_DEFS:
        groups = {}
        for g, kind, label in GROUP_DEFS:
            stats = {}
            syms: set[str] = set()
            points = 0
            for h in out_horizons:
                vals, days, ss = bucket[c][g][h["k"]]
                stats[h["k"]] = _stats(vals, days)
                syms |= ss
                points = max(points, len(vals))
            groups[g] = {"kind": kind, "label": label, "points": points,
                         "signals": counts[c][g],
                         "tokens": len(syms), "stats": stats}
        classes[c] = {"label": clabel, "groups": groups}

    rows = [timeline_row(s) for s in snaps]
    first, last = (rows[0]["t"] if rows else None), (rows[-1]["t"] if rows else None)
    span_days = round((rows[-1]["ts"] - rows[0]["ts"]) / 86400, 2) if len(rows) > 1 else 0
    # 마지막 회차의 시장 컨텍스트(비트코인·공포탐욕) — 화면 '성과 검증' 요약에 같이 보여 준다
    market = snaps[-1].get("mk") if snaps else None
    # 벤치마크 비교 — 화면이 바로 그릴 수 있게 BTC 집계와 비교 대상 키를 함께 담는다
    bench = btc_benchmark(snaps, btc or {})
    labels = {g: label for g, _, label in GROUP_DEFS}
    bench["compare"] = [
        {"k": "buy", "label": labels["buy"]},
        {"k": "combo", "label": labels["combo"]},
        {"k": "all", "label": "전체 평균"},
    ]
    return {
        "generated_at": datetime.now(tz=KST).isoformat(timespec="seconds"),
        "market": market,
        "horizons": out_horizons,
        "coverage": {"snapshots": len(rows), "first": first, "last": last,
                     "days": span_days, "points": rows[-1].get("n") if rows else 0},
        "classes": classes,
        "timeline": rows,
        "benchmark": bench,
    }


def update_history(data: dict, now: datetime) -> None:
    """현재 alpha.json 을 이력에 누적하고 성과 집계를 다시 쓴다(매 실행)."""
    now_ts = int(now.timestamp())
    snap = snapshot_from_data(data, src="ci")
    if snap:
        added = add_snapshot(snap, now_ts)
        print(f"성과 이력: {'추가' if added else '같은 시각이라 건너뜀'} ({snap['t']}, {snap['n']}종목)")
    months = load_all_snapshots()
    snaps = [s for m in sorted(months) for s in months[m]]
    btc: dict[int, float] = {}
    try:
        btc = load_btc_series(snaps)
    except Exception as exc:  # noqa: BLE001
        print(f"  BTC 벤치마크 시세 실패 — 저장된 시세만 사용합니다: {exc}", file=sys.stderr)
    perf = compute_performance(snaps, btc)
    payload = json.dumps(perf, ensure_ascii=False, separators=(",", ":"))
    if not PERF.exists() or PERF.read_text(encoding="utf-8") != payload:
        PERF.write_text(payload, encoding="utf-8")
    cov = perf["coverage"]
    print(f"성과 집계: 회차 {cov['snapshots']} · 기간 {cov['days']}일 ({cov['first']} ~ {cov['last']})"
          f" · performance.json {PERF.stat().st_size / 1024:.1f} KB")
    bench = perf.get("benchmark") or {}
    if bench.get("ok"):
        def _r(k):
            s = (bench.get("stats") or {}).get(k) or {}
            return f"{s['avg'] * 100:+.2f}%" if s.get("avg") is not None else "–"
        print(f"BTC 벤치마크: 시세 {bench.get('quotes')}개({bench.get('gran')}) "
              f"· +1일 {_r('1d')} · +3일 {_r('3d')} · +7일 {_r('7d')}")
    else:
        print("BTC 벤치마크: 시세가 없어 비교 칸을 비웁니다")


# ======================= 📋 신규 편입 · 이탈(제외) 목록 =======================
# docs/data/changes.json — 화면의 '📋 신규·이탈' 탭이 읽는다.
#   added   : 최근 CHANGES_ADDED_DAYS일 안에 알파 활성 목록에 새로 들어온 코인.
#             '편입일'은 히스토리 스냅샷에 처음 등장한 시각과 바이낸스 알파 상장 시각(listedAt) 중
#             빠른 쪽(기록 시작 전 상장 시각은 쓰지 않는다).
#   removed : 바이낸스 알파 API 원본에서 offline·offsell·fullyDelisted 로 내려온 토큰과
#             히스토리에는 있었는데 지금 활성 목록에 없는 토큰. 히스토리에서 사라진 시각을
#             '이탈일'(removedAt), 그 직전 마지막으로 보이던 시각을 lastSeenAt 으로 붙인다.
#             기록 시작(첫 스냅샷) 전에 이미 빠져 있던 코인은 removedAt 이 null 이다.
#
# 저장 구조(2026-12-21 추가):
#   meta   기준 시각 · 집계(신규/이탈 · 기록 있는 이탈) · 기록 시작 시각
#   added  [ { key, symbol, name, chain, contract, alphaId, icon, addedAt, addedSrc,
#            listedAt, price, change24h, liquidity, marketCap, volume24h, holders,
#            ratio, eqPrice1B, score, signal, signalLabel, days, relistDays, notices } ]
#   removed[ { key, symbol, name, chain, contract, alphaId, icon, status, statusLabel,
#            offline, offsell, fullyDelisted, canTransfer, removedAt, lastSeenAt,
#            removedSrc, listedAt, price, change24h, liquidity, marketCap, volume24h,
#            holders, notices } ]

CHANGES_VERSION = 1
CHANGES_ADDED_DAYS = 30

REMOVED_STATUS_LABEL = {
    "delisted": "완전 제거(상장폐지)",
    "offsell": "매도 불가(잠금)",
    "offline": "오프라인(매도 가능)",
    "removed": "목록에서 제외",
}


def parse_iso_ts(text) -> int | None:
    """ISO 시각 문자열('Z' 포함) → epoch 초."""
    if not text:
        return None
    try:
        d = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
        if d.tzinfo is None:
            d = d.replace(tzinfo=timezone.utc)
        return int(d.timestamp())
    except Exception:  # noqa: BLE001
        return None


def kst_iso(ts) -> str | None:
    if ts is None:
        return None
    return datetime.fromtimestamp(int(ts), KST).isoformat(timespec="seconds")


def build_changes(data: dict, raw: list[dict], now: datetime,
                  announcements: list[dict] | None = None,
                  fetch_icons: bool = True) -> dict:
    """신규 편입·이탈(제외) 목록 — 히스토리 스냅샷 · 원본 API · 공지를 합쳐 만든다."""
    now_ts = int(now.timestamp())
    meta = data.get("meta") or {}
    tokens = data.get("tokens") or []
    cur_keys = [token_key(t.get("symbol"), t.get("contract")) for t in tokens]
    cur_set = set(cur_keys)

    months = load_all_snapshots()
    snaps = sorted((s for m in sorted(months) for s in months[m]), key=lambda s: s.get("ts") or 0)
    snaps = [s for s in snaps if (s.get("ts") or 0) <= now_ts + 60]
    # 지금 활성 목록이 마지막 스냅샷과 다르면(이력 갱신이 실패했거나 같은 시각이라 건너뜀)
    # 지금 시점을 한 회차로 보태서 판단한다.
    if snaps and abs((snaps[-1].get("ts") or 0) - now_ts) < 180:
        if set(snaps[-1].get("sym") or []) != cur_set:
            snaps[-1] = dict(snaps[-1], sym=list(cur_keys), n=len(cur_keys),
                             t=kst_iso(now_ts), ts=now_ts)
    else:
        snaps.append({"t": kst_iso(now_ts), "ts": now_ts, "n": len(cur_keys),
                      "sym": list(cur_keys)})
    snap_sets = [set(s.get("sym") or []) for s in snaps]

    first_idx: dict[str, int] = {}
    first_ts: dict[str, int] = {}
    last_idx: dict[str, int] = {}
    last_ts: dict[str, int] = {}
    for i, s in enumerate(snaps):
        ts = s.get("ts") or 0
        for k in snap_sets[i]:
            if k not in first_idx:
                first_idx[k] = i
                first_ts[k] = ts
            last_idx[k] = i
            last_ts[k] = ts
    track_start = snaps[0].get("ts") if snaps else now_ts
    window = CHANGES_ADDED_DAYS * 86400

    # ---------- 신규 편입 ----------
    added: list[dict] = []
    for t in tokens:
        sym = str(t.get("symbol") or "")
        key = token_key(sym, t.get("contract"))
        listed_ts = parse_iso_ts(t.get("listedAt"))
        i = first_idx.get(key)
        added_ts = None
        src = None
        if i is not None and i > 0:
            # 기록 시작 뒤 히스토리에 처음 등장 — 편입일은 등장 시각과 (기록 시작 뒤) 상장 시각 중 빠른 쪽
            cands = [first_ts[key]]
            if listed_ts and track_start < listed_ts <= now_ts:
                cands.append(listed_ts)
            added_ts = min(cands)
            src = "history"
        elif listed_ts and 0 <= (now_ts - listed_ts) <= window:
            # 첫 스냅샷에 이미 있던 코인 — 알파 상장 시각이 최근이면 신규
            added_ts = listed_ts
            src = "listing"
        if added_ts is None or (now_ts - added_ts) > window:
            continue
        sig = signal_key(t)
        notices = [a for a in (t.get("announcements") or [])
                   if a.get("type") in ("listing", "delist")][:2]
        added.append({
            "key": key, "symbol": t.get("symbol") or "", "name": t.get("name") or "",
            "chain": t.get("chain") or "", "contract": t.get("contract") or "",
            "alphaId": t.get("alphaId") or "", "icon": t.get("icon") or "",
            "addedAt": kst_iso(added_ts), "addedSrc": src,
            "listedAt": t.get("listedAt"),
            "price": r_sig(t.get("price"), 10), "change24h": r_sig(t.get("change24h"), 4),
            "liquidity": round(num(t.get("liquidity"))),
            "marketCap": round(num(t.get("marketCap"))),
            "volume24h": round(num(t.get("volume24h"))),
            "holders": int(num(t.get("holders"))),
            "ratio": t.get("ratio"), "eqPrice1B": t.get("eqPrice1B"),
            "score": (t.get("score") or {}).get("total"),
            "signal": sig, "signalLabel": SIG_LABEL.get(sig, ""),
            "days": t.get("days"), "relistDays": t.get("relistDays"),
            "notices": notices, "_ts": added_ts,
        })
    added.sort(key=lambda x: (-(x["_ts"] or 0), -num(x.get("score"))))
    for x in added:
        x.pop("_ts", None)

    # ---------- 이탈 · 오프라인 · 제거 ----------
    removed: list[dict] = []
    seen_keys: set[str] = set()

    def _hist_dates(key: str) -> tuple[int | None, str | None]:
        """히스토리에서 사라진 시각(첫 누락 스냅샷)과 마지막으로 보이던 시각."""
        li = last_idx.get(key)
        rem_ts = None
        if li is not None and li < len(snaps) - 1:
            for j in range(li + 1, len(snaps)):
                if key not in snap_sets[j]:
                    rem_ts = snaps[j].get("ts")
                    break
        return rem_ts, (kst_iso(last_ts.get(key)) if key in last_ts else None)

    for x in raw:
        if not (x.get("offline") or x.get("offsell") or x.get("fullyDelisted")):
            continue
        sym = str(x.get("symbol") or "")
        contract = x.get("contractAddress") or ""
        key = token_key(sym, contract)
        if not sym or key in cur_set or key in seen_keys:
            continue
        seen_keys.add(key)
        fd = bool(x.get("fullyDelisted"))
        osell = bool(x.get("offsell"))
        status = "delisted" if fd else ("offsell" if osell else "offline")
        rem_ts, last_seen = _hist_dates(key)
        listed_ts = None
        if x.get("listingTime"):
            listed_ts = int(num(x.get("listingTime")) // 1000) or None
        icon_rel = ""
        iname = icon_name(sym, contract)
        if (ICON_DIR / iname).exists():
            icon_rel = f"icons/{iname}"
        elif key in first_idx and fetch_icons and x.get("iconUrl"):
            icon_rel = ensure_icon(sym, contract, x.get("iconUrl") or "")
        removed.append({
            "key": key, "symbol": sym, "name": x.get("name") or "",
            "chain": x.get("chainName") or "", "contract": contract,
            "alphaId": x.get("alphaId") or "", "icon": icon_rel,
            "status": status, "statusLabel": REMOVED_STATUS_LABEL[status],
            "offline": bool(x.get("offline")), "offsell": osell,
            "fullyDelisted": fd, "canTransfer": bool(x.get("canTransfer")),
            "removedAt": kst_iso(rem_ts), "lastSeenAt": last_seen,
            "removedSrc": "history" if rem_ts else "api",
            "listedAt": kst_iso(listed_ts) if listed_ts else None,
            "price": r_sig(num(x.get("price")), 10),
            "change24h": r_sig(num(x.get("percentChange24h")), 4),
            "liquidity": round(num(x.get("liquidity"))),
            "marketCap": round(num(x.get("marketCap"))),
            "volume24h": round(num(x.get("volume24h"))),
            "holders": int(num(x.get("holders"))),
            "notices": [], "_ts": rem_ts,
        })

    # 히스토리에는 있었는데 원본 API에 아예 없는 토큰(드묾) — 심볼만으로라도 남긴다
    for key, li in last_idx.items():
        if key in cur_set or key in seen_keys or li >= len(snaps) - 1:
            continue
        seen_keys.add(key)
        rem_ts, last_seen = _hist_dates(key)
        removed.append({
            "key": key, "symbol": key.split("·")[0], "name": "", "chain": "",
            "contract": "", "alphaId": "", "icon": "", "status": "removed",
            "statusLabel": REMOVED_STATUS_LABEL["removed"],
            "offline": False, "offsell": False, "fullyDelisted": False, "canTransfer": False,
            "removedAt": kst_iso(rem_ts), "lastSeenAt": last_seen,
            "removedSrc": "history", "listedAt": None,
            "price": None, "change24h": None, "liquidity": None, "marketCap": None,
            "volume24h": None, "holders": None, "notices": [], "_ts": rem_ts,
        })

    # 관련 바이낸스 공지 — 이탈 코인은 제거(delist) 공지만 붙인다(정기심사 제외 등)
    if announcements:
        try:
            probes = [{"symbol": r["symbol"], "name": r.get("name") or ""} for r in removed]
            amap = match_announcements(probes, announcements, now)
            for r in removed:
                # 알파 제외 공지(Binance Alpha Will Remove …)만 — 현물·마진 상장폐지 공지는 알파와 별개
                rows = [a for a in amap.get(str(r["symbol"]).upper(), [])
                        if a.get("type") == "delist"
                        and re.search(r"\bAlpha\b", a.get("title") or "", re.I)
                        and DELIST_WORD.search(a.get("title") or "")]
                r["notices"] = rows[:2]
        except Exception as exc:  # noqa: BLE001
            print(f"  이탈 코인 공지 매칭 실패(무시): {exc}", file=sys.stderr)

    # 최근 이탈(히스토리 날짜 있음)을 날짜 내림차순으로 먼저, 기록 전 오프라인은 심볼순으로 뒤에
    removed.sort(key=lambda r: (0 if r["_ts"] else 1, -(r["_ts"] or 0),
                                str(r.get("symbol") or "").upper(), str(r.get("contract") or "")))
    for r in removed:
        r.pop("_ts", None)

    dated = sum(1 for r in removed if r.get("removedAt"))
    return {
        "v": CHANGES_VERSION,
        "meta": {
            "as_of": meta.get("as_of"),
            "as_of_kst": meta.get("as_of_kst"),
            "added_window_days": CHANGES_ADDED_DAYS,
            "tracking_since": kst_iso(track_start),
            "active_count": len(tokens),
            "snapshots": len(snaps),
            "added_count": len(added),
            "removed_count": len(removed),
            "removed_dated": dated,
            "removed_undated": len(removed) - dated,
        },
        "added": added,
        "removed": removed,
    }


def maybe_commit_data() -> None:
    """GitHub Actions 안에서 alpha.json·이력·집계를 함께 커밋한다.

    워크플로(.github/workflows/update.yml)는 alpha.json 과 icons 만 커밋하므로,
    이력 파일이 매 실행마다 사라지지 않도록 스크립트가 같은 일을 먼저 끝낸다.
    (워크플로 파일은 GitHub App 에 workflows 권한이 없어 고칠 수 없다.)
    로컬 실행에서는 아무것도 하지 않는다.
    """
    if os.environ.get("GITHUB_ACTIONS") != "true":
        return
    git = lambda *a: subprocess.run(["git", *a], cwd=str(ROOT), capture_output=True, text=True)
    try:
        paths = ["docs/data/alpha.json", "docs/data/performance.json",
                 "docs/data/history", "docs/icons", "scripts/cg_supply_cache.json",
                 "scripts/futures_oi.json", "scripts/btc_history.json",
                 "docs/coin", "docs/sitemap.xml", "docs/data/changes.json"]
        # 아직 없는 파일이 섞이면 git add 자체가 실패하므로 있는 것만 넣는다
        git("add", *[p for p in paths if (ROOT / p).exists()])
        if git("diff", "--cached", "--quiet").returncode == 0:
            print("커밋할 데이터 변경 없음")
            return
        msg = "data: " + datetime.now(tz=timezone.utc).strftime("%Y-%m-%dT%H:%MZ") + " 알파코인 데이터 갱신"
        c = git("-c", "user.name=github-actions[bot]",
                "-c", "user.email=41898282+github-actions[bot]@users.noreply.github.com",
                "commit", "-m", msg)
        if c.returncode != 0:
            print(f"  데이터 커밋 실패(워크플로 단계에 맡김): {c.stderr[-300:]}", file=sys.stderr)
            return
        for _ in range(5):
            if (git("pull", "--rebase", "--autostash", "origin", "main").returncode == 0
                    and git("push", "origin", "main").returncode == 0):
                print("데이터 커밋·푸시 완료 — Pages가 자동 재배포합니다")
                return
            time.sleep(5)
        git("reset", "--soft", "HEAD~1")
        print("  데이터 푸시 실패 — 커밋을 되돌리고 워크플로 단계에 맡깁니다", file=sys.stderr)
    except Exception as exc:  # noqa: BLE001
        print(f"  데이터 자동 커밋 실패(무시): {exc}", file=sys.stderr)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", help="저장된 API 응답 JSON (오프라인 생성용)")
    ap.add_argument("--no-icons", action="store_true", help="아이콘 내려받기 생략")
    ap.add_argument("--no-info-lookup", action="store_true",
                    help="캐시에 없는 신규 코인의 프로젝트 정보 조회 생략")
    ap.add_argument("--no-announcements", action="store_true",
                    help="바이낸스 공지 수집 생략(이전 스냅샷의 코인별 공지 유지)")
    ap.add_argument("--announcements", help="저장된 공지 JSON 으로 오프라인 생성")
    ap.add_argument("--no-exchanges", action="store_true",
                    help="상장 거래소(CMC 마켓 페어) 조회 생략(직전 스냅샷 값 유지)")
    ap.add_argument("--no-cg", action="store_true",
                    help="CoinGecko 유통량 조회 생략(직전 캐시 값 유지)")
    ap.add_argument("--no-futures", action="store_true",
                    help="선물 펀딩비·OI(⚡ 스퀴즈) 수집 생략")
    ap.add_argument("--rebuild-history", action="store_true",
                    help="git 이력의 alpha.json 커밋에서 성과 이력을 다시 만든다")
    args = ap.parse_args()

    if args.rebuild_history:
        n = rebuild_from_git()
        months = load_all_snapshots()
        snaps = [s for m in sorted(months) for s in months[m]]
        try:
            btc = load_btc_series(snaps)
        except Exception as exc:  # noqa: BLE001
            print(f"BTC 벤치마크 시세 실패(무시): {exc}", file=sys.stderr)
            btc = {}
        perf = compute_performance(snaps, btc)
        PERF.write_text(json.dumps(perf, ensure_ascii=False, separators=(",", ":")),
                        encoding="utf-8")
        print(f"이력 재구성: 스냅샷 {len(snaps)}회(새로 {n}회) · "
              f"기간 {perf['coverage']['days']}일 · performance.json 갱신")
        return 0

    if args.input:
        raw = json.loads(Path(args.input).read_text(encoding="utf-8"))
        raw = raw.get("data", raw)
    else:
        print("바이낸스 알파 API 호출 중…")
        raw = fetch()

    now = datetime.now(tz=timezone.utc)

    # 시장 컨텍스트(비트코인·공포탐욕) — 실패해도 null 로 두고 본 작업은 계속한다
    print("시장 지표(BTC·공포탐욕지수) 수집 중…")
    args.market = fetch_market_context()
    if args.market:
        mk = args.market
        print(f"  BTC ${mk['btcPrice'] or '–'} ({mk['btcChange24h'] if mk['btcChange24h'] is not None else '–'}%) · "
              f"공포탐욕 {mk['fngValue'] if mk['fngValue'] is not None else '–'}"
              f" {mk['fngLabel'] or ''} · 출처 {','.join(mk['src']) or '없음'}")
    else:
        print("  시장 지표를 받지 못했습니다 — null 로 저장합니다.", file=sys.stderr)

    # 전일 대비 변화율의 기준(직전 스냅샷)
    args.baseline_snap, age_h = baseline_snapshot(int(now.timestamp()))
    if args.baseline_snap:
        print(f"변화율 기준 스냅샷: {args.baseline_snap.get('t')} ({age_h:.1f}시간 전)")
    else:
        print("변화율 기준 스냅샷이 없습니다 — 이번 회차는 증감률이 null 입니다.")

    announcements = None
    if args.announcements:
        announcements = json.loads(Path(args.announcements).read_text(encoding="utf-8"))
    elif args.no_announcements:
        print("공지 수집 생략 — 이전 스냅샷의 코인별 공지를 유지합니다.")
    else:
        print("바이낸스 공지 수집 중…")
        try:
            announcements = fetch_announcements()
        except Exception as exc:  # noqa: BLE001
            print(f"  공지 수집 실패 — 이전 스냅샷의 코인별 공지를 유지합니다: {exc}", file=sys.stderr)

    out = build(raw, now, fetch_icons=not args.no_icons,
                info_lookup=not args.no_info_lookup, announcements=announcements,
                baseline=args.baseline_snap, market=args.market,
                fetch_exchanges=not args.no_exchanges,
                fetch_cg=not args.no_cg,
                futures_enabled=not args.no_futures)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    m = out["meta"]
    print(f"저장 완료: {OUT} ({OUT.stat().st_size / 1024:.1f} KB)")
    icons = sum(1 for t in out["tokens"] if t["icon"])
    print(f"아이콘 확보 {icons}/{out['meta']['count']}")
    print(f"활성 {m['count']}종목 · 핵심 기준(1B 환산) {m['core']} · 여유 기준 {m['loose']} · "
          f"핵심+실제가격 {m['core_both']} (실제가격만 {m['core_real']}) · "
          f"BSC {m['bsc']} · 평균 유통비율 {(m['avg_ratio'] or 0) * 100:.1f}% · "
          f"공지 있는 코인 {m['notice_count']} · "
          f"유통량 대조 {m.get('cg_matched', 0)} (괴리 {m.get('gap_count', 0)} · 배지 {m.get('gap_badge', 0)}"
          f" · 보수적 제외 {m.get('gap_conservative', 0)})")
    for t in out["tokens"][:10]:
        print(f"  {t['rank']:>2}. {t['symbol']:<8} {t['score']['total']:>5.1f}점 "
              f"(신규 {t['score']['new']:.0f}/유통 {t['score']['float']:.0f}"
              f"(원 {t['score'].get('floatRaw', t['score']['float']):.0f})"
              f"/가격 {t['score']['price']:.0f}"
              f"+가점 {t['score']['bonus']}"
              f"{zombie_tag(t)}) 유통 {(t['ratio'] or 0) * 100:.1f}% {gap_tag(t)} "
              f"1B환산 ${t['eqPrice1B'] or 0:.4g} (실제 ${t['price']:.4g})")
    # 성과 검증 — 이번 스냅샷을 이력에 누적하고 집계를 다시 계산
    try:
        update_history(out, now)
    except Exception as exc:  # noqa: BLE001
        print(f"  성과 이력 갱신 실패(화면 데이터는 정상): {exc}", file=sys.stderr)
    # 📋 신규 · 이탈 목록 (changes.json) — 히스토리·원본 API·공지를 합쳐 만든다
    try:
        chg = build_changes(out, raw, now, announcements)
        payload = json.dumps(chg, ensure_ascii=False, separators=(",", ":"))
        CHANGES.write_text(payload, encoding="utf-8")
        cm = chg["meta"]
        print(f"신규·이탈: 신규 {cm['added_count']} · 이탈 {cm['removed_count']}"
              f"(기간 내 이탈 {cm['removed_dated']} · 기록 전 {cm['removed_undated']})"
              f" · changes.json {CHANGES.stat().st_size / 1024:.1f} KB")
    except Exception as exc:  # noqa: BLE001
        print(f"  신규·이탈 목록 생성 실패(화면은 정상): {exc}", file=sys.stderr)
    # 검색 유입용 개별 코인 페이지(/coin/SYM/)·사이트맵 — 2026-12-12 추가
    try:
        import build_coin_pages
        st = build_coin_pages.build(OUT, ROOT / "docs")
        print(f"코인 페이지 {st['pages']}장 · 사이트맵 {st['urls']}개 URL ({st['sec']:.2f}초)")
    except Exception as exc:  # noqa: BLE001
        print(f"  코인 페이지 생성 실패(사이트는 정상): {exc}", file=sys.stderr)
    # Actions 에서는 이력·집계까지 같은 커밋에 넣는다
    maybe_commit_data()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
