#!/usr/bin/env python3
"""개별 코인 페이지(/coin/{SYMBOL}/)와 docs/sitemap.xml 생성기.

검색엔진에서 "EVAA 코인 전망", "STRN 유통량", "QAIT 시총" 같은 롱테일로 들어오는
사람을 받기 위한 정적 페이지를 docs/data/alpha.json 스냅샷으로 만든다.
(2026-12-12 인기 경제·코인 블로그 벤치마킹 보고서 '실험 D')

- 대상: 활성 코인 중 유동성 $50,000 이상이거나 핵심 기준(유통비율 25% 이하 + 1B 환산 $0.20 이하)을 통과한 코인
- 만드는 것: docs/coin/{SYMBOL}/index.html, docs/coin/index.html(전체 코인 색인), docs/coin/page.css, docs/sitemap.xml
- 숫자·신호 규칙은 화면(docs/app.js)과 스크립트(scripts/update_data.py)의 것을 그대로 가져다 쓴다.

2026-12-24: 활성 목록에서 빠지거나 조건 밖으로 밀린 코인의 페이지를 **삭제하지 않는다**.
(구글 서치콘솔 404 보고 — MAT·GUA·OBT·XCX·GAIN·POP·NES·EVAA)
- changes.json removed 에 있으면: '⚠️ 바이낸스 알파 이탈 (비활성)' 상태 안내 페이지(HTTP 200)
- 활성 목록에는 있으나 유동성·핵심 기준 밖이면: 일반 페이지에 'ℹ️ 현재 스크리너 조건 제외' 배너
- sitemap.xml 에는 활성(조건 통과) 코인만 넣고, 비활성 페이지는 색인(index)은 허용한 채 색인 페이지 하단에 모아 둔다.

2026-12-28: 애드센스 통과 우선 — 개별 페이지 전체 색인을 멈추고 핵심 신호 코인만 색인한다.
- index,follow + sitemap.xml 포함: 🟢 매수검토 추천점수 상위 INDEX_BUY_TOP(40)개 · 🔥 추격금지 전체 · ⚡ 스퀴즈 포착(squeeze.hit) 전체
- 나머지(관망·주의·하위 매수검토·조건 제외·이탈) 페이지는 HTTP 200 그대로 두고 <meta name="robots" content="noindex,follow">만 넣는다.
- /coin/ 전체 색인 페이지와 / 루트는 기존처럼 색인 허용. ?coin= 쿼리 URL 은 / 의 canonical 이 / 로 향한다.

사용:
  python scripts/build_coin_pages.py                # docs/data/alpha.json 으로 생성
  python scripts/build_coin_pages.py --check        # 생성 결과만 확인(파일 쓰기 없음)
update_data.py 실행 끝에서 자동으로 호출되므로, 6시간 크론이 돌 때마다 최신 수치로 다시 만들어진다.
"""
from __future__ import annotations

import argparse
import html
import json
import math
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from update_data import is_stock_coin, num, signal_key  # noqa: E402  (화면과 같은 신호 규칙)

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"
ALPHA = DOCS / "data" / "alpha.json"
COIN_DIR = DOCS / "coin"
SITEMAP = DOCS / "sitemap.xml"
INDEX = DOCS / "index.html"           # 메인 페이지의 '주요 코인 분석 바로가기' 블록을 갱신
MARK_S = "<!-- coin-links:start -->"
MARK_E = "<!-- coin-links:end -->"

SITE = "https://alpha.mohading.com"
SITE_NAME = "모하딩 알파코인"
CSS_V = "20261224b"
# 2026-12-24 GSC 404로 삭제됐던 페이지 복구 시드 — 한 번 만들면 docs/coin/{SYM}/ 디렉터리가 남아 계속 유지된다.
RESTORE_SYMBOLS = ("MAT", "GUA", "OBT", "XCX", "GAIN", "POP", "NES", "EVAA")
REF_WEB3_URL = "https://web3.binance.com/m/referral?ref=FJ42B7BW"
BLOG_POSTS = (
    ("https://mohading.tistory.com/68", "바이낸스 알파코인 수익 인증 (+7,010%)"),
    ("https://mohading.tistory.com/70", "알파코인 손실 인증 (−99.97%)"),
    ("https://mohading.tistory.com/74", "EVAA +1,632% 매도 결산"),
)

MIN_LIQ = 50_000            # 페이지를 만드는 유동성 하한
CORE_RATIO, CORE_EQ = 0.25, 0.20   # 핵심 기준(유통비율·1B 환산가)
INDEX_BUY_TOP = 40          # 🟢 매수검토 중 색인 허용할 추천점수 상위 개수 (2026-12-28)
SIGNAL_LBL = {"buy": "🟢 매수검토", "watch": "🟡 관망", "chase": "🔥 추격금지", "careful": "⛔ 주의"}
CHAIN_LBL = {"BSC": "BSC(BNB 체인)", "ETH": "이더리움", "SOL": "솔라나", "BASE": "Base"}

CEX_LBL = (
    ("upbit", "업비트"), ("bithumb", "빗썸"), ("coinone", "코인원"),
    ("binance", "바이낸스"), ("okx", "OKX"), ("bybit", "바이비트"),
    ("bitget", "비트겟"), ("coinbase", "코인베이스"), ("gate", "게이트"), ("mexc", "MEXC"),
)
MODE_LBL = {"spot": "현물", "perp": "선물"}
SIM_RE = re.compile(r"^[A-Za-z0-9]{1,20}$")
SUB = "₀₁₂₃₄₅₆₇₈₉"


# ---------------------------------------------------------------- 숫자 포맷(docs/app.js 와 같게)
def fmt_price(p) -> str:
    if p is None:
        return "–"
    p = float(p)
    if p == 0:
        return "$0"
    if p >= 1:
        return "$" + f"{p:,.2f}"
    if p < 0.0001:
        s = f"{p:.12f}"
        m = re.match(r"^0\.(0+)(\d+)", s)
        if m:
            zeros = len(m.group(1))
            digits = m.group(2).rstrip("0")[:4]
            return "$0.0" + "".join(SUB[int(d)] for d in str(zeros)) + digits
    s = f"{p:.4g}"
    if "e" in s:
        s = f"{p:.8f}"
    s = s.rstrip("0").rstrip(".")
    return "$" + s


def fmt_usd(v) -> str:
    if v is None:
        return "–"
    v = float(v)
    a = abs(v)
    if a >= 1e9:
        return f"${v / 1e9:.2f}B"
    if a >= 1e8:
        return f"${v / 1e6:.0f}M"
    if a >= 1e6:
        return f"${v / 1e6:.1f}M"
    if a >= 1e3:
        return f"${v / 1e3:.1f}K"
    if a >= 1:
        return f"${v:.0f}"
    return f"${v:.2f}"


def fmt_num(v) -> str:
    if v is None:
        return "–"
    a = abs(float(v))
    if a >= 1e9:
        return f"{v / 1e9:.2f}B"
    if a >= 1e6:
        return f"{v / 1e6:.2f}M"
    if a >= 1e3:
        return f"{v / 1e3:.1f}K"
    return f"{int(v):,}" if float(v).is_integer() else f"{v}"


def fmt_turnover(v) -> str:
    if v is None:
        return "–"
    n = float(v)
    if n >= 100:
        return f"{round(n)}x"
    if n >= 10:
        return f"{n:.0f}x"
    if n >= 0.1:
        return f"{n:.1f}x"
    return "<0.1x" if n > 0 else "0x"


def pct1(v) -> str:
    if v is None:
        return "–"
    s = f"{float(v):.1f}"
    if s == "30.0" and round(float(v), 1) == 30 and float(v) != 30:
        return f"{float(v):.3f}".rstrip("0").rstrip(".")
    return s


def fmt_chg(v) -> str:
    if v is None:
        return "–"
    n = float(v)
    return ("+" if n >= 0 else "−") + f"{abs(n):.2f}%"


# ---------------------------------------------------------------- 신호·점수 계산
def eq1b(t: dict):
    if t.get("eqPrice1B") is not None:
        return num(t["eqPrice1B"])
    if not t.get("totalSupply"):
        return None
    return num(t.get("price")) * (num(t["totalSupply"]) / 1e9)


def turnover(t: dict):
    if t.get("turnoverRatio") is not None:
        return num(t["turnoverRatio"])
    liq = num(t.get("liquidity"))
    return num(t.get("volume24h")) / liq if liq > 0 else None


def _round_half_up(x: float) -> int:
    return int(math.floor(x + 0.5))


def combo_ok(t: dict) -> bool:
    """'✨ 통합 추천' 조건 — docs/app.js comboOk 와 같은 규칙."""
    if is_stock_coin(t):
        return False
    if any((a or {}).get("type") == "delist" for a in t.get("announcements") or []):
        return False
    if num(t.get("liquidity")) < 100_000:
        return False
    if num(t.get("volume24h")) < 50_000:
        return False
    tr = turnover(t)
    if tr is None or tr < 0.2:
        return False
    if num(t.get("change24h")) >= 25:
        return False
    return True


def combo_parts(t: dict) -> dict:
    """추천점수 + v2 가감점 = ✨ 통합점수 — docs/app.js comboParts 와 같은 규칙."""
    bonus, why = 0, []
    hv = t.get("holderChangePct")
    if hv is not None:
        if hv >= 5:
            bonus += 6
            why.append(f"👥 홀더 +{hv:.1f}%")
        elif hv > 0:
            bonus += 4
            why.append(f"👥 홀더 +{hv:.1f}%")
    vv = t.get("volChangePct")
    if vv is not None:
        if vv >= 50:
            bonus += 6
            why.append(f"📊 거래량 +{_round_half_up(vv)}%")
        elif vv > 0:
            bonus += 4
            why.append(f"📊 거래량 +{_round_half_up(vv)}%")
    tr = turnover(t)
    if tr is not None:
        if 0.2 <= tr <= 3:
            bonus += 4
            why.append(f"🔄 회전 {fmt_turnover(tr)}")
        elif tr > 3:
            bonus += 2
            why.append(f"🔄 회전 {fmt_turnover(tr)} (과열)")
    if num(t.get("liquidity")) >= 300_000:
        bonus += 4
        why.append("💧 유동성 탄탄")
    sig = signal_key(t)
    if sig == "buy":
        bonus += 6
        why.append("🟢 매수검토")
    elif sig in ("chase", "careful"):
        bonus -= 4
        why.append(f"{SIGNAL_LBL[sig]} −4")
    total = round(num((t.get("score") or {}).get("total")) + bonus, 1)
    return {"total": total, "bonus": bonus, "why": why}


def signal_reasons(t: dict) -> list[str]:
    """신호 판정 이유를 사람이 읽는 문장으로 — docs/app.js getTradePlan 의 why 를 옮긴 것."""
    key = signal_key(t)
    liq = num(t.get("liquidity"))
    chg = num(t.get("change24h"))
    stock = is_stock_coin(t)
    mcap = num(t.get("marketCap"))
    eq = eq1b(t)
    ratio = t.get("ratio")
    cg_ratio = t.get("cgRatio")
    ratio_pct = None if ratio is None else num(ratio) * 100
    cg_pct = None if cg_ratio is None else num(cg_ratio) * 100
    eff = max([v for v in (ratio_pct, cg_pct) if v is not None], default=None)
    vm = num(t.get("volMcap")) or (num(t.get("volume24h")) / mcap if mcap > 0 else 0)
    delist = any((a or {}).get("type") == "delist" for a in t.get("announcements") or [])
    out: list[str] = []

    if delist:
        out.append("바이낸스가 제거(상장폐지) 예고 공지를 냈습니다. 거래 중단·가격 급락 위험이 있어 매수 판정에서 뺍니다.")
    if not stock and liq < 100_000:
        out.append(f"유동성 {fmt_usd(liq)} — $100,000 미만이라 슬리피지 부담이 커서 진입을 피하는 구간입니다.")

    if key == "careful":
        return out
    if key == "chase":
        out.append(f"24시간 {fmt_chg(chg)} 급등 구간입니다. 추격 매수 대신 눌림목을 기다리는 자리로 봅니다.")
        return out

    if stock or liq >= 300_000:
        if vm >= 0.3 and -5 <= chg < 20:
            out.append(f"거래량 유입/돌파 — 24시간 거래량이 시총의 {vm * 100:.0f}%이고 변동은 {fmt_chg(chg)}입니다.")
        if -15 <= chg < 10 and eff is not None and eff <= 30 and eq is not None and eq <= 0.2:
            src = f"유통비율 {pct1(eff)}%"
            if cg_pct is not None and cg_pct > (ratio_pct or 0) + 0.05:
                src = f"유통비율 CMC {pct1(ratio_pct)}% · CoinGecko {pct1(cg_pct)}%"
            out.append(f"조용한 매집/조정 — {src}, 1B 환산가 {fmt_price(eq)}, 변동 {fmt_chg(chg)}로 저유통·저가격 조건 안에 있습니다.")
        if chg <= -15 and (stock or liq >= 500_000):
            out.append(f"급락 후 안정 — 24시간 {fmt_chg(chg)}. 지지를 확인한 뒤 소액 분할하는 자리로 봅니다.")
        if key == "buy":
            if not stock:
                out.append(f"유동성 {fmt_usd(liq)} — $300,000 이상이라 슬리피지 부담이 작은 편입니다.")
        else:
            if (ratio_pct is not None and ratio_pct <= 30 and cg_pct is not None and cg_pct > 30
                    and -15 <= chg < 10 and eq is not None and eq <= 0.2):
                out.append(f"바이낸스(CMC) 유통은 {pct1(ratio_pct)}%지만 CoinGecko 유통이 {pct1(cg_pct)}%로 30%를 넘어, 매집 신호에서 뺐습니다.")
            out.append("뚜렷한 진입 신호가 없는 상승·횡보 구간이라 관망으로 표시합니다.")
    else:
        out.append(f"유동성 {fmt_usd(liq)} ($100K~$300K) — 얇아서 관망으로 표시합니다.")
    return out


# ---------------------------------------------------------------- 페이지 내용
def pick_coins(tokens: list[dict]) -> list[dict]:
    """페이지를 만들 코인 — 유동성 $50K 이상 또는 핵심 기준 통과. 같은 심볼은 유동성 큰 쪽만."""
    chosen: dict[str, dict] = {}
    for t in tokens:
        sym = str(t.get("symbol") or "").strip()
        if not SIM_RE.match(sym):
            continue                      # 한글·공백·기호 심볼은 URL 로 쓰기 나빠서 제외
        liq = num(t.get("liquidity"))
        eq = eq1b(t)
        ratio = t.get("ratio")
        core = ratio is not None and eq is not None and num(ratio) <= CORE_RATIO and eq <= CORE_EQ
        if liq < MIN_LIQ and not core:
            continue
        key = sym.upper()
        prev = chosen.get(key)
        if prev is None or num(t.get("liquidity")) > num(prev.get("liquidity")):
            chosen[key] = t
    return sorted(chosen.values(), key=lambda t: t["symbol"].upper())


def index_symbols(coins: list[dict]) -> set[str]:
    """검색 색인(index,follow)과 sitemap.xml 에 넣을 핵심 코인 심볼 (2026-12-28).

    애드센스·GSC 의 저가치 템플릿 페이지 신호를 줄이기 위해 활성 코인 전체(251개)가 아니라
    신호가 있는 코인만 색인한다.
      - 🟢 매수검토 중 추천점수 상위 INDEX_BUY_TOP(40)개 (동점은 심볼순)
      - 🔥 추격금지 전체
      - ⚡ 선물 숏 스퀴즈 징후(squeeze.hit) 전체
    나머지 페이지는 그대로 HTTP 200 으로 서비스하되 robots meta 만 noindex,follow 로 바꾼다.
    """
    buys = sorted((t for t in coins if signal_key(t) == "buy"),
                  key=lambda t: (-num((t.get("score") or {}).get("total")), t["symbol"].upper()))
    keep = {t["symbol"].upper() for t in buys[:INDEX_BUY_TOP]}
    for t in coins:
        if signal_key(t) == "chase" or (t.get("squeeze") or {}).get("hit"):
            keep.add(t["symbol"].upper())
    return keep


def chain_text(t: dict) -> str:
    chain = str(t.get("chain") or "")
    return CHAIN_LBL.get(chain, chain or "체인 정보 없음")


def days_text(t: dict) -> str:
    """경과일 — 재상장(체인 마이그레이션) 코인은 최초 상장일 기준으로 보여 준다(2026-12-12)."""
    relist = t.get("relistDays") or 0
    d = t.get("firstDays") if relist and t.get("firstDays") is not None else t.get("days")
    if d is None:
        return ""
    base = f"상장 {int(d)}일 차" if d < 400 else f"상장 {int(d)}일"
    if relist:
        base = f"최초 {'상장'} {int(d)}일 차 · 알파 재상장 {int(t.get('days') or 0)}일"
    return base


def exchange_rows(t: dict) -> list[tuple[str, str]]:
    ex = t.get("exchanges") or {}
    rows = []
    for key, label in CEX_LBL:
        modes = ex.get(key)
        if not modes:
            continue
        txt = "·".join(MODE_LBL.get(m, m) for m in modes)
        rows.append((label, txt))
    return rows


def stat_cells(t: dict) -> list[tuple[str, str, str]]:
    ratio = t.get("ratio")
    cg = t.get("cgRatio")
    gap = t.get("gapRatio")
    ratio_txt = "–" if ratio is None else pct1(num(ratio) * 100) + "%"
    ratio_sub = "바이낸스(CMC) 기준"
    if ratio is not None and cg is not None and abs(num(cg) * 100 - num(ratio) * 100) >= 0.05:
        ratio_sub = f"CMC {pct1(num(ratio) * 100)}% · CoinGecko {pct1(num(cg) * 100)}%"
        if num(ratio) >= num(cg):
            ratio_sub += " · 바이낸스가 더 큼(감점 없음)"
    elif gap:
        ratio_sub = f"CMC 기준 · 괴리 {pct1(num(gap) * 100)}%p"
    eq = eq1b(t)
    combo = combo_parts(t)
    ex = exchange_rows(t)
    return [
        ("현재가", fmt_price(t.get("price")), "개당 가격(USD)"),
        ("24시간 변동", fmt_chg(t.get("change24h")), "직전 스냅샷 대비"),
        ("추천점수", f"{num((t.get('score') or {}).get('total')):.0f}점", "신규성·저유통·저가격·호재 가점"),
        ("✨ 통합점수", f"{combo['total']:.0f}점", "추천점수 + 수급·회전 가감"),
        ("매수 신호", SIGNAL_LBL.get(signal_key(t), "–"), "진입 시점 판정"),
        ("유통비율", ratio_txt, ratio_sub),
        ("1B 환산가", fmt_price(eq), "가격 × 총발행량 ÷ 10억"),
        ("시총", fmt_usd(t.get("marketCap")), "유통량 × 가격"),
        ("FDV", fmt_usd(t.get("fdv")), "총발행량 × 가격"),
        ("유동성", fmt_usd(t.get("liquidity")), "알파 풀 유동성"),
        ("24h 거래량", fmt_usd(t.get("volume24h")), "회전 " + fmt_turnover(turnover(t))),
        ("상장 거래소", f"{len(ex)}곳" if ex else "–", "현물·선물 구분은 아래"),
    ]


def faq_items(t: dict) -> list[tuple[str, str]]:
    sym = t["symbol"].upper()
    name = t.get("name") or sym
    ts = t.get("totalSupply")
    circ = t.get("circulatingSupply")
    ratio = t.get("ratio")
    eq = eq1b(t)
    price = num(t.get("price"))
    liq = num(t.get("liquidity"))

    # 1) 유통량 · 1B 환산 가격
    parts = []
    if ts:
        parts.append(f"총발행량은 {ts:,.0f}개(10억 개 기준 {ts / 1e9:.2f}B)")
    if circ:
        parts.append(f"유통량은 {circ:,.0f}개")
    if ratio is not None:
        parts.append(f"유통비율은 {pct1(num(ratio) * 100)}%")
    if t.get("cgRatio") is not None and ratio is not None and abs(num(t['cgRatio']) * 100 - num(ratio) * 100) >= 0.05:
        cg_pct = pct1(num(t['cgRatio']) * 100)
        if num(ratio) >= num(t['cgRatio']):
            parts.append(f"CoinGecko 기준 유통비율은 {cg_pct}%로 더 작게 잡혀 있습니다(바이낸스가 더 크게 집계한 보수적 값이라 유통량 점수를 깎지 않음)")
        else:
            parts.append(f"CoinGecko 기준 유통비율은 {cg_pct}%로 출처에 따라 차이가 있습니다")
    a1 = (", ".join(parts) + ". ") if parts else ""
    if eq is not None and price > 0:
        mult = eq / price
        a1 += (f"1B(10억 개) 환산 가격은 {fmt_price(eq)}로, 실제 개당 가격 {fmt_price(price)}의 약 {mult:.2f}배입니다. "
               f"총발행량이 {ts / 1e9:.2f}B이기 때문에 발행량이 10억 개인 코인과 같은 잣대로 비교하려고 환산한 값입니다. "
               if ts else f"1B 환산 가격은 {fmt_price(eq)}입니다. ")
        a1 += "이 사이트는 유통비율 25% 이하이면서 1B 환산 가격 $0.20 이하인 코인을 '핵심 기준'으로 봅니다."
    else:
        a1 += "유통량·총발행량이 아직 집계되지 않아 1B 환산 가격을 계산하지 못했습니다."

    # 2) 매수/관망 기준
    key = signal_key(t)
    why = signal_reasons(t)
    a2 = (f"{label_of(t)}의 현재 신호는 {SIGNAL_LBL.get(key, '–')}입니다. " + " ".join(why) + " "
          "판정 기준은 ① 유동성 $100,000 미만이거나 제거 예고면 ⛔ 주의 ② 24시간 +25% 이상 급등이면 🔥 추격금지 "
          "③ 유동성 $300,000 이상에서 거래량 유입·저유통 매집·급락 후 안정 중 하나면 🟢 매수검토, 나머지는 🟡 관망입니다. "
          f"여기에 통합 추천은 회전율 0.2배 이상·24시간 거래량 $50,000 이상 같은 조건을 더 봅니다. "
          f"가격이 계속 움직이므로 판단은 스크리너에서 실시간 값으로 다시 확인하는 것을 권합니다.")

    out = [(f"{sym} 유통량과 1B 환산 가격은?", a1),
           (f"{sym} 지금 매수·관망 기준은?", a2)]
    ex = exchange_rows(t)
    if ex:
        out.append((f"{sym} 상장 거래소는 어디인가요?",
                    f"{label_of(t)}는 " + ", ".join(f"{lbl}({mode})" for lbl, mode in ex)
                    + "에서 거래됩니다. 국내 거래소(업비트·빗썸·코인원)에 있으면 김치 프리미엄과 급등이, "
                      "글로벌 거래소에만 있으면 숏 스퀴즈성 움직임이 나오는 경우가 많아 이 사이트는 상장 거래소를 함께 보여 줍니다."))
    if liq:
        out.append((f"{sym} 유동성과 회전율은?",
                    f"알파 풀 유동성은 {fmt_usd(liq)}입니다. 24시간 거래량은 {fmt_usd(t.get('volume24h'))}로 "
                    f"유동성 대비 회전율은 {fmt_turnover(turnover(t))}입니다. "
                    "$100,000 미만이면 슬리피지가 크고, $300,000 이상이면 소액 분할 매매에 무리가 적은 편으로 봅니다."))
    return out


def related(t: dict, coins: list[dict], n: int = 6) -> list[dict]:
    """같은 체인 → 비슷한 점수 순으로 관련 코인 (내부 링크·크롤 경로)."""
    me = t["symbol"].upper()
    score = num((t.get("score") or {}).get("total"))
    pool = [c for c in coins if c["symbol"].upper() != me]
    same = [c for c in pool if c.get("chain") == t.get("chain")]
    same.sort(key=lambda c: abs(num((c.get("score") or {}).get("total")) - score))
    picked = same[:n // 2]
    rest = [c for c in pool if c not in picked]
    rest.sort(key=lambda c: -num(c.get("liquidity")))
    for c in rest:
        if len(picked) >= n:
            break
        picked.append(c)
    return picked[:n]


def esc(s) -> str:
    return html.escape(str(s), quote=True)


def display_name(t: dict) -> str:
    """이름이 심볼과 같으면(EVAA 등) 이름을 따로 적지 않는다 — 'EVAA (EVAA)' 를 피한다."""
    sym = str(t.get("symbol") or "").upper()
    name = str(t.get("name") or "").strip()
    return "" if name.upper() == sym else name


def label_of(t: dict) -> str:
    sym = str(t.get("symbol") or "").upper()
    name = display_name(t)
    return f"{sym} ({name})" if name else sym


# ---------------------------------------------------------------- 비활성·조건 제외 페이지
def _date10(iso) -> str:
    s = str(iso or "")
    return s[:10] if len(s) >= 10 else ""


def load_changes(docs: Path) -> dict:
    """docs/data/changes.json — 이탈(offline·offsell·완전 제거) 기록. 없으면 빈 dict."""
    p = Path(docs) / "data" / "changes.json"
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}


def removed_by_symbol(changes: dict) -> dict[str, dict]:
    """심볼 → 대표 이탈 기록. 같은 심볼에 여러 계약이 있으면 가장 최근까지 활성이던 쪽."""
    out: dict[str, dict] = {}

    def rank(x: dict) -> tuple:
        return (1 if x.get("removedAt") else 0, str(x.get("removedAt") or ""),
                str(x.get("lastSeenAt") or ""), 0 if x.get("status") == "delisted" else 1)

    for r in (changes.get("removed") or []):
        sym = str(r.get("symbol") or "").upper()
        if not SIM_RE.match(sym):
            continue
        cur = out.get(sym)
        if cur is None or rank(r) > rank(cur):
            out[sym] = r
    return out


def state_banner_offline(rec: dict | None) -> str:
    """이탈(offline·offsell·완전 제거) 코인 상단 배너 — changes.json 에 있는 사실만 적는다."""
    rec = rec or {}
    st = rec.get("statusLabel") or "알파 활성 목록 제외"
    when = _date10(rec.get("removedAt"))
    sub = st + (f" · {when} 이탈" if when else " · 이탈 날짜 확인 불가")
    return ('<div class="state-banner offline" role="status">'
            f'<b>⚠️ 바이낸스 알파 이탈 (비활성)</b><span>{esc(sub)}</span></div>')


def state_banner_excluded() -> str:
    """활성 목록에는 있으나 페이지 생성 기준(유동성 $50K↑ 또는 핵심 기준) 밖인 코인 상단 배너."""
    return ('<div class="state-banner excluded" role="status">'
            '<b>ℹ️ 현재 스크리너 조건 제외</b>'
            '<span>활성 목록에는 있지만 유동성 $50,000 미만이고 핵심 기준(유통비율 25% 이하 · 1B 환산가 $0.20 이하)에 들지 않아 '
            '스크리너 종목 목록에서 빠져 있습니다. 아래 수치는 최신 스냅샷 기준 참고값입니다.</span></div>')


def back_cta_html() -> str:
    return ('<section class="card">'
            '<h2>다른 알파코인 보기</h2>'
            '<div class="back-cta">'
            '<a class="btn primary" href="/">현재 활성 알파코인 스크리너 보기</a>'
            '<a class="btn ghost" href="/coin/">코인 전체 색인</a>'
            '</div></section>')


def removed_notice_block(rec: dict | None) -> str:
    items = []
    for a in (rec or {}).get("notices") or []:
        if not isinstance(a, dict) or not a.get("title"):
            continue
        title = esc(a["title"])
        link = a.get("url")
        body = (f'<a href="{esc(link)}" target="_blank" rel="noopener nofollow">{title}</a>'
                if link else title)
        date = _date10(a.get("date"))
        items.append(f'<li><span class="tag">⚠️ 제거 공지</span> {body}'
                     + (f' <span class="dim">{esc(date)}</span>' if date else '') + '</li>')
    if not items:
        return ""
    return f'<section class="card"><h2>📢 바이낸스 공지</h2><ul class="notices">{"".join(items)}</ul></section>'


def inactive_page_html(sym: str, rec: dict | None, as_of_kst: str, tracking_since: str = "") -> str:
    """이탈(offline·offsell·완전 제거) 코인 상태 안내 페이지 — 삭제 대신 HTTP 200으로 유지.

    changes.json 에서 확인되는 이름·심볼·상태·이탈일·마지막 확인일·체인·계약·공지만 적는다.
    가격·점수처럼 갱신이 멈춘 값을 지어내지 않는다.
    """
    rec = rec or {}
    sym = sym.upper()
    name_full = str(rec.get("name") or "").strip()
    name = "" if name_full.upper() == sym else name_full
    label = f"{sym} ({name})" if name else sym
    icon = rec.get("icon") or ""
    icon_abs = f"{SITE}/{icon}" if icon else ""
    chain = CHAIN_LBL.get(str(rec.get("chain") or ""), str(rec.get("chain") or "") or "–")
    status_label = rec.get("statusLabel") or "알파 활성 목록 제외"
    removed_at = str(rec.get("removedAt") or "")
    last_seen = str(rec.get("lastSeenAt") or "")
    listed = _date10(rec.get("listedAt"))
    contract = rec.get("contract") or ""
    canonical = f"{SITE}/coin/{sym}/"
    title = f"{label} 바이낸스 알파 이탈(비활성) 상태 | {SITE_NAME}"
    when_txt = _date10(removed_at)
    if not when_txt:
        when_txt = (f"기록 시작({_date10(tracking_since)}) 전이라 날짜 확인 불가"
                    if tracking_since else "날짜 확인 불가")
    desc = (f"{label} — 바이낸스 알파 활성 목록에서 빠진 비활성 코인입니다. 상태: {status_label}"
            + (f", 이탈일 {_date10(removed_at)}" if removed_at else "")
            + ". 현재 스크리너 활성 종목에서 제외되어 가격·점수는 갱신되지 않으며, 이 페이지는 기록·검색용으로 유지됩니다.")
    desc = re.sub(r"\s+", " ", desc)[:200]

    rows: list[tuple[str, str]] = [("상태", status_label), ("알파 이탈", when_txt)]
    if last_seen:
        rows.append(("마지막 활성 확인", _date10(last_seen)))
    rows.append(("체인", chain))
    if listed:
        rows.append(("상장일", listed))
    if contract:
        rows.append(("계약 주소", contract))
    spec = "".join(
        f'<li><span class="k">{esc(k)}</span><b' + (' class="mono"' if k == "계약 주소" else '') + f'>{esc(v)}</b></li>'
        for k, v in rows
    )
    meta_line = " · ".join(x for x in (chain, (f"상장 {listed}" if listed else ""), "바이낸스 알파 비활성") if x)
    crumb_ld = {"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": [
        {"@type": "ListItem", "position": 1, "name": "알파코인 스크리너", "item": SITE + "/"},
        {"@type": "ListItem", "position": 2, "name": "코인 전체 색인", "item": SITE + "/coin/"},
        {"@type": "ListItem", "position": 3, "name": label, "item": canonical},
    ]}

    return f"""<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(title)}</title>
<meta name="description" content="{esc(desc)}">
<meta name="robots" content="noindex,follow">
<link rel="canonical" href="{esc(canonical)}">
<meta property="og:type" content="article">
<meta property="og:site_name" content="{esc(SITE_NAME)}">
<meta property="og:title" content="{esc(label)} 바이낸스 알파 이탈(비활성)">
<meta property="og:description" content="{esc(desc)}">
<meta property="og:url" content="{esc(canonical)}">
{f'<meta property="og:image" content="{esc(icon_abs)}">' if icon_abs else ''}
<meta name="twitter:card" content="summary">
<meta name="theme-color" content="#0b1220">
<link rel="stylesheet" href="../page.css?v={CSS_V}">
<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'%3E%3Crect width='32' height='32' rx='8' fill='%23f0b90b'/%3E%3Cpath d='M16 6l3.2 3.2L16 12.4l-3.2-3.2L16 6zm-7.4 7.4L11.8 10l3.2 3.2-3.2 3.2-3.2-3.2zm14.8 0l-3.2 3.2-3.2-3.2L20.2 10l3.2 3.4zM16 15.6l3.2 3.2L16 22l-3.2-3.2 3.2-3.2zm0 8l3.2 3.2L16 30l-3.2-3.2L16 23.6z' fill='%230b1220'/%3E%3C/svg%3E">
<script async src="https://www.googletagmanager.com/gtag/js?id=G-15WVY98YQD"></script>
<script>
  window.dataLayer = window.dataLayer || [];
  function gtag(){{dataLayer.push(arguments);}}
  gtag('js', new Date());
  gtag('config', 'G-15WVY98YQD');
</script>
<script defer src="https://static.cloudflareinsights.com/beacon.min.js" data-cf-beacon='{{"token": "6a017100f631479d8bfb5718d222a14b"}}'></script>
<script type="application/ld+json">{json.dumps(crumb_ld, ensure_ascii=False)}</script>
</head>
<body>
<header class="topbar">
  <div class="inner">
    <a class="brand" href="/"><span class="logo">◆</span><span><b>{esc(SITE_NAME)}</b><i>바이낸스 알파 개인 기준 스크리너</i></span></a>
    <a class="nav-btn" href="/coin/">코인 전체 색인</a>
  </div>
</header>
<main>
  <nav class="crumb"><a href="/">스크리너</a><span>›</span><a href="/coin/">코인 전체 색인</a><span>›</span><b>{esc(sym)}</b></nav>

  {state_banner_offline(rec)}

  <section class="hero card">
    <div class="hero-top">
      {f'<img class="ico" src="/{esc(icon)}" alt="{esc(name or sym)} 아이콘" width="56" height="56" loading="eager">' if icon else '<span class="ico none">◆</span>'}
      <div class="hero-txt">
        <h1>{esc(label)} 바이낸스 알파 이탈</h1>
        <p class="meta">{esc(meta_line)}</p>
      </div>
    </div>
    <div class="badges">
      <span class="sig sig-careful">{esc(status_label)}</span>
      <span class="pill">비활성 페이지</span>
    </div>
    <p class="asof">{esc(as_of_kst)} 기준 상태 · 바이낸스 알파 공개 API·이탈 기록 기준이며 투자 권유가 아닙니다.</p>
  </section>

  <section class="card">
    <h2>현재 상태</h2>
    <ul class="spec">{spec}</ul>
    <p class="dim" style="margin-top:12px">바이낸스 알파 활성 목록에서 빠져 스크리너의 활성 종목·추천점수·매수 신호 계산에서 제외되어 있습니다. 가격·유통량은 더 이상 갱신되지 않으므로 이 페이지에는 표시하지 않습니다.</p>
  </section>

  {removed_notice_block(rec)}

  <section class="card">
    <h2>{esc(sym)} 이탈 후에는 어떻게 보나요?</h2>
    <p>활성 종목은 <a href="/coin/">코인 전체 색인</a>과 <a href="/">스크리너</a>에서 보고, 최근 빠진 코인의 이탈일·마지막 시세·제거 공지는 스크리너 상단 <b>📋 신규·이탈</b> 탭에서 확인할 수 있습니다. 바이낸스 알파 활성 목록에 다시 들어오면 다음 갱신 때 최신 스냅샷으로 다시 만들어집니다.</p>
  </section>

  {back_cta_html()}

  <footer class="foot">
    <p>{esc(label)} 페이지는 {esc(as_of_kst)} 기준 상태로 만들었습니다. 점수·신호는 이 사이트가 정한 개인 기준의 계산 결과이고 바이낸스의 공식 평가가 아니며, <b>투자 판단과 책임은 본인에게 있습니다.</b></p>
    <nav class="foot-nav">
      <a href="/">알파코인 스크리너</a>
      <a href="/coin/">코인 전체 색인</a>
      <a href="https://mohading.com/">모하딩 홈</a>
      <a href="https://mohading.com/alpha-guide.html">알파코인 가이드</a>
      <a href="https://stock.mohading.com/">주식 스크리너</a>
      <a href="https://mohading.com/disclaimer.html">투자 유의사항</a>
    </nav>
  </footer>
</main>
</body>
</html>
"""


def update_index_link(coins: list[dict], as_of_kst: str) -> bool:
    """docs/index.html 푸터의 '코인 전체 색인' 링크 하나를 최신 종목 수로 교체한다.

    메인 화면은 심플하게 두고, 종목별 페이지로 가는 길은 /coin/ 색인 한 곳으로 모은다.
    """
    if not INDEX.exists():
        return False
    txt = INDEX.read_text(encoding="utf-8")
    if MARK_S not in txt or MARK_E not in txt:
        return False
    link = f'<a href="/coin/" title="알파코인 종목별 분석 페이지 전체 보기">코인 전체 색인 <b>{len(coins)}</b>종목</a>'
    new = re.sub(MARK_S + r".*?" + MARK_E, MARK_S + link + MARK_E, txt, flags=re.S)
    if new != txt:
        INDEX.write_text(new, encoding="utf-8")
        return True
    return False


def write_coin_pages_meta(alpha_path: Path, symbols: list[str]) -> None:
    """alpha.json meta.coinPages — 화면(app.js)이 '이 코인은 개별 페이지가 있다'를 아는 유일한 근거."""
    path = Path(alpha_path)
    data = json.loads(path.read_text(encoding="utf-8"))
    meta = data.setdefault("meta", {})
    if meta.get("coinPages") == symbols:
        return
    meta["coinPages"] = symbols
    path.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


def note_block(t: dict) -> str:
    """공지(제거 예고·이벤트)가 있으면 눈에 띄게."""
    items = []
    for a in t.get("announcements") or []:
        if not isinstance(a, dict) or not a.get("title"):
            continue
        tag = {"delist": "⚠️ 제거 예고", "event": "🎉 이벤트", "listing": "📢 공지"}.get(a.get("type"), "📢 공지")
        link = a.get("url")
        title = esc(a["title"])
        items.append(f'<li><span class="tag">{tag}</span> '
                     + (f'<a href="{esc(link)}" target="_blank" rel="noopener nofollow">{title}</a>' if link else title)
                     + "</li>")
    if not items:
        return ""
    return f'<section class="card"><h2>📢 바이낸스 공지</h2><ul class="notices">{"".join(items)}</ul></section>'


def highlight_block(t: dict) -> str:
    hl = t.get("highlight") or {}
    if not hl:
        return ""
    rows = []
    if hl.get("backer"):
        rows.append(f"<p><b>🏢 백커·파트너</b> {esc(hl['backer'])}</p>")
    if hl.get("note"):
        rows.append(f"<p>{esc(hl['note'])}</p>")
    src = ""
    if hl.get("link"):
        src = (f' · <a href="{esc(hl["link"])}" target="_blank" rel="noopener nofollow">출처 보기</a>')
    when = f'<p class="dim">웹에서 확인한 내용 · 확인일 {esc(hl.get("checked") or "–")}{src}</p>'
    return f'<section class="card"><h2>🏢 백커·이벤트</h2>{"".join(rows)}{when}</section>'


def promo_block(t: dict, dup: bool = False) -> str:
    sym = t["symbol"].upper()
    deep = f"{SITE}/?coin={sym}"
    if dup and t.get("contract"):
        deep += f"&c={t['contract']}"          # 같은 심볼이 둘 이상이면 계약 주소로 구분
    blog = "".join(
        f'<li><a href="{esc(url)}" target="_blank" rel="noopener">{esc(title)}</a></li>' for url, title in BLOG_POSTS
    )
    return f"""<section class="card cta" id="cta">
  <h2>{esc(sym)} 더 보기</h2>
  <p class="cta-lead">숫자는 6시간마다 갱신되는 스냅샷입니다. 아래 버튼을 누르면 스크리너가 열리면서 <b>{esc(sym)}</b> 상세 창이 바로 뜹니다(실시간 시세로 다시 계산).</p>
  <a class="btn primary" href="{esc(deep)}">🪙 스크리너에서 {esc(sym)} 열기</a>
  <div class="cta-cols">
    <div>
      <h3>📄 관련 실전 글</h3>
      <ul class="links">{blog}</ul>
    </div>
    <div>
      <h3>💧 바이낸스 Web3 지갑</h3>
      <p class="dim">레퍼럴 코드 <b>FJ42B7BW</b> · 스왑·거래 수수료 최대 10% 할인</p>
      <a class="btn ghost" href="{esc(REF_WEB3_URL)}" target="_blank" rel="noopener noreferrer sponsored">Web3 지갑 열기 / 가입하기 ↗</a>
    </div>
  </div>
</section>"""


def page_html(t: dict, coins: list[dict], as_of: str, as_of_kst: str,
              dup_syms: set[str] | None = None, state_banner: str = "",
              back_cta: bool = False, noindex: bool = False) -> str:
    sym = t["symbol"].upper()
    robots = "noindex,follow" if noindex else "index,follow,max-image-preview:large"
    # 같은 심볼이 둘 이상(활성 코인 전체 기준)이면 계약 주소로 구분해야 스크리너가 맞는 코인을 연다
    dups = sym in (dup_syms or set())
    name = display_name(t) or sym
    purpose_short = t.get("purposeShort") or ""
    purpose_detail = t.get("purposeDetail") or ""
    canonical = f"{SITE}/coin/{sym}/"
    icon = t.get("icon") or ""
    icon_abs = f"{SITE}/{icon}" if icon else ""
    score = num((t.get("score") or {}).get("total"))
    combo = combo_parts(t)
    key = signal_key(t)
    label = label_of(t)
    title = f"{label} 가격·유통량·매수 신호 분석 | {SITE_NAME}"
    desc_bits = [f"{label} {fmt_price(t.get('price'))}", fmt_chg(t.get("change24h"))]
    if t.get("ratio") is not None:
        desc_bits.append(f"유통비율 {pct1(num(t['ratio']) * 100)}%")
    if eq1b(t) is not None:
        desc_bits.append(f"1B 환산가 {fmt_price(eq1b(t))}")
    desc_bits.append(f"추천점수 {score:.0f} · {SIGNAL_LBL.get(key, '')}")
    desc = (", ".join(desc_bits) + f". {as_of_kst} 스냅샷 기준 가격·유통량·시총·FDV·유동성·상장 거래소와 "
            "매수·관망 판정 이유를 한 페이지에 정리했습니다. 투자 권유가 아닌 개인 기준 기록입니다.")
    desc = re.sub(r"\s+", " ", desc)[:200]

    cells = "".join(
        f'<div class="cell"><span class="k">{esc(k)}</span><b class="v">{esc(v)}</b><span class="s">{esc(s)}</span></div>'
        for k, v, s in stat_cells(t)
    )
    ex = exchange_rows(t)
    ex_html = ""
    if ex:
        ex_html = ('<div class="ex-row"><span class="k">상장 거래소</span>'
                   + "".join(f'<span class="chip">{esc(lbl)} <i>{esc(mode)}</i></span>' for lbl, mode in ex)
                   + "</div>")
    class_note = ""
    if is_stock_coin(t):
        class_note = '<p class="dim">📈 Ondo가 발행한 토큰화 주식·ETF입니다. 유동성 조건은 신호 판정에서 제외합니다.</p>'
    combo_note = ""
    if not combo_ok(t):
        combo_note = ('<p class="dim">통합 추천 조건(일반 코인 · 유동성 $100K↑ · 24h 거래량 $50K↑ · 회전 0.2x↑ · '
                      '24h +25% 미만) 밖이라 ✨ 통합점수는 참고용입니다.</p>')
    elif combo["why"]:
        combo_note = '<p class="dim">✨ 가감 근거 — ' + esc(" · ".join(combo["why"])) + "</p>"

    faqs = faq_items(t)
    faq_html = "".join(
        f'<div class="faq"><h3>Q. {esc(q)}</h3><p>A. {esc(a)}</p></div>' for q, a in faqs
    )
    faq_ld = {"@context": "https://schema.org", "@type": "FAQPage",
              "mainEntity": [{"@type": "Question", "name": q,
                              "acceptedAnswer": {"@type": "Answer", "text": a}} for q, a in faqs]}
    crumb_ld = {"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": [
        {"@type": "ListItem", "position": 1, "name": "알파코인 스크리너", "item": SITE + "/"},
        {"@type": "ListItem", "position": 2, "name": "코인 전체 색인", "item": SITE + "/coin/"},
        {"@type": "ListItem", "position": 3, "name": label, "item": canonical},
    ]}
    rel = related(t, coins)
    rel_html = "".join(
        f'<li><a href="/coin/{esc(c["symbol"].upper())}/"><b>{esc(c["symbol"].upper())}</b> '
        f'<span class="dim">{esc(c.get("name") or "")}</span></a></li>' for c in rel
    )
    reasons = "".join(f"<li>{esc(r)}</li>" for r in signal_reasons(t)) or "<li>판정 이유를 계산하지 못했습니다.</li>"
    banner_block = f"  {state_banner}" if state_banner else ""
    back_cta_block = f"\n  {back_cta_html()}" if back_cta else ""
    meta_line = " · ".join(x for x in (chain_text(t), purpose_short, days_text(t)) if x)
    contract = t.get("contract") or ""
    website = t.get("website") or ""
    listed = str(t.get("listedAt") or "")[:10]

    return f"""<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(title)}</title>
<meta name="description" content="{esc(desc)}">
<meta name="robots" content="{robots}">
<link rel="canonical" href="{esc(canonical)}">
<meta property="og:type" content="article">
<meta property="og:site_name" content="{esc(SITE_NAME)}">
<meta property="og:title" content="{esc(label)} 가격·유통량·매수 신호">
<meta property="og:description" content="{esc(desc)}">
<meta property="og:url" content="{esc(canonical)}">
{f'<meta property="og:image" content="{esc(icon_abs)}">' if icon_abs else ''}
<meta name="twitter:card" content="summary">
<meta name="theme-color" content="#0b1220">
<link rel="stylesheet" href="../page.css?v={CSS_V}">
<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'%3E%3Crect width='32' height='32' rx='8' fill='%23f0b90b'/%3E%3Cpath d='M16 6l3.2 3.2L16 12.4l-3.2-3.2L16 6zm-7.4 7.4L11.8 10l3.2 3.2-3.2 3.2-3.2-3.2zm14.8 0l-3.2 3.2-3.2-3.2L20.2 10l3.2 3.4zM16 15.6l3.2 3.2L16 22l-3.2-3.2 3.2-3.2zm0 8l3.2 3.2L16 30l-3.2-3.2L16 23.6z' fill='%230b1220'/%3E%3C/svg%3E">
<script async src="https://www.googletagmanager.com/gtag/js?id=G-15WVY98YQD"></script>
<script>
  window.dataLayer = window.dataLayer || [];
  function gtag(){{dataLayer.push(arguments);}}
  gtag('js', new Date());
  gtag('config', 'G-15WVY98YQD');
</script>
<script defer src="https://static.cloudflareinsights.com/beacon.min.js" data-cf-beacon='{{"token": "6a017100f631479d8bfb5718d222a14b"}}'></script>
<script type="application/ld+json">{json.dumps(faq_ld, ensure_ascii=False)}</script>
<script type="application/ld+json">{json.dumps(crumb_ld, ensure_ascii=False)}</script>
</head>
<body>
<header class="topbar">
  <div class="inner">
    <a class="brand" href="/"><span class="logo">◆</span><span><b>{esc(SITE_NAME)}</b><i>바이낸스 알파 개인 기준 스크리너</i></span></a>
    <a class="nav-btn" href="/coin/">코인 전체 색인</a>
  </div>
</header>
<main>
  <nav class="crumb"><a href="/">스크리너</a><span>›</span><a href="/coin/">코인 전체 색인</a><span>›</span><b>{esc(sym)}</b></nav>
{banner_block}
  <section class="hero card">
    <div class="hero-top">
      {f'<img class="ico" src="/{esc(icon)}" alt="{esc(name)} 아이콘" width="56" height="56" loading="eager">' if icon else '<span class="ico none">◆</span>'}
      <div class="hero-txt">
        <h1>{esc(label)} 가격·유통량·매수 신호</h1>
        <p class="meta">{esc(meta_line)}</p>
      </div>
    </div>
    <div class="price-row">
      <strong class="price">{esc(fmt_price(t.get('price')))}</strong>
      <span class="chg {'up' if num(t.get('change24h')) >= 0 else 'down'}">{esc(fmt_chg(t.get('change24h')))} <i>24h</i></span>
    </div>
    <div class="badges">
      <span class="sig sig-{esc(key)}">{esc(SIGNAL_LBL.get(key, '–'))}</span>
      <span class="pill">추천점수 <b>{score:.0f}</b></span>
      <span class="pill combo{' minus' if combo['bonus'] < 0 else ''}">✨ 통합점수 <b>{combo['total']:.0f}</b></span>
    </div>
    {class_note}
    <p class="asof">{esc(as_of_kst)} 스냅샷 기준 · 투자 권유가 아닌 개인 기준 기록입니다.</p>
  </section>

  <section class="card">
    <h2>핵심 수치</h2>
    <div class="grid">{cells}</div>
    {ex_html}
    {combo_note}
  </section>

  <section class="card">
    <h2>{esc(sym)} 코인 설명</h2>
    {f'<p class="lead">{esc(purpose_short)}</p>' if purpose_short else ''}
    {f'<p>{esc(purpose_detail)}</p>' if purpose_detail else ''}
    <ul class="spec">
      <li><span class="k">체인</span><b>{esc(chain_text(t))}</b></li>
      {f'<li><span class="k">분류</span><b>{esc(t.get("category"))}</b></li>' if t.get('category') else ''}
      {f'<li><span class="k">상장일</span><b>{esc(listed)} ({esc(days_text(t))})</b></li>' if listed else ''}
      {f'<li><span class="k">최초 상장일</span><b>{esc(str(t.get("firstListedAt"))[:10])} — ' + (('리브랜딩: 구 ' + esc(str(t.get("rebrandFrom")))) if t.get('rebrandFrom') else '알파 재상장 전부터 거래된 코인') + '</b></li>' if t.get('relistDays') and t.get('firstListedAt') else ''}
      {f'<li><span class="k">계약 주소</span><b class="mono">{esc(contract)}</b></li>' if contract else ''}
      {f'<li><span class="k">공식 사이트</span><b><a href="{esc(website)}" target="_blank" rel="noopener nofollow">바로 가기 ↗</a></b></li>' if website else ''}
    </ul>
  </section>

  {note_block(t)}
  {highlight_block(t)}

  <section class="card">
    <h2>매수·관망 판정과 이유</h2>
    <p><b class="sig-inline sig-{esc(key)}">{esc(SIGNAL_LBL.get(key, '–'))}</b> — 아래는 이 사이트가 정한 기준으로 계산한 이유입니다.</p>
    <ul class="reasons">{reasons}</ul>
    <details class="rules">
      <summary>판정 기준 보기</summary>
      <ul>
        <li>⛔ 주의 — 바이낸스 제거(상장폐지) 예고 공지가 있거나 유동성 $100,000 미만</li>
        <li>🔥 추격금지 — 24시간 +25% 이상 급등</li>
        <li>🟢 매수검토 — 유동성 $300,000 이상에서 ① 24시간 거래량÷시총 30% 이상 ② 유통비율 30% 이하·1B 환산가 $0.20 이하의 조정 구간 ③ -15% 이하 급락 후 안정 중 하나</li>
        <li>🟡 관망 — 위 어디에도 걸리지 않는 상승·횡보 구간</li>
        <li>점수 — 신규성 35 + 저유통 35 + 저가격·가성비 30 + 호재 가점(거래량·에어드랍·TGE·핫·백커)</li>
        <li>🧟 좀비 감점 — 최초 상장 1년(365일)이 지난 코인이 24시간 거래량 $1천 미만이면 -20점, $1천~$5천이면 -12점, $5천~$1만이면 -6점($1만 이상·1년 미만은 감점 없음 · 기본점은 0점 아래로 내리지 않음)</li>
      </ul>
    </details>
  </section>

  <section class="card">
    <h2>자주 묻는 질문</h2>
    {faq_html}
  </section>

  {promo_block(t, dups)}
{back_cta_block}
  <section class="card">
    <h2>함께 보면 좋은 코인</h2>
    <ul class="rel">{rel_html}</ul>
  </section>

  <footer class="foot">
    <p>{esc(label)} 페이지는 바이낸스 알파 공개 API의 {esc(as_of_kst)} 스냅샷으로 만들었습니다. 가격·유통량은 계속 바뀌므로 <a href="/?coin={esc(sym)}">스크리너에서 실시간 값</a>을 확인하세요. 점수·신호는 이 사이트가 정한 개인 기준의 계산 결과이고 바이낸스의 공식 평가가 아니며, <b>투자 판단과 책임은 본인에게 있습니다.</b></p>
    <nav class="foot-nav">
      <a href="/">알파코인 스크리너</a>
      <a href="/coin/">코인 전체 색인</a>
      <a href="https://mohading.com/">모하딩 홈</a>
      <a href="https://mohading.com/alpha-guide.html">알파코인 가이드</a>
      <a href="https://stock.mohading.com/">주식 스크리너</a>
      <a href="https://mohading.com/disclaimer.html">투자 유의사항</a>
    </nav>
  </footer>
</main>
</body>
</html>
"""


def index_html(coins: list[dict], as_of_kst: str, inactive: list[dict] | None = None) -> str:
    rows = []
    for t in sorted(coins, key=lambda x: -num(x.get("liquidity"))):
        sym = t["symbol"].upper()
        key = signal_key(t)
        ratio = "–" if t.get("ratio") is None else pct1(num(t["ratio"]) * 100) + "%"
        rows.append(
            f'<a class="crow" href="/coin/{esc(sym)}/">'
            f'<span class="csym"><b>{esc(sym)}</b><i>{esc(display_name(t))}</i></span>'
            f'<span class="cpx num">{esc(fmt_price(t.get("price")))}</span>'
            f'<span class="cch num {"up" if num(t.get("change24h")) >= 0 else "down"}">{esc(fmt_chg(t.get("change24h")))}</span>'
            f'<span class="csig"><span class="sig sig-{esc(key)} sm">{esc(SIGNAL_LBL.get(key, "–"))}</span></span>'
            f'<span class="cmeta"><span>점수 <b>{num((t.get("score") or {}).get("total")):.0f}</b></span>'
            f'<span>유통 {esc(ratio)}</span><span>유동성 {esc(fmt_usd(t.get("liquidity")))}</span></span>'
            "</a>"
        )
    inactive = inactive or []
    inact_html = ""
    if inactive:
        items = []
        for r in inactive:
            cls = "offline" if r.get("kind") == "offline" else "excluded"
            ic = "⚠️ 알파 이탈" if r.get("kind") == "offline" else "ℹ️ 조건 제외"
            nm = f'<span class="iname">{esc(r["name"])}</span>' if r.get("name") else ""
            items.append(
                f'<li><a href="/coin/{esc(r["sym"])}/"><b>{esc(r["sym"])}</b>{nm}'
                f'<span class="ibadge {cls}">{ic} · {esc(r.get("statusLabel") or "")}</span></a></li>')
        inact_html = (
            '<section class="card">'
            f'<h2>이탈 · 비활성 코인 <span class="cnt">{len(inactive)}종목</span></h2>'
            '<p class="dim">과거에 개별 페이지가 있던 코인 중 바이낸스 알파 활성 목록에서 빠지거나 '
            '스크리너 조건 밖으로 밀린 코인입니다. 페이지는 삭제하지 않고 상태를 표시해 유지합니다 '
            '(사이트맵·검색 색인에는 핵심 신호 코인만 넣습니다).</p>'
            f'<ul class="inactive-list">{"".join(items)}</ul></section>')
    title = f"알파코인 전체 코인 색인 — 종목별 가격·유통량·매수 신호 ({len(coins)}종목)"
    desc = (f"바이낸스 알파코인 {len(coins)}종목의 가격·유통비율·1B 환산가·매수 신호를 종목별 페이지로 정리했습니다. "
            f"{as_of_kst} 스냅샷 기준. 투자 권유가 아닌 개인 기준 기록입니다.")
    ld = {"@context": "https://schema.org", "@type": "CollectionPage",
          "name": "알파코인 전체 코인 색인", "url": SITE + "/coin/",
          "isPartOf": {"@type": "WebSite", "name": SITE_NAME, "url": SITE + "/"}}
    return f"""<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(title)}</title>
<meta name="description" content="{esc(desc)}">
<meta name="robots" content="index,follow">
<link rel="canonical" href="{esc(SITE)}/coin/">
<meta property="og:type" content="website">
<meta property="og:title" content="{esc(title)}">
<meta property="og:description" content="{esc(desc)}">
<meta property="og:url" content="{esc(SITE)}/coin/">
<link rel="stylesheet" href="page.css?v={CSS_V}">
<script async src="https://www.googletagmanager.com/gtag/js?id=G-15WVY98YQD"></script>
<script>
  window.dataLayer = window.dataLayer || [];
  function gtag(){{dataLayer.push(arguments);}}
  gtag('js', new Date());
  gtag('config', 'G-15WVY98YQD');
</script>
<script type="application/ld+json">{json.dumps(ld, ensure_ascii=False)}</script>
</head>
<body>
<header class="topbar">
  <div class="inner">
    <a class="brand" href="/"><span class="logo">◆</span><span><b>{esc(SITE_NAME)}</b><i>바이낸스 알파 개인 기준 스크리너</i></span></a>
    <a class="nav-btn" href="/">스크리너로 가기</a>
  </div>
</header>
<main>
  <nav class="crumb"><a href="/">스크리너</a><span>›</span><b>코인 전체 색인</b></nav>
  <section class="hero card">
    <h1>알파코인 전체 코인 색인</h1>
    <p class="meta">바이낸스 알파 활성 코인 중 유동성 $50,000 이상이거나 핵심 기준(유통 25% 이하·1B 환산가 $0.20 이하)을 통과한 {len(coins)}종목</p>
    <p class="asof">{esc(as_of_kst)} 스냅샷 기준 · 종목 이름을 누르면 개별 페이지로 갑니다.</p>
  </section>
  <section class="card">
    <div class="clist-head"><span>코인</span><span class="num">가격</span><span class="num">24h</span><span>신호</span><span class="num">점수 · 유통 · 유동성</span></div>
    <div class="clist">{"".join(rows)}</div>
  </section>
  {inact_html}
  <footer class="foot">
    <p>유동성 $50,000 미만이면서 핵심 기준에 들지 않는 코인은 새 페이지를 만들지 않습니다(검색·크롤 품질 관리). 이미 만든 페이지는 활성 목록에서 빠져도 삭제하지 않고 상태를 표시해 유지합니다. 개별 페이지 중에서도 🟢 매수검토 상위 40개 · 🔥 추격금지 · ⚡ 스퀴즈 코인만 검색 색인을 허용하고 나머지는 noindex,follow로 둡니다. 점수·신호는 개인 기준 계산 결과이며 <b>투자 판단과 책임은 본인에게 있습니다.</b></p>
    <nav class="foot-nav"><a href="/">알파코인 스크리너</a><a href="https://mohading.com/">모하딩 홈</a><a href="https://mohading.com/alpha-guide.html">알파코인 가이드</a></nav>
  </footer>
</main>
</body>
</html>
"""


PAGE_CSS = """:root{
  color-scheme:light;
  --bg:#f4f5f8;--card:#fff;--chip:#eef0f4;--ink:#0f1620;--ink2:#33404f;--muted:#68737f;
  --line:#e4e7ec;--accent:#b58200;--accent2:#f0b90b;--accent-soft:#fff7dd;--accent-line:#f6e2a6;
  --topbar:rgba(255,255,255,.94);--ok:#0b7a53;--ok-soft:#e7f6ef;--warn:#b45309;--warn-soft:#fff3e2;
  --bad:#b91c1c;--up:#d92b2b;--down:#2563eb;--shadow:0 1px 2px rgba(16,24,40,.05),0 10px 28px rgba(16,24,40,.06);
  --radius:14px;
}
@media (prefers-color-scheme:dark){:root{
  color-scheme:dark;--bg:#0b0f16;--card:#141a24;--chip:#1d2531;--ink:#eef2f7;--ink2:#c3ccd8;
  --muted:#8d99a8;--line:#232c39;--accent:#f0b90b;--accent-soft:#2a2310;--accent-line:#4a3b0d;
  --topbar:rgba(11,15,22,.93);--ok:#4ade80;--ok-soft:#0f2a1e;--warn:#fbbf24;--warn-soft:#2b2110;
  --bad:#f87171;--up:#ff6b6b;--down:#6aa8ff;--shadow:0 1px 2px rgba(0,0,0,.4),0 12px 30px rgba(0,0,0,.35);
}}
*{box-sizing:border-box}
html,body{margin:0;padding:0}
body{background:var(--bg);color:var(--ink);font-family:-apple-system,BlinkMacSystemFont,"Apple SD Gothic Neo","Pretendard","Malgun Gothic",'Noto Sans KR',Roboto,sans-serif;font-size:15.5px;line-height:1.6;-webkit-text-size-adjust:100%;-webkit-font-smoothing:antialiased}
a{color:inherit;text-decoration:none}
a:hover{text-decoration:underline}
h1,h2,h3,p,ul{margin:0}
.num{font-variant-numeric:tabular-nums}
.dim{color:var(--muted);font-size:13px}
.mono{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:12.5px;word-break:break-all;font-weight:500}
.topbar{position:sticky;top:0;z-index:20;background:var(--topbar);backdrop-filter:saturate(180%) blur(10px);border-bottom:1px solid var(--line)}
.topbar .inner{max-width:920px;margin:0 auto;padding:11px 18px;display:flex;align-items:center;justify-content:space-between;gap:12px}
.brand{display:flex;align-items:center;gap:10px;min-width:0}
.brand .logo{width:28px;height:28px;border-radius:8px;background:var(--accent2);color:#0b1220;display:grid;place-items:center;font-size:14px;flex:0 0 auto}
.brand b{display:block;font-size:15.5px;letter-spacing:-.01em}
.brand i{display:block;font-style:normal;font-size:11.5px;color:var(--muted);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.nav-btn{font-size:13px;padding:7px 12px;border:1px solid var(--line);border-radius:999px;background:var(--card);white-space:nowrap}
main{max-width:920px;margin:0 auto;padding:14px 16px 40px}
.crumb{display:flex;gap:7px;align-items:center;font-size:12.5px;color:var(--muted);padding:4px 2px 12px;flex-wrap:wrap}
.crumb b{color:var(--ink2)}
.card{background:var(--card);border:1px solid var(--line);border-radius:var(--radius);box-shadow:var(--shadow);padding:18px;margin-bottom:14px}
.card h2{font-size:16.5px;letter-spacing:-.01em;margin-bottom:12px}
.hero{padding:20px}
.hero-top{display:flex;gap:14px;align-items:center}
.ico{width:56px;height:56px;border-radius:50%;object-fit:cover;background:var(--chip);flex:0 0 auto}
.ico.none{display:grid;place-items:center;color:var(--accent);font-size:24px}
.hero h1{font-size:21px;line-height:1.3;letter-spacing:-.02em}
.meta{font-size:13px;color:var(--muted);margin-top:4px}
.price-row{display:flex;align-items:baseline;gap:12px;margin-top:14px;flex-wrap:wrap}
.price{font-size:32px;letter-spacing:-.02em;font-variant-numeric:tabular-nums}
.chg{font-size:15px;font-weight:700;font-variant-numeric:tabular-nums}
.chg i{font-style:normal;font-size:11.5px;color:var(--muted);font-weight:500}
.up{color:var(--up)}.down{color:var(--down)}
.badges{display:flex;gap:8px;flex-wrap:wrap;margin-top:12px;align-items:center}
.pill{display:inline-flex;align-items:center;justify-content:center;gap:4px;line-height:1.25;vertical-align:middle;font-size:13px;padding:5px 11px;border-radius:999px;background:var(--chip);color:var(--ink2)}
.pill b{font-weight:750}
.pill.combo{background:var(--accent-soft);color:var(--accent);border:1px solid var(--accent-line)}
.pill.combo.minus{background:var(--warn-soft);color:var(--warn);border-color:var(--warn)}
.sig{display:inline-flex;align-items:center;justify-content:center;line-height:1.25;vertical-align:middle;font-size:13px;font-weight:750;padding:5px 12px;border-radius:999px;white-space:nowrap}
.sig.sm{font-size:11.5px;padding:3px 8px}
.sig-buy{background:var(--ok-soft);color:var(--ok)}
.sig-watch{background:var(--chip);color:var(--ink2)}
.sig-chase{background:var(--warn-soft);color:var(--warn)}
.sig-careful{background:#fde8e8;color:var(--bad)}
@media (prefers-color-scheme:dark){.sig-careful{background:#2a1414}}
.sig-inline{display:inline-flex;align-items:center;justify-content:center;line-height:1.25;vertical-align:middle;padding:2px 9px;border-radius:999px}
.asof{font-size:12.5px;color:var(--muted);margin-top:10px}
.grid{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px}
.cell{background:var(--chip);border-radius:10px;padding:10px 11px;display:flex;flex-direction:column;gap:2px;min-width:0}
.cell .k{font-size:11.5px;color:var(--muted)}
.cell .v{font-size:15px;font-weight:750;font-variant-numeric:tabular-nums;word-break:break-word}
.cell .s{font-size:10.5px;color:var(--muted);line-height:1.35}
.ex-row{display:flex;gap:7px;align-items:center;flex-wrap:wrap;margin-top:12px;padding-top:12px;border-top:1px dashed var(--line)}
.ex-row .k{font-size:11.5px;color:var(--muted);margin-right:2px}
.chip{display:inline-flex;align-items:center;justify-content:center;gap:3px;line-height:1.25;vertical-align:middle;font-size:12px;padding:3px 9px;border-radius:8px;background:var(--accent-soft);color:var(--accent);border:1px solid var(--accent-line)}
.chip i{font-style:normal;font-size:10.5px;opacity:.8}
.grid+.dim,#combo-note{margin-top:10px}
.lead{font-weight:700;font-size:16px;margin-bottom:6px}
.card p+.spec,.card ul+.spec{margin-top:12px}
.spec{list-style:none;padding:0;display:grid;gap:6px;margin-top:12px;font-size:13.5px}
.spec .k{display:inline-block;min-width:78px;margin-right:8px;color:var(--muted)}
.notices{list-style:none;padding:0;display:grid;gap:8px;font-size:13.5px}
.notices .tag{display:inline-flex;align-items:center;line-height:1.25;vertical-align:middle;font-size:11.5px;padding:2px 8px;border-radius:999px;background:var(--accent-soft);color:var(--accent);margin-right:6px}
.reasons{list-style:none;padding:0;display:grid;gap:8px;margin-top:10px}
.reasons li{position:relative;padding-left:16px;font-size:14px;color:var(--ink2)}
.reasons li:before{content:"·";position:absolute;left:4px;color:var(--accent);font-weight:900}
.rules{margin-top:14px;font-size:13.5px;color:var(--ink2)}
.rules summary{cursor:pointer;color:var(--accent);font-weight:650}
.rules ul{margin-top:8px;padding-left:18px;display:grid;gap:4px}
.faq{padding:12px 0;border-top:1px solid var(--line)}
.faq:first-of-type{border-top:0;padding-top:0}
.faq h3{font-size:14.5px;margin-bottom:5px}
.faq p{font-size:14px;color:var(--ink2)}
.cta h2{margin-bottom:8px}
.cta-lead{font-size:14px;color:var(--ink2)}
.btn{display:inline-block;padding:11px 18px;border-radius:10px;font-weight:750;font-size:14.5px;text-align:center}
.btn.primary{background:var(--accent2);color:#0b1220;margin-top:12px;width:100%}
.btn.ghost{border:1px solid var(--line);background:var(--card);margin-top:6px}
.cta-cols{display:grid;grid-template-columns:1fr 1fr;gap:16px;margin-top:16px;padding-top:14px;border-top:1px solid var(--line)}
.cta-cols h3{font-size:13.5px;margin-bottom:6px;color:var(--ink2)}
.links{list-style:none;padding:0;display:grid;gap:5px;font-size:13.5px}
.links a{color:var(--accent)}
.rel{list-style:none;padding:0;display:flex;flex-wrap:wrap;gap:8px}
.rel a{display:inline-flex;gap:6px;align-items:baseline;padding:6px 11px;border:1px solid var(--line);border-radius:999px;font-size:13px;background:var(--chip)}
/* 이탈·조건 제외 상태 배지 — 2026-12-24 삭제 대신 유지 */
.state-banner{display:flex;flex-direction:column;gap:2px;padding:13px 16px;border-radius:12px;margin-bottom:14px;border:1px solid transparent;font-size:13.5px;line-height:1.45;word-break:keep-all;overflow-wrap:anywhere}
.state-banner b{font-size:16px;font-weight:800;letter-spacing:-.01em}
.state-banner.offline{background:#fef2f2;border-color:#fecaca;color:#991b1b}
.state-banner.excluded{background:var(--accent-soft);border-color:var(--accent-line);color:var(--ink2)}
.state-banner.excluded b{color:var(--accent)}
@media (prefers-color-scheme:dark){.state-banner.offline{background:#2a1414;border-color:#5b2626;color:#fca5a5}}
.back-cta{display:flex;gap:10px;flex-wrap:wrap}
.back-cta .btn{margin-top:0;width:auto;flex:1 1 200px}
.cnt{font-size:12px;font-weight:600;color:var(--muted);margin-left:4px}
.inactive-list{list-style:none;padding:0;display:flex;flex-wrap:wrap;gap:8px;margin-top:12px}
.inactive-list li{min-width:0;max-width:100%}
.inactive-list a{display:inline-flex;align-items:center;gap:6px;flex-wrap:wrap;padding:7px 11px;border:1px solid var(--line);border-radius:10px;background:var(--chip);font-size:13px;max-width:100%}
.inactive-list b{font-variant-numeric:tabular-nums}
.inactive-list .iname{color:var(--muted);font-size:12px}
.ibadge{display:inline-flex;align-items:center;line-height:1.25;font-size:11px;padding:2px 7px;border-radius:999px;white-space:nowrap}
.ibadge.offline{background:#fde8e8;color:var(--bad)}
.ibadge.excluded{background:var(--accent-soft);color:var(--accent)}
@media (prefers-color-scheme:dark){.ibadge.offline{background:#2a1414}}
/* 코인 색인 — PC 는 한 줄, 모바일은 두 줄(코인·가격·변동 / 신호·점수·유통·유동성) */
.clist-head{display:none}
.clist{display:flex;flex-direction:column}
.crow{display:grid;grid-template-columns:1fr auto auto;align-items:center;gap:4px 10px;padding:10px 2px;border-bottom:1px solid var(--line);text-decoration:none}
.crow:hover{background:var(--chip)}
.crow:last-child{border-bottom:0}
.csym{display:flex;align-items:baseline;gap:6px;min-width:0}
.csym b{font-size:14px;font-variant-numeric:tabular-nums}
.csym i{font-style:normal;font-size:11.5px;color:var(--muted);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.cpx{font-size:13.5px;font-variant-numeric:tabular-nums;text-align:right}
.cch{font-size:12.5px;font-weight:700;font-variant-numeric:tabular-nums;text-align:right;min-width:62px}
.csig{grid-column:1;grid-row:2}
.cmeta{grid-column:2/-1;grid-row:2;display:flex;flex-wrap:wrap;gap:2px 10px;justify-content:flex-end;font-size:11px;color:var(--muted);font-variant-numeric:tabular-nums}
.cmeta b{color:var(--ink-2)}
@media (min-width:721px){
  .clist-head{display:grid;grid-template-columns:1fr 96px 72px 96px 220px;gap:10px;padding:4px 2px 8px;border-bottom:1px solid var(--line);font-size:11.5px;color:var(--muted)}
  .clist-head .num{text-align:right}
  .crow{grid-template-columns:1fr 96px 72px 96px 220px}
  .csig{grid-column:4;grid-row:1}
  .cmeta{grid-column:5;grid-row:1}
  .csym i{font-size:12.5px}
}
.foot{padding:6px 4px 20px;font-size:12.5px;color:var(--muted)}
.foot p{margin-bottom:10px}
.foot-nav{display:flex;flex-wrap:wrap;gap:10px}
.foot-nav a{color:var(--ink2)}
@media (max-width:720px){
  main{padding:10px 12px 32px}
  .card{padding:15px;border-radius:12px}
  .grid{grid-template-columns:repeat(2,minmax(0,1fr));gap:8px}
  .hero h1{font-size:18.5px}
  .price{font-size:27px}
  .cta-cols{grid-template-columns:1fr}
  .brand i{display:none}
  .cell .v{font-size:14px}
}
"""


# ---------------------------------------------------------------- 사이트맵
LOC_RE = re.compile(r"<loc>\s*([^<\s]+)\s*</loc>")


def build_sitemap(coin_urls: list[tuple[str, str]], day: str) -> str:
    """기존 sitemap.xml 을 살리고(/coin/ 이외 항목은 그대로) 코인 URL 을 다시 채운다.

    병렬 작업(다른 작업이 robots.txt·sitemap.xml 기본본을 추가)과 부딪히지 않도록,
    이미 있는 항목은 순서·문구를 유지하고 없는 항목만 덧붙인다.
    """
    keep: list[str] = []
    seen: set[str] = set()
    if SITEMAP.exists():
        txt = SITEMAP.read_text(encoding="utf-8")
        for block in re.findall(r"<url>.*?</url>", txt, re.S):
            m = LOC_RE.search(block)
            if not m:
                continue
            loc = m.group(1)
            if "/coin/" in loc:
                continue                       # 코인 URL 은 이번 생성 결과로 새로 채운다
            if loc in seen:
                continue
            seen.add(loc)
            keep.append(block.strip())
    if SITE + "/" not in seen:
        keep.insert(0, f"<url><loc>{SITE}/</loc><lastmod>{day}</lastmod><changefreq>hourly</changefreq></url>")
    blocks = keep + [
        f"<url><loc>{loc}</loc><lastmod>{lm}</lastmod><changefreq>daily</changefreq></url>"
        for loc, lm in coin_urls
    ]
    return ('<?xml version="1.0" encoding="UTF-8"?>\n'
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n  '
            + "\n  ".join(blocks) + "\n</urlset>\n")


# ---------------------------------------------------------------- 실행
def build(alpha_path: Path = ALPHA, docs: Path = DOCS, check: bool = False) -> dict:
    t0 = time.time()
    data = json.loads(Path(alpha_path).read_text(encoding="utf-8"))
    meta = data.get("meta") or {}
    tokens = data.get("tokens") or []
    as_of = str(meta.get("as_of") or "")
    as_of_kst = str(meta.get("as_of_kst") or as_of[:16].replace("T", " ") + " KST")
    day = as_of[:10] or time.strftime("%Y-%m-%d")

    docs = Path(docs)
    out_dir = docs / "coin"
    coins = pick_coins(tokens)
    picked = {t["symbol"].upper() for t in coins}

    # 같은 심볼이 둘 이상이면 유동성 큰 쪽 — 활성인데 페이지 기준 밖인 코인도 이걸로 찾는다
    by_sym: dict[str, dict] = {}
    for t in tokens:
        s = str(t.get("symbol") or "").strip().upper()
        if not SIM_RE.match(s):
            continue
        prev = by_sym.get(s)
        if prev is None or num(t.get("liquidity")) > num(prev.get("liquidity")):
            by_sym[s] = t

    changes = load_changes(docs)
    removed_map = removed_by_symbol(changes)
    tracking_since = str((changes.get("meta") or {}).get("tracking_since") or "")

    # 이미 페이지가 있는 디렉터리는 삭제하지 않는다(2026-12-24). 복구 시드도 함께.
    existing = ({d.name for d in out_dir.iterdir() if d.is_dir() and SIM_RE.match(d.name)}
                if out_dir.exists() else set())
    inactive_syms = sorted((existing - picked) | (set(RESTORE_SYMBOLS) - picked))

    if not check:
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "page.css").write_text(PAGE_CSS, encoding="utf-8")

    sym_count: dict[str, int] = {}
    for t in tokens:
        s = str(t.get("symbol") or "").upper()
        sym_count[s] = sym_count.get(s, 0) + 1
    dup_syms = {s for s, n in sym_count.items() if n > 1}

    # 0) 색인 허용할 핵심 코인 — 이 밖의 개별 페이지는 noindex,follow (2026-12-28)
    indexed = index_symbols(coins)

    # 1) 활성(조건 통과) 코인 — 전체 페이지를 만들되 핵심 코인만 index,follow
    for t in coins:
        sym = t["symbol"].upper()
        target = out_dir / sym
        if not check:
            target.mkdir(parents=True, exist_ok=True)
            (target / "index.html").write_text(
                page_html(t, coins, as_of, as_of_kst, dup_syms, noindex=sym not in indexed),
                encoding="utf-8")

    # 2) 비활성·조건 제외 코인 — 삭제하지 않고 상태를 표시한 페이지(HTTP 200) · 전부 noindex,follow
    inactive_rows: list[dict] = []
    for sym in inactive_syms:
        target = out_dir / sym
        if sym in by_sym:
            # 활성 목록에는 있으나 유동성 $50K 미만·핵심 기준 밖 → 배너만 붙인 일반 페이지
            t = by_sym[sym]
            html_txt = page_html(t, coins, as_of, as_of_kst, dup_syms,
                                 state_banner=state_banner_excluded(), back_cta=True, noindex=True)
            inactive_rows.append({"sym": sym, "kind": "excluded", "name": display_name(t),
                                  "statusLabel": "스크리너 조건 제외"})
        else:
            # 알파 활성 목록에서 빠진 코인(changes.json removed) → 상태 안내 페이지
            rec = removed_map.get(sym)
            html_txt = inactive_page_html(sym, rec, as_of_kst, tracking_since)
            rname = str((rec or {}).get("name") or "").strip()
            if rname.upper() == sym:
                rname = ""
            inactive_rows.append({"sym": sym, "kind": "offline", "name": rname,
                                  "statusLabel": (rec or {}).get("statusLabel") or "알파 활성 목록 제외"})
        if not check:
            target.mkdir(parents=True, exist_ok=True)
            (target / "index.html").write_text(html_txt, encoding="utf-8")
    inactive_rows.sort(key=lambda r: (0 if r["kind"] == "offline" else 1, r["sym"]))

    if not check:
        (out_dir / "index.html").write_text(index_html(coins, as_of_kst, inactive_rows), encoding="utf-8")
        update_index_link(coins, as_of_kst)
        write_coin_pages_meta(alpha_path, sorted(t["symbol"].upper() for t in coins))

    # 사이트맵에는 핵심 신호(색인 허용) 코인만 — 나머지는 200으로 두되 noindex·사이트맵 제외
    urls = [(f"{SITE}/coin/", day)] + [
        (f"{SITE}/coin/{t['symbol'].upper()}/", day)
        for t in coins if t["symbol"].upper() in indexed
    ]
    if not check:
        SITEMAP.write_text(build_sitemap(urls, day), encoding="utf-8")

    total_pages = len(coins) + len(inactive_rows)
    return {"pages": len(coins), "inactive": len(inactive_rows), "listed": len(coins),
            "indexed": len(indexed), "noindex": total_pages - len(indexed),
            "urls": len(urls) + 1, "sec": time.time() - t0, "as_of": as_of_kst}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="파일을 쓰지 않고 결과만 확인")
    ap.add_argument("--alpha", default=str(ALPHA))
    args = ap.parse_args()
    st = build(Path(args.alpha), DOCS, check=args.check)
    print(f"코인 페이지 {st['pages']}장 · 비활성/조건 제외 {st['inactive']}장 · 전체 색인 {st['listed']}종목 "
          f"· index,follow {st['indexed']}장 · noindex,follow {st['noindex']}장 "
          f"· 사이트맵 {st['urls']}개 URL · {st['sec']:.2f}초 ({st['as_of']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
