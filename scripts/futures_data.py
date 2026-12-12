#!/usr/bin/env python3
"""선물 펀딩비·미결제약정(OI) 수집 — ⚡ 선물 숏 스퀴즈 징후.

바이낸스 알파 토큰과 같은 코인이 **Gate.io · Bitget · OKX** 선물(무기한)에 상장돼 있으면
공개 API에서 다음을 받아 코인 객체의 `squeeze` 필드로 붙인다.

  펀딩비(fundingRate, 8시간 환산 %)   미결제약정(OI 규모 USD, 24시간 변화율 %)
  출처 거래소(Gate / Bitget / OKX)

숏 스퀴즈 징후 판정(화면 푸터·모달 설명과 같은 기준):
  A. 펀딩 8h ≤ -0.01% 이고 OI 24h ≥ +10%   (숏이 펀딩비를 물면서 포지션이 급증)
  B. 펀딩 8h ≤ -0.05% 이고 OI 24h ≥ 0%     (극단적 숏 쏠림인데 포지션이 줄지 않고 버팀)
  단, OI 규모가 10만 달러 미만이면 포지션 몇 개로 수치가 튀므로 신호에서 뺀다(MIN_OI_USD).
  → 둘 중 하나라도 맞으면 ⚡ 스퀴즈. 여러 거래소에 있으면 OI가 가장 큰 충족 거래소를 대표로 쓴다.

수집 방식(6시간 크론마다 도는 비용을 줄이려고):
  - 펀딩비·OI 현재값: 거래소별 **전 종목 벌크 호출 1~2회**
  - OI 24시간 변화율: `scripts/futures_oi.json` 에 회차마다 (시각, OI) 를 쌓아 두고 24시간 전 값과 비교.
    캐시에 24시간 전 값이 없을 때만(첫 배포·오래 끊긴 뒤) 거래소 히스토리로 한 번 채운다
    — Gate `contract_stats`(1시간봉 25개), OKX rubik `open-interest-volume`(1시간봉). Bitget은 히스토리가
    없어 첫 회차에는 변화율이 null 이고, 다음 회차(6시간 뒤)부터 값이 붙는다.
  - 네트워크·API 실패는 코인별로 조용히 건너뛰고 사이트 생성은 계속한다.

사용(단독 확인):
  python scripts/futures_data.py            # 매칭·판정 결과만 출력(파일 쓰지 않음)
  python scripts/futures_data.py --seed     # OI 히스토리 캐시를 실제로 채운다
"""
from __future__ import annotations

import json
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / "scripts" / "futures_oi.json"

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")

GATE_URL = "https://api.gateio.ws/api/v4/futures/usdt/contracts"
BITGET_TICKERS = "https://api.bitget.com/api/v2/mix/market/tickers?productType=usdt-futures"
BITGET_FUNDING = "https://api.bitget.com/api/v2/mix/market/current-fund-rate?productType=usdt-futures"
OKX_INSTRUMENTS = "https://www.okx.com/api/v5/public/instruments?instType=SWAP"
OKX_OI = "https://www.okx.com/api/v5/public/open-interest?instType=SWAP"
OKX_FUNDING = "https://www.okx.com/api/v5/public/funding-rate?instId={inst}"

VENUE_LABEL = {"gate": "Gate", "bitget": "Bitget", "okx": "OKX"}
VENUE_ORDER = {"gate": 0, "bitget": 1, "okx": 2}

# 스퀴즈 판정 기준 — 바꾸면 docs/index.html 푸터·모달 설명도 같이 바꿔야 한다.
RULE_A = {"key": "A", "funding_max": -0.01, "oi_min": 10.0}
RULE_B = {"key": "B", "funding_max": -0.05, "oi_min": 0.0}
RULES = (RULE_A, RULE_B)

# OI 규모 하한 — OI 가 10만 달러 미만이면 포지션 몇 개로 펀딩비·OI 변화율이 튀어 신호가 아니라 노이즈가 된다.
MIN_OI_USD = 100_000

CACHE_KEEP_H = 96          # OI 캐시 보관 시간
OI_LOOKBACK_H = 24         # 비교 기준 시점
OI_MIN_AGE_H = 18          # 이보다 최근 값과는 비교하지 않는다(24h 변화율이므로)
OI_MAX_AGE_H = 40          # 이보다 오래된 값과도 비교하지 않는다

PRICE_MIN_RATIO, PRICE_MAX_RATIO = 0.55, 1.8   # 선물가/알파 현물가 허용 배수(다른 코인 오매칭 방지)
PREFIXES = ("1000000", "100000", "10000", "1000")  # 1000PEPE 처럼 1000개 단위로 상장된 계약


def _get_json(url: str, timeout: int = 20, retries: int = 2):
    last = None
    for i in range(retries):
        try:
            req = urllib.request.Request(url, headers={"accept": "application/json", "user-agent": UA})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                body = json.loads(r.read().decode("utf-8"))
            if isinstance(body, dict) and body.get("code") not in (None, "0", "00000", 0):
                raise RuntimeError(body.get("msg") or "API 오류")
            return body
        except Exception as exc:  # noqa: BLE001
            last = exc
            time.sleep(1.5 * (i + 1))
    raise RuntimeError(f"{url.split('?')[0]} 실패: {last}")


def _f(v, default=0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


# ---------------------------------------------------------------- 거래소별 현재값
def fetch_gate() -> list[dict]:
    """Gate.io USDT 무기한 계약 전체 — 펀딩주기·펀딩비·OI·가격을 한 번에."""
    rows = _get_json(GATE_URL, timeout=30)
    out = []
    for c in rows or []:
        name = c.get("name") or ""
        base, _, quote = name.partition("_")
        if quote != "USDT" or not base:
            continue
        interval = int(_f(c.get("funding_interval"), 28800) or 28800)
        price = _f(c.get("mark_price")) or _f(c.get("last_price"))
        size = _f(c.get("position_size"))
        mult = _f(c.get("quanto_multiplier"), 1.0) or 1.0
        if price <= 0:
            continue
        out.append({
            "ex": "gate", "sym": base.upper(), "contract": name,
            "rate": _f(c.get("funding_rate")), "interval_h": max(1.0, interval / 3600.0),
            "oi_usd": max(0.0, size * mult * price), "price": price,
        })
    return out


def fetch_bitget() -> list[dict]:
    """Bitget USDT 무기한 — 티커(가격·OI) + 컨트랙트별 펀딩주기."""
    tickers = (_get_json(BITGET_TICKERS, timeout=30) or {}).get("data") or []
    intervals: dict[str, tuple[float, float]] = {}
    try:
        fund = (_get_json(BITGET_FUNDING, timeout=25) or {}).get("data") or []
        for r in fund:
            sym = str(r.get("symbol") or "").upper()
            intervals[sym] = (_f(r.get("fundingRate")), _f(r.get("fundingRateInterval"), 8.0) or 8.0)
    except Exception as exc:  # noqa: BLE001
        print(f"  Bitget 펀딩 조회 실패(티커 값 사용): {exc}", file=sys.stderr)
    out = []
    for t in tickers:
        sym = str(t.get("symbol") or "").upper()
        if not sym.endswith("USDT") or len(sym) <= 4:
            continue
        if t.get("deliveryTime"):        # 무기한이 아닌 인도 계약 제외
            continue
        base = sym[:-4]
        price = _f(t.get("markPrice")) or _f(t.get("lastPr"))
        if price <= 0:
            continue
        rate, interval_h = intervals.get(sym, (_f(t.get("fundingRate")), 8.0))
        out.append({
            "ex": "bitget", "sym": base, "contract": sym,
            "rate": rate, "interval_h": max(1.0, interval_h),
            "oi_usd": max(0.0, _f(t.get("holdingAmount")) * price), "price": price,
        })
    return out


def fetch_okx(instruments_all: list[str] | None = None) -> tuple[list[dict], list[str]]:
    """OKX USDT 무기한 — instruments(계약 목록) + open-interest(전 종목 OI 벌크).

    펀딩비는 종목별 API 만 있어서 여기서는 목록만 만들고, 실제 가격 매칭이 끝난 뒤
    알파코인과 겹치는 종목에만 따로 조회한다(fetch_okx_funding).
    """
    inst = (_get_json(OKX_INSTRUMENTS, timeout=30) or {}).get("data") or []
    oi_map: dict[str, float] = {}
    try:
        oi_rows = (_get_json(OKX_OI, timeout=25) or {}).get("data") or []
        for r in oi_rows:
            oi_map[str(r.get("instId") or "")] = _f(r.get("oiUsd"))
    except Exception as exc:  # noqa: BLE001
        print(f"  OKX OI 조회 실패: {exc}", file=sys.stderr)
    out, ids = [], []
    for c in inst:
        inst_id = str(c.get("instId") or "")
        if not inst_id.endswith("-USDT-SWAP"):
            continue
        if str(c.get("state") or "live") != "live":
            continue
        base = inst_id.split("-")[0].upper()
        out.append({"ex": "okx", "sym": base, "contract": inst_id,
                    "rate": None, "interval_h": 8.0,
                    "oi_usd": oi_map.get(inst_id, 0.0), "price": 0.0})
        ids.append(inst_id)
    return out, ids


def fetch_okx_funding(inst_ids: list[str], workers: int = 5) -> dict[str, tuple[float, float]]:
    """OKX 종목별 펀딩비·주기(시간) — 알파코인과 겹치는 종목만."""
    def one(inst_id: str):
        try:
            d = (_get_json(OKX_FUNDING.format(inst=inst_id), timeout=15, retries=1) or {}).get("data") or []
            if not d:
                return inst_id, None
            r = d[0]
            rate = _f(r.get("fundingRate"))
            try:
                nxt = int(r.get("nextFundingTime") or 0)
                now = int(r.get("fundingTime") or 0)
                cur = int(r.get("ts") or 0)
                base = nxt - now if nxt > now else None
                if not base or base <= 0:
                    base = nxt - cur if nxt > cur else 8 * 3600 * 1000
                hours = base / 3_600_000
                if hours <= 0 or hours > 24:
                    hours = 8.0
            except Exception:  # noqa: BLE001
                hours = 8.0
            return inst_id, (rate, hours)
        except Exception:  # noqa: BLE001
            return inst_id, None

    out: dict[str, tuple[float, float]] = {}
    if not inst_ids:
        return out
    with ThreadPoolExecutor(max_workers=workers) as ex:
        for inst_id, val in ex.map(one, inst_ids):
            if val:
                out[inst_id] = val
    return out


def fetch_okx_mark_prices(inst_ids: list[str]) -> dict[str, float]:
    """OKX 종목별 mark price — 매칭 확인용. /market/tickers(SWAP) 한 번으로 전 종목."""
    try:
        rows = (_get_json("https://www.okx.com/api/v5/market/tickers?instType=SWAP",
                          timeout=25) or {}).get("data") or []
        return {str(r.get("instId") or ""): _f(r.get("last")) for r in rows}
    except Exception as exc:  # noqa: BLE001
        print(f"  OKX 시세 조회 실패: {exc}", file=sys.stderr)
        return {}


# ---------------------------------------------------------------- OI 24시간 변화율 캐시
def load_cache() -> dict[str, list]:
    if not CACHE.exists():
        return {}
    try:
        raw = json.loads(CACHE.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def save_cache(data: dict[str, list], now_ts: float) -> None:
    cut = now_ts - CACHE_KEEP_H * 3600
    out: dict[str, list] = {}
    for key, pts in data.items():
        keep = []
        seen_hours = set()
        last_old = None
        for p in sorted((p for p in pts if isinstance(p, list) and len(p) == 2), key=lambda x: x[0]):
            ts, oi = int(p[0]), float(p[1])
            if ts < cut or oi <= 0:
                continue
            hour = ts // 3600
            if ts >= now_ts - 30 * 3600:
                if hour in seen_hours:      # 같은 시간대 값은 마지막 것만
                    keep = [k for k in keep if k[0] // 3600 != hour]
                seen_hours.add(hour)
                keep.append([ts, round(oi, 2)])
            else:                           # 30시간 넘은 값은 6시간에 하나만
                slot = ts // (6 * 3600)
                if slot != last_old:
                    keep.append([ts, round(oi, 2)])
                    last_old = slot
        if keep:
            out[key] = keep
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    CACHE.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


def add_point(cache: dict[str, list], key: str, ts: float, oi_usd: float) -> None:
    if oi_usd <= 0:
        return
    pts = cache.setdefault(key, [])
    pts.append([int(ts), round(float(oi_usd), 2)])


def oi_change_24h(cache: dict[str, list], key: str, now_ts: float) -> float | None:
    pts = cache.get(key) or []
    if len(pts) < 2:
        return None
    now_oi = max(pts, key=lambda p: p[0])[1]
    best, best_gap = None, None
    for ts, oi in pts:
        age_h = (now_ts - ts) / 3600.0
        if OI_MIN_AGE_H <= age_h <= OI_MAX_AGE_H and oi > 0:
            gap = abs(age_h - OI_LOOKBACK_H)
            if best_gap is None or gap < best_gap:
                best, best_gap = oi, gap
    if not best or best <= 0 or now_oi <= 0:
        return None
    return round((now_oi / best - 1) * 100, 2)


def needs_seed(cache: dict[str, list], key: str, now_ts: float) -> bool:
    """24시간 전과 비교할 값이 없으면 True(첫 배포·장기 중단 뒤)."""
    pts = [p for p in (cache.get(key) or []) if isinstance(p, list) and len(p) == 2]
    for ts, oi in pts:
        age_h = (now_ts - ts) / 3600.0
        if OI_MIN_AGE_H <= age_h <= OI_MAX_AGE_H and oi > 0:
            return False
    return True


def seed_gate(cache: dict[str, list], contracts: list[str], now_ts: float,
              workers: int = 4) -> int:
    """Gate contract_stats(1시간봉)로 최근 24시간 OI 를 캐시에 채운다."""
    def one(name: str):
        url = ("https://api.gateio.ws/api/v4/futures/usdt/contract_stats"
               f"?contract={name}&interval=1h&limit=25")
        try:
            rows = _get_json(url, timeout=20, retries=1) or []
        except Exception:  # noqa: BLE001
            return name, []
        pts = []
        for r in rows:
            # contract_stats 의 open_interest_usd 는 롱+숏을 합친 값(현재값 position_size 의 2배)이라
            # 현재값(계약수 × 승수 × 가격)과 같은 잣대가 되도록 2로 나눈다.
            oi = _f(r.get("open_interest_usd")) / 2.0
            ts = int(_f(r.get("time")))
            if oi > 0 and ts > 0:
                pts.append([ts, round(oi, 2)])
        return name, pts

    filled = 0
    with ThreadPoolExecutor(max_workers=workers) as ex:
        for name, pts in ex.map(one, contracts):
            if pts:
                have = {p[0] for p in cache.get("gate:" + name, [])}
                merged = list(cache.get("gate:" + name, [])) + [p for p in pts if p[0] not in have]
                cache["gate:" + name] = merged
                filled += 1
    return filled


def seed_okx(cache: dict[str, list], ccys: list[str], now_ts: float, workers: int = 4) -> int:
    """OKX rubik open-interest-volume(1시간봉)로 코인별 OI 히스토리를 채운다.

    rubik 은 같은 코인의 OKX 선물 전체를 합친 값이라, USDT 무기한 하나만 상장된 알파코인은
    사실상 그 계약의 OI 와 같다. 그래서 캐시 키는 `okx:<ccy>` 가 아니라 계약 id 대신 ccy 로 둔다.
    """
    def one(ccy: str):
        url = ("https://www.okx.com/api/v5/rubik/stat/contracts/open-interest-volume"
               f"?ccy={ccy}&period=1H")
        try:
            rows = (_get_json(url, timeout=20, retries=1) or {}).get("data") or []
        except Exception:  # noqa: BLE001
            return ccy, []
        pts = []
        for r in rows:
            try:
                ts = int(int(r[0]) / 1000)
                oi = _f(r[1])
            except Exception:  # noqa: BLE001
                continue
            if oi > 0 and ts > 0:
                pts.append([ts, round(oi, 2)])
        return ccy, pts

    filled = 0
    with ThreadPoolExecutor(max_workers=workers) as ex:
        for ccy, pts in ex.map(one, ccys):
            if pts:
                key = "okx:" + ccy
                have = {p[0] for p in cache.get(key, [])}
                cache[key] = list(cache.get(key, [])) + [p for p in pts if p[0] not in have]
                filled += 1
    return filled


# ---------------------------------------------------------------- 매칭·판정
def _match_price(fut_price: float, ref_prices: list[float]) -> float | None:
    """선물 가격이 알파 현물가와 같은 코인인지 배수로 확인. 맞으면 배수(1·1000 등)를 돌려준다."""
    for mult in (1, 1000, 10000, 100000, 1000000):
        for ref in ref_prices:
            if ref <= 0:
                continue
            ratio = fut_price / (ref * mult)
            if PRICE_MIN_RATIO <= ratio <= PRICE_MAX_RATIO:
                return mult
    return None


def judge(funding8h: float | None, oi_chg: float | None, oi_usd: float) -> str | None:
    if funding8h is None or oi_chg is None or (oi_usd or 0) < MIN_OI_USD:
        return None
    for rule in RULES:
        if funding8h <= rule["funding_max"] and oi_chg >= rule["oi_min"]:
            return rule["key"]
    return None


def load_prev_squeeze() -> dict[str, dict]:
    """직전 스냅샷의 코인별 squeeze — 모든 거래소 조회가 실패했을 때 쓰는 안전망."""
    path = ROOT / "docs" / "data" / "alpha.json"
    if not path.exists():
        return {}
    try:
        prev = json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}
    out: dict[str, dict] = {}
    for tok in prev.get("tokens") or []:
        sq = tok.get("squeeze")
        if isinstance(sq, dict):
            out[f"{tok.get('symbol')}|{tok.get('contract')}"] = sq
    return out


def attach(tokens: list[dict], now: datetime | None = None, seed: bool = True,
           verbose: bool = True) -> dict:
    """토큰 목록에 squeeze 필드를 붙이고 통계를 돌려준다."""
    now = now or datetime.now(tz=timezone.utc)
    now_ts = now.timestamp()
    cache = load_cache()

    # 알파코인: 심볼 → [(토큰, 기준가)]
    by_sym: dict[str, list[tuple[dict, float]]] = {}
    for t in tokens:
        sym = str(t.get("symbol") or "").upper()
        price = _f(t.get("price"))
        if sym and price > 0:
            by_sym.setdefault(sym, []).append((t, price))

    stats = {"venues": {}, "matched": {}, "squeeze": 0, "futures_tokens": 0, "seeded": {}}
    rows: list[dict] = []

    for fn, name in ((fetch_gate, "gate"), (fetch_bitget, "bitget")):
        try:
            got = fn()
        except Exception as exc:  # noqa: BLE001
            print(f"  {VENUE_LABEL[name]} 선물 조회 실패(건너뜀): {exc}", file=sys.stderr)
            got = []
        stats["venues"][name] = len(got)
        rows.extend(got)

    try:
        okx_rows, _ = fetch_okx()
    except Exception as exc:  # noqa: BLE001
        print(f"  OKX 선물 조회 실패(건너뜀): {exc}", file=sys.stderr)
        okx_rows = []
    stats["venues"]["okx"] = len(okx_rows)
    rows.extend(okx_rows)

    # 심볼 매칭 + 가격 검증
    matched: dict[str, dict] = {}   # "ex:contract" → row(토큰·배수 추가)
    okx_ids: list[str] = []
    for r in rows:
        sym = r["sym"]
        cands = by_sym.get(sym)
        mult = None
        if cands is None:
            for pre in PREFIXES:            # 1000PEPE · 1MBABYDOGE 같은 단위 계약
                if sym.startswith(pre) and len(sym) > len(pre):
                    cands = by_sym.get(sym[len(pre):])
                    if cands:
                        mult = int(pre)
                        break
                elif pre == "1000000" and sym.startswith("1M") and len(sym) > 2:
                    cands = by_sym.get(sym[2:])
                    if cands:
                        mult = 1000000
                        break
        if not cands:
            continue
        if mult is None:
            if r["ex"] == "okx":
                okx_ids.append(r["contract"])
                continue                      # OKX 가격은 따로 받아 검증
            mult = _match_price(r["price"], [p for _, p in cands])
            if mult is None:
                continue
        r["mult"] = mult
        best = None
        for tok, ref in cands:
            ratio = r["price"] / (ref * mult) if r["price"] > 0 else 1.0
            if PRICE_MIN_RATIO <= ratio <= PRICE_MAX_RATIO:
                best = tok
                break
        if best is None:
            continue
        r["token"] = best
        matched[f"{r['ex']}:{r['contract']}"] = r

    # OKX: 시세로 매칭 검증 + 매칭된 종목만 펀딩비 조회
    if okx_ids:
        prices = fetch_okx_mark_prices(okx_ids)
        for inst_id in okx_ids:
            r = next((x for x in rows if x["ex"] == "okx" and x["contract"] == inst_id), None)
            if not r:
                continue
            px = prices.get(inst_id) or 0.0
            if px <= 0:
                continue
            r["price"] = px
            sym = r["sym"]
            cands = by_sym.get(sym)
            mult = None
            if cands is None:
                for pre in PREFIXES:
                    if sym.startswith(pre) and len(sym) > len(pre):
                        cands = by_sym.get(sym[len(pre):])
                        if cands:
                            mult = int(pre)
                            break
                    elif pre == "1000000" and sym.startswith("1M") and len(sym) > 2:
                        cands = by_sym.get(sym[2:])
                        if cands:
                            mult = 1000000
                            break
            if not cands:
                continue
            if mult is None:
                mult = _match_price(px, [p for _, p in cands])
                if mult is None:
                    continue
            best = None
            for tok, ref in cands:
                ratio = px / (ref * mult) if ref * mult > 0 else 0
                if PRICE_MIN_RATIO <= ratio <= PRICE_MAX_RATIO:
                    best = tok
                    break
            if best is None:
                continue
            r["mult"] = mult
            r["token"] = best
            matched[f"okx:{inst_id}"] = r
        funds = fetch_okx_funding(list({r["contract"] for r in matched.values() if r["ex"] == "okx"}))
        for key, r in matched.items():
            if r["ex"] == "okx" and r["contract"] in funds:
                r["rate"], r["interval_h"] = funds[r["contract"]]

    # 거래소별 매칭 수
    for key in matched:
        ex = key.split(":", 1)[0]
        stats["matched"][ex] = stats["matched"].get(ex, 0) + 1

    # OI 24h 비교용 캐시 — 없는 거래소는 히스토리로 한 번 채운다
    if seed:
        gate_need = [r["contract"] for r in matched.values()
                     if r["ex"] == "gate" and needs_seed(cache, "gate:" + r["contract"], now_ts)]
        if gate_need:
            n = seed_gate(cache, gate_need[:400], now_ts)
            stats["seeded"]["gate"] = n
            if verbose:
                print(f"  Gate OI 히스토리 시드 {n}종목")
        okx_need = sorted({r["sym"] for r in matched.values()
                           if r["ex"] == "okx" and needs_seed(cache, "okx:" + r["sym"], now_ts)})
        if okx_need:
            n = seed_okx(cache, okx_need[:400], now_ts)
            stats["seeded"]["okx"] = n
            if verbose:
                print(f"  OKX OI 히스토리 시드 {n}종목")

    # 코인별로 모아 판정
    per_token: dict[int, list[dict]] = {}
    for r in matched.values():
        key = ("gate:" + r["contract"]) if r["ex"] == "gate" else (
              "bitget:" + r["contract"] if r["ex"] == "bitget" else "okx:" + r["sym"])
        add_point(cache, key, now_ts, r["oi_usd"])
        chg = oi_change_24h(cache, key, now_ts)
        funding8h = (r["rate"] * 100 * (8.0 / r["interval_h"])) if r["rate"] is not None else None
        hit = judge(funding8h, chg, r["oi_usd"])
        venue = {
            "ex": r["ex"],
            "funding8h": round(funding8h, 4) if funding8h is not None else None,
            "interval": round(r["interval_h"], 2),
            "oiUsd": round(r["oi_usd"], 0),
            "oiChg24h": chg,
            "hit": bool(hit),
            "rule": hit,
        }
        per_token.setdefault(id(r["token"]), []).append(venue)

    caught = []
    for tok_id, venues in per_token.items():
        tok = next(r["token"] for r in matched.values() if id(r["token"]) == tok_id)
        venues.sort(key=lambda v: (-(v["oiUsd"] or 0), VENUE_ORDER.get(v["ex"], 9)))
        hits = [v for v in venues if v["hit"]]
        ref = (sorted(hits, key=lambda v: -(v["oiUsd"] or 0)) or
               [v for v in venues if v["oiChg24h"] is not None] or venues)[0]
        tok["squeeze"] = {
            "src": ref["ex"],
            "venue": VENUE_LABEL.get(ref["ex"], ref["ex"]),
            "funding8h": ref["funding8h"],
            "interval": ref["interval"],
            "oiUsd": ref["oiUsd"],
            "oiChg24h": ref["oiChg24h"],
            "hit": bool(hits),
            "rule": ref["rule"] if ref["hit"] else None,
            "venues": venues,
            "asOf": now.isoformat(timespec="seconds").replace("+00:00", "Z"),
        }
        stats["futures_tokens"] += 1
        if hits:
            stats["squeeze"] += 1
            caught.append({
                "symbol": tok.get("symbol"), "name": tok.get("name"),
                "src": ref["ex"], "funding8h": ref["funding8h"],
                "oiChg24h": ref["oiChg24h"], "oiUsd": ref["oiUsd"], "rule": ref["rule"],
            })

    # 매칭 안 된 코인은 필드를 남기지 않는다(직전 스냅샷 값이 남아 있으면 지운다).
    # 단, 거래소를 **하나도** 못 읽었을 때(네트워크·차단 장애)는 직전 값을 그대로 둔다 —
    # 수집기가 죽었다고 해서 사이트에서 기능이 사라지면 안 되므로.
    if not matched:
        prev_sq = load_prev_squeeze()
        kept = 0
        for t in tokens:
            key = f"{t.get('symbol')}|{t.get('contract')}"
            if key in prev_sq:
                t["squeeze"] = prev_sq[key]
                kept += 1
        if kept:
            print(f"  선물 API 전부 실패 — 직전 스냅샷 스퀴즈 {kept}종목 유지", file=sys.stderr)
            stats["futures_tokens"] = kept
            stats["squeeze"] = sum(1 for t in tokens
                                   if isinstance(t.get("squeeze"), dict) and t["squeeze"].get("hit"))
    else:
        for t in tokens:
            if not isinstance(t.get("squeeze"), dict):
                t.pop("squeeze", None)

    save_cache(cache, now_ts)
    caught.sort(key=lambda c: -(c["oiChg24h"] or 0))
    stats["caught"] = caught
    stats["neg_funding"] = sorted(
        [{"symbol": t.get("symbol"), "src": t["squeeze"]["src"],
          "funding8h": t["squeeze"]["funding8h"], "oiChg24h": t["squeeze"]["oiChg24h"]}
         for t in tokens if isinstance(t.get("squeeze"), dict)
         and t["squeeze"].get("funding8h") is not None and t["squeeze"]["funding8h"] < 0],
        key=lambda x: x["funding8h"])[:10]
    return stats


if __name__ == "__main__":
    seed = "--seed" in sys.argv
    data = json.loads((ROOT / "docs" / "data" / "alpha.json").read_text(encoding="utf-8"))
    st = attach(data.get("tokens") or [], seed=seed)
    print("거래소별 선물 종목:", st["venues"])
    print("알파코인 매칭:", st["matched"], "· 선물 상장 코인", st["futures_tokens"])
    print("스퀴즈 포착:", st["squeeze"], "종목")
    for c in st["caught"]:
        print(f"  ⚡ {c['symbol']:<10} {c['src']:<6} 펀딩 {c['funding8h']:+.4f}% · OI 24h {c['oiChg24h']:+.2f}% · OI ${c['oiUsd']/1e6:.1f}M [규칙 {c['rule']}]")
    print("마이너스 펀딩 상위:", [(x["symbol"], x["src"], x["funding8h"], x["oiChg24h"]) for x in st["neg_funding"]])
