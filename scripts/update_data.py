#!/usr/bin/env python3
"""바이낸스 알파코인 스크리너 데이터 수집기.

바이낸스 알파 공개 API에서 토큰 목록을 받아
  - 유통비율(circulatingSupply / totalSupply), 상장 경과일, 개당 가격, 거래량/시총
으로 필터·점수를 계산해 docs/data/alpha.json 을 만든다.
점수 로직은 docs/app.js 의 computeToken 과 같은 공식이며, 이 파일이 단일 소스다.

사용:
  python scripts/update_data.py            # 실제 API 호출
  python scripts/update_data.py --input raw.json   # 저장된 응답으로 오프라인 생성
  python scripts/update_data.py --no-info-lookup   # 신규 코인 프로젝트 정보 조회 생략

프로젝트 정보(목적·서비스 설명)는 scripts/coin_info_cache.json 에 사람이 확인한 한국어
요약으로 쌓인다. 캐시에 있는 코인은 다시 조회하지 않고, 신규 상장 코인만 외부에서
확인 가능한 범위(공식 홈페이지·분류)를 조회해 캐시에 추가한다.
"""
from __future__ import annotations

import argparse
import io
import json
import math
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

API_URL = ("https://www.binance.com/bapi/defi/v1/public/wallet-direct/buw/wallet/"
           "cex/alpha/all/token/list")
ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "data" / "alpha.json"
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
}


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
                or tok.get("descriptionEn") or tok.get("website")):
            continue
        key = info_key(tok.get("chain", ""), tok.get("contract", ""), tok.get("symbol", ""))
        if key in cache:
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


def build(raw: list[dict], now: datetime, fetch_icons: bool = True, info_lookup: bool = True,
          announcements: list[dict] | None = None) -> dict:
    highlights = {}
    if HIGHLIGHTS.exists():
        try:
            for row in json.loads(HIGHLIGHTS.read_text(encoding="utf-8")).get("tokens", []):
                highlights[str(row.get("symbol", "")).upper()] = row
        except Exception as exc:  # noqa: BLE001
            print(f"  highlights.json 읽기 실패(무시): {exc}", file=sys.stderr)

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

        s_new = score_new(days)
        s_float = score_float(ratio)
        p_pts, b_pts, s_price = score_price(eq1b, mcap_ratio)
        base = s_new + s_float + s_price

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
            "holders": int(num(t.get("holders"))),
            "count24h": int(num(t.get("count24h"))),
            "listedAt": listed.isoformat().replace("+00:00", "Z") if listed else None,
            "days": round(days, 1) if days is not None else None,
            "ratio": round(ratio, 6) if ratio is not None else None,
            "volMcap": round(vr, 4),
            "score": {
                "new": round(s_new, 1),
                "float": round(s_float, 1),
                "price": round(s_price, 1),
                "priceLow": round(min(18.0, p_pts), 1),
                "burden": round(min(12.0, b_pts), 1),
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

    info_cache = load_info_cache()
    seeded = seed_cache_from_snapshot(info_cache)
    if seeded:
        print(f"이전 스냅샷에서 프로젝트 정보 {seeded}건을 캐시로 복원했습니다.")
    added = attach_info(tokens, info_cache, info_lookup)
    if added or seeded:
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
        },
        "tokens": tokens,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", help="저장된 API 응답 JSON (오프라인 생성용)")
    ap.add_argument("--no-icons", action="store_true", help="아이콘 내려받기 생략")
    ap.add_argument("--no-info-lookup", action="store_true",
                    help="캐시에 없는 신규 코인의 프로젝트 정보 조회 생략")
    ap.add_argument("--no-announcements", action="store_true",
                    help="바이낸스 공지 수집 생략(이전 스냅샷의 코인별 공지 유지)")
    ap.add_argument("--announcements", help="저장된 공지 JSON 으로 오프라인 생성")
    args = ap.parse_args()

    if args.input:
        raw = json.loads(Path(args.input).read_text(encoding="utf-8"))
        raw = raw.get("data", raw)
    else:
        print("바이낸스 알파 API 호출 중…")
        raw = fetch()

    now = datetime.now(tz=timezone.utc)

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
                info_lookup=not args.no_info_lookup, announcements=announcements)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    m = out["meta"]
    print(f"저장 완료: {OUT} ({OUT.stat().st_size / 1024:.1f} KB)")
    icons = sum(1 for t in out["tokens"] if t["icon"])
    print(f"아이콘 확보 {icons}/{out['meta']['count']}")
    print(f"활성 {m['count']}종목 · 핵심 기준(1B 환산) {m['core']} · 여유 기준 {m['loose']} · "
          f"핵심+실제가격 {m['core_both']} (실제가격만 {m['core_real']}) · "
          f"BSC {m['bsc']} · 평균 유통비율 {(m['avg_ratio'] or 0) * 100:.1f}% · "
          f"공지 있는 코인 {m['notice_count']}")
    for t in out["tokens"][:10]:
        print(f"  {t['rank']:>2}. {t['symbol']:<8} {t['score']['total']:>5.1f}점 "
              f"(신규 {t['score']['new']:.0f}/유통 {t['score']['float']:.0f}/가격 {t['score']['price']:.0f}"
              f"+가점 {t['score']['bonus']}) 유통 {(t['ratio'] or 0) * 100:.1f}% "
              f"1B환산 ${t['eqPrice1B'] or 0:.4g} (실제 ${t['price']:.4g})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
