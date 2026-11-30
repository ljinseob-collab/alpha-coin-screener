#!/usr/bin/env python3
"""바이낸스 알파코인 스크리너 데이터 수집기.

바이낸스 알파 공개 API에서 토큰 목록을 받아
  - 유통비율(circulatingSupply / totalSupply), 상장 경과일, 개당 가격, 거래량/시총
으로 필터·점수를 계산해 docs/data/alpha.json 을 만든다.
점수 로직은 docs/app.js 의 computeToken 과 같은 공식이며, 이 파일이 단일 소스다.

사용:
  python scripts/update_data.py            # 실제 API 호출
  python scripts/update_data.py --input raw.json   # 저장된 응답으로 오프라인 생성
"""
from __future__ import annotations

import argparse
import io
import json
import math
import re
import sys
import time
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
KST = timezone(timedelta(hours=9))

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


def build(raw: list[dict], now: datetime, fetch_icons: bool = True) -> dict:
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
        },
        "tokens": tokens,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", help="저장된 API 응답 JSON (오프라인 생성용)")
    ap.add_argument("--no-icons", action="store_true", help="아이콘 내려받기 생략")
    args = ap.parse_args()

    if args.input:
        raw = json.loads(Path(args.input).read_text(encoding="utf-8"))
        raw = raw.get("data", raw)
    else:
        print("바이낸스 알파 API 호출 중…")
        raw = fetch()

    now = datetime.now(tz=timezone.utc)
    out = build(raw, now, fetch_icons=not args.no_icons)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    m = out["meta"]
    print(f"저장 완료: {OUT} ({OUT.stat().st_size / 1024:.1f} KB)")
    icons = sum(1 for t in out["tokens"] if t["icon"])
    print(f"아이콘 확보 {icons}/{out['meta']['count']}")
    print(f"활성 {m['count']}종목 · 핵심 기준(1B 환산) {m['core']} · 여유 기준 {m['loose']} · "
          f"핵심+실제가격 {m['core_both']} (실제가격만 {m['core_real']}) · "
          f"BSC {m['bsc']} · 평균 유통비율 {(m['avg_ratio'] or 0) * 100:.1f}%")
    for t in out["tokens"][:10]:
        print(f"  {t['rank']:>2}. {t['symbol']:<8} {t['score']['total']:>5.1f}점 "
              f"(신규 {t['score']['new']:.0f}/유통 {t['score']['float']:.0f}/가격 {t['score']['price']:.0f}"
              f"+가점 {t['score']['bonus']}) 유통 {(t['ratio'] or 0) * 100:.1f}% "
              f"1B환산 ${t['eqPrice1B'] or 0:.4g} (실제 ${t['price']:.4g})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
