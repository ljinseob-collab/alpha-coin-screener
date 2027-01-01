/* 바이낸스 알파코인 스크리너 — 데이터 렌더·필터·정렬·상세 모달 */
(function () {
  "use strict";

  const $ = (s) => document.querySelector(s);
  const state = {
    tokens: [],
    meta: null,
    snapshotMeta: null,
    snapshotTokens: [],
    liveAt: null,
    openSym: null,
    openContract: null,
    preset: "core",
    chain: "all",
    exchange: "all", // 거래소 필터: all · kr · binance-spot · binance-perp · global · coinbase · none
    kind: "all", // 전체 · 일반 코인 · 주식 코인
    q: "",
    sort: "score",
    maxFloat: 25,
    maxEqPrice: 0.2,
    maxPrice: Number.POSITIVE_INFINITY,
    minScore: 0,
    buyOnly: false,
    squeezeOnly: false, // ⚡ 선물 숏 스퀴즈 징후만 보기
    newOnly: false, // 🆕 최초 상장 90일 이내 신규상장만 보기
    view: "screen",
    coinPages: new Set(), // 개별 페이지(/coin/SYM/)가 있는 코인 — alpha.json meta.coinPages
  };

  const PRESETS = {
    core: { maxFloat: 25, maxEqPrice: 0.2, maxPrice: Number.POSITIVE_INFINITY, title: "핵심 기준 통과 코인" },
    loose: { maxFloat: 30, maxEqPrice: 0.25, maxPrice: Number.POSITIVE_INFINITY, title: "여유 기준(그 언저리) 통과 코인" },
    all: { maxFloat: 100, maxEqPrice: Number.POSITIVE_INFINITY, maxPrice: Number.POSITIVE_INFINITY, title: "전체 활성 코인" },
    combo: { maxFloat: 100, maxEqPrice: Number.POSITIVE_INFINITY, maxPrice: Number.POSITIVE_INFINITY,
      title: "✨ 통합 추천 코인", combo: true },
  };

  const CHAIN_SLUG = {
    BSC: "bsc",
    Base: "base",
    Ethereum: "ethereum",
    Solana: "solana",
    Sui: "sui",
    Arbitrum: "arbitrum",
    Sonic: "sonic",
    TRON: "tron",
    Linea: "linea",
    Robinhood: "robinhood",
  };

  const BADGE_LBL = {
    whale: "🐳 수급",
    airdrop: "🎁 에어드랍",
    tge: "🎉 TGE",
    hot: "🔥 핫",
    backer: "🏢 백커",
  };

  const KIND_LBL = { all: "", coin: " \u00b7 \uc77c\ubc18 \ucf54\uc778", stock: " \u00b7 \ud83d\udcc8 \uc8fc\uc2dd \ucf54\uc778" };

  /* ---------- ⚡ 선물 숏 스퀴즈 징후 (Gate · Bitget · OKX 선물 펀딩비·미결제약정) ----------
     선물에서 숏(매도 포지션)이 펀딩비를 물면서도 미결제약정(OI)이 늘거나 버티면,
     숏 청산(강제 매수)이 위쪽 압력이 될 수 있다고 봅니다. 값은 scripts/update_data.py 가
     6시간마다 Gate·Bitget·OKX 공개 API 에서 받아 alpha.json 의 squeeze 에 담고,
     브라우저는 그 값을 그대로 보여 줍니다(실시간 시세 갱신 때도 스냅샷 값을 유지). */
  const SQ_NAME = { gate: "Gate", bitget: "Bitget", okx: "OKX" };
  const SQ_RULE_TXT = "펀딩 8시간 −0.01% 이하 + OI 24h +10% 이상, 또는 펀딩 8시간 −0.05% 이하 + OI 24h 0% 이상";
  const SQ_MIN_OI = 100000; // OI 10만 달러 미만은 포지션 몇 개로 수치가 튀어 신호에서 뺀다(수집 스크립트와 같은 값)

  function sqOf(t) {
    const s = t && t.squeeze;
    if (!s || (!s.oiUsd && (s.funding8h === null || s.funding8h === undefined))) return null;
    return s;
  }

  function fmtFunding8h(v) {
    if (v === null || v === undefined || !isFinite(Number(v))) return "–";
    const n = Number(v);
    const abs = Math.abs(n);
    const txt = abs >= 0.1 ? abs.toFixed(3) : abs >= 0.001 ? abs.toFixed(3) : abs.toFixed(4);
    return (n > 0 ? "+" : n < 0 ? "−" : "") + txt + "%";
  }

  function fmtOiChg(v) {
    if (v === null || v === undefined || !isFinite(Number(v))) return "–";
    const n = Number(v);
    return (n > 0 ? "+" : n < 0 ? "−" : "") + Math.abs(n).toFixed(1) + "%";
  }

  // 목록(PC 행)·모바일 카드 호재 칸의 ⚡ 스퀴즈 배지 — 조건을 만족한 코인에만
  function squeezeBadgeHtml(t) {
    const s = sqOf(t);
    if (!s || !s.hit) return "";
    const tip = `${SQ_NAME[s.src] || s.src} 선물 · 펀딩 ${fmtFunding8h(s.funding8h)}(8h) · ` +
      `OI 24h ${fmtOiChg(s.oiChg24h)} · OI ${fmtUsd(s.oiUsd)} — ` +
      "숏이 펀딩비를 물면서 미결제약정이 늘거나 버텼습니다(숏 스퀴즈 후보)";
    return `<span class="bdg squeeze" title="${esc(tip)}">⚡ 스퀴즈</span>`;
  }

  // 상세 모달 본문 맨 위 — 선물 상장 코인은 실제 펀딩비·OI 를, 조건 충족 코인은 징후 카드로
  function squeezeSectionHtml(t) {
    const s = sqOf(t);
    if (!s) return "";
    const venues = (s.venues || []).slice().sort((a, b) => (b.oiUsd || 0) - (a.oiUsd || 0));
    const venueLine = venues.length > 1
      ? `<p class="sq-venues">거래소별 — ${venues.map((v) =>
          `${SQ_NAME[v.ex] || v.ex} 펀딩 ${fmtFunding8h(v.funding8h)}` +
          (v.oiChg24h === null || v.oiChg24h === undefined ? "" : ` (OI 24h ${fmtOiChg(v.oiChg24h)})`)
        ).join(" · ")}</p>`
      : "";
    const thin = (s.oiUsd || 0) < SQ_MIN_OI
      ? ` OI 규모가 ${fmtUsd(s.oiUsd)} 로 $10만 미만이라 신호에서는 뺍니다.` : "";
    if (s.hit) {
      const note = s.rule === "B"
        ? `펀딩비가 −0.05% 아래로 극단적인데 미결제약정(OI)이 줄지 않고 버텼습니다. 숏 쏠림이 풀리는 국면에서 숏 청산(강제 매수)이 위쪽 압력이 될 수 있습니다.${thin}`
        : `숏이 펀딩비를 물면서 OI 가 24시간 사이 크게 늘었습니다. 숏 청산(강제 매수)이 위쪽 압력이 될 수 있는 구간입니다.${thin}`;
      return `<div class="m-sec sq-sec">
        <div class="sq-box sq-hit">
          <div class="sq-line">
            <span class="sq-tag">⚡ 선물 숏 스퀴즈 징후</span>
            <b class="sq-funding">${SQ_NAME[s.src] || s.src} 선물 펀딩비 ${fmtFunding8h(s.funding8h)} (8h)</b>
            <b class="sq-oi">미결제약정(OI) 24h ${fmtOiChg(s.oiChg24h)}</b>
          </div>
          <p class="sq-note">OI ${fmtUsd(s.oiUsd)} 규모 · 펀딩 ${s.interval ? s.interval + "시간" : "8시간"} 주기 → 8시간 환산. ${note}</p>
          ${venueLine}
        </div>
      </div>`;
    }
    const tone = (s.funding8h || 0) < 0 ? "sq-box sq-neg" : "sq-box";
    return `<div class="m-sec sq-sec">
      <div class="${tone}">
        <div class="sq-line">
          <span class="sq-tag sq-tag-plain">선물 펀딩·미결제약정</span>
          <b class="sq-funding">${SQ_NAME[s.src] || s.src} 선물 펀딩비 ${fmtFunding8h(s.funding8h)} (8h)</b>
          <b class="sq-oi">OI 24h ${fmtOiChg(s.oiChg24h)}</b>
        </div>
        <p class="sq-note">OI ${fmtUsd(s.oiUsd)} 규모. ⚡ 스퀴즈 기준(${SQ_RULE_TXT})에는 들지 않습니다.${thin}</p>
        ${venueLine}
      </div>
    </div>`;
  }

  /* ---------- 주식 코인(토큰화 주식·ETF) 판별 ----------
     바이낸스 알파에는 Ondo가 발행한 토큰화 주식·ETF가 섞여 있고, 이름이 "(Ondo)"로 끝납니다
     (예: SNOWon = Snowflake (Ondo), UBERon, SQQQon). 심볼이 on으로 끝나는지만 보면
     Anon(HeyAnon, AI)·AEON·RION 같은 일반 코인을 잘못 잡으므로 이름의 "(Ondo)" 표기를 기준으로 봅니다. */
  const STOCK_RE = /\(\s*Ondo\b[^)]*\)/i;

  function isStockCoin(t) {
    return STOCK_RE.test(String((t && t.name) || ""));
  }

  /* 개별 페이지(/coin/{SYMBOL}/)가 만들어진 코인인지 — scripts/build_coin_pages.py 가
     alpha.json meta.coinPages 로 알려 준다. 없으면(예전 스냅샷) 상세 페이지 버튼을 그리지 않는다. */
  function hasCoinPage(t) {
    return !!(state.coinPages && state.coinPages.has(String((t && t.symbol) || "").toUpperCase()));
  }

  function stockTagHtml(t, cls) {
    if (!isStockCoin(t)) return "";
    return `<span class="bdg stock${cls ? " " + cls : ""}" title="Ondo\uac00 \ubc1c\ud589\ud55c \ud1a0\ud070\ud654 \uc8fc\uc2dd\u00b7ETF">\ud83d\udcc8 \uc8fc\uc2dd</span>`;
  }

  /* ---------- 바이낸스 공지(코인별 매칭) ----------
     scripts/update_data.py 와 같은 API·같은 규칙입니다. 스냅샷(alpha.json)의 공지를
     먼저 보여 주고, 브라우저에서 공지 API를 직접 불러 방금 뜬 공지를 더합니다. */
  const ANN_API =
    "https://www.binance.com/bapi/composite/v1/public/cms/article/list/query?type=1&catalogId={cid}&pageNo={page}&pageSize=50";
  const ANN_DETAIL = "https://www.binance.com/en/support/announcement/detail/";
  const ANN_CATALOGS = [
    [48, "listing"],
    [93, "event"],
    [161, "delist"],
  ];
  const ANN_WINDOW_DAYS = { listing: 60, event: 60, delist: 180 };
  const ANN_MAX = 6;
  const ANN_TYPE_LBL = { listing: "상장·신규", event: "이벤트·대회", delist: "제거 예고" };
  const ANN_TIMEOUT_MS = 12000;

  /* ---------- 점수 계산 ----------
     scripts/update_data.py 의 calcScore 와 같은 공식(같은 앵커·같은 가중치)입니다.
     가격·거래량·유통량이 실시간으로 바뀌면 이 함수들이 다시 계산합니다. */
  const API_URL =
    "https://www.binance.com/bapi/defi/v1/public/wallet-direct/buw/wallet/cex/alpha/all/token/list";
  const LIVE_INTERVAL_MS = 30000;
  const LIVE_TIMEOUT_MS = 15000;
  // 버튼 글자로 지금 상태를 보여 준다: 누르는 중 → 끝남 → 원래대로
  const LIVE_BTN_IDLE = "🔄 실시간 새로고침";
  const LIVE_BTN_BUSY = "⏳ 불러오는 중…";
  const LIVE_BTN_DONE = "✅ 갱신 완료";
  const LIVE_DONE_MS = 1500;
  const AUTO_KEY = "alphaScreener.liveAuto";
  const CHAIN_GROUPS = ["BSC", "Ethereum", "Solana", "Base"];
  /* ---------- 유통량 괴리 (바이낸스·CMC vs CoinGecko) ----------
     scripts/update_data.py 와 같은 기준입니다. 스냅샷(alpha.json)이 들고 있는
     cgSupply(CoinGecko 유통량)로 괴리율을 다시 계산합니다.
     감점은 CoinGecko가 바이낸스(CMC)보다 크게 볼 때만 — 바이낸스가 같거나 크면
     보수적 집계라 감점 0(2026-12-13 수정). */
  const GAP_TOLERANCE = 0.05; // 이 안의 차이는 같은 값(감점 없음)
  const GAP_BADGE = 0.25;     // 이 이상 벌어지면 목록·카드에 ⚠️ 유통량 괴리 배지

  // 감점에 쓰는 괴리율 — CoinGecko > 바이낸스(CMC)일 때만 (cg - cmc) / cg
  function gapApplied(cgSupply, circ) {
    if (!(cgSupply > 0) || !(circ > 0)) return null;
    if (cgSupply <= circ) return 0;
    return (cgSupply - circ) / cgSupply;
  }

  // 표기용 차이 — 방향과 무관하게 둘 중 큰 값 대비(|cg - cmc| / max). 25% 기준은 이 값으로 본다.
  function gapDiffOf(cgSupply, circ) {
    if (!(cgSupply > 0) || !(circ > 0)) return null;
    return Math.abs(cgSupply - circ) / Math.max(cgSupply, circ);
  }
  // 재상장(체인 마이그레이션) 보정 — 최초 상장일 기준 (2026-12-12)
  const RELIST_MIN_DAYS = 7;    // 이보다 짧은 차이는 시점 차이로 보고 보정하지 않는다
  const RELIST_LABEL_DAYS = 30; // 이만큼 벌어지면 '최초 상장 …' 을 함께 보여 준다
  // 🆕 신규상장 필터 — 재상장 보정된 최초 상장일(firstDays) 기준 90일 이내, firstDays 가 없을 때만 days 폴백
  const NEW_LISTING_DAYS = 90;
  function newListingAge(t) {
    if (t && t.firstDays !== null && t.firstDays !== undefined && isFinite(Number(t.firstDays))) return Number(t.firstDays);
    if (t && t.days !== null && t.days !== undefined && isFinite(Number(t.days))) return Number(t.days);
    return null;
  }
  function isNewListing(t) {
    const d = newListingAge(t);
    return d !== null && d <= NEW_LISTING_DAYS;
  }
  /* ---------- 🧟 좀비 코인 감점 — 최초 상장 1년 경과 + 거래량 극저 (2026-12-12)
     scripts/update_data.py 의 zombie_cut 과 같은 기준입니다. 오래돼 신규성 점수가 0에 가까운데
     거래가 끊긴 코인이 유통·가격 점수만으로 상위에 남지 않게 기본점에서 깎습니다.
     - $1천 미만 -20점 · $1천~$5천 -12점 · $5천~$1만 -6점 · $1만 이상은 0점
     최초 상장 1년 미만은 거래량이 적어도 감점 없음(배집 후보 보존). 기본점은 0 아래로 내리지 않음. */
  const ZOMBIE_DAYS = 365;
  const ZOMBIE_VOL_DEAD = 1000;  // 이 아래는 -20점
  const ZOMBIE_VOL_MID = 5000;   // 이 아래는 -12점
  const ZOMBIE_VOL_WEAK = 10000; // 이 아래는 -6점

  /* ---------- 바이낸스 Web3 지갑 레퍼럴 ----------
     알파코인은 바이낸스 Web3 지갑에서 거래하므로 상세 창·푸터에 같은 레퍼럴을 둡니다.
     코드 FJ42B7BW = Web3 지갑 수수료 최대 10% 할인 (tistory-blogger-rules.md에서 확인한 링크). */
  const REF_CODE = "FJ42B7BW";
  const REF_WEB3_URL = "https://web3.binance.com/m/referral?ref=" + REF_CODE;
  const REF_CEX_URL =
    "https://www.binance.com/referral/earn-together/refer2earn-usdc/claim?hl=en&ref=GRO_28502_14HTX&utm_medium=web_share_copy&utm_source=referral_entrance";
  const REF_QR = "assets/binance-web3-referral-qr.png";

  function num(v) {
    const x = typeof v === "number" ? v : parseFloat(v);
    return Number.isFinite(x) ? x : 0;
  }

  // 파이썬 round()와 맞추기: double의 실제 값 기준으로 자릿수를 맞춘다.
  // toFixed 는 0에서 먼 쪽으로 반올림하므로, 딱 .5 로 떨어지는 경계만 파이썬처럼 짝수 쪽으로 고친다.
  function tieIsExact(a, nd) {
    // 17자리 유효숫자(= double을 유일하게 결정하는 자릿수)로 보고 딱 .5 인지 확인
    const m = /^(\d)(?:\.(\d+))?e([+-]\d+)$/.exec(a.toExponential(16));
    if (!m) return false;
    const digits = m[1] + (m[2] || "");
    const cut = parseInt(m[3], 10) + 1 + nd;
    if (cut < 0 || cut >= digits.length) return false;
    if (digits.charAt(cut) !== "5") return false;
    for (let i = cut + 1; i < digits.length; i++) if (digits.charAt(i) !== "0") return false;
    return true;
  }

  function pyRound(x, nd) {
    if (!Number.isFinite(x)) return x;
    const neg = x < 0;
    const a = Math.abs(x);
    const f = Math.pow(10, nd);
    if (tieIsExact(a, nd)) {
      const n = Math.round(a * f);
      const even = n % 2 === 0 ? n : n - 1;
      return (neg ? -even : even) / f;
    }
    const r = Number(a.toFixed(nd));
    return neg ? -r : r;
  }

  function lerp(x, x0, x1, y0, y1) {
    if (x1 === x0) return y1;
    let t = (x - x0) / (x1 - x0);
    t = Math.max(0, Math.min(1, t));
    return y0 + (y1 - y0) * t;
  }

  // anchors: [[x, y], ...] x 오름차순. 구간 사이 선형 보간.
  function piecewise(x, anchors) {
    if (x <= anchors[0][0]) return anchors[0][1];
    const last = anchors[anchors.length - 1];
    if (x >= last[0]) return last[1];
    for (let i = 0; i < anchors.length - 1; i++) {
      const xa = anchors[i][0], ya = anchors[i][1];
      const xb = anchors[i + 1][0], yb = anchors[i + 1][1];
      if (xa <= x && x <= xb) return lerp(x, xa, xb, ya, yb);
    }
    return last[1];
  }

  // 가격은 자릿수 차가 커서 log10 기준으로 보간
  function piecewiseLogPrice(p) {
    if (p <= 0) return 0.0;
    return piecewise(Math.log10(p), [
      [-4.0, 18.0], // $0.0001
      [-3.0, 18.0], // $0.001
      [-2.0, 14.0], // $0.01
      [-1.301, 10.0], // $0.05
      [-1.0, 7.0], // $0.10
      [-0.699, 4.0], // $0.20
      [-0.301, 1.5], // $0.50
      [0.0, 0.0], // $1
    ]);
  }

  function scoreNew(days) {
    if (days === null || days === undefined) return 0.0;
    if (days <= 30) return 35.0;
    if (days <= 90) return lerp(days, 30, 90, 35, 25);
    if (days <= 180) return lerp(days, 90, 180, 25, 15);
    if (days <= 365) return lerp(days, 180, 365, 15, 5);
    if (days <= 730) return lerp(days, 365, 730, 5, 0);
    return 0.0;
  }

  function scoreFloat(ratio) {
    if (ratio === null || ratio === undefined) return 0.0;
    return piecewise(ratio, [
      [0.0, 35.0], [0.05, 35.0], [0.10, 30.0], [0.15, 25.0],
      [0.20, 18.0], [0.30, 8.0], [0.50, 0.0], [1.0, 0.0],
    ]);
  }

  // 1B(10억 개) 기준 환산 가격 = price × totalSupply ÷ 1e9 = FDV ÷ 1e9
  function equivPrice1B(price, total) {
    if (!(total > 0)) return null;
    return price * (total / 1e9);
  }

  // 저가격·가성비 30점 — 개당 가격이 아니라 1B 환산 가격 기준
  function scorePrice(eqPrice, mcapRatio) {
    const pricePts = piecewiseLogPrice(eqPrice || 0.0);
    const burdenPts = piecewise(mcapRatio === null || mcapRatio === undefined ? 1.0 : mcapRatio, [
      [0.0, 12.0], [0.05, 12.0], [0.10, 10.0], [0.20, 7.0],
      [0.30, 4.0], [0.50, 1.0], [0.80, 0.0], [1.0, 0.0],
    ]);
    return [pricePts, burdenPts, Math.min(18.0, pricePts) + Math.min(12.0, burdenPts)];
  }

  function zombieCut(days, vol) {
    if (days === null || days === undefined || days < ZOMBIE_DAYS) return 0;
    const v = vol || 0;
    if (v < ZOMBIE_VOL_DEAD) return 20;
    if (v < ZOMBIE_VOL_MID) return 12;
    if (v < ZOMBIE_VOL_WEAK) return 6;
    return 0;
  }

  function whaleBonus(vr) {
    if (vr >= 1.0) return 10;
    if (vr >= 0.5) return 8;
    if (vr >= 0.2) return 6;
    if (vr >= 0.1) return 4;
    if (vr >= 0.05) return 2;
    return 0;
  }

  /* ---------- API 원본 → 화면용 토큰 (점수·뱃지·1B 환산가 재계산) ---------- */
  function computeToken(raw, prev, highlight, now) {
    const price = num(raw.price);
    const total = num(raw.totalSupply);
    const circ = num(raw.circulatingSupply);
    const mcap = num(raw.marketCap) || price * circ;
    const fdv = num(raw.fdv) || price * total;
    const vol = num(raw.volume24h);
    const ratio = total > 0 ? circ / total : null;
    const mcapRatio = fdv > 0 ? mcap / fdv : null;
    const eq1b = equivPrice1B(price, total);

    const lt = num(raw.listingTime);
    const listed = lt > 0 ? new Date(lt) : null;
    const days = listed ? Math.max(0, (now - listed.getTime()) / 86400000) : null;

    // 최초 상장일 기준 경과일 — 재상장(체인 마이그레이션) 코인의 신규성 착시 보정
    const firstIso = (prev && prev.firstListedAt) || null;
    let firstDays = days;
    if (firstIso) {
      const fd = new Date(firstIso);
      if (!isNaN(fd.getTime())) firstDays = Math.max(0, (now - fd.getTime()) / 86400000);
    }
    const relistDays = days !== null && firstDays !== null ? firstDays - days : null;
    const effDays = relistDays !== null && relistDays >= RELIST_MIN_DAYS ? firstDays : days;

    const sNew = scoreNew(effDays);
    const sFloatRaw = scoreFloat(ratio);
    // 유통량 착시 보정 — CoinGecko가 바이낸스(CMC)보다 크게 볼 때만 그 차이만큼 감점(2026-12-13)
    const cgSupply = prev && prev.cgSupply ? num(prev.cgSupply) : null;
    const gapRatio = gapApplied(cgSupply, circ);
    const gapDiff = gapDiffOf(cgSupply, circ);
    const gapMult = gapRatio !== null && gapRatio > GAP_TOLERANCE ? 1 - gapRatio : 1;
    const sFloat = sFloatRaw * gapMult;
    const parts = scorePrice(eq1b, mcapRatio);
    const pPts = parts[0], bPts = parts[1], sPrice = parts[2];
    // 🧟 1년 경과 + 저거래량 감점 — 기본점에서 빼고 0점 아래로는 내리지 않음
    const zCut = zombieCut(effDays, vol);
    const base = Math.max(0.0, sNew + sFloat + sPrice - zCut);

    const vr = mcap > 0 ? vol / mcap : 0.0;
    const wh = whaleBonus(vr);
    // 전일(직전 스냅샷) 대비 — 기준값은 스냅샷 토큰이 들고 있는 prevHolders·prevVolume24h
    const liq = num(raw.liquidity);
    const holders = Math.trunc(num(raw.holders));
    const baseHolders = prev ? num(prev.prevHolders) : 0;
    const baseVol = prev ? num(prev.prevVolume24h) : 0;
    const holderChangePct = baseHolders > 0 && holders > 0
      ? pyRound((holders / baseHolders - 1) * 100, 2) : null;
    const volChangePct = baseVol > 0 ? pyRound((vol / baseVol - 1) * 100, 2) : null;
    const turnoverRatio = liq > 0 ? pyRound(vol / liq, 4) : null;
    let ev = 0;
    const badges = [];
    if (raw.onlineAirdrop) { ev += 4; badges.push({ k: "airdrop", t: "🎁 에어드랍", w: 4 }); }
    if (raw.onlineTge) { ev += 4; badges.push({ k: "tge", t: "🎉 TGE", w: 4 }); }
    if (raw.hotTag) { ev += 2; badges.push({ k: "hot", t: "🔥 핫태그", w: 2 }); }
    if (wh) badges.push({ k: "whale", t: "🐳 수급", w: wh });
    const bk = highlight ? 5 : 0;
    if (bk) badges.push({ k: "backer", t: "🏢 백커/이벤트", w: 5 });

    const bonus = wh + ev + bk;
    const totalScore = base + bonus;
    const chain = raw.chainName || "기타";

    return {
      symbol: raw.symbol || "",
      name: raw.name || "",
      chain,
      chainGroup: CHAIN_GROUPS.indexOf(chain) >= 0 ? chain : "기타",
      contract: raw.contractAddress || "",
      alphaId: raw.alphaId || "",
      tokenId: raw.tokenId || "",
      // 스냅샷에 있던 로컬 아이콘·백커/이벤트는 유지, 스냅샷에 없던 코인은 API 아이콘
      icon: (prev && prev.icon) || raw.iconUrl || "",
      isNew: !prev,
      // 프로젝트 설명·공식 사이트·분류는 스냅샷(alpha.json)에서 그대로 이어받는다
      purposeShort: (prev && prev.purposeShort) || "",
      purposeDetail: (prev && prev.purposeDetail) || "",
      descriptionEn: (prev && prev.descriptionEn) || "",
      website: (prev && prev.website) || "",
      category: (prev && prev.category) || "",
      price,
      eqPrice1B: eq1b === null ? null : pyRound(eq1b, 10),
      change24h: num(raw.percentChange24h),
      marketCap: mcap,
      fdv,
      volume24h: vol,
      liquidity: num(raw.liquidity),
      holderChangePct,
      volChangePct,
      turnoverRatio,
      prevHolders: baseHolders > 0 ? baseHolders : null,
      prevVolume24h: baseVol > 0 ? baseVol : null,
      totalSupply: total,
      supplyB: total > 0 ? pyRound(total / 1e9, 4) : null,
      circulatingSupply: circ,
      // 다른 출처(CoinGecko) 유통량 — 괴리 계산·표기용
      cgSupply,
      cgRatio: cgSupply && total > 0 ? pyRound(cgSupply / total, 6) : null,
      cgId: (prev && prev.cgId) || "",
      gapRatio: gapRatio === null ? null : pyRound(gapRatio, 4),
      gapDiff: gapDiff === null ? null : pyRound(gapDiff, 4),
      holders: Math.trunc(num(raw.holders)),
      count24h: Math.trunc(num(raw.count24h)),
      listedAt: listed ? listed.toISOString() : null,
      days: days === null ? null : pyRound(days, 1),
      firstListedAt: (prev && prev.firstListedAt) || (listed ? listed.toISOString() : null),
      firstDays: firstDays === null ? null : pyRound(firstDays, 1),
      relistDays: relistDays === null ? null : pyRound(relistDays, 1),
      relistSrc: (prev && prev.relistSrc) || null,
      // 리브랜딩(구형 코인 교체) 표기 — 스냅샷 값을 그대로 이어받는다(2026-12-12)
      rebrandFrom: (prev && prev.rebrandFrom) || null,
      rebrandNote: (prev && prev.rebrandNote) || null,
      ratio: ratio === null ? null : pyRound(ratio, 6),
      volMcap: pyRound(vr, 4),
      score: {
        new: pyRound(sNew, 1),
        floatRaw: pyRound(sFloatRaw, 1),
        float: pyRound(sFloat, 1),
        gapCut: pyRound(sFloatRaw - sFloat, 1),
        price: pyRound(sPrice, 1),
        priceLow: pyRound(Math.min(18.0, pPts), 1),
        burden: pyRound(Math.min(12.0, bPts), 1),
        zombieCut: pyRound(zCut, 1),
        base: pyRound(base, 1),
        bonus,
        total: pyRound(totalScore, 1),
      },
      badges,
      announcements: (prev && prev.announcements) || [],
      // 상장 거래소는 스냅샷(alpha.json) 값을 그대로 이어받는다(실시간 API에는 없음)
      exchanges: (prev && prev.exchanges !== undefined) ? prev.exchanges : null,
      // 선물 펀딩·OI(⚡ 스퀴즈) — 실시간 시세 갱신 뒤에도 스냅샷 값을 유지한다
      squeeze: (prev && prev.squeeze) || null,
      cmcSlug: (prev && prev.cmcSlug) || "",
      highlight: highlight
        ? {
            backer: highlight.backer || "",
            note: highlight.note || "",
            link: highlight.link || "",
            checked: highlight.checked || "",
          }
        : null,
      rank: 0,
    };
  }

  function computeMeta(tokens, now) {
    const eqOk = (t, cap) => t.eqPrice1B !== null && t.eqPrice1B !== undefined && t.eqPrice1B <= cap;
    const core = tokens.filter((t) => (t.ratio || 1) <= 0.25 && eqOk(t, 0.2)).length;
    const loose = tokens.filter((t) => (t.ratio || 1) <= 0.3 && eqOk(t, 0.25)).length;
    const coreBoth = tokens.filter((t) => (t.ratio || 1) <= 0.25 && eqOk(t, 0.2) && t.price <= 0.2).length;
    const coreReal = tokens.filter((t) => (t.ratio || 1) <= 0.25 && t.price <= 0.2).length;
    const ratios = tokens.map((t) => t.ratio).filter((r) => r !== null);
    const stamp = kstStamp(new Date(now));
    return {
      as_of: stamp.replace(" ", "T") + "+09:00",
      as_of_kst: stamp + " KST",
      live: true,
      count: tokens.length,
      core,
      core_both: coreBoth,
      core_real: coreReal,
      loose,
      bsc: tokens.filter((t) => t.chainGroup === "BSC").length,
      avg_ratio: ratios.length ? pyRound(ratios.reduce((a, b) => a + b, 0) / ratios.length, 4) : null,
      source: API_URL,
      highlights_count: tokens.filter((t) => t.highlight).length,
      // 기준 스냅샷의 시장 컨텍스트·변화율 기준 시점은 그대로 이어받는다
      marketContext: (state.snapshotMeta && state.snapshotMeta.marketContext) || null,
      prev_as_of: (state.snapshotMeta && state.snapshotMeta.prev_as_of) || null,
      prev_age_h: state.snapshotMeta ? state.snapshotMeta.prev_age_h : null,
    };
  }

  function kstStamp(d) {
    const k = new Date(d.getTime() + 9 * 3600 * 1000);
    const iso = k.toISOString();
    return iso.slice(0, 10) + " " + iso.slice(11, 19);
  }

  /* ---------- 숫자 포맷 ---------- */
  function fmtPrice(p) {
    if (!p && p !== 0) return "–";
    if (p === 0) return "$0";
    if (p >= 1) return "$" + p.toLocaleString("en-US", { maximumFractionDigits: 2 });
    // 유효숫자 4자리, 아주 작은 값은 $0.0₅ 형태로
    if (p < 0.0001) {
      const s = p.toFixed(12);
      const m = s.match(/^0\.(0+)(\d+)/);
      if (m) {
        const zeros = m[1].length;
        const digits = m[2].replace(/0+$/, "").slice(0, 4);
        const sub = String(zeros).replace(/\d/g, (d) => "₀₁₂₃₄₅₆₇₈₉"[+d]);
        return "$0.0" + sub + digits;
      }
    }
    let s = p.toPrecision(4);
    if (s.includes("e")) s = p.toFixed(8);
    s = s.replace(/(\.\d*?)0+$/, "$1").replace(/\.$/, "");
    return "$" + s;
  }

  function fmtUsd(v) {
    if (!v && v !== 0) return "–";
    const a = Math.abs(v);
    if (a >= 1e9) return "$" + (v / 1e9).toFixed(2) + "B";
    if (a >= 1e8) return "$" + (v / 1e6).toFixed(0) + "M";
    if (a >= 1e6) return "$" + (v / 1e6).toFixed(1) + "M";
    if (a >= 1e3) return "$" + (v / 1e3).toFixed(1) + "K";
    if (a >= 1) return "$" + v.toFixed(0);
    return "$" + v.toFixed(2);
  }

  function fmtNum(v) {
    if (v === null || v === undefined || Number.isNaN(v)) return "–";
    const a = Math.abs(v);
    if (a >= 1e9) return (v / 1e9).toFixed(2) + "B";
    if (a >= 1e6) return (v / 1e6).toFixed(2) + "M";
    if (a >= 1e3) return (v / 1e3).toFixed(1) + "K";
    return String(v);
  }

  // 보유자 수 — 카드 칸이 좁아 13.7K · 2.27M 처럼 짧게. 값이 없으면 –
  function fmtHolders(v) {
    const n = num(v);
    if (!n) return "–";
    return fmtNum(n);
  }

  function fmtPct(r) {
    if (r === null || r === undefined) return "–";
    const v = r * 100;
    return (v < 10 ? v.toFixed(1) : v.toFixed(0)) + "%";
  }

  /* ---------- 전일 대비 증감률 · 회전율 (2026-12-06 추가) ----------
     증감률은 스냅샷을 만들 때 서버가 전일(직전 24시간 전과 가장 가까운 회차) 기준으로 계산해
     holderChangePct·volChangePct 로 넣어 두고, 실시간 새로고침 때는 스냅샷이 들고 있는
     기준값(prevHolders·prevVolume24h)으로 다시 계산합니다. */
  function fmtDelta(v) {
    if (v === null || v === undefined || !Number.isFinite(Number(v))) return "";
    const n = Number(v);
    const a = Math.abs(n);
    return (n > 0 ? "▲" : n < 0 ? "▼" : "") + (a < 10 ? a.toFixed(1) : a.toFixed(0)) + "%";
  }

  function deltaCls(v) {
    const n = Number(v);
    return n > 0 ? "up" : n < 0 ? "down" : "flat";
  }

  // 작은 증감 표시 — 값이 없으면 아무것도 그리지 않는다(null 은 '–' 대신 생략)
  function deltaHtml(v, extraCls) {
    const txt = fmtDelta(v);
    if (!txt) return "";
    return `<em class="dlt ${deltaCls(v)}${extraCls ? " " + extraCls : ""}">${txt}</em>`;
  }

  function turnoverOf(t) {
    if (t.turnoverRatio !== null && t.turnoverRatio !== undefined) return Number(t.turnoverRatio);
    const liq = num(t.liquidity);
    return liq > 0 ? num(t.volume24h) / liq : null;
  }

  /* ---------- ✨ 통합 추천 (v2 지표) ----------
     스크리너 추천점수(score) + v2 가산점 = 통합점수(comboScore).
     대상 조건은 scripts/update_data.py 의 'combo' 성과 그룹과 같다.
       일반 코인(토큰화 주식 제외) · 제거예고 없음 · 유동성 $100K↑ ·
       24h 거래량 $50K↑ · 회전율 0.2x↑ · 24h 등급 +25% 미만(추격 구간 제외) */
  function comboOk(t) {
    if (isStockCoin(t)) return false;
    if (hasDelist(t)) return false;
    if (num(t.liquidity) < 100000) return false;
    if (num(t.volume24h) < 50000) return false;
    const tr = turnoverOf(t);
    if (tr === null || tr < 0.2) return false;
    if (num(t.change24h) >= 25) return false;
    return true;
  }

  function comboParts(t) {
    let bonus = 0;
    const why = [];
    const hv = t.holderChangePct;
    if (hv !== null && hv !== undefined) {
      if (hv >= 5) { bonus += 6; why.push("👥 홀더 +" + hv.toFixed(1) + "%"); }
      else if (hv > 0) { bonus += 4; why.push("👥 홀더 +" + hv.toFixed(1) + "%"); }
    }
    const vv = t.volChangePct;
    if (vv !== null && vv !== undefined) {
      if (vv >= 50) { bonus += 6; why.push("📊 거래량 +" + Math.round(vv) + "%"); }
      else if (vv > 0) { bonus += 4; why.push("📊 거래량 +" + Math.round(vv) + "%"); }
    }
    const tr = turnoverOf(t);
    if (tr !== null) {
      if (tr >= 0.2 && tr <= 3) { bonus += 4; why.push("🔄 회전 " + fmtTurnover(tr)); }
      else if (tr > 3) { bonus += 2; why.push("🔄 회전 " + fmtTurnover(tr) + " (과열)"); }
    }
    if (num(t.liquidity) >= 300000) { bonus += 4; why.push("💧 유동성 탄탄"); }
    const sig = getTradePlan(t).key;
    if (sig === "buy") { bonus += 6; why.push("🟢 매수검토"); }
    else if (sig === "chase") { bonus -= 4; why.push("🔥 추격 구간 −4"); }
    else if (sig === "careful") { bonus -= 4; why.push("⛔ 주의 −4"); }
    return { total: pyRound(t.score.total + bonus, 1), bonus, why };
  }

  function comboScore(t) {
    return comboParts(t).total;
  }

  function comboBadgeHtml(t, cls) {
    const c = comboParts(t);
    const tip = `✨ 통합점수 ${c.total.toFixed(0)} = 추천점수 ${t.score.total.toFixed(0)}` +
      (c.bonus ? ` ${c.bonus > 0 ? "+" : "−"}${Math.abs(c.bonus)}` : "") +
      (c.why.length ? ` · ${c.why.join(" · ")}` : "");
    return `<span class="combo-b${c.bonus < 0 ? " minus" : ""}${cls ? " " + cls : ""}" title="${esc(tip)}">✨ ${c.total.toFixed(0)}</span>`;
  }

  /* 상세 모달의 ✨ 통합점수 요약 — 추천점수 + 가감점 = 통합점수와 그 근거를 한 덩어리로.
     목록·모바일 카드의 ✨ 배지(title 툴팁)와 같은 내용을 손가락으로도 읽을 수 있게 펼친 것 */
  function comboSummaryHtml(t) {
    const c = comboParts(t);
    const base = t.score.total.toFixed(0);
    const sign = c.bonus > 0 ? "+" : c.bonus < 0 ? "−" : "±";
    const eq = c.bonus
      ? `추천점수 ${base}점 ${sign} 가감점 ${Math.abs(c.bonus)}점`
      : `추천점수 ${base}점 · 가감점 없음`;
    const why = c.why.length
      ? c.why.map((w) => `<span class="mc-chip">${esc(w)}</span>`).join("")
      : `<span class="mc-chip none">가감 요인 없음</span>`;
    return `
          <div class="m-combo${c.bonus < 0 ? " minus" : ""}">
            <div class="mc-top">
              <span class="mc-k">✨ 통합점수</span>
              <b class="mc-v">${c.total.toFixed(0)}</b>
              <span class="mc-eq">${eq}</span>
            </div>
            <div class="mc-why">${why}</div>
          </div>`;
  }

  function fmtTurnover(v) {
    if (v === null || v === undefined || !Number.isFinite(Number(v))) return "–";
    const n = Number(v);
    if (n >= 100) return Math.round(n) + "x";
    if (n >= 10) return n.toFixed(0) + "x";
    if (n >= 1) return n.toFixed(1) + "x";
    if (n >= 0.1) return n.toFixed(1) + "x";
    return n > 0 ? "<0.1x" : "0x";
  }

  // 회전율 배지 — 3배 이상이면 '높음'으로 강조(유동성 대비 거래가 활발)
  function turnBadgeHtml(t, extraCls) {
    const v = turnoverOf(t);
    if (v === null) return "";
    const hot = v >= 3;
    return `<span class="bdg turn${hot ? " hi" : ""}${extraCls ? " " + extraCls : ""}" title="회전율 ${fmtTurnover(v)} = 24h 거래량 ÷ 유동성${hot ? " · 유동성 대비 거래가 많이 도는 구간입니다" : ""}">회전 ${fmtTurnover(v)}</span>`;
  }

  // PC 목록의 유통비율 칸 아래에 붙는 작은 회전율 표시(배지와 같은 정보를 좁은 칸에 맞춘 것)
  function turnPillHtml(t) {
    const v = turnoverOf(t);
    if (v === null) return "";
    const hot = v >= 3;
    return `<span class="turn-pill${hot ? " hi" : ""}" title="회전율 ${fmtTurnover(v)} = 24h 거래량 ÷ 유동성${hot ? " · 유동성 대비 거래가 많이 도는 구간입니다" : ""}">회전 ${fmtTurnover(v)}</span>`;
  }

  function fmtDays(d) {
    if (d === null || d === undefined) return "–";
    if (d < 1) return "오늘";
    if (d < 45) return Math.round(d) + "일";
    if (d < 365) return (d / 30.44).toFixed(1) + "개월";
    return (d / 365).toFixed(1) + "년";
  }

  function fmtDate(iso) {
    if (!iso) return "–";
    const d = new Date(iso);
    const kst = new Date(d.getTime() + 9 * 3600 * 1000);
    return kst.toISOString().slice(0, 10);
  }

  // 재상장(체인 마이그레이션)·리브랜딩 코인 — '최초 상장일' 기준으로 보여 준다(2026-12-12)
  function relistInfo(t) {
    const rd = num(t.relistDays);
    if (!rd || rd < RELIST_LABEL_DAYS || !t.firstListedAt) return null;
    // 리브랜딩(구형 코인을 새 이름·티커·컨트랙트로 교체)은 표현을 따로 쓴다 — 2026-12-12
    const isRebrand = /rebrand/.test(String(t.relistSrc || ""));
    const why = isRebrand
      ? (t.rebrandFrom ? `리브랜딩: 구 ${t.rebrandFrom}` : "리브랜딩")
      : "알파 재상장";
    return {
      rd,
      isRebrand,
      why,
      title: `최초 상장 ${fmtDate(t.firstListedAt)} (${fmtDays(t.firstDays)} 경과) · ` +
             `${why}${isRebrand && t.rebrandNote ? ` — ${t.rebrandNote}` : ""} · ` +
             `알파 재상장 ${fmtDate(t.listedAt)} (${fmtDays(t.days)} 경과)`,
    };
  }

  // '최신 상장 순'도 신규성 점수와 같은 기준(최초 상장일)으로 섮는다(2026-12-12)
  function ageDays(t) {
    if (num(t.relistDays) >= RELIST_MIN_DAYS && t.firstDays !== null && t.firstDays !== undefined) {
      return num(t.firstDays);
    }
    return t.days === null || t.days === undefined ? null : num(t.days);
  }

  function sinceHtml(t) {
    const rl = relistInfo(t);
    if (!rl) return fmtDays(t.days);
    return `<span title="${esc(rl.title)}">${fmtDays(t.firstDays)}<i class="rl-mark">${rl.isRebrand ? "⇄" : "↻"}</i></span>`;
  }

  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  }

  function iconHtml(t, cls) {
    const sym = esc(t.symbol || "?");
    if (t.icon) {
      return `<img src="${esc(t.icon)}" alt="" loading="lazy" decoding="async" referrerpolicy="no-referrer" onerror="this.replaceWith(Object.assign(document.createElement('span'),{className:'ph ${cls || ""}',textContent:'${sym.slice(0, 2)}'}))">`;
    }
    return `<span class="ph ${cls || ""}">${esc(sym.slice(0, 2))}</span>`;
  }

  function chainClass(c) {
    return c === "BSC" ? "bsc" : c === "Ethereum" ? "eth" : c === "Solana" ? "sol" : c === "Base" ? "base" : "etc";
  }

  /* ---------- 상장 거래소 아이콘 ----------
     외부 이미지를 쓰지 않고 인라인 SVG로 그립니다(깨질 일 없음).
     exchanges 는 scripts/update_data.py 가 CoinMarketCap 마켓 페어를 컨트랙트 주소로 확인해 넣은 값입니다.
     바이낸스 알파는 이 사이트의 기본 플랫폼이라 거래소 목록에서 뺍니다. */
  const EXCH = {
    upbit: { name: "업비트", color: "#093687", ink: "#fff",
      mark: '<path d="M12 6.1 17.6 12.3h-3.7v5.6h-3.8v-5.6H6.4z" fill="#fff"/>' },
    bithumb: { name: "빗썸", color: "#F37321", ink: "#fff",
      mark: '<rect x="6.9" y="5.6" width="3.4" height="12.8" rx="1.6" fill="#fff"/><circle cx="14" cy="14.2" r="4.1" fill="#fff"/>' },
    coinone: { name: "코인원", color: "#006BD6", ink: "#fff",
      mark: '<path d="M16.9 8.9a5.9 5.9 0 1 0 0 6.2" fill="none" stroke="#fff" stroke-width="2.7" stroke-linecap="round"/>' },
    binance: { name: "바이낸스", color: "#F0B90B", ink: "#0B1220",
      mark: '<g transform="scale(.75)" fill="#0B1220"><path d="M16 6l3.2 3.2L16 12.4l-3.2-3.2L16 6zm-7.4 7.4L11.8 10l3.2 3.2-3.2 3.2-3.2-3.2zm14.8 0l-3.2 3.2-3.2-3.2L20.2 10l3.2 3.4zM16 15.6l3.2 3.2L16 22l-3.2-3.2 3.2-3.2zm0 8l3.2 3.2L16 30l-3.2-3.2L16 23.6z"/></g>' },
    okx: { name: "OKX", color: "#0B0E11", ink: "#fff",
      mark: '<path d="M8.3 8.3 15.7 15.7M15.7 8.3 8.3 15.7" stroke="#fff" stroke-width="2.8" stroke-linecap="round"/>' },
    bybit: { name: "바이비트", color: "#FF9C2E", ink: "#12141A",
      mark: '<path d="M7.8 5.6h5.8a3.1 3.1 0 0 1 0 6.2H7.8zM7.8 11.8h6.2a3.3 3.3 0 0 1 0 6.6H7.8z" fill="#12141A"/>' },
    bitget: { name: "비트겟", color: "#001F29", ink: "#00F0FF",
      mark: '<path d="M12 5.3 17.6 8.5v6.6L12 18.7l-5.6-3.6V8.5z" fill="none" stroke="#00F0FF" stroke-width="2.1" stroke-linejoin="round"/><path d="M9.4 10.3h5.2" stroke="#00F0FF" stroke-width="2.1" stroke-linecap="round"/>' },
    coinbase: { name: "코인베이스", color: "#0052FF", ink: "#fff",
      mark: '<path fill-rule="evenodd" d="M12 4.5a7.5 7.5 0 1 0 0 15 7.5 7.5 0 0 0 0-15zm-2.7 5.3h5.4v4.4H9.3z" fill="#fff"/>' },
    gate: { name: "게이트", color: "#01505F", ink: "#fff",
      mark: '<path d="M16.9 9.3A5.7 5.7 0 1 0 17.4 13H12" fill="none" stroke="#fff" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/>' },
    mexc: { name: "MEXC", color: "#1463FE", ink: "#fff",
      mark: '<path d="M6.4 17.2V8.4l5.6 5.1 5.6-5.1v8.8" fill="none" stroke="#fff" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"/>' },
  };
  const EXCH_ORDER = ["upbit", "bithumb", "coinone", "binance", "okx", "bybit", "bitget", "coinbase", "gate", "mexc"];
  const EXCH_KR = ["upbit", "bithumb", "coinone"];
  const EXCH_GLOBAL = ["okx", "bybit", "bitget", "gate", "mexc"];
  const EXCH_FILTER_LBL = {
    all: "", kr: "국내 거래소", "binance-spot": "바이낸스 현물", "binance-perp": "바이낸스 선물",
    global: "글로벌 거래소", coinbase: "코인베이스", none: "알파 전용",
  };

  function exchModes(t, key) {
    const e = t && t.exchanges;
    return (e && e[key]) || [];
  }

  function hasExch(t, key, mode) {
    const m = exchModes(t, key);
    return mode ? m.indexOf(mode) >= 0 : m.length > 0;
  }

  function exchTitle(key, modes) {
    const ko = (EXCH[key] && EXCH[key].name) || key;
    const mm = (modes || []).map((m) => (m === "perp" ? "선물" : "현물"));
    return mm.length ? `${ko} (${mm.join("·")})` : ko;
  }

  // modes: ["spot"]·["perp"]·["spot","perp"] — 아래 오른쪽 점 = 현물, 위 오른쪽 삼각 = 선물
  function exchIconHtml(key, modes, cls) {
    const e = EXCH[key];
    if (!e) return "";
    const m = modes || [];
    const marks =
      (m.indexOf("spot") >= 0 ? `<circle cx="19.3" cy="20.2" r="1.8" fill="${e.ink}"/>` : "") +
      (m.indexOf("perp") >= 0 ? `<path d="M19.3 14.2l2.2 3.7h-4.4z" fill="${e.ink}"/>` : "");
    return `<span class="xic${cls ? " " + cls : ""}" title="${esc(exchTitle(key, m))}">` +
      `<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">` +
      `<rect width="24" height="24" rx="6.6" fill="${e.color}"/>${e.mark}${marks}</svg></span>`;
  }

  // 글자 없이 아이콘만 — 목록은 max 개까지 + 나머지는 +N 배지(툴팁에 이름)
  function exchStripHtml(t, max) {
    const e = t && t.exchanges;
    if (!e) return "";
    const keys = EXCH_ORDER.filter((k) => (e[k] || []).length);
    if (!keys.length) return "";
    const cap = max || keys.length;
    const shown = keys.slice(0, cap);
    const rest = keys.slice(cap);
    let html = shown.map((k) => exchIconHtml(k, e[k])).join("");
    if (rest.length) {
      const tip = rest.map((k) => exchTitle(k, e[k])).join(" · ");
      html += `<span class="xic xic-more" title="${esc(tip)}">+${rest.length}</span>`;
    }
    return `<span class="xstrip">${html}</span>`;
  }

  function exchMatch(t, f) {
    if (f === "all") return true;
    const e = t && t.exchanges;
    if (f === "none") return !!e && Object.keys(e).length === 0;
    if (!e) return false;
    if (f === "kr") return EXCH_KR.some((k) => hasExch(t, k));
    if (f === "binance-spot") return hasExch(t, "binance", "spot");
    if (f === "binance-perp") return hasExch(t, "binance", "perp");
    if (f === "global") return EXCH_GLOBAL.some((k) => hasExch(t, k));
    if (f === "coinbase") return hasExch(t, "coinbase");
    return true;
  }

  /* 필터 칩의 작은 아이콘 — data-x="upbit,bithumb" 또는 data-x="binance:spot" */
  function hydrateExchIcons() {
    document.querySelectorAll("[data-x]").forEach((el) => {
      const parts = String(el.dataset.x || "").split(",").filter(Boolean);
      el.innerHTML = parts
        .map((p) => {
          const bits = p.split(":");
          return exchIconHtml(bits[0], bits[1] ? [bits[1]] : []);
        })
        .join("");
    });
  }

  /* ---------- 코인별 공지: 제목에서 '이 코인'이라고 명시된 것만 뽑는다 ---------- */
  // 괄호 안 티커 (CT) (RIVER) — 날짜 괄호 (2026-11-27)는 하이픈 때문에 걸리지 않는다
  const PAREN_SYM = /\(([A-Z0-9]{1,12})\)/g;
  // 선물 계약 표기 CTUSDT → CT, HYPEUSDC → HYPE
  const PERP_SYM = /(?<![A-Z0-9])([A-Z0-9]{1,10})(?:USDT|USDC|FDUSD)(?![A-Z0-9])/g;
  const DELIST_WORD = /\b(?:Delist|Delisting|Delists|Remove|Removal|Removes|Removing)\b/i;
  // 제거·상장폐지 문구 뒤의 대문자 토큰 목록. 한 글자 토큰은 잡지 않는다.
  const TICKER_SEQ = /[A-Z0-9\u4e00-\u9fff]{2,12}(?:\s*(?:,|&|and)\s*[A-Z0-9\u4e00-\u9fff]{1,12})+/g;
  const PERP_SUFFIX = /(?:USDT|USDC|FDUSD)$/;
  // 코인 풀네임 매칭에서 뺄 일반 단어
  const NAME_STOP = new Set(
    ("binance alpha spot futures margin contract contracts perpetual trading trade trader " +
      "notice removal delist delisting listing listed new update announcement article " +
      "reward rewards voucher vouchers competition campaign program activity activities " +
      "share shares earn simple convert deposit withdraw withdrawal wallet market markets " +
      "price prices global community season series exclusive limited special bonus task tasks " +
      "leaderboard prize pool user users hour hours daily weekly month monthly year years " +
      "based total support supports close closes closure launch launches addition remains remain " +
      "crypto token tokens will with from your this that have been more than on in").split(" ")
  );
  const NAME_OK = /^[A-Za-z0-9][A-Za-z0-9 .'&-]*$/;

  function escapeRe(s) {
    return String(s).replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  }

  function titleSymbols(title) {
    const out = new Set();
    let m;
    PAREN_SYM.lastIndex = 0;
    while ((m = PAREN_SYM.exec(title))) out.add(m[1].toUpperCase());
    PERP_SYM.lastIndex = 0;
    while ((m = PERP_SYM.exec(title))) out.add(m[1].toUpperCase());
    if (DELIST_WORD.test(title)) {
      TICKER_SEQ.lastIndex = 0;
      while ((m = TICKER_SEQ.exec(title))) {
        m[0].split(/\s*(?:,|&|and)\s*/).forEach((raw) => {
          const part = raw.trim();
          if (!part || part.toUpperCase() !== part) return;
          out.add(part.toUpperCase());
          const base = part.replace(PERP_SUFFIX, "");
          if (base && base !== part && base.length >= 2) out.add(base);
        });
      }
    }
    return out;
  }

  function nameIndex(tokens) {
    const idx = new Map();
    tokens.forEach((t) => {
      const name = String(t.name || "").trim();
      if (name.length < 5 || NAME_STOP.has(name.toLowerCase())) return;
      if (!NAME_OK.test(name) || name.toLowerCase() === String(t.symbol || "").toLowerCase()) return;
      if (!idx.has(name)) idx.set(name, new Set());
      idx.get(name).add(String(t.symbol || "").toUpperCase());
    });
    return idx;
  }

  function matchAnnouncements(tokens, articles, now) {
    const alive = new Set(tokens.map((t) => String(t.symbol || "").toUpperCase()));
    const names = nameIndex(tokens);
    const out = new Map();
    articles.forEach((a) => {
      const kind = a.type || "event";
      const when = Date.parse(a.date + "T00:00:00+09:00");
      if (!Number.isFinite(when)) return;
      if (now - when > (ANN_WINDOW_DAYS[kind] || 60) * 86400000) return;
      const title = a.title || "";
      const hit = new Set();
      titleSymbols(title).forEach((s) => { if (alive.has(s)) hit.add(s); });
      names.forEach((syms, name) => {
        if (!new RegExp("(?<![A-Za-z0-9])" + escapeRe(name) + "(?![A-Za-z0-9])").test(title)) return;
        syms.forEach((s) => { if (alive.has(s)) hit.add(s); });
      });
      if (!hit.size) return;
      hit.forEach((sym) => {
        if (!out.has(sym)) out.set(sym, []);
        out.get(sym).push({ title: a.title, date: a.date, type: kind, code: a.code, url: a.url });
      });
    });
    return out;
  }

  // 같은 공지를 코드 기준으로 합치고, 최신순 정렬 후 기간이 지난 것은 뺀다
  function mergeNotices(existing, found, now) {
    const byCode = new Map();
    (existing || []).concat(found || []).forEach((a) => {
      if (!a || !a.code) return;
      if (!byCode.has(a.code)) byCode.set(a.code, a);
    });
    const rows = [];
    byCode.forEach((a) => {
      const when = Date.parse(a.date + "T00:00:00+09:00");
      if (Number.isFinite(when) && now - when > (ANN_WINDOW_DAYS[a.type] || 60) * 86400000) return;
      rows.push(a);
    });
    rows.sort((x, y) => {
      if (x.date !== y.date) return x.date < y.date ? 1 : -1;
      return (x.type === "delist" ? 0 : 1) - (y.type === "delist" ? 0 : 1);
    });
    return rows.slice(0, ANN_MAX);
  }

  async function fetchAnnouncements() {
    const ctl = typeof AbortController !== "undefined" ? new AbortController() : null;
    const timer = ctl ? setTimeout(() => ctl.abort(), ANN_TIMEOUT_MS) : null;
    try {
      const lists = await Promise.all(
        ANN_CATALOGS.map(async ([cid, kind]) => {
          const res = await fetch(ANN_API.replace("{cid}", cid).replace("{page}", 1), {
            cache: "no-store",
            headers: { accept: "application/json" },
            referrerPolicy: "no-referrer",
            signal: ctl ? ctl.signal : undefined,
          });
          if (!res.ok) throw new Error("HTTP " + res.status);
          const body = await res.json();
          const cat = ((body && body.data && body.data.catalogs) || [])[0];
          return (cat && cat.articles ? cat.articles : []).map((a) => ({
            code: String(a.code || ""),
            title: String(a.title || "").trim(),
            date: kstDate(a.releaseDate),
            type: DELIST_WORD.test(String(a.title || "")) ? "delist" : kind,
            url: ANN_DETAIL + a.code,
          }));
        })
      );
      const merged = new Map();
      lists.forEach((rows) => rows.forEach((a) => {
        if (!a.code || !a.title) return;
        const prev = merged.get(a.code);
        if (prev && prev.type === "delist") return;
        merged.set(a.code, a);
      }));
      return Array.from(merged.values());
    } finally {
      if (timer) clearTimeout(timer);
    }
  }

  function kstDate(ms) {
    const n = Number(ms);
    if (!Number.isFinite(n) || n <= 0) return "";
    const d = new Date(n + 9 * 3600 * 1000);
    return d.toISOString().slice(0, 10);
  }

  function noticeChips(t) {
    const rows = t.announcements || [];
    if (!rows.length) return [];
    const chips = [];
    if (rows.some((a) => a.type === "delist")) chips.push({ k: "noticedel", t: "⚠️ 제거예고" });
    chips.push({ k: "notice", t: "📢 공지" });
    return chips;
  }

  function noticeChipsHtml(list, limit) {
    const rows = limit ? list.slice(0, limit) : list;
    return rows.map((b) => `<span class="bdg ${b.k}">${b.t}</span>`).join("");
  }

  function badgesHtml(list, limit) {
    if (!list || !list.length) return "";
    const shown = limit ? list.slice(0, limit) : list;
    const rest = list.length - shown.length;
    const html = shown.map((b) => `<span class="bdg ${b.k}" title="${b.w}점 가점">${BADGE_LBL[b.k] || esc(b.t)}${b.w ? " +" + b.w : ""}</span>`).join("");
    return html + (rest > 0 ? `<span class="bdg more" title="${esc(list.slice(limit).map((b) => b.t).join(", "))}">+${rest}</span>` : "");
  }

  /* ---------- 유통량 괴리 표기 (바이낸스·CMC vs CoinGecko) ---------- */
  function gapPctOf(t) {
    const g = t.gapRatio;
    if (g === null || g === undefined) return null;
    const n = Number(g);
    return Number.isFinite(n) ? n : null;
  }

  function gapCutOf(t) {
    const raw = num(t.score && t.score.floatRaw);
    return Math.max(0, raw - num(t.score && t.score.float));
  }

  // 표기용 차이 — 스냅샷 gapDiff 가 있으면 그걸, 없으면 두 유통량으로 다시 계산
  function gapDiffPctOf(t) {
    const d = t.gapDiff;
    if (d !== undefined && d !== null) {
      const n = Number(d);
      if (Number.isFinite(n)) return n;
    }
    return gapDiffOf(num(t.cgSupply), num(t.circulatingSupply));
  }

  // 바이낸스(CMC)가 CoinGecko보다 크게 집계한 경우 — 보수적이라 감점 없음(2026-12-13)
  function gapConservative(t) {
    const cg = num(t.cgSupply);
    return cg > 0 && num(t.circulatingSupply) > cg;
  }

  // 목록·모바일 카드용 배지 — CoinGecko가 25% 이상 더 크게 볼 때만(바이낸스가 더 크면 붙이지 않음)
  function gapBadgeHtml(t) {
    const g = gapPctOf(t);
    if (g === null || g < GAP_BADGE || gapConservative(t)) return "";
    const cut = gapCutOf(t);
    const tip = `유통량 괴리 ${(g * 100).toFixed(1)}% · 바이낸스(CMC) ${fmtNum(t.circulatingSupply)} vs CoinGecko ${fmtNum(t.cgSupply)}`
      + (cut > 0.05 ? ` · 유통량 점수 ${num(t.score.float).toFixed(1)}점 (원래 ${num(t.score.floatRaw).toFixed(0)}점, -${cut.toFixed(1)})` : "");
    return `<span class="bdg gap" title="${esc(tip)}">⚠️ 유통량 괴리</span>`;
  }

  // 상세 모달 — 바이낸스(CMC) 유통량·CoinGecko 유통량·괴리율·감점 내역을 한 칸에
  function gapSectionHtml(t) {
    const g = gapPctOf(t);
    const head = `<div class="m-sec"><h3>🪙 유통량 출처 비교</h3>`;
    if (g === null) {
      return `${head}
          <div class="metrics">
            <div class="metric hi"><div class="metric-k">유통량 · 바이낸스(CMC)</div><div class="metric-v">${fmtNum(t.circulatingSupply)}<small> (${(num(t.ratio) * 100).toFixed(1)}%)</small></div></div>
          </div>
          <p class="m-note">CoinGecko에서 같은 컨트랙트의 유통량을 확인하지 못해 바이낸스(CMC) 값 그대로 유통량 점수 100%를 반영했습니다.</p>
        </div>`;
    }
    const cut = gapCutOf(t);
    const raw = num(t.score.floatRaw);
    const got = num(t.score.float);
    const diff = gapDiffPctOf(t) || 0;
    const conservative = gapConservative(t);
    const bad = !conservative && g >= GAP_BADGE;
    const diffLabel = conservative ? "차이 · 바이낸스가 더 큼" : "괴리율";
    const diffTxt = (diff * 100).toFixed(1);
    // 보수적(바이낸스가 더 큼)은 안내를 한 줄로 모으고, 감점이 있을 때만 내역 문장을 따로 쓴다
    let note;
    if (conservative && diff >= GAP_BADGE) {
      note = `<p class="m-note"><b>바이낸스가 더 크게 집계해 감점 없음(보수적)</b> — 두 값이 ${diffTxt}% 벌어졌지만 작은 쪽이 CoinGecko라 매물 압력이 과소평가되지 않습니다. 그래서 목록·카드에 ⚠️ 유통량 괴리 배지를 붙이지 않고, 원점수 ${got.toFixed(1)}점을 그대로 반영했습니다.</p>`;
    } else if (conservative) {
      note = `<p class="m-note">바이낸스(CMC)가 CoinGecko보다 ${diffTxt}% 더 크게 집계했습니다. 유통량을 더 많이 보는 쪽이 바이낸스라 매물 압력이 과소평가되지 않으므로(보수적), 감점 없이 원점수 ${got.toFixed(1)}점을 그대로 반영했습니다.</p>`;
    } else if (cut > 0.05) {
      note = `<p class="m-note">CoinGecko가 더 크게 본 괴리율 ${(g * 100).toFixed(1)}% 만큼 유통량 점수를 깎았습니다 — ${raw.toFixed(0)}점 → ${got.toFixed(1)}점 (${cut.toFixed(1)}점 감점).</p>`;
    } else {
      note = `<p class="m-note">두 출처 차이 ${diffTxt}% 는 5% 이내라 같은 값으로 보고 유통량 점수를 100% 반영했습니다.</p>`;
    }
    return `${head}
          <div class="metrics">
            <div class="metric"><div class="metric-k">유통량 · 바이낸스(CMC)</div><div class="metric-v">${fmtNum(t.circulatingSupply)}<small> (${(num(t.ratio) * 100).toFixed(1)}%)</small></div></div>
            <div class="metric${conservative ? "" : " hi"}"><div class="metric-k">유통량 · CoinGecko</div><div class="metric-v">${fmtNum(t.cgSupply)}<small> (${(num(t.cgRatio) * 100).toFixed(1)}%)</small></div></div>
            <div class="metric${bad ? " gaphi" : ""}"><div class="metric-k">${diffLabel}</div><div class="metric-v">${diffTxt}%${conservative ? ` <small class="ok">감점 없음</small>` : ""}</div></div>
            <div class="metric"><div class="metric-k">유통량 점수 (35점 만점)</div><div class="metric-v">${got.toFixed(1)}${cut > 0.05 ? ` <small class="cut">-${cut.toFixed(1)}점</small>` : ` <small>(100% 반영)</small>`}</div></div>
          </div>
          ${note}
          <p class="m-note">CoinGecko가 바이낸스 알파·CMC보다 유통량을 크게 보면 실제 매물 압력이 더 클 수 있어 그 차이만큼 유통량 점수를 깎습니다. 반대로 바이낸스가 더 크거나 같으면 보수적 집계라 깎지 않습니다. 기본 유통비율·필터는 바이낸스(CMC) 기준 그대로입니다.</p>
        </div>`;
  }

  /* ---------- 1B 환산 가격 ---------- */
  // 1B(10억 개) 기준 환산 가격 = price × totalSupply ÷ 1e9 = FDV ÷ 1e9
  function eq1b(t) {
    if (t.eqPrice1B !== null && t.eqPrice1B !== undefined) return t.eqPrice1B;
    if (!t.totalSupply || t.totalSupply <= 0) return null;
    return t.price * (t.totalSupply / 1e9);
  }

  /* ---------- 매수 · 매도 시점 기준 (crypto-whale-analyst) ----------
     진입 시점 신호 → 분할 매수 3단계 → 원금 회수 + 시총 마일스톤 분할 익절 → 리스크 경고.
     스냅샷(alpha.json)과 실시간 시세 모두 같은 토큰 필드로 계산하므로 값이 바뀌면 같이 바뀐다. */
  const SIG_LBL = { buy: "🟢 매수검토", chase: "🔥 추격금지", watch: "🟡 관망", careful: "⛔ 주의" };
  // 토큰화 주식(isStockCoin)은 바이낸스 알파 API가 유동성을 $0으로 내려줘 유동성 조건을 쓸 수 없다.
  // 신호·리스크 계산에서 유동성 기준을 빼고, 그 사실만 짧게 알린다.
  const STOCK_LIQ_NOTE = "토큰화 주식(유동성 데이터 미제공 · 유동성 조건 제외)";
  // 시총 마일스톤 후보 — 라운드 넘버. 작은 시총 구간도 있어야 +40%/+120%/+250% 세 단계가 채워진다.
  const MCAP_LADDER = [
    500e3, 1e6, 1.5e6, 2e6, 3e6,
    5e6, 10e6, 15e6, 20e6, 30e6, 50e6,
    100e6, 150e6, 200e6, 300e6, 500e6,
    1e9, 2e9, 3e9, 5e9, 10e9, 20e9, 30e9, 50e9, 100e9,
  ];
  const MCAP_MIN_MULT = [1.4, 2.2, 3.5]; // 최소 +40% / +120% / +250%
  const TP_SHARE = [40, 30, 30]; // 분할 익절 비중

  function hasDelist(t) {
    return (t.announcements || []).some((a) => a.type === "delist");
  }

  // 30% 경계에 딱 붙은 값(30.002%)은 소수를 늘려 적는다 — "30.0%로 30% 초과"가 모순처럼 보이지 않게
  function pct1(v) {
    if (v === null || v === undefined) return "-";
    const s = v.toFixed(1);
    if (s === "30.0" && Math.round(v * 10) / 10 === 30 && v !== 30) {
      return v.toFixed(3).replace(/0+$/, "").replace(/\.$/, "");
    }
    return s;
  }

  function pickMilestones(mcap) {
    const out = [];
    const near = MCAP_LADDER.filter((m) => m > mcap);
    MCAP_MIN_MULT.forEach((mult) => {
      const target = mcap * mult;
      const pick = near.find((m) => m >= target && out.indexOf(m) < 0);
      out.push(pick === undefined ? null : pick);
    });
    return out;
  }

  function getTradePlan(t) {
    const liq = num(t.liquidity);
    const chg = num(t.change24h);
    const mcap = num(t.marketCap);
    const fdv = num(t.fdv);
    const price = num(t.price);
    // 유통비율은 출처를 모두 본다(2026-12-11 사용자 지시 "유통비율은 전체를 다 봐야할것같아").
    //   화면의 기본 유통비율 표기는 바이낸스(CMC) ratio 그대로, 신호 판정만 CMC·CoinGecko 중 큰 값.
    const cmcRatioPct = t.ratio === null || t.ratio === undefined ? null : t.ratio * 100;
    const cgRatioPct = t.cgRatio === null || t.cgRatio === undefined ? null : t.cgRatio * 100;
    const ratioPct = cmcRatioPct;
    const effRatioPct = cgRatioPct !== null && (cmcRatioPct === null || cgRatioPct > cmcRatioPct) ? cgRatioPct : cmcRatioPct;
    const ratioSrcTxt = cmcRatioPct !== null && cgRatioPct !== null && Math.abs(cgRatioPct - cmcRatioPct) >= 0.05
      ? "CMC " + pct1(cmcRatioPct) + "% · CG " + pct1(cgRatioPct) + "%"
      : (effRatioPct === null ? "-" : pct1(effRatioPct) + "%");
    const eq = eq1b(t);
    const vm = t.volMcap !== null && t.volMcap !== undefined ? num(t.volMcap) : mcap > 0 ? num(t.volume24h) / mcap : 0;
    const delist = hasDelist(t);
    const stock = isStockCoin(t); // 토큰화 주식: 유동성 값이 $0으로 내려오므로 유동성 기준 제외
    const chgTxt = (chg >= 0 ? "+" : "") + chg.toFixed(1) + "%";

    /* 1) 진입 시점 신호 — 주의 > 추격금지 > 매수검토 > 관망
       일반 코인은 기존 그대로 계산하고, 토큰화 주식(stock)만 유동성 조건을 건너뛴다.
       (주의 <$100K · 매수검토 >=$300K · 급락 후 안정 >=$500K 세 곳) */
    let key = "watch";
    let why = [];
    let reasons = [];
    if (delist || (!stock && liq < 100000)) {
      key = "careful";
      if (delist) why.push("바이낸스 제거(상장폐지) 예고 공지가 있습니다.");
      if (!stock && liq < 100000) why.push("유동성 " + fmtUsd(liq) + " — $100,000 미만이라 진입을 피합니다.");
    } else if (chg >= 25) {
      key = "chase";
      why.push("24시간 " + chgTxt + " 급등 구간 — 추격 매수 금지, 눌림목을 기다립니다.");
    } else if (stock || liq >= 300000) {
      if (vm >= 0.3 && chg >= -5 && chg < 20) {
        reasons.push("거래량 유입/돌파 — 24h 거래량÷시총 " + (vm * 100).toFixed(0) + "% · 변동 " + chgTxt);
      }
      if (chg >= -15 && chg < 10 && effRatioPct !== null && effRatioPct <= 30 && eq !== null && eq <= 0.2) {
        reasons.push("조용한 매집/조정 — 유통 " + ratioSrcTxt + " · 1B 환산가 " + fmtPrice(eq) + " · 변동 " + chgTxt);
      }
      if (chg <= -15 && (stock || liq >= 500000)) {
        reasons.push(stock
          ? "급락 후 안정 — 변동 " + chgTxt + " (지지 확인 후 소액 분할)"
          : "급락 후 안정 — 변동 " + chgTxt + " · 유동성 " + fmtUsd(liq) + " (지지 확인 후 소액 분할)");
      }
      if (reasons.length) {
        key = "buy";
        // 주식 코인은 유동성 문장을 붙이지 않고, 조건 제외 안내를 note로 따로 보여 준다
        why = stock
          ? reasons
          : reasons.concat("유동성 " + fmtUsd(liq) + " — $300,000 이상으로 슬리피지 부담이 작습니다.");
      } else {
        // 바이낸스(CMC)만 보면 30% 이하인데 CoinGecko 유통이 더 크면, 왜 매수검토가 아닌지 밝힌다
        if (chg >= -15 && chg < 10 && cmcRatioPct !== null && cmcRatioPct <= 30
            && cgRatioPct !== null && cgRatioPct > 30 && eq !== null && eq <= 0.2) {
          why.push("바이낸스 유통 " + pct1(cmcRatioPct) + "%지만 CoinGecko 유통 " + pct1(cgRatioPct)
            + "%로 30% 초과 — 조용한 매집/조정 신호에서 뺐습니다.");
        }
        why.push("뚜렷한 진입 신호가 없는 상승/횡보 구간이라 관망합니다.");
      }
    } else {
      why.push("유동성 " + fmtUsd(liq) + " ($100K-$300K) — 얇아서 관망합니다.");
    }

    /* 2) 분할 매수 3단계 */
    const pullback = chg >= 25; // 급등 구간이면 현재가 대신 눌림목만
    const dcaDefs = pullback
      ? [
          { label: "1차", note: "-15% 눌림", mult: 0.85, share: null },
          { label: "2차", note: "-25% 눌림", mult: 0.75, share: null },
          { label: "3차", note: "-35% 눌림", mult: 0.65, share: null },
        ]
      : [
          { label: "1차", note: "현재가 부근", mult: 1, share: 40 },
          { label: "2차", note: "-15% 눌림", mult: 0.85, share: 35 },
          { label: "3차", note: "-30% 눌림", mult: 0.7, share: 25 },
        ];
    const dcaRows = dcaDefs.map((d) => ({
      label: d.label,
      note: d.note,
      price: price > 0 ? price * d.mult : null,
      eq: eq !== null && price > 0 ? eq * d.mult : null,
      share: d.share,
    }));

    /* 3) 매도 시점 — 원금 회수 +100%, 시총 마일스톤 3단계 */
    const principal = price > 0 ? price * 2 : null;
    const picks = mcap > 0 ? pickMilestones(mcap) : [null, null, null];
    const milestones = picks.map((m, i) => {
      const fallbackMult = [1.5, 2, 3][i];
      const mult = m ? m / mcap : fallbackMult;
      return {
        label: (i + 1) + "단계",
        mcap: m,
        price: price > 0 ? price * mult : null,
        ret: mult - 1,
        share: TP_SHARE[i],
        fallback: !m,
      };
    });

    /* 4) 리스크 · 주의사항 */
    const risks = [];
    if (ratioPct !== null && ratioPct <= 25 && (fdv >= 100000000 || (mcap > 0 && fdv / mcap >= 4))) {
      risks.push({ tone: "bad", text: "저유통·고FDV — 언락/매물 압력 주의, 장기 보유 비권장" });
    }
    if (!stock && (liq < 300000 || (mcap > 0 && liq / mcap < 0.03))) {
      risks.push({ tone: "warn", text: "유동성 얇음 — 슬리피지 주의, 소액 분할 필수" });
    }
    if (delist) {
      risks.push({ tone: "bad", text: "제거(상장폐지) 예고 공지 — 거래 중단·가격 급락 위험" });
    }

    return {
      key,
      label: SIG_LBL[key],
      why,
      dca: { mode: pullback ? "pullback" : "standard", rows: dcaRows },
      exit: { principal, milestones, fallback: picks.every((m) => !m) },
      risks,
      note: stock ? STOCK_LIQ_NOTE : "",
    };
  }

  function sigChipHtml(t) {
    const p = getTradePlan(t);
    return `<span class="sig sig-${p.key}" title="${esc(p.why.concat(p.note ? [p.note] : []).join(" / "))}">${p.label}</span>`;
  }

  /* 가로형 [신호 | 추천점수] 통합 배지 — 목록·모바일 카드·상세 모달 공통 */
  function sigScoreHtml(t, mode) {
    const p = getTradePlan(t);
    const n = t.score.total.toFixed(0);
    const planWhy = p.why.concat(p.note ? [p.note] : []).join(" / ");
    const title = mode === "modal"
      ? `추천점수 ${n}점 (기본 100점 만점 + 호재 가점) · ${planWhy}`
      : `추천점수 ${n}점 · ${planWhy}`;
    // 모바일 카드만 3줄 세로형 박스 — 위 상태 알약 / 가운데 큰 숫자 / 아래 작은 '추천점수'
    // 알약은 진한 단색 배경이라 이모지가 묻히므로, 카드에서는 같은 문구를 흰 점으로 표시
    if (mode === "card") {
      const txt = p.label.replace(/^[^가-힣]+/, "");
      return `<span class="sigscore ss-${p.key} ss-card" title="${esc(title)}">
        <span class="ss-pill"><i class="ss-dot"></i>${txt}</span>
        <span class="ss-num">${n}</span>
        <span class="ss-lbl">추천점수</span>
      </span>`;
    }
    const lbl = mode === "modal" ? `<span class="ss-lbl">추천점수</span>` : "";
    return `<span class="sigscore ss-${p.key}${mode ? " ss-" + mode : ""}" title="${esc(title)}">
        <span class="ss-pill">${p.label}</span>
        <span class="ss-num">${n}${lbl}</span>
      </span>`;
  }

  /* ---------- 필터 ---------- */
  function kindOf(t) {
    return isStockCoin(t) ? "stock" : "coin";
  }

  // skipKind: 분류(전체·일반·주식)만 빼고 나머지 조건으로 거른다 — 분류 버튼의 종목 수를 셀 때
  // skipExch: 거래소 필터만 빼고 센다 — 거래소 칩의 종목 수를 셀 때
  function passes(t, skipKind, skipExch) {
    if (!skipKind && state.kind !== "all" && kindOf(t) !== state.kind) return false;
    if (!skipExch && state.exchange !== "all" && !exchMatch(t, state.exchange)) return false;
    if (PRESETS[state.preset] && PRESETS[state.preset].combo && !comboOk(t)) return false;
    if (state.chain !== "all" && t.chainGroup !== state.chain) return false;
    if (state.q) {
      // 심볼·이름·컨트랙트에 더해 프로젝트 설명과 분류(AI, DeFi, 게임 …)로도 찾는다
      // 주식 코인은 "주식"으로도 검색되게 한다
      const q = state.q.toLowerCase();
      const hay = [t.symbol, t.name, t.contract, t.category, t.purposeShort, t.purposeDetail, t.descriptionEn]
        .map((x) => String(x || "").toLowerCase());
      if (isStockCoin(t)) hay.push("\uc8fc\uc2dd \ud1a0\ud070\ud654\uc8fc\uc2dd \ud1a0\ud070\ud654 \uc8fc\uc2dd\ucf54\uc778");
      if (!hay.some((x) => x.includes(q))) return false;
    }
    if (t.ratio === null) return false;
    if (t.ratio * 100 > state.maxFloat) return false;
    const eq = eq1b(t);
    if (eq === null || eq > state.maxEqPrice) return false;
    if (t.price > state.maxPrice) return false;
    if (t.score.total < state.minScore) return false;
    if (state.buyOnly && getTradePlan(t).key !== "buy") return false;
    if (state.squeezeOnly) {
      const s = sqOf(t);
      if (!s || !s.hit) return false;
    }
    if (state.newOnly && !isNewListing(t)) return false;
    return true;
  }

  function sorted(arr) {
    const a = arr.slice();
    const cmp = {
      score: (x, y) => y.score.total - x.score.total,
      combo: (x, y) => comboScore(y) - comboScore(x),
      new: (x, y) => (y.days ?? 1e9) * -1 - (x.days ?? 1e9) * -1 || 0,
      float: (x, y) => (x.ratio ?? 9) - (y.ratio ?? 9),
      price: (x, y) => (x.price || 9e9) - (y.price || 9e9),
      eq: (x, y) => (eq1b(x) ?? 9e9) - (eq1b(y) ?? 9e9),
      vol: (x, y) => y.volume24h - x.volume24h,
      mcap: (x, y) => y.marketCap - x.marketCap,
    }[state.sort];
    a.sort(state.sort === "new" ? (x, y) => (ageDays(x) ?? 1e9) - (ageDays(y) ?? 1e9) : cmp);
    return a;
  }

  /* ---------- 🔥 오늘의 TOP 3 캐러셀 (추천 3 · 급등 3 · 급락 3) ----------
     안내 배너와 요약 카드 사이의 얇은 카드 한 장. 8초마다 3장이 저절로 넘어가고
     (추천 3 → 급등 3 → 급락 3), 탭·도트·화살표·좌우 스와이프로 직접 넘길 수 있다.
     가리키면(PC) / 누르면(모바일) 자동 전환을 멈추고, 손을 떼면 다시 돈다.

     세 목록 모두 아래 기본 안전 필터를 거친 코인만 쓴다(급등·급락도 예외 없음).
       · 토큰화 주식(Ondo) 제외 — 유동성이 $0으로 내려와 순위가 왜곡된다
       · 유동성 $100K 미만 제외 — 얇은 호가의 급등락은 실제로 팔 수 없는 값이다
     화면의 필터(프리셋·체인·검색)와는 무관하게 전체 활성 코인에서 고른다.
     카드를 누르면 그 코인 상세 창이 열리고, 30초 자동 갱신 때도 최신값으로 함께 바뀐다. */
  const HOOK_SLIDES = [
    { key: "top", label: "추천 3", tip: "🟢 매수검토 신호 중 ✨ 통합점수 상위 3" },
    { key: "up", label: "급등 3", tip: "24시간 상승률 상위 3" },
    { key: "dn", label: "급락 3", tip: "24시간 하락률 상위 3" },
  ];
  const HOOK_AUTO_MS = 8000;   // 자동 전환 주기
  const HOOK_SIG_LBL = { buy: "매수검토", chase: "추격금지", watch: "관망", careful: "주의" };
  // 캐러셀 상태 — idx: 지금 슬라이드, hold: 멈춰 있는 이유들(hover·touch·focus·card), prog: 8초 중 지난 시간(ms)
  const hookCar = { idx: 0, paused: false, halted: false, hold: {}, prog: 0, last: 0, raf: 0, resumeT: 0 };

  // 기본 안전 필터 — 추천 3 · 급등 3 · 급락 3 에 공통으로 건다
  function hookBase(t) {
    if (isStockCoin(t)) return false;                // 토큰화 주식 제외
    if (num(t.liquidity) < 100000) return false;     // 유동성 $10만 미만 제외
    return true;
  }

  function hookSlides() {
    const pool = state.tokens.filter(hookBase);
    const top = pool
      .filter((t) => getTradePlan(t).key === "buy")
      .map((t) => ({ t, score: comboScore(t) }))
      .sort((a, b) => b.score - a.score)
      .slice(0, 3);
    const up = pool
      .filter((t) => num(t.change24h) > 0)
      .sort((a, b) => num(b.change24h) - num(a.change24h))
      .slice(0, 3);
    const dn = pool
      .filter((t) => num(t.change24h) < 0)
      .sort((a, b) => num(a.change24h) - num(b.change24h))
      .slice(0, 3);
    return { top, up, dn };
  }

  // 카드 1장 — 1줄: 순번 · 심볼 · 24h 등락 / 2줄: 가격 · 점수(또는 유동성) · 신호 배지
  function hookCardHtml(t, i, mode, score) {
    const chg = num(t.change24h);
    const cls = chg > 0 ? "up" : chg < 0 ? "down" : "flat";
    const chgTxt = chg ? (chg > 0 ? "+" : "-") + Math.abs(chg).toFixed(1) + "%" : "–";
    const meta = [fmtPrice(t.price), mode === "top" ? "✨ " + score.toFixed(0) + "점" : "유동 " + fmtUsd(num(t.liquidity))];
    const plan = getTradePlan(t).key;
    const sq = sqOf(t);
    const squeeze = !!(sq && sq.hit);
    const btxt = squeeze ? "⚡ 스퀴즈 + " + (HOOK_SIG_LBL[plan] || "관망") : (HOOK_SIG_LBL[plan] || "관망");
    const bcls = squeeze ? "sq" : plan;
    const tip = t.symbol + (t.name ? " " + t.name : "") + " · " + (btxt || "관망") + " · 눌러서 상세 보기";
    return `<button type="button" class="hook-item" data-sym="${esc(t.symbol)}" data-contract="${esc(t.contract || "")}" data-mode="${mode}" title="${esc(tip)}">
        <span class="hk-row1">
          <span class="hook-rk">${i + 1}</span>
          <b class="hk-sym">${esc(t.symbol)}</b>
          <span class="hook-chg ${cls}">${chgTxt}</span>
        </span>
        <span class="hk-row2">
          <span class="hk-meta">${esc(meta.join(" · "))}</span>
          <span class="hk-bdg ${bcls}">${esc(btxt)}</span>
        </span>
      </button>`;
  }

  function hookSlideHtml(list, mode) {
    if (!list.length) {
      const msg = mode === "top"
        ? "지금은 🟢 매수검토 신호가 나온 코인이 없습니다."
        : mode === "up"
          ? "지금은 24시간 상승한 코인이 없습니다."
          : "지금은 24시간 하락한 코인이 없습니다.";
      return `<p class="hook-empty">${msg} 잠시 뒤 🔄 실시간 새로고침하면 다시 계산합니다.</p>`;
    }
    return list.map((x, i) => mode === "top" ? hookCardHtml(x.t, i, mode, x.score) : hookCardHtml(x, i, mode, 0)).join("");
  }

  function hookPaint() {
    const bar = $("#hook-bar");
    if (!bar) return;
    const pct = hookCar.halted ? 100 : Math.min(100, (hookCar.prog / HOOK_AUTO_MS) * 100);
    bar.style.width = pct.toFixed(2) + "%";
  }

  function hookLabel() {
    const txt = $("#hook-auto-txt");
    const box = $("#hook-auto");
    if (txt) txt.textContent = hookCar.halted ? "자동 전환 꺼짐" : hookCar.paused ? "일시정지" : "자동 전환 중 · 8초";
    if (box) box.classList.toggle("paused", hookCar.paused || hookCar.halted);
  }

  function hookTimerStop() {
    if (hookCar.raf) cancelAnimationFrame(hookCar.raf);
    hookCar.raf = 0;
    hookCar.last = 0;
  }

  function hookTimerStart() {
    hookTimerStop();
    if (hookCar.paused || hookCar.halted) return;
    const sec = $("#hook");
    if (!sec || sec.hidden) return;   // 데이터가 오기 전·성과 검증 탭에서는 돌리지 않는다
    hookCar.raf = requestAnimationFrame(hookTick);
  }

  function hookTick(ts) {
    hookCar.raf = 0;
    if (!hookCar.last) hookCar.last = ts;
    const dt = Math.min(250, ts - hookCar.last);   // 탭을 다시 열었을 때 한꺼번에 넘어가지 않게
    hookCar.last = ts;
    hookCar.prog += dt;
    if (hookCar.prog >= HOOK_AUTO_MS) {
      hookApply(hookCar.idx + 1);                  // hookApply 가 8초를 다시 시작한다
      return;
    }
    hookPaint();
    hookCar.raf = requestAnimationFrame(hookTick);
  }

  // 슬라이드 이동 — 탭·도트·화살표·스와이프·자동 전환이 모두 이 함수를 탄다
  function hookApply(i) {
    const n = HOOK_SLIDES.length;
    hookCar.idx = ((Math.round(i) % n) + n) % n;
    const sec = $("#hook");
    if (sec) sec.dataset.slide = HOOK_SLIDES[hookCar.idx].key;
    const track = $("#hook-track");
    if (track) track.style.transform = "translate3d(-" + hookCar.idx * 100 + "%,0,0)";
    document.querySelectorAll(".hook-slide").forEach((el, k) => {
      const on = k === hookCar.idx;
      el.classList.toggle("on", on);
      el.setAttribute("aria-hidden", on ? "false" : "true");
      if (on) el.removeAttribute("inert"); else el.setAttribute("inert", "");
    });
    document.querySelectorAll(".hook-tab").forEach((b) => {
      const on = Number(b.dataset.slide) === hookCar.idx;
      b.classList.toggle("active", on);
      b.setAttribute("aria-selected", on ? "true" : "false");
      b.tabIndex = on ? 0 : -1;
    });
    document.querySelectorAll(".hook-dot").forEach((b) => {
      b.classList.toggle("active", Number(b.dataset.slide) === hookCar.idx);
    });
    hookCar.prog = 0;
    hookPaint();
    hookTimerStart();
  }

  function hookPause(reason) {
    hookCar.hold[reason || "user"] = true;
    hookCar.paused = true;
    hookTimerStop();
    hookLabel();
  }

  function hookResume(reason) {
    delete hookCar.hold[reason || "user"];
    hookCar.paused = Object.keys(hookCar.hold).length > 0;
    hookLabel();
    if (!hookCar.paused) hookTimerStart();
  }

  // 탭·도트·화살표·스와이프·일시정지 연결 (한 번만)
  function hookWire() {
    const sec = $("#hook");
    const view = $("#hook-viewport");
    if (!sec || !view || sec.dataset.wired) return;
    sec.dataset.wired = "1";
    hookCar.halted = !!(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches);
    hookLabel();

    sec.addEventListener("click", (e) => {
      const tab = e.target.closest(".hook-tab");
      if (tab) { hookApply(Number(tab.dataset.slide)); return; }
      const dot = e.target.closest(".hook-dot");
      if (dot) { hookApply(Number(dot.dataset.slide)); return; }
      const arr = e.target.closest(".hook-arr");
      if (arr) hookApply(hookCar.idx + Number(arr.dataset.dir));
    });

    // 탭 키보드 이동 (←/→/Home/End)
    sec.addEventListener("keydown", (e) => {
      if (!e.target.closest || !e.target.closest(".hook-tab")) return;
      let next = null;
      if (e.key === "ArrowRight") next = hookCar.idx + 1;
      else if (e.key === "ArrowLeft") next = hookCar.idx - 1;
      else if (e.key === "Home") next = 0;
      else if (e.key === "End") next = HOOK_SLIDES.length - 1;
      if (next === null) return;
      e.preventDefault();
      hookApply(next);
      const b = document.querySelector('.hook-tab[data-slide="' + hookCar.idx + '"]');
      if (b) b.focus();
    });

    // PC: 가리키는 동안 멈춤 · 벗어나면 재개
    sec.addEventListener("pointerenter", (e) => { if (e.pointerType === "mouse") hookPause("hover"); });
    sec.addEventListener("pointerleave", (e) => { if (e.pointerType === "mouse") hookResume("hover"); });
    // 키보드로 들어와 있는 동안도 멈춤(마우스로 누른 버튼에 포커스가 남는 경우는 멈추지 않는다)
    sec.addEventListener("focusin", (e) => {
      const t = e.target;
      if (t && t.matches && !t.matches(":focus-visible")) return;
      hookPause("focus");
    });
    sec.addEventListener("focusout", () => {
      setTimeout(() => { if (!sec.contains(document.activeElement)) hookResume("focus"); }, 0);
    });

    // 모바일: 누르는 동안 멈추고, 손을 뗀 뒤 12초 조용하면 다시 돈다
    let sx = 0, sy = 0;
    view.addEventListener("touchstart", (e) => {
      const t = e.touches[0];
      if (!t) return;
      sx = t.clientX; sy = t.clientY;
      clearTimeout(hookCar.resumeT);
      hookPause("touch");
    }, { passive: true });
    view.addEventListener("touchend", (e) => {
      const t = e.changedTouches[0];
      if (t) {
        const dx = t.clientX - sx;
        const dy = t.clientY - sy;
        // 좌우로 40px 이상, 세로보다 가로로 더 그었을 때만 넘긴다(세로 스크롤과 구분)
        if (Math.abs(dx) >= 40 && Math.abs(dx) > Math.abs(dy) * 1.3) hookApply(hookCar.idx + (dx < 0 ? 1 : -1));
      }
      clearTimeout(hookCar.resumeT);
      hookCar.resumeT = setTimeout(() => hookResume("touch"), 12000);
    }, { passive: true });
    view.addEventListener("touchcancel", () => {
      clearTimeout(hookCar.resumeT);
      hookCar.resumeT = setTimeout(() => hookResume("touch"), 12000);
    }, { passive: true });
  }

  function renderHook() {
    const sec = $("#hook");
    const track = $("#hook-track");
    if (!sec || !track) return;
    const slides = hookSlides();
    sec.hidden = false;   // 데이터가 준비되어 채울 때만 카드를 보여 준다(빈 카드 깜빡임 방지)
    track.innerHTML = HOOK_SLIDES.map((s, i) =>
      `<div class="hook-slide" id="hook-slide-${i}" role="tabpanel" aria-labelledby="hook-tab-${i}" aria-label="${esc(s.label)}">${hookSlideHtml(slides[s.key], s.key)}</div>`
    ).join("");
    HOOK_SLIDES.forEach((s, i) => {
      const tab = document.getElementById("hook-tab-" + i);
      if (tab) tab.title = s.tip + " · " + slides[s.key].length + "종목";
    });
    hookApply(hookCar.idx);
  }

  /* ---------- 렌더 ---------- */
  function rowHtml(t, i) {
    const chg = t.change24h || 0;
    const chgCls = chg > 0 ? "up" : chg < 0 ? "down" : "";
    const fr = t.ratio === null ? 0 : Math.min(100, t.ratio * 100);
    const fb = fr <= 10 ? "" : fr <= 25 ? "mid" : "high";
    return `<div class="row" role="button" tabindex="0" data-sym="${esc(t.symbol)}" data-contract="${esc(t.contract || "")}">
      <div class="rk">${i + 1}</div>
      <div class="coin">
        ${iconHtml(t)}
        <div class="coin-txt">
          <div class="coin-sym">${esc(t.symbol)} ${t.isNew ? '<span class="new-mark">NEW</span>' : ""} ${stockTagHtml(t)} <span class="chg ${chgCls}">${chg ? (chg > 0 ? "▲" : "▼") + Math.abs(chg).toFixed(1) + "%" : ""}</span> ${comboBadgeHtml(t)}</div>
          <div class="coin-name">${esc(t.name)}</div>
          ${exchStripHtml(t, 5)}
          ${t.purposeShort ? `<div class="coin-purpose" title="${esc(t.purposeDetail || t.purposeShort)}">${esc(t.purposeShort)}</div>` : ""}
        </div>
      </div>
      <div class="cell-n col-price"><b>${fmtPrice(t.price)}</b></div>
      <div class="col-sigscore">${sigScoreHtml(t, "row")}</div>
      <div><span class="chain ${chainClass(t.chain)}">${esc(t.chain)}</span></div>
      <div class="cell-n col-float">${fmtPct(t.ratio)}${turnPillHtml(t)}</div>
      <div class="cell-n col-hld"><b>${fmtHolders(t.holders)}</b>${deltaHtml(t.holderChangePct)}</div>
      <div class="cell-n col-eq"><b>${fmtPrice(eq1b(t))}</b></div>
      <div class="cell-n col-mcap">${fmtUsd(t.marketCap)}</div>
      <div class="cell-n col-vol"><b>${fmtUsd(t.volume24h)}</b>${deltaHtml(t.volChangePct)}</div>
      <div class="col-since cell-n"><small>${sinceHtml(t)}</small></div>
      <div class="badges">${squeezeBadgeHtml(t)}${gapBadgeHtml(t)}${noticeChipsHtml(noticeChips(t), 2)}${badgesHtml(t.badges, 2)}</div>
    </div>`;
  }

  function cardHtml(t, i) {
    const chg = t.change24h || 0;
    const chgCls = chg > 0 ? "up" : chg < 0 ? "down" : "";
    return `<button type="button" class="card" data-sym="${esc(t.symbol)}" data-contract="${esc(t.contract || "")}">
      <div class="c-top">
        ${iconHtml(t)}
        <div class="c-txt">
          <div class="c-sym">${esc(t.symbol)} <span class="chain ${chainClass(t.chain)}">${esc(t.chain)}</span> ${comboBadgeHtml(t)}</div>
          <div class="c-price">${fmtPrice(t.price)}<span class="chg ${chgCls}">${chg ? (chg > 0 ? "▲" : "▼") + Math.abs(chg).toFixed(1) + "%" : "–"}</span></div>
          <div class="c-name">${esc(t.name)}${t.isNew ? ' <span class="new-mark">신규 상장</span>' : ""}</div>
          ${exchStripHtml(t, 5)}
          ${t.purposeShort ? `<div class="c-purpose">${esc(t.purposeShort)}</div>` : ""}
        </div>
        <div class="c-sigscore">${sigScoreHtml(t, "card")}</div>
      </div>
      <div class="c-mid">
        <div><div class="c-k">1B 환산가</div><div class="c-v">${fmtPrice(eq1b(t))}</div></div>
        <div><div class="c-k">유통비율</div><div class="c-v">${fmtPct(t.ratio)}</div></div>
        <div><div class="c-k">유동성</div><div class="c-v">${fmtUsd(t.liquidity)}</div></div>
        <div><div class="c-k">홀더</div><div class="c-v">${fmtHolders(t.holders)} ${deltaHtml(t.holderChangePct)}</div></div>
        <div><div class="c-k">시총</div><div class="c-v">${fmtUsd(t.marketCap)}</div></div>
        <div><div class="c-k">FDV</div><div class="c-v">${fmtUsd(t.fdv)}</div></div>
        <div><div class="c-k">24h 거래량</div><div class="c-v">${fmtUsd(t.volume24h)} ${deltaHtml(t.volChangePct)}</div></div>
        <div><div class="c-k">상장</div><div class="c-v">${sinceHtml(t)}</div></div>
      </div>
      <div class="c-bot">
        <div class="badges">${squeezeBadgeHtml(t)}${gapBadgeHtml(t)}${turnBadgeHtml(t)}${stockTagHtml(t)}${noticeChipsHtml(noticeChips(t))}${badgesHtml(t.badges)}</div>
      </div>
    </button>`;
  }

  // 프리셋(유통·환산가·점수) 조건만 잠시 풀어 보고 세는 함수 — 빈 목록에서 '전체 활성' 안내에 쓴다
  function countWithoutPreset() {
    const saved = { maxFloat: state.maxFloat, maxEqPrice: state.maxEqPrice, maxPrice: state.maxPrice, minScore: state.minScore };
    state.maxFloat = 100;
    state.maxEqPrice = Number.POSITIVE_INFINITY;
    state.maxPrice = Number.POSITIVE_INFINITY;
    state.minScore = 0;
    const n = state.tokens.filter((t) => passes(t, false)).length;
    Object.assign(state, saved);
    return n;
  }

  function render() {
    renderCounts();
    renderHook();
    const sqN = $("#sq-n");
    if (sqN) sqN.textContent = String(state.tokens.filter((t) => { const s = sqOf(t); return !!(s && s.hit); }).length);
    const newN = $("#new-n");
    if (newN) newN.textContent = String(state.tokens.filter(isNewListing).length);
    const rows = sorted(state.tokens.filter((t) => passes(t, false)));
    const base = PRESETS[state.preset] ? PRESETS[state.preset].title : "직접 설정한 조건";
    const exLbl = EXCH_FILTER_LBL[state.exchange] ? ` · ${EXCH_FILTER_LBL[state.exchange]}` : "";
    $("#list-title").textContent = (state.chain !== "all" ? `[${state.chain}] ` : "") + base + exLbl +
      (state.squeezeOnly ? " · ⚡ 스퀴즈" : "") + (state.newOnly ? " · 🆕 신규상장" : "") + (KIND_LBL[state.kind] || "");
    $("#list-count").textContent = `${rows.length}종목`;
    if (!rows.length) {
      const alt = countWithoutPreset();
      const kindTxt = state.kind === "stock" ? "주식 코인" : state.kind === "coin" ? "일반 코인" : "";
      const why = state.kind === "stock"
        ? `<p class="empty-why">주식 코인은 유통버율이 100%로 잡혀 유통·1B 환산가 조건을 거는 프리셋에는 걸리지 않습니다.</p>`
        : (state.newOnly
            ? `<p class="empty-why">지금 조건에는 최초 상장 ${NEW_LISTING_DAYS}일 이내 신규상장 코인이 없습니다. 🆕 신규상장을 끄거나 다른 조건을 풀어 보세요.</p>`
            : state.squeezeOnly
            ? `<p class="empty-why">지금은 ⚡ 스퀴즈 기준(${SQ_RULE_TXT} · OI $10만 이상)을 만족하는 코인이 없습니다. 선물 펀딩·OI는 6시간마다 다시 계산합니다.</p>`
            : "");
      const more = alt > 0
        ? `<button type="button" class="empty-more" data-act="relax">${kindTxt || "전체 활성"} 전체 보기 (${alt}종목)</button>`
        : "";
      $("#list").innerHTML = `<div class="empty">조건에 맞는 코인이 없습니다. 조건을 조금 풀어 보세요.${why}${more}</div>`;
      return;
    }
    $("#list").innerHTML =
      `<div class="thead">
        <div>#</div><div>코인</div><div class="cell-n col-price">실제 가격</div><div class="col-sigscore">매수신호·점수</div><div>체인</div><div class="cell-n col-float">유통·회전</div>
        <div class="cell-n col-hld">홀더</div>
        <div class="cell-n col-eq">1B 환산가</div><div class="cell-n col-mcap">시총</div><div class="cell-n col-vol">24h 거래량</div>
        <div class="col-since cell-n">상장</div><div style="text-align:right">호재</div>
      </div>
      <div class="cards">${rows.map(cardHtml).join("")}</div>
      ${rows.map(rowHtml).join("")}`;
  }

  /* ---------- 실시간 시세 ---------- */
  function applyLive(rawList, arts) {
    const now = Date.now();
    const byContract = new Map();
    const bySymbol = new Map();
    const hlBySymbol = new Map();
    (state.snapshotTokens || []).forEach((t) => {
      if (t.contract) byContract.set(String(t.contract).toLowerCase(), t);
      bySymbol.set(String(t.symbol || "").toUpperCase(), t);
      if (t.highlight) hlBySymbol.set(String(t.symbol || "").toUpperCase(), t.highlight);
    });

    const tokens = [];
    rawList.forEach((raw) => {
      // 활성 코인만: 오프라인·판매중지·완전상장폐지 제외
      if (raw.offline || raw.offsell || raw.fullyDelisted) return;
      const sym = String(raw.symbol || "").toUpperCase();
      const prev = byContract.get(String(raw.contractAddress || "").toLowerCase()) || bySymbol.get(sym) || null;
      tokens.push(computeToken(raw, prev, hlBySymbol.get(sym) || null, now));
    });
    if (!tokens.length) throw new Error("활성 코인 없음");

    // 코인별 공지 — 받은 공지가 있으면 지금 상장된 코인 목록으로 다시 매칭한다.
    // 공지 요청이 실패했으면(arts 없음) 스냅샷의 공지를 그대로 둔다.
    if (arts && arts.length) {
      const map = matchAnnouncements(tokens, arts, now);
      tokens.forEach((t) => {
        const sym = String(t.symbol || "").toUpperCase();
        t.announcements = mergeNotices(t.announcements, map.get(sym) || [], now);
      });
    }

    tokens.sort((a, b) => b.score.total - a.score.total);
    tokens.forEach((t, i) => { t.rank = i + 1; });

    state.tokens = tokens;
    state.meta = computeMeta(tokens, now);
    state.liveAt = now;
    updateStats(state.meta);
    updateAsOf();
    renderCounts();
    render();
    refreshOpenModal();
    refreshPerfLive();   // 성과 검증 탭이 열려 있으면 '지금 가격'도 함께 갱신
    if (state.view === "changes" && chgState.loaded) renderChanges();   // 신규·이탈 탭이 열려 있으면 실시간 값으로 다시 그림
  }

  async function fetchAlphaList() {
    const ctl = typeof AbortController !== "undefined" ? new AbortController() : null;
    const timer = ctl ? setTimeout(() => ctl.abort(), LIVE_TIMEOUT_MS) : null;
    try {
      const res = await fetch(API_URL, {
        cache: "no-store",
        headers: { accept: "application/json" },
        referrerPolicy: "no-referrer",
        signal: ctl ? ctl.signal : undefined,
      });
      if (!res.ok) throw new Error("HTTP " + res.status);
      const body = await res.json();
      const list = body && body.data;
      if (!Array.isArray(list) || !list.length) throw new Error("응답에 토큰 목록이 없음");
      return list;
    } finally {
      if (timer) clearTimeout(timer);
    }
  }

  function setStatus(kind, text) {
    const el = $("#status");
    if (!el) return;
    el.textContent = text;
    el.dataset.state = kind;
  }

  function updateStats(meta) {
    if (!meta) return;
    $("#st-count").textContent = meta.count + "종목";
    $("#st-core").textContent = meta.core + "종목";
    $("#st-bsc").textContent = meta.count ? Math.round((meta.bsc / meta.count) * 100) + "%" : "–";
    $("#st-ratio").textContent = meta.avg_ratio != null ? (meta.avg_ratio * 100).toFixed(1) + "%" : "–";
    updateMarketDisplay(meta);
  }

  // 갱신 시점의 시장 분위기(비트코인·공포탐욕) — 기준 시각 줄에 가볍게 붙인다
  function updateMarketDisplay(meta) {
    const el = $("#mkt");
    if (!el) return;
    const mk = (meta && meta.marketContext) || (state.snapshotMeta && state.snapshotMeta.marketContext) || null;
    if (!mk || (mk.btcPrice == null && mk.fngValue == null)) { el.innerHTML = ""; return; }
    const parts = [];
    if (mk.btcPrice != null) {
      parts.push(`<span class="mk-item" title="스냅샷 시점 비트코인 가격·24h 등락률 (${esc(mk.asOf || "")})">₿ BTC $${Number(mk.btcPrice).toLocaleString("en-US", { maximumFractionDigits: 0 })} ${deltaHtml(mk.btcChange24h)}</span>`);
    }
    if (mk.fngValue != null) {
      const v = Number(mk.fngValue);
      const tone = v <= 25 ? "fear" : v >= 75 ? "greed" : "neutral";
      parts.push(`<span class="mk-item ${tone}" title="공포탐욕지수 ${v} · ${esc(mk.fngLabel || "")} (갱신 시점 ${esc(mk.asOf || "")})">공포탐욕 ${v} ${esc(mk.fngLabel || "")}</span>`);
    }
    el.innerHTML = " · " + parts.join(" · ");
  }

  function updateAsOf() {
    const el = $("#as-of");
    if (!el) return;
    const snap = state.snapshotMeta && state.snapshotMeta.as_of_kst ? state.snapshotMeta.as_of_kst : "–";
    let txt = "기준 시각 " + snap;
    if (state.liveAt) txt += " · 실시간 " + kstStamp(new Date(state.liveAt)) + " 반영";
    el.textContent = txt;
  }

  let liveBusy = false;
  let liveTimer = null;
  let liveDoneTimer = null;
  let bound = false;

  function liveBtnIdle(btn) {
    if (!btn) return;
    btn.textContent = LIVE_BTN_IDLE;
    btn.classList.remove("done");
  }

  async function refreshLive() {
    const btn = $("#live-btn");
    if (liveDoneTimer) { clearTimeout(liveDoneTimer); liveDoneTimer = null; }
    if (liveBusy) {
      // 이미 돌고 있을 때 눌러도 '아무 반응 없음'처럼 보이지 않게 진행 중임을 다시 보여 준다
      if (btn) { btn.textContent = LIVE_BTN_BUSY; btn.classList.remove("done"); }
      setStatus("wait", "⏳ 실시간 시세 받는 중…");
      return false;
    }
    liveBusy = true;
    if (btn) {
      btn.classList.add("busy");
      btn.classList.remove("done");
      btn.textContent = LIVE_BTN_BUSY;
      btn.setAttribute("aria-busy", "true");
    }
    const hadData = state.tokens.length > 0;
    setStatus("wait", "⏳ 실시간 시세 받는 중…");
    try {
      // 시세와 공지를 함께 받아, 방금 뜬 공지까지 같은 화면에서 반영한다
      const [list, arts] = await Promise.all([
        fetchAlphaList(),
        fetchAnnouncements().catch(() => null),
      ]);
      applyLive(list, arts);
      setStatus("live", "🟢 실시간 · " + kstStamp(new Date()));
      if (btn) {
        btn.classList.remove("busy");
        btn.removeAttribute("aria-busy");
        btn.textContent = LIVE_BTN_DONE;
        btn.classList.add("done");
        liveDoneTimer = setTimeout(() => {
          liveDoneTimer = null;
          liveBtnIdle(btn);
        }, LIVE_DONE_MS);
      }
      return true;
    } catch (err) {
      // 실패해도 스냅샷 화면은 그대로 유지한다
      if (hadData) setStatus("warn", "🟡 스냅샷 유지 (실시간 연결 실패)");
      else setStatus("warn", "🟡 실시간 연결 실패 · 잠시 후 다시 시도해 주세요");
      return false;
    } finally {
      liveBusy = false;
      if (btn) {
        btn.classList.remove("busy");
        btn.removeAttribute("aria-busy");
        // 성공(done 표시 중)이 아니면 바로 원래 글자로 되돌린다
        if (!btn.classList.contains("done")) btn.textContent = LIVE_BTN_IDLE;
      }
    }
  }

  function setAuto(on) {
    if (liveTimer) { clearInterval(liveTimer); liveTimer = null; }
    try { localStorage.setItem(AUTO_KEY, on ? "1" : "0"); } catch (e) { /* 저장할 수 없으면 그냥 무시 */ }
    if (on) {
      liveTimer = setInterval(() => {
        if (!document.hidden) refreshLive();
      }, LIVE_INTERVAL_MS);
    }
  }

  function renderCounts() {
    const all = state.tokens;
    const inChain = (t) => state.chain === "all" || t.chainGroup === state.chain;
    const ofKind = (t) => state.kind === "all" || kindOf(t) === state.kind;

    // 분류 세그먼트 — 지금 걸린 조건(프리셋·체인·검색·매수검토·조건 직접 조정)에서
    // 분류만 빼고 세어, 전체 = 일반 + 주식 이 되도록 한다
    const base = all.filter((t) => passes(t, true));
    const nStock = base.filter(isStockCoin).length;
    const segAll = $("#kind-all"), segCoin = $("#kind-coin"), segStock = $("#kind-stock");
    if (segAll) segAll.textContent = base.length;
    if (segCoin) segCoin.textContent = base.length - nStock;
    if (segStock) segStock.textContent = nStock;

    // 프리셋 — 지금 고른 분류·체인에서 그 기준을 통과하는 종목 수
    const core = all.filter((t) => ofKind(t) && inChain(t) && t.ratio !== null && t.ratio <= 0.25 && eq1b(t) !== null && eq1b(t) <= 0.2).length;
    const loose = all.filter((t) => ofKind(t) && inChain(t) && t.ratio !== null && t.ratio <= 0.3 && eq1b(t) !== null && eq1b(t) <= 0.25).length;
    $("#cnt-core").textContent = core;
    $("#cnt-loose").textContent = loose;
    $("#cnt-all").textContent = all.filter((t) => ofKind(t) && inChain(t)).length;
    const cntCombo = $("#cnt-combo");
    if (cntCombo) {
      cntCombo.textContent = all.filter((t) => ofKind(t) && inChain(t) && comboOk(t)).length;
    }
    $("#chain-all").textContent = all.length;
    $("#chain-bsc").textContent = all.filter((t) => t.chainGroup === "BSC").length;

    // 거래소 칩 — 다른 조건(프리셋·체인·분류·검색)은 그대로 두고 거래소 필터만 빼고 센다
    const exBase = all.filter((t) => passes(t, false, true));
    [
      ["all", "#exch-n-all"], ["kr", "#exch-n-kr"],
      ["binance-spot", "#exch-n-bspot"], ["binance-perp", "#exch-n-bperp"],
      ["global", "#exch-n-global"], ["coinbase", "#exch-n-cb"], ["none", "#exch-n-none"],
    ].forEach(([f, sel]) => {
      const el = $(sel);
      if (el) el.textContent = exBase.filter((t) => exchMatch(t, f)).length;
    });
  }

  /* ---------- 모달 ---------- */
  let lastFocus = null;

  function brkRow(label, val, max, sub) {
    return `<div class="brk-row">
      <span class="brk-lbl">${label}</span>
      <span class="brk-track"><i class="${sub ? "alt" : ""}" style="width:${Math.max(0, Math.min(100, (val / max) * 100)).toFixed(0)}%"></i></span>
      <span class="brk-v">${val.toFixed(0)} / ${max}</span>
    </div>`;
  }

  function exchSectionHtml(t) {
    const head = `<div class="m-sec"><h3>🏦 상장 거래소</h3>`;
    const e = t.exchanges;
    if (e === null || e === undefined) {
      const msg = isStockCoin(t)
        ? "토큰화 주식·ETF라 주요 CEX 현물 상장 확인 대상에서 제외했습니다."
        : "거래소 정보를 아직 확인하지 못했습니다. 다음 갱신에서 다시 확인합니다.";
      return `${head}<p class="m-exch-none">${msg}</p></div>`;
    }
    const keys = EXCH_ORDER.filter((k) => (e[k] || []).length);
    if (!keys.length) {
      return `${head}<p class="m-exch-none">주요 CEX 미상장 (바이낸스 알파 전용)</p>
        <p class="m-note">업비트·빗썸·코인원·바이낸스(현물·선물)·OKX·바이비트·비트겟·코인베이스·게이트·MEXC 어느 곳에도 상장되지 않은 상태입니다. 바이낸스 알파(Web3 지갑)에서만 거래됩니다.</p></div>`;
    }
    const rows = keys
      .map((k) => {
        const modes = e[k];
        const bdg = modes
          .map((x) => `<span class="xmode ${x}">${x === "perp" ? "선물" : "현물"}</span>`)
          .join("");
        return `<div class="xrow">${exchIconHtml(k, modes)}<b>${esc(EXCH[k].name)}</b><span class="xrow-modes">${bdg}</span></div>`;
      })
      .join("");
    return `${head}<div class="m-exch">${rows}</div>
      <p class="m-note">CoinMarketCap 마켓 페어로 확인한 현재 상장 현황입니다. 바이낸스 알파는 기본 플랫폼이라 거래소 목록에서 제외했고, <span class="xmode perp">선물</span>은 퍼페추얼(무기한) 상장을 뜻합니다.</p></div>`;
  }

  function noticeSectionHtml(t) {
    const rows = t.announcements || [];
    if (!rows.length) return "";
    const items = rows
      .map((a) => `<li class="ann-item ${esc(a.type)}">
          <a href="${esc(a.url)}" target="_blank" rel="noopener">
            <span class="ann-type ${esc(a.type)}">${esc(ANN_TYPE_LBL[a.type] || "공지")}</span>
            <span class="ann-date">${esc(a.date)}</span>
            <span class="ann-title">${esc(a.title)}</span>
            <span class="ann-go">원문 ↗</span>
          </a>
        </li>`)
      .join("");
    return `<div class="m-sec">
          <h3>📢 관련 바이낸스 공지</h3>
          <ul class="ann-list">${items}</ul>
          <p class="m-note">바이낸스 공식 공지 중 이 코인 이름·티커가 명시된 것만 골라 최신순으로 보여 줍니다(상장·이벤트 60일, 제거 예고 180일).</p>
        </div>`;
  }

  function fmtRetPct(r) {
    return (r >= 0 ? "+" : "") + (r * 100).toFixed(0) + "%";
  }

  /* ---------- 상세: 매수 · 매도 시점 기준 ---------- */
  function tradePlanHtml(t) {
    const p = getTradePlan(t);
    const why = p.why.map((w) => `<li>${esc(w)}</li>`).join("");
    const planNote = p.note ? `<p class="tp-note">📈 ${esc(p.note)}</p>` : "";
    const dcaRows = p.dca.rows
      .map((r) => `<tr>
        <td class="tp-step">${r.label}</td>
        <td>${esc(r.note)}</td>
        <td class="num">${r.price === null ? "–" : fmtPrice(r.price)}</td>
        <td class="num">${r.eq === null ? "–" : fmtPrice(r.eq)}</td>
        <td class="num">${r.share === null ? "–" : r.share + "%"}</td>
      </tr>`)
      .join("");
    const msRows = p.exit.milestones
      .map((m) => {
        const multTxt = String(Math.round((m.ret + 1) * 10) / 10);
        return `<tr>
        <td class="tp-step">${m.label}</td>
        <td class="num">${m.mcap === null ? `<span class="tp-fb">가격 ×${multTxt}</span>` : fmtUsd(m.mcap)}</td>
        <td class="num">${m.price === null ? "–" : fmtPrice(m.price)}</td>
        <td class="num tp-ret">${fmtRetPct(m.ret)}</td>
        <td class="num">${m.share}%</td>
      </tr>`;
      })
      .join("");
    const riskHtml = p.risks.length
      ? `<div class="tp-risks">${p.risks
          .map((r) => `<div class="tp-risk ${r.tone}"><span>${r.tone === "bad" ? "⛔" : "⚠️"}</span>${esc(r.text)}</div>`)
          .join("")}</div>`
      : `<p class="tp-note">특별한 위험 신호는 잡히지 않았습니다. 그래도 소액 분할과 손절 기준은 정해 두세요.</p>`;

    return `<div class="m-sec tp-sec">
        <h3>🐋 매수 · 매도 시점 기준</h3>
        <div class="tp-card tp-${p.key}">
          <span class="sig sig-${p.key}">${p.label}</span>
          <ul class="tp-why">${why}</ul>
          ${planNote}
        </div>
        <div class="tp-block">
          <div class="tp-sub">분할 매수 3단계 <span>${p.dca.mode === "pullback" ? "급등 구간 — 지금 추격 대신 눌림목 대기" : "현재가부터 40% / 35% / 25%로 나누어"}</span></div>
          <table class="tp-table">
            <thead><tr><th>단계</th><th>구분</th><th class="num">예상 가격</th><th class="num">1B 환산가</th><th class="num">비중</th></tr></thead>
            <tbody>${dcaRows}</tbody>
          </table>
        </div>
        <div class="tp-block">
          <div class="tp-sub">매도 시점 — 원금 회수 우선 <span>2배에서 원금 100% 회수 → 수익금만 보유</span></div>
          <div class="tp-principal">
            <span class="tp-principal-k">원금 회수 +100% (2배)</span>
            <b>${p.exit.principal === null ? "–" : fmtPrice(p.exit.principal)}</b>
          </div>
          <table class="tp-table">
            <thead><tr><th>단계</th><th class="num">목표 시총</th><th class="num">예상 가격</th><th class="num">예상 수익률</th><th class="num">익절 비중</th></tr></thead>
            <tbody>${msRows}</tbody>
          </table>
          <p class="tp-note">${p.exit.fallback ? "시총이 확인되지 않아 가격 배수(+50% / +100% / +200%)로 대체했습니다." : "시총이 오르면 같은 유통량을 가정해 개당 가격을 환산한 값입니다."}</p>
        </div>
        <div class="tp-block">
          <div class="tp-sub">리스크 · 주의사항</div>
          ${riskHtml}
        </div>
        <p class="tp-disc">참고용 기준 계산이며 투자 조언이 아닙니다.</p>
      </div>`;
  }

  function modalHtml(t) {
    const s = t.score;
    const slug = CHAIN_SLUG[t.chain] || (t.chain || "").toLowerCase();
    const binance = t.contract ? `https://www.binance.com/en/alpha/${slug}/${t.contract}` : "https://www.binance.com/en/alpha";
    const gecko = `https://www.coingecko.com/en/search?query=${encodeURIComponent(t.contract || t.symbol)}`;
    const dex = `https://dexscreener.com/search?q=${encodeURIComponent(t.contract || t.symbol)}`;
    const bonusRows = [];
    if (s.bonus === 0) bonusRows.push(`<div class="brk-row"><span class="brk-lbl">가점 없음</span><span class="brk-track"><i class="alt" style="width:0%"></i></span><span class="brk-v">0</span></div>`);
    t.badges.forEach((b) => {
      bonusRows.push(`<div class="brk-row"><span class="brk-lbl">${BADGE_LBL[b.k] || esc(b.t)}</span><span class="brk-track"><i class="alt" style="width:${Math.min(100, b.w * 10)}%"></i></span><span class="brk-v">+${b.w}</span></div>`);
    });
    const hl = t.highlight;
    const chg = t.change24h || 0;
    const chgCls = chg > 0 ? "up" : chg < 0 ? "down" : "";
    return `
      <div class="m-hero">
        <div class="m-head">
          ${iconHtml(t)}
          <div class="m-hd-txt">
            <div class="m-title" id="m-title">${esc(t.symbol)} <span class="chain ${chainClass(t.chain)}">${esc(t.chain)}</span> ${comboBadgeHtml(t, "lg")}</div>
            <div class="m-name">${esc(t.name)} ${stockTagHtml(t)} ${relistInfo(t)
              ? `<span title="${esc(relistInfo(t).title)}">· 최초 상장 ${fmtDate(t.firstListedAt)} (${fmtDays(t.firstDays)} 경과) · ${relistInfo(t).isRebrand ? `${esc(relistInfo(t).why)} · ` : ""}알파 재상장 ${fmtDate(t.listedAt)} (${fmtDays(t.days)} 경과)</span>`
              : `<span>· 상장 ${fmtDate(t.listedAt)} (${fmtDays(t.days)} 경과)</span>`}</div>
          </div>
        </div>
        <div class="m-sigscore">${sigScoreHtml(t, "modal")}</div>
        <div class="m-pricebar">
          <span class="mp-k">현재 실제 가격</span>
          <b class="mp-v">${fmtPrice(t.price)}</b>
          <span class="mp-chg ${chgCls}">24h ${chg ? (chg > 0 ? "▲" : "▼") + Math.abs(chg).toFixed(1) + "%" : "–"}</span>
        </div>
      </div>
      <div class="m-body">
${squeezeSectionHtml(t)}
${tradePlanHtml(t)}
        <div class="m-sec">
          <h3>📌 어떤 코인인가요?</h3>
          <div class="m-purp">
            ${isStockCoin(t)
              ? `<span class="cat-badge stock" title="Ondo가 발행한 토큰화 주식·ETF">📈 주식</span>${t.category ? `<span class="cat-badge sub">${esc(t.category)}</span>` : ""}`
              : (t.category ? `<span class="cat-badge">${esc(t.category)}</span>` : "")}
            ${t.purposeShort ? `<b class="purp-short">${esc(t.purposeShort)}</b>` : ""}
            ${isStockCoin(t) ? `<p class="purp-note">Ondo가 발행한 토큰화 주식·ETF입니다. 일반 RWA 프로토콜 코인과 구분해 표시합니다.</p>` : ""}
            ${t.purposeDetail
              ? `<p class="purp-detail">${esc(t.purposeDetail)}</p>`
              : (t.descriptionEn
                  ? `<p class="purp-detail en">${esc(t.descriptionEn)}</p><p class="purp-note">영문 원문 · 한국어 요약 준비 중</p>`
                  : `<p class="purp-detail">프로젝트 설명이 아직 확인되지 않았습니다.</p>`)}
            ${t.website ? `<div class="purp-actions"><a class="site-btn" href="${esc(t.website)}" target="_blank" rel="noopener nofollow">🌐 공식 사이트 ↗</a></div>` : ""}
          </div>
        </div>
${exchSectionHtml(t)}
${noticeSectionHtml(t)}
        <div class="m-sec">
          <h3>점수 breakdown</h3>
          <div class="brk">
            ${brkRow("신규성", s.new, 35)}
            ${relistInfo(t) ? `<div class="brk-row" style="grid-template-columns:88px 1fr;color:var(--muted);font-size:11.5px;margin-top:-2px"><span></span><span>└ 최초 상장 기준 — ${relistInfo(t).isRebrand ? "리브랜딩으로 " : "알파 재상장보다 "}${Math.round(relistInfo(t).rd)}일 앞섬</span></div>` : ""}
            ${brkRow("저유통", s.float, 35)}
            ${gapCutOf(t) > 0.05 ? `<div class="brk-row" style="grid-template-columns:88px 1fr;color:var(--muted);font-size:11.5px;margin-top:-2px"><span></span><span>└ 유통량 괴리 ${((gapPctOf(t) || 0) * 100).toFixed(1)}% → ${gapCutOf(t).toFixed(1)}점 감점</span></div>` : ""}
            ${brkRow("저가격·가성비", s.price, 30)}
            <div class="brk-row" style="grid-template-columns:88px 1fr;color:var(--muted);font-size:11.5px;margin-top:-2px">
              <span></span><span>└ 1B 환산가 ${s.priceLow.toFixed(0)}/18 · 시총÷FDV ${s.burden.toFixed(0)}/12</span>
            </div>
            ${num(s.zombieCut) > 0 ? `<div class="brk-row" style="grid-template-columns:88px 1fr;font-size:11.5px;margin-top:-2px">
              <span></span><span>└ <b class="zb-cut">1년+ 저거래량 차감 -${num(s.zombieCut).toFixed(0)}점</b> <span style="color:var(--muted)">· 24h 거래량 ${fmtUsd(t.volume24h)} · 최초 상장 ${fmtDays(ageDays(t))} 경과</span></span>
            </div>` : ""}
          </div>
          <div class="brk" style="margin-top:12px">
            <div class="brk-row" style="grid-template-columns:1fr auto"><span class="brk-lbl" style="font-size:12px;color:var(--muted)">호재 가점</span><span class="brk-v">+${s.bonus}</span></div>
            ${bonusRows.join("")}
          </div>
          <div class="brk-total"><span>기본 ${s.base.toFixed(0)}${num(s.zombieCut) > 0 ? ` (좀비 -${num(s.zombieCut).toFixed(0)} 반영)` : ""} + 가점 ${s.bonus}</span><b>${s.total.toFixed(0)}점</b></div>
${comboSummaryHtml(t)}
        </div>

        ${gapSectionHtml(t)}

        <div class="m-sec">
          <h3>지표</h3>
          <div class="metrics">
            <div class="metric hi"><div class="metric-k">1B 환산가</div><div class="metric-v">${fmtPrice(eq1b(t))}</div></div>
            <div class="metric"><div class="metric-k">실제 개당 가격</div><div class="metric-v">${fmtPrice(t.price)}</div></div>
            <div class="metric"><div class="metric-k">24h 변동</div><div class="metric-v ${t.change24h > 0 ? "chg up" : t.change24h < 0 ? "chg down" : ""}">${t.change24h > 0 ? "+" : ""}${(t.change24h || 0).toFixed(1)}%</div></div>
            <div class="metric"><div class="metric-k">유통비율</div><div class="metric-v">${fmtPct(t.ratio)}</div></div>
            <div class="metric"><div class="metric-k">시가총액</div><div class="metric-v">${fmtUsd(t.marketCap)}</div></div>
            <div class="metric"><div class="metric-k">FDV (완전희석)</div><div class="metric-v">${fmtUsd(t.fdv)}</div></div>
            <div class="metric"><div class="metric-k">24h 거래량</div><div class="metric-v">${fmtUsd(t.volume24h)} ${deltaHtml(t.volChangePct)}</div></div>
            <div class="metric"><div class="metric-k">유동성</div><div class="metric-v">${fmtUsd(t.liquidity)}</div></div>
            <div class="metric" title="회전율 = 24h 거래량 ÷ 유동성 · 유동성 대비 거래가 얼마나 도는지"><div class="metric-k">회전율</div><div class="metric-v">${fmtTurnover(turnoverOf(t))}</div></div>
            <div class="metric"><div class="metric-k">보유자수</div><div class="metric-v">${t.holders ? t.holders.toLocaleString("en-US") : "–"} ${deltaHtml(t.holderChangePct)}</div></div>
            <div class="metric"><div class="metric-k">24h 거래건수</div><div class="metric-v">${t.count24h ? t.count24h.toLocaleString("en-US") : "–"}</div></div>
            <div class="metric hi"><div class="metric-k">총발행량</div><div class="metric-v">${fmtNum(t.totalSupply)}${t.totalSupply ? ` <small>(${(t.totalSupply / 1e9).toFixed(2)}B)</small>` : ""}</div></div>
            <div class="metric"><div class="metric-k">유통량 (바이낸스·CMC)</div><div class="metric-v">${fmtNum(t.circulatingSupply)}</div></div>
            <div class="metric"><div class="metric-k">거래량÷시총</div><div class="metric-v">${(t.volMcap * 100).toFixed(1)}%</div></div>
          </div>
          <p class="m-note">1B 환산가 = 실제 개당 가격 × 총발행량 ÷ 10억 개(1B) = FDV ÷ 1B. 발행량이 다른 코인끼리 같은 잣대로 비교하는 값입니다(예: 0.06B 발행 · $0.66 → 1B 환산 $0.04). 회전율은 24h 거래량 ÷ 유동성입니다.</p>
        </div>

        <div class="m-sec" id="m-hist">
          <h3>📊 최근 이력</h3>
          <div id="m-hist-body"><p class="m-note">이력을 불러오는 중…</p></div>
        </div>

        ${hl ? `<div class="m-sec"><h3>백커·이벤트</h3>
          <div class="hl"><b>${esc(hl.backer)}</b><br>${esc(hl.note)}
          <span class="hl-date">웹에서 확인한 내용 · 확인일 ${esc(hl.checked)}${hl.link ? ` · <a href="${esc(hl.link)}" target="_blank" rel="noopener">출처 보기</a>` : ""}</span></div>
        </div>` : ""}

        <div class="m-sec">
          <h3>컨트랙트</h3>
          <div class="contract">
            <code>${esc(t.contract || "–")}</code>
            ${t.contract ? `<button type="button" class="copy" data-copy="${esc(t.contract)}">복사</button>` : ""}
          </div>
          ${t.alphaId ? `<div class="m-note">바이낸스 알파 ID: ${esc(t.alphaId)}</div>` : ""}
        </div>

        <div class="m-sec">
          <h3>바로가기</h3>
          <div class="links">
            <a class="primary" href="${binance}" target="_blank" rel="noopener">바이낸스 알파 ↗</a>
            <a href="${gecko}" target="_blank" rel="noopener">CoinGecko ↗</a>
            <a href="${dex}" target="_blank" rel="noopener">DexScreener ↗</a>
            ${hasCoinPage(t) ? `<a href="/coin/${encodeURIComponent(String(t.symbol).toUpperCase())}/" data-coin-page="${esc(t.symbol)}">📄 상세 페이지 ↗</a>` : ""}
          </div>
          <p class="m-note">점수는 이 사이트의 개인 기준으로 계산한 값이며 투자 권유가 아닙니다. 상장 폐지·유동성 급감·컨트랙트 위험이 있는 코인이 있으니 직접 확인하세요.</p>
        </div>
${refCardHtml()}
      </div>`;
  }

  /* 상세 창 맨 아래 — 바이낸스 Web3 지갑 레퍼럴 카드(QR·코드 복사). 푸터와 같은 내용입니다. */
  function refCardHtml() {
    return `
        <section class="ref-card ref-card--modal" aria-labelledby="m-ref-title">
          <div class="ref-main">
            <h3 class="ref-title" id="m-ref-title">바이낸스 Web3 지갑으로 알파코인 거래하기</h3>
            <p class="ref-desc">레퍼럴 코드 <b>${REF_CODE}</b> · 스왑·거래 수수료 <b>최대 10% 할인</b></p>
            <div class="ref-actions">
              <a class="ref-btn" href="${REF_WEB3_URL}" target="_blank" rel="noopener noreferrer">Web3 지갑 열기 / 가입하기 ↗</a>
              <button type="button" class="ref-copy" data-copy-code="${REF_CODE}" aria-label="바이낸스 Web3 지갑 레퍼럴 코드 ${REF_CODE} 복사">
                <code>${REF_CODE}</code><span class="ref-copy-lbl">복사</span>
              </button>
            </div>
            <p class="ref-note">휴대폰 카메라로 QR을 찍어도 같은 링크로 갑니다. 일반 거래소 가입은 <a href="${REF_CEX_URL}" target="_blank" rel="noopener noreferrer">리워드형 최대 400 USDC 링크</a>를 쓰세요.</p>
          </div>
          <a class="ref-qr" href="${REF_WEB3_URL}" target="_blank" rel="noopener noreferrer" aria-label="바이낸스 Web3 지갑 레퍼럴 QR — 새 창에서 열기">
            <img src="${REF_QR}" width="80" height="80" alt="바이낸스 Web3 지갑 추천인 ${REF_CODE} QR 코드" loading="lazy" decoding="async">
          </a>
        </section>`;
  }

  function findToken(sym, contract) {
    if (contract) {
      const byContract = state.tokens.find((x) => (x.contract || "").toLowerCase() === String(contract).toLowerCase());
      if (byContract) return byContract;
    }
    return state.tokens.find((x) => x.symbol === sym) || null;
  }

  function openModal(sym, contract) {
    const t = findToken(sym, contract);
    if (!t) return;
    lastFocus = document.activeElement;
    state.openSym = t.symbol;
    state.openContract = t.contract;
    const body = $("#m-body");
    body.innerHTML = modalHtml(t);
    const modal = $("#modal");
    modal.hidden = false;
    document.body.style.overflow = "hidden";
    body.scrollTop = 0;               // hidden 상태에서는 scrollTop 지정이 무시되므로 표시 후 초기화
    $("#m-close").focus({ preventScroll: true });
    fillModalHistory(t);
  }

  // 실시간 갱신 때 열려 있는 상세 창도 같은 코인·같은 스크롤 위치로 다시 그린다
  function refreshOpenModal() {
    if (!state.openSym) return;
    const t = findToken(state.openSym, state.openContract);
    if (!t) { closeModal(); return; }
    const body = $("#m-body");
    const scroll = body ? body.scrollTop : 0;
    if (body) body.innerHTML = modalHtml(t);
    if (body) body.scrollTop = scroll;
    fillModalHistory(t);
  }

  function closeModal() {
    state.openSym = null;
    state.openContract = null;
    $("#modal").hidden = true;
    document.body.style.overflow = "";
    if (lastFocus && lastFocus.focus) lastFocus.focus();
    hookResume("card");   // 상세 창을 닫으면 상단 TOP 3 자동 전환을 다시 시작
  }

  /* ---------- 이벤트 ---------- */
  function syncControls() {
    document.querySelectorAll(".preset").forEach((b) => b.classList.toggle("active", b.dataset.preset === state.preset));
    document.querySelectorAll(".chip[data-chain]").forEach((b) => b.classList.toggle("active", b.dataset.chain === state.chain));
    document.querySelectorAll(".chip[data-exch]").forEach((b) => b.classList.toggle("active", b.dataset.exch === state.exchange));
    // .seg-btn 전체가 아니라 코인 분류(data-kind) 버튼만 — 신규·이탈 탭의 .chg-seg 버튼을 건드리지 않는다
    document.querySelectorAll(".seg-btn[data-kind]").forEach((b) => {
      const on = b.dataset.kind === state.kind;
      b.classList.toggle("active", on);
      b.setAttribute("aria-pressed", String(on));
    });
    $("#max-float").value = state.maxFloat;
    $("#max-eq-price").value = Number.isFinite(state.maxEqPrice) ? state.maxEqPrice : "";
    $("#max-price").value = Number.isFinite(state.maxPrice) ? state.maxPrice : "";
    $("#min-score").value = state.minScore;
    const bo = $("#buy-only");
    if (bo) bo.checked = state.buyOnly;
    const sq = $("#squeeze-only");
    if (sq) sq.checked = state.squeezeOnly;
    const nw = $("#new-only");
    if (nw) nw.checked = state.newOnly;
  }

  function setPreset(p) {
    state.preset = p;
    state.maxFloat = PRESETS[p].maxFloat;
    state.maxEqPrice = PRESETS[p].maxEqPrice;
    state.maxPrice = PRESETS[p].maxPrice;
    // 통합 추천은 통합점수 내림차순이 기본 — 다른 기준으로 돌아가면 점수순으로 돌린다
    const sel = $("#sort");
    if (p === "combo") {
      state.sort = "combo";
      if (sel) sel.value = "combo";
    } else if (state.sort === "combo") {
      state.sort = "score";
      if (sel) sel.value = "score";
    }
    syncControls();
    render();
  }

  function debounce(fn, ms) {
    let t;
    return function () {
      clearTimeout(t);
      const args = arguments;
      t = setTimeout(() => fn.apply(null, args), ms);
    };
  }

  function bind() {
    if (bound) return;
    bound = true;
    hydrateExchIcons();
    document.querySelectorAll(".preset").forEach((b) =>
      b.addEventListener("click", () => setPreset(b.dataset.preset))
    );
    document.querySelectorAll(".chip[data-chain]").forEach((b) =>
      b.addEventListener("click", () => {
        state.chain = b.dataset.chain;
        syncControls();
        render();
      })
    );
    document.querySelectorAll(".chip[data-exch]").forEach((b) =>
      b.addEventListener("click", () => {
        state.exchange = b.dataset.exch;
        syncControls();
        render();
      })
    );
    document.querySelectorAll(".seg-btn[data-kind]").forEach((b) =>
      b.addEventListener("click", () => {
        state.kind = b.dataset.kind;
        syncControls();
        render();
      })
    );
    // 📋 신규·이탈 탭 — 전체/신규/이탈 필터 · 검색 · 신규 코인 상세 모달 연결
    document.querySelectorAll(".chg-seg").forEach((b) =>
      b.addEventListener("click", () => {
        chgState.filter = b.dataset.chg;
        syncChgControls();
        renderChanges();
      })
    );
    const chgQ = $("#chg-q");
    if (chgQ) chgQ.addEventListener("input", debounce((e) => { chgState.q = e.target.value.trim(); renderChanges(); }, 160));
    const chgList = $("#chg-list");
    if (chgList) {
      chgList.addEventListener("click", (e) => {
        const el = e.target.closest("[data-active='1'][data-sym]");
        if (el) openModal(el.dataset.sym, el.dataset.contract);
      });
      chgList.addEventListener("keydown", (e) => {
        if (e.key !== "Enter" && e.key !== " ") return;
        const el = e.target.closest("[data-active='1'][data-sym]");
        if (el) { e.preventDefault(); openModal(el.dataset.sym, el.dataset.contract); }
      });
    }
    const chgBack = $("#chg-back");
    if (chgBack) chgBack.addEventListener("click", () => setView("screen"));
    $("#q").addEventListener("input", debounce((e) => { state.q = e.target.value.trim(); render(); }, 160));
    const buyOnly = $("#buy-only");
    if (buyOnly) buyOnly.addEventListener("change", (e) => { state.buyOnly = e.target.checked; render(); });
    const squeezeOnly = $("#squeeze-only");
    if (squeezeOnly) squeezeOnly.addEventListener("change", (e) => { state.squeezeOnly = e.target.checked; render(); });
    const newOnly = $("#new-only");
    if (newOnly) newOnly.addEventListener("change", (e) => { state.newOnly = e.target.checked; render(); });
    $("#sort").addEventListener("change", (e) => { state.sort = e.target.value; render(); });
    $("#toggle-cond").addEventListener("click", () => {
      const box = $("#cond-box");
      box.hidden = !box.hidden;
      $("#toggle-cond").setAttribute("aria-expanded", String(!box.hidden));
    });
    // 상단 안내: 기본은 접힘. 핵심 한 줄과 기준 시각·시장 분위기만 보이고, 누르면 사용법 6줄이 펼쳐진다.
    const noticeEl = $("#notice");
    const noticeToggle = $("#notice-toggle");
    if (noticeEl && noticeToggle) {
      const setNoticeOpen = (open) => {
        noticeEl.classList.toggle("is-open", open);
        noticeToggle.setAttribute("aria-expanded", String(open));
        const txt = noticeToggle.querySelector(".notice-toggle-txt");
        if (txt) txt.textContent = open ? "접기" : "사용법·기준 보기";
      };
      noticeToggle.addEventListener("click", () => {
        setNoticeOpen(!noticeEl.classList.contains("is-open"));
      });
      const noticeDetail = $("#notice-detail");
      if (noticeDetail) {
        // 펼친 상태에서 Esc를 누르면 바로 접는다(포커스가 안내 안 어디에 있든).
        noticeEl.addEventListener("keydown", (e) => {
          if (e.key === "Escape" && noticeEl.classList.contains("is-open")) {
            setNoticeOpen(false);
            noticeToggle.focus();
          }
        });
      }
    }
    const onCond = () => {
      state.preset = "custom";
      state.maxFloat = Math.max(1, Math.min(100, Number($("#max-float").value) || 100));
      const eqRaw = $("#max-eq-price").value;
      state.maxEqPrice = eqRaw === "" ? Number.POSITIVE_INFINITY : Math.max(0, Number(eqRaw));
      const mp = $("#max-price").value;
      state.maxPrice = mp === "" ? Number.POSITIVE_INFINITY : Math.max(0, Number(mp));
      state.minScore = Math.max(0, Number($("#min-score").value) || 0);
      document.querySelectorAll(".preset").forEach((b) => b.classList.remove("active"));
      render();
    };
    ["#max-float", "#max-eq-price", "#max-price", "#min-score"].forEach((s) => $(s).addEventListener("change", onCond));
    $("#reset").addEventListener("click", () => {
      state.q = ""; $("#q").value = "";
      state.sort = "score"; $("#sort").value = "score";
      state.chain = "all";
      state.kind = "all";
      state.exchange = "all";
      state.minScore = 0; $("#min-score").value = 0;
      state.buyOnly = false;
      state.squeezeOnly = false;
      state.newOnly = false;
      const sqBox = $("#squeeze-only");
      if (sqBox) sqBox.checked = false;
      const nwBox = $("#new-only");
      if (nwBox) nwBox.checked = false;
      setPreset("core");
      renderCounts();
    });

    $("#list").addEventListener("click", (e) => {
      if (e.target.closest("[data-act='relax']")) { setPreset("all"); return; }
      const el = e.target.closest("[data-sym]");
      if (el) openModal(el.dataset.sym, el.dataset.contract);
    });
    // 🔥 상단 TOP 3 캐러셀 — 탭·도트·좌우 화살표·스와이프·자동 전환 준비
    hookWire();
    // 카드를 누르면 그 코인 상세 창(클릭 기록은 GA4 이벤트로 남긴다)
    const hookSec = $("#hook");
    if (hookSec) hookSec.addEventListener("click", (e) => {
      const el = e.target.closest(".hook-item[data-sym]");
      if (!el) return;
      if (typeof window.gtag === "function") {
        window.gtag("event", "hook_click", { symbol: el.dataset.sym, rank: el.querySelector(".hook-rk") ? el.querySelector(".hook-rk").textContent : "", slide: el.dataset.mode || "" });
      }
      hookPause("card");   // 상세 창을 보는 동안은 자동 전환을 멈춘다(닫으면 재개)
      openModal(el.dataset.sym, el.dataset.contract);
    });
    $("#list").addEventListener("keydown", (e) => {
      if (e.key !== "Enter" && e.key !== " ") return;
      const el = e.target.closest(".row[data-sym]");
      if (el) { e.preventDefault(); openModal(el.dataset.sym, el.dataset.contract); }
    });
    $("#m-close").addEventListener("click", closeModal);
    $("#modal").addEventListener("click", (e) => {
      if (e.target.dataset.close) closeModal();
      const cp = e.target.closest("[data-copy]");
      if (cp) {
        navigator.clipboard.writeText(cp.dataset.copy).then(() => {
          cp.textContent = "복사됨";
          setTimeout(() => (cp.textContent = "복사"), 1400);
        }).catch(() => {});
      }
    });
    // 레퍼럴 코드 복사 — 상세 창·푸터 공통(누르고 1.6초 동안 '복사됨' 표시)
    document.addEventListener("click", (e) => {
      const cp = e.target.closest("[data-copy-code]");
      if (!cp) return;
      const lbl = cp.querySelector(".ref-copy-lbl");
      const done = (ok) => {
        if (!lbl) return;
        cp.classList.toggle("done", ok);
        lbl.textContent = ok ? "복사됨 ✓" : "복사 실패";
        setTimeout(() => {
          cp.classList.remove("done");
          lbl.textContent = "복사";
        }, 1600);
      };
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(cp.dataset.copyCode).then(() => done(true)).catch(() => done(false));
      } else {
        done(false);
      }
    });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && !$("#modal").hidden) closeModal();
    });

    // 화면 전환 · 성과 검증 탭
    document.querySelectorAll(".viewtab").forEach((b) =>
      b.addEventListener("click", () => setView(b.dataset.view))
    );
    const ph = $("#perf-horizon");
    if (ph) ph.addEventListener("change", (e) => {
      perfState.horizon = e.target.value;
      renderPerfCards(); renderPerfTable(); renderPerfChart();
    });
    const psort = $("#perf-sort");
    if (psort) psort.addEventListener("change", (e) => {
      perfState.sort = e.target.value;
      renderPerfTable(); renderPerfChart();
    });
    const ssel = $("#snap-select");
    if (ssel) ssel.addEventListener("change", (e) => {
      perfState.snapSel = Number(e.target.value);
      renderSnapshot();
    });
    const sfilt = $("#snap-filter");
    if (sfilt) sfilt.addEventListener("change", (e) => {
      perfState.snapFilter = e.target.value;
      renderSnapshot();
    });
    // 코인별 이력 검색 — 심볼·이름을 입력하면 그 코인의 날짜별 기록을 보여 준다
    const hq = $("#hist-q");
    if (hq) {
      const run = () => {
        const q = hq.value.trim();
        const status = $("#hist-status");
        if (!q) { perfState.histKey = null; renderCoinHistory(null); return; }
        const found = findCoinByQuery(q);
        if (!found) {
          if (status) status.textContent = "그런 코인을 찾지 못했습니다";
          $("#hist-coin").innerHTML = "";
          return;
        }
        hq.value = found.symbol;
        perfState.histKey = tokenKey(found);
        renderCoinHistory(perfState.histKey);
      };
      hq.addEventListener("change", run);
      hq.addEventListener("keydown", (e) => {
        if (e.key === "Enter") { e.preventDefault(); run(); }
      });
    }
    const perfBack = $("#perf-back");
    if (perfBack) perfBack.addEventListener("click", () => setView("screen"));
    const shotBtn = $("#shot-btn");
    if (shotBtn) shotBtn.addEventListener("click", recordShot);
    const shotList = $("#shot-list");
    if (shotList) shotList.addEventListener("click", (e) => {
      const del = e.target.closest("[data-shot-del]");
      if (!del) return;
      saveShots(loadShots().filter((s) => s.id !== del.dataset.shotDel));
      renderShots();
    });

    const liveBtn = $("#live-btn");
    if (liveBtn) liveBtn.addEventListener("click", () => { refreshLive(); });
    const autoBox = $("#live-auto");
    if (autoBox) {
      autoBox.addEventListener("change", (e) => {
        setAuto(e.target.checked);
        if (e.target.checked) refreshLive();
      });
    }
    document.addEventListener("visibilitychange", () => {
      if (!document.hidden && autoBox && autoBox.checked) refreshLive();
    });
  }

  /* ---------- 📊 성과 검증 (신호·조건·이벤트별 수익률·승률) ----------
     scripts/update_data.py 가 6시간(일별) 스냅샷을 docs/data/history/ 에 쌓고,
     docs/data/performance.json 에 기간별 승률·평균·중앙값·최고를 미리 계산해 둔다.
     이 화면은 그 집계를 표·차트로 보여 주고, 시기별 원본(월 파일)은 선택할 때만 받아 온다.
     — 토큰화 주식(Ondo)은 측정에서 제외한다(2026-12-06 사용자 지시). */
  const PERF_URL = "data/performance.json";
  const HISTORY_INDEX_URL = "data/history/index.json";
  const HISTORY_MONTH_URL = (m) => "data/history/" + m + ".json";
  const PERF_V = "20261213a";
  const SHOT_KEY = "alphaScreener.perfShots";
  const SHOT_MAX = 30;
  const F_CORE = 1, F_LOOSE = 2, F_STOCK = 4, F_NOTICE = 8, F_DELIST = 16;
  const F_WHALE = 32, F_TGE = 64, F_AIRDROP = 128, F_HOT = 256, F_BACKER = 512;
  const SIG_FROM_CODE = { b: "buy", w: "watch", c: "chase", x: "careful" };
  const SIG_TO_CODE = { buy: "b", watch: "w", chase: "c", careful: "x" };
  const FLAG_BADGES = [
    [F_CORE, "핵심", "core"], [F_LOOSE, "언저리", "loose"], [F_STOCK, "📈 주식", "stock"],
    [F_NOTICE, "📢 공지", "notice"], [F_DELIST, "⚠️ 제거", "delist"],
    [F_WHALE, "🐳 수급", "whale"], [F_TGE, "🎉 TGE", "tge"], [F_AIRDROP, "🎁 에어드랍", "airdrop"],
    [F_HOT, "🔥 핫", "hot"], [F_BACKER, "🏢 백커", "backer"],
  ];
  const PERF_GROUPS = ["all", "buy", "watch", "chase", "careful", "core", "loose",
    "holderup", "volsurge", "highturn", "combo", "squeeze",
    "notice", "delist", "whale", "tge", "airdrop", "hot", "backer"];

  const perfState = {
    loaded: false, loading: null, data: null, idx: null,
    horizon: "1d", sort: "kind",
    snapSel: null, snapFilter: "all", months: new Map(), snapBusy: false,
    histKey: null,
  };

  // 이력 키 — scripts/update_data.py 의 token_key 와 같은 규칙(심볼 + 컨트랙트 끝 6자리)
  function tokenKey(t) {
    const sym = String((t && t.symbol) || "").toUpperCase();
    const tail = String((t && t.contract) || "").toLowerCase().replace(/[^a-z0-9]/g, "").slice(-6);
    return tail ? sym + "·" + tail : sym;
  }

  function symOfKey(k) {
    return String(k || "").split("·")[0];
  }

  async function fetchJSON(url) {
    const res = await fetch(url, { cache: "no-store" });
    if (!res.ok) throw new Error("HTTP " + res.status);
    return res.json();
  }

  function fmtRet(r) {
    if (r === null || r === undefined) return "–";
    const v = r * 100;
    return (v >= 0 ? "+" : "") + (Math.abs(v) < 10 ? v.toFixed(1) : v.toFixed(0)) + "%";
  }

  function fmtWin(w) {
    if (w === null || w === undefined) return "–";
    return (w * 100).toFixed(1) + "%";
  }

  function retCls(r) {
    if (r === null || r === undefined) return "";
    return r > 0 ? "up" : r < 0 ? "down" : "";
  }

  function currentMap() {
    const m = new Map();
    state.tokens.forEach((t) => m.set(tokenKey(t), t.price));
    return m;
  }

  /* ---------- 화면 전환 ---------- */
  function setView(v) {
    state.view = v;
    document.querySelectorAll(".viewtab").forEach((b) => {
      const on = b.dataset.view === v;
      b.classList.toggle("active", on);
      b.setAttribute("aria-selected", String(on));
    });
    $("#view-screen").hidden = v !== "screen";
    $("#view-perf").hidden = v !== "perf";
    $("#view-changes").hidden = v !== "changes";
    // 성과 검증·신규·이탈 탭에 있는 동안은 상단 TOP 3 자동 전환도 멈춘다(다시 돌아오면 이어서)
    if (v === "perf" || v === "changes") hookPause("view");
    else hookResume("view");
    if (v === "perf") {
      ensurePerf();
      window.scrollTo({ top: 0, behavior: "auto" });
    }
    if (v === "changes") {
      ensureChanges();
      window.scrollTo({ top: 0, behavior: "auto" });
    }
  }

  function ensurePerf() {
    if (perfState.loaded) { renderPerfAll(); return Promise.resolve(); }
    if (perfState.loading) return perfState.loading;
    perfState.loading = (async () => {
      try {
        const [data, idx] = await Promise.all([
          fetchJSON(PERF_URL + "?v=" + PERF_V),
          fetchJSON(HISTORY_INDEX_URL + "?v=" + PERF_V).catch(() => null),
        ]);
        perfState.data = data;
        perfState.idx = idx;
        perfState.loaded = true;
        buildHorizonSelect();
        buildSnapSelect();
        buildCoinDatalist();
        renderPerfAll();
      } catch (err) {
        const el = $("#perf-meta");
        if (el) el.textContent = "성과 데이터를 불러오지 못했습니다 (" + err.message + "). 잠시 후 다시 열어 주세요.";
      } finally {
        perfState.loading = null;
      }
    })();
    return perfState.loading;
  }

  function renderPerfAll() {
    if (!perfState.data) return;
    renderPerfMeta();
    renderPerfCards();
    renderPerfBench();
    renderPerfTable();
    renderPerfChart();
    renderSnapshot();
    renderShots();
  }

  /* ---------- 1) 요약·비교표 ---------- */
  function buildHorizonSelect() {
    const sel = $("#perf-horizon");
    if (!sel) return;
    sel.innerHTML = perfState.data.horizons
      .map((h) => `<option value="${h.k}">${h.label}${h.d ? "" : " (지금까지)"}</option>`)
      .join("");
    sel.value = perfState.horizon;
  }

  function groupList() {
    const g = perfState.data.classes.coin.groups;
    return PERF_GROUPS.map((k) => Object.assign({ key: k }, g[k])).filter((x) => x && x.label);
  }

  function renderPerfMeta() {
    const c = perfState.data.coverage;
    const total = perfState.data.classes.coin.groups.all;
    const el = $("#perf-meta");
    if (!el) return;
    const first = (c.first || "").replace("T", " ").slice(0, 16);
    const last = (c.last || "").replace("T", " ").slice(0, 16);
    el.innerHTML = `기록 <b>${c.snapshots}회</b> · ${c.days}일 (${esc(first)} ~ ${esc(last)}) · ` +
      `일반 코인 <b>${total.tokens}종목</b> 추적 · 측정 ${total.points.toLocaleString("en-US")}건 ` +
      `<span class="perf-dim">· 주식 코인 제외</span>`;
  }

  function bestGroup(list, key, minN) {
    return list
      .filter((x) => x.key !== "all" && x.kind !== "base")
      .map((x) => ({ x, s: x.stats[perfState.horizon] }))
      .filter((o) => o.s && o.s.n >= (minN || 20))
      .sort((a, b) => (key === "win" ? b.s.win - a.s.win : b.s.avg - a.s.avg))[0];
  }

  function renderPerfCards() {
    const box = $("#perf-cards");
    if (!box) return;
    const list = groupList();
    const hLabel = (perfState.data.horizons.find((h) => h.k === perfState.horizon) || {}).label || "";
    const bestWin = bestGroup(list, "win");
    const bestAvg = bestGroup(list, "avg");
    const worst = list
      .filter((x) => x.stats[perfState.horizon] && x.stats[perfState.horizon].n >= 20)
      .map((x) => ({ x, s: x.stats[perfState.horizon] }))
      .sort((a, b) => a.s.avg - b.s.avg)[0];
    const card = (k, v, s, cls) => `<div class="stat perf-card ${cls || ""}"><span class="stat-k">${k}</span>` +
      `<strong class="stat-v">${v}</strong><span class="stat-s">${s}</span></div>`;
    box.innerHTML =
      card("최고 승률", bestWin ? fmtWin(bestWin.s.win) : "–",
        bestWin ? `${bestWin.x.label} · ${hLabel} · ${bestWin.s.n}건` : "표본이 더 쌓이면 나옵니다", "good") +
      card("최고 평균 수익률", bestAvg ? fmtRet(bestAvg.s.avg) : "–",
        bestAvg ? `${bestAvg.x.label} · ${hLabel}` : "–") +
      card("가장 나쁜 평균", worst ? fmtRet(worst.s.avg) : "–",
        worst ? `${worst.x.label} · ${hLabel}` : "–", "bad") +
      card("기록 기간", perfState.data.coverage.snapshots + "회",
        `${perfState.data.coverage.days}일 · 하루 1회 이상 누적`);
  }

  /* ---------- 1-b) ₿ BTC 벤치마크 대비 ----------
     "신호가 시장보다 나았는가"를 한눈에 본다. 기준선은 비트코인 하나.
     scripts/update_data.py 가 CoinGecko 시간별 시세(scripts/btc_history.json)를 회차 시각에 붙여
     +1·3·7일 뒤 수익률을 내고 performance.json 의 benchmark 에 집계해 둔다.
     코인 쪽 수치는 같은 파일의 classes.coin.groups[buy|combo|all].stats 를 그대로 쓴다. */
  const BENCH_HZ = ["1d", "3d", "7d"];

  function renderPerfBench() {
    const box = $("#perf-bench");
    if (!box) return;
    const b = perfState.data.benchmark;
    const hs = (perfState.data.horizons || []).filter((h) => BENCH_HZ.indexOf(h.k) >= 0);
    if (!b || !b.ok || !b.stats || !hs.length) {
      box.innerHTML = "";
      return;
    }
    const groups = perfState.data.classes.coin.groups;
    const btcStat = (k) => (b.stats[k] || null);
    const rows = (b.compare || [])
      .map((c) => {
        const g = groups[c.k];
        return g ? { k: c.k, label: c.label || g.label, tokens: g.tokens, stats: g.stats } : null;
      })
      .filter(Boolean);
    rows.push({ k: "btc", label: "₿ BTC (벤치마크)", quotes: (b.stats["1d"] || {}).n || 0, stats: b.stats, bench: true });

    const head = hs.map((h) => `<th scope="col" class="num">${esc(h.label)}</th>`).join("");
    const body = rows.map((r) => {
      const cells = hs.map((h) => {
        const s = r.stats ? r.stats[h.k] : null;
        if (!s || !s.n) return `<td class="num">–</td>`;
        const bs = btcStat(h.k);
        if (r.bench || !bs || bs.avg === null || s.avg === null) {
          return `<td class="num ${retCls(s.avg)}">${fmtRet(s.avg)}</td>`;
        }
        const d = (s.avg - bs.avg) * 100;               // 퍼센트포인트(p) 차이
        const sign = d >= 0 ? "+" : "";
        return `<td class="num ${retCls(s.avg)}">${fmtRet(s.avg)}` +
          `<span class="pb-d ${d >= 0 ? "up" : "down"}">${sign}${d.toFixed(1)}p</span></td>`;
      }).join("");
      const sub = r.bench
        ? `${r.quotes}회차 · 시세 ${b.quotes}개`
        : `${(r.tokens || 0)}종목`;
      return `<tr class="perf-row ${r.bench ? "bench" : ""}"><th scope="row">` +
        `<span class="perf-lbl">${esc(r.label)}</span><span class="pb-n">${sub}</span></th>${cells}</tr>`;
    }).join("");

    const from = String(b.from || "").replace("T", " ").slice(0, 16);
    const to = String(b.to || "").replace("T", " ").slice(0, 16);
    box.innerHTML = `<h3 class="perf-h3">₿ BTC 벤치마크 대비</h3>` +
      `<p class="perf-sub">같은 기간 <b>비트코인보다 더 벌었는지</b> 봅니다. BTC는 CoinGecko 시간별 시세로 회차마다 +1·3·7일 뒤 수익률을 내 평균했고(${esc(from)} ~ ${esc(to)}), ` +
      `회색 작은 숫자 <b>p</b>는 같은 기간 BTC 대비 차이(퍼센트포인트)입니다.</p>` +
      `<div class="perf-table-wrap"><table class="perf-table bench-table">` +
      `<thead><tr><th scope="col">표시</th>${head}</tr></thead><tbody>${body}</tbody></table></div>` +
      `<p class="perf-note">BTC는 시장 전체(알트코인 다수)의 방향을 보는 기준선입니다. ` +
      `신호가 BTC보다 나으면 <b>양수 p</b>, 못하면 음수 p입니다. ` +
      `표본이 적은 기간(+7일)은 며칠 더 쌓이면 더 안정적입니다.</p>`;
  }

  function sortedGroups() {
    const list = groupList();
    if (perfState.sort === "kind") return list;
    return list.slice().sort((a, b) => {
      const sa = a.stats[perfState.horizon] || {};
      const sb = b.stats[perfState.horizon] || {};
      if (perfState.sort === "n") return (sb.n || 0) - (sa.n || 0);
      if (!sa.n && !sb.n) return 0;
      if (!sa.n) return 1;
      if (!sb.n) return -1;
      return perfState.sort === "win" ? sb.win - sa.win : sb.avg - sa.avg;
    });
  }

  function renderPerfTable() {
    const table = $("#perf-table");
    if (!table) return;
    const list = sortedGroups();
    const hs = perfState.data.horizons.find((h) => h.k === perfState.horizon) || {};
    const bestWin = bestGroup(groupList(), "win");
    const rows = list.map((g) => {
      const s = g.stats[perfState.horizon];
      const isBest = bestWin && bestWin.x.key === g.key && s && s.n >= 20;
      if (!s) {
        // 기록이 쌓이는 중인 행 — 조건을 만족한 기록 수를 보여 준다
        let wait = "–";
        if (g.kind === "squeeze") {
          const cnt = `${g.signals || 0}건`;
          wait = perfState.horizon === "1d"
            ? `${cnt} · 수집 시작(내일 +1일부터 집계)`
            : `${cnt} · 집계 전(기록이 쌓이면 자동 계산)`;
        } else if (g.kind === "v2" && g.signals) {
          wait = `데이터 수집 중 (${g.signals}건)`;
        }
        return `<tr class="perf-row ${g.kind}"><th scope="row">${esc(g.label)}</th>` +
          `<td class="num perf-wait" colspan="5">${wait}</td></tr>`;
      }
      const barW = Math.max(0, Math.min(100, s.win * 100));
      return `<tr class="perf-row ${g.kind}${isBest ? " best" : ""}">
        <th scope="row"><span class="perf-lbl">${esc(g.label)}</span>${isBest ? ' <span class="perf-best">최고</span>' : ""}</th>
        <td class="num">${s.n.toLocaleString("en-US")}</td>
        <td class="num"><span class="perf-win"><i style="width:${barW.toFixed(1)}%"></i></span>${fmtWin(s.win)}</td>
        <td class="num ${retCls(s.avg)}">${fmtRet(s.avg)}</td>
        <td class="num ${retCls(s.med)}">${fmtRet(s.med)}</td>
        <td class="num">${fmtRet(s.max)}</td>
      </tr>`;
    }).join("");
    table.innerHTML = `<thead><tr>
        <th scope="col">표시</th><th scope="col" class="num">표본</th><th scope="col" class="num">승률</th>
        <th scope="col" class="num">평균</th><th scope="col" class="num">중앙값</th><th scope="col" class="num">최고</th>
      </tr></thead><tbody>${rows}</tbody>`;
    const note = $("#perf-note");
    if (note) {
      const cov = list.filter((g) => g.stats[perfState.horizon] && g.stats[perfState.horizon].n).length;
      const base = list.find((g) => g.key === "all");
      note.innerHTML = `<b>${esc(hs.label || "")}</b> 기준 · 표본 = 그 표시가 뜬 코인×회차 수 · ` +
        `승률 = 수익률 0% 초과 비율 · 최고 = 가장 좋았던 1건 · 같은 코인이 여러 회차에 잡히면 각각 셉니다. ` +
        `기록이 쌓여야 +7·+14·+30일이 채워집니다(현재 ${cov}개 표시에 데이터).` +
        `<br>평균 경과 ${base && base.stats[perfState.horizon] && base.stats[perfState.horizon].days != null
          ? base.stats[perfState.horizon].days.toFixed(1) + "일" : "–"} 기준입니다.`;
    }
  }

  function renderPerfChart() {
    const box = $("#perf-chart");
    if (!box) return;
    const hs = perfState.data.horizons.find((h) => h.k === perfState.horizon) || {};
    const rows = sortedGroups().filter((g) => g.stats[perfState.horizon] && g.stats[perfState.horizon].n);
    if (!rows.length) { box.innerHTML = ""; return; }
    const maxAbs = Math.max(0.05, ...rows.map((g) => Math.abs(g.stats[perfState.horizon].avg)));
    box.innerHTML = `<div class="perf-chart-t">${esc(hs.label || "")} 승률 · 평균 수익률 비교</div>` +
      rows.map((g) => {
        const s = g.stats[perfState.horizon];
        const w = Math.max(0, Math.min(100, s.win * 100));
        const a = Math.max(-1, Math.min(1, s.avg / maxAbs));
        const aw = Math.abs(a) * 50;
        return `<div class="perf-bar">
          <span class="pb-lbl">${esc(g.label)}</span>
          <span class="pb-track"><i class="pb-win" style="width:${w.toFixed(1)}%"></i></span>
          <span class="pb-winv">${fmtWin(s.win)}</span>
          <span class="pb-track pb-avg"><i class="${a >= 0 ? "pos" : "neg"}" style="${a >= 0
            ? `left:50%;width:${aw.toFixed(1)}%`
            : `right:50%;width:${aw.toFixed(1)}%`}"></i></span>
          <span class="pb-avgv ${retCls(s.avg)}">${fmtRet(s.avg)}</span>
        </div>`;
      }).join("");
  }

  /* ---------- 2) 시기별 스냅샷 조회 ---------- */
  function buildSnapSelect() {
    const sel = $("#snap-select");
    if (!sel) return;
    const snaps = (perfState.idx && perfState.idx.snaps) || [];
    if (!snaps.length) { sel.innerHTML = '<option>기록 없음</option>'; return; }
    sel.innerHTML = snaps.slice().reverse().map((s) => {
      const t = String(s.t || "").replace("T", " ").slice(0, 16);
      const coins = s.n - (s.stock || 0);   // 토큰화 주식은 성과 검증에서 제외하므로 일반 코인 수로 표시
      return `<option value="${s.ts}">${esc(t)} · ${coins}종목</option>`;
    }).join("");
    perfState.snapSel = perfState.snapSel || snaps[snaps.length - 1].ts;
    sel.value = String(perfState.snapSel);
  }

  async function loadMonth(m) {
    if (perfState.months.has(m)) return perfState.months.get(m);
    const data = await fetchJSON(HISTORY_MONTH_URL(m) + "?v=" + PERF_V);
    perfState.months.set(m, data);
    return data;
  }

  async function renderSnapshot() {
    const table = $("#snap-table");
    const sumEl = $("#snap-summary");
    if (!table || !perfState.idx) return;
    const snaps = perfState.idx.snaps || [];
    if (!snaps.length) {
      table.innerHTML = "";
      if (sumEl) sumEl.textContent = "아직 기록이 없습니다.";
      return;
    }
    const row = snaps.find((s) => s.ts === perfState.snapSel) || snaps[snaps.length - 1];
    const want = row.ts;
    try {
      const monthObj = await loadMonth(row.m);
      if (perfState.snapSel !== want && perfState.snapSel !== null) return;  // 그 사이 다른 회차 선택
      const snap = (monthObj.snaps || []).find((s) => s.ts === row.ts);
      if (!snap) throw new Error("스냅샷을 찾지 못했습니다");
      const cur = currentMap();
      const rows = [];
      for (let i = 0; i < (snap.sym || []).length; i++) {
        const flags = (snap.fl || [])[i] || 0;
        if (flags & F_STOCK) continue;            // 주식 코인은 성과 검증에서 제외
        if (perfState.snapFilter === "event" && !(flags & (F_NOTICE | F_WHALE | F_TGE | F_AIRDROP | F_HOT | F_BACKER))) continue;
        if (perfState.snapFilter === "core" && !(flags & F_CORE)) continue;
        if (["buy", "watch", "chase", "careful"].indexOf(perfState.snapFilter) >= 0 &&
            SIG_FROM_CODE[(snap.sg || [])[i]] !== perfState.snapFilter) continue;
        const key = snap.sym[i];
        const p0 = snap.px[i];
        const now = cur.get(key);
        rows.push({
          key, p0, flags, sig: SIG_FROM_CODE[(snap.sg || [])[i]] || "watch",
          sq: (snap.sq || [])[i] || 0,
          cur: now === undefined ? null : now,
          ret: now !== undefined && p0 > 0 ? now / p0 - 1 : null,
        });
      }
      rows.sort((a, b) => (b.ret === null ? -9 : b.ret) - (a.ret === null ? -9 : a.ret));
      const rets = rows.filter((r) => r.ret !== null).map((r) => r.ret);
      const avg = rets.length ? rets.reduce((x, y) => x + y, 0) / rets.length : null;
      const win = rets.length ? rets.filter((r) => r > 0).length / rets.length : null;
      if (sumEl) {
        sumEl.innerHTML = `<b>${esc(String(snap.t).replace("T", " ").slice(0, 16))}</b> 기준 · ` +
          `${rows.length}종목 · 지금 가격과 비교 ${rets.length}건 · 평균 <b class="${retCls(avg)}">${fmtRet(avg)}</b> · ` +
          `승률 <b>${win === null ? "–" : fmtWin(win)}</b> · 현재 가격은 화면의 실시간/스냅샷 시세`;
      }
      const shown = rows.slice(0, 300);
      table.innerHTML = `<thead><tr>
          <th scope="col">코인</th><th scope="col">당시 신호</th><th scope="col" class="num">당시 가격</th>
          <th scope="col">상태</th><th scope="col" class="num">지금 가격</th><th scope="col" class="num">수익률</th>
        </tr></thead><tbody>` + shown.map((r) => `<tr>
          <th scope="row">${esc(symOfKey(r.key))}</th>
          <td><span class="sig sig-${r.sig}">${SIG_LBL[r.sig]}</span></td>
          <td class="num">${fmtPrice(r.p0)}</td>
          <td class="perf-badges">${r.sq ? '<span class="bdg squeeze" title="이 회차에 ⚡ 스퀴즈 포착">⚡ 스퀴즈</span>' : ""}${FLAG_BADGES.filter((b) => r.flags & b[0] && b[0] !== F_STOCK)
            .map((b) => `<span class="bdg ${b[2]}">${b[1]}</span>`).join("")}</td>
          <td class="num">${r.cur === null ? "–" : fmtPrice(r.cur)}</td>
          <td class="num ${retCls(r.ret)}"><b>${r.ret === null ? "–" : fmtRet(r.ret)}</b></td>
        </tr>`).join("") + `</tbody>`;
      if (rows.length > shown.length && sumEl) {
        sumEl.innerHTML += ` <span class="perf-dim">· 수익률 높은 ${shown.length}종목만 표시(전체 ${rows.length})</span>`;
      }
    } catch (err) {
      table.innerHTML = `<tbody><tr><td>스냅샷을 불러오지 못했습니다 (${esc(err.message)})</td></tr></tbody>`;
    }
  }

  /* ---------- 코인별 날짜 이력 (상세 모달 · 성과 검증 공통) ----------
     docs/data/history/index.json 으로 달 목록을 알고, 그 달 파일(YYYY-MM.json)에서
     코인 키(심볼·컨트랙트 끝6자리)의 회차별 가격·점수·신호·홀더·거래량·회전율을 꺼낸다.
     파일은 한 번 받으면 브라우저 메모리에 두고 다시 받지 않는다. */
  const histState = { idx: null, idxLoading: null, months: new Map() };

  function loadHistIndex() {
    if (histState.idx) return Promise.resolve(histState.idx);
    if (histState.idxLoading) return histState.idxLoading;
    histState.idxLoading = fetchJSON(HISTORY_INDEX_URL + "?v=" + PERF_V)
      .then((d) => { histState.idx = d; histState.idxLoading = null; return d; })
      .catch((err) => { histState.idxLoading = null; throw err; });
    return histState.idxLoading;
  }

  async function loadHistMonth(m) {
    if (histState.months.has(m)) return histState.months.get(m);
    const data = await fetchJSON(HISTORY_MONTH_URL(m) + "?v=" + PERF_V);
    histState.months.set(m, data);
    return data;
  }

  async function loadTokenHistory(key) {
    const idx = await loadHistIndex();
    const months = (idx.months || []).map((x) => x.m).reverse();   // 최근 달부터
    const rows = [];
    for (const m of months) {
      let obj;
      try { obj = await loadHistMonth(m); } catch (e) { continue; }
      const snaps = (obj.snaps || []).slice().sort((a, b) => (b.ts || 0) - (a.ts || 0));
      for (const s of snaps) {
        const i = (s.sym || []).indexOf(key);
        if (i < 0) continue;
        const lq = (s.lq || [])[i];
        const vl = (s.vl || [])[i];
        rows.push({
          t: s.t, ts: s.ts, ms: Date.parse(s.t) || 0,
          px: (s.px || [])[i],
          sg: SIG_FROM_CODE[(s.sg || [])[i]] || "watch",
          score: (((s.sc || [])[i]) || [])[0],
          hld: (s.hld || [])[i],
          vl, lq, rt: (s.rt || [])[i],
          turn: lq > 0 && vl !== null && vl !== undefined ? vl / lq : null,
          mk: s.mk || null,
        });
      }
    }
    rows.sort((a, b) => (b.ts || 0) - (a.ts || 0));
    return rows;
  }

  function histStamp(iso) {
    const s = String(iso || "").replace("T", " ");
    return s.slice(5, 16);   // MM-DD HH:MM
  }

  function histRowsHtml(rows, limit, curPrice, mode) {
    const shown = limit ? rows.slice(0, limit) : rows;
    const first = rows.length ? rows[rows.length - 1] : null;
    const perf = mode === "perf";
    return shown.map((r, i) => {
      const older = shown[i + 1] || null;   // 최신순이므로 바로 아래가 '이전 기록'
      const dH = older && older.hld > 0 && r.hld != null ? (r.hld / older.hld - 1) * 100 : null;
      const dV = older && older.vl > 0 && r.vl != null ? (r.vl / older.vl - 1) * 100 : null;
      const fromFirst = first && first.px > 0 && r.px > 0 ? (r.px / first.px - 1) * 100 : null;
      const fromNow = curPrice > 0 && r.px > 0 ? (curPrice / r.px - 1) * 100 : null;
      return `<tr>
        <th scope="row" class="hist-when">${esc(histStamp(r.t))}</th>
        <td class="num"><b>${fmtPrice(r.px)}</b>${!perf && fromFirst !== null && i < shown.length - 1 ? `<em class="dlt ${deltaCls(fromFirst)}" title="최초 기록 대비">${fmtDelta(fromFirst)}</em>` : ""}</td>
        <td><span class="sig sig-${r.sg}">${SIG_LBL[r.sg]}</span></td>
        <td class="num">${r.score != null ? r.score : "–"}</td>
        ${perf ? `<td class="num">${r.rt != null ? r.rt.toFixed(1) + "%" : "–"}</td>` : ""}
        <td class="num">${fmtHolders(r.hld)}${deltaHtml(dH)}</td>
        <td class="num">${r.vl != null ? fmtUsd(r.vl) : "–"}${deltaHtml(dV)}</td>
        <td class="num">${r.turn !== null ? fmtTurnover(r.turn) : "–"}</td>
        ${perf ? `<td class="num ${fromFirst === null ? "" : retCls(fromFirst / 100)}">${fromFirst === null ? "–" : fmtRet(fromFirst / 100)}</td>` : ""}
        ${perf ? `<td class="num ${fromNow === null ? "" : retCls(fromNow / 100)}"><b>${fromNow === null ? "–" : fmtRet(fromNow / 100)}</b></td>` : ""}
      </tr>`;
    }).join("");
  }

  // 상세 모달의 📊 최근 이력 — 그 코인의 회차별 기록을 최신순으로
  async function fillModalHistory(t) {
    const box = document.getElementById("m-hist-body");
    if (!box) return;
    const key = tokenKey(t);
    try {
      const rows = await loadTokenHistory(key);
      const now = document.getElementById("m-hist-body");
      if (!now) return;                                  // 모달이 닫혔거나 다시 그려졌다
      if (state.openSym !== t.symbol) return;            // 그 사이 다른 코인을 열었다
      if (!rows.length) {
        now.innerHTML = `<p class="m-note">아직 이 기록에 이 코인이 잡힌 회차가 없습니다. 다음 갱신(6시간 간격)부터 쌓입니다.</p>`;
        return;
      }
      const cur = state.tokens.find((x) => tokenKey(x) === key);
      const first = rows[rows.length - 1];
      const fromFirst = cur && first.px > 0 ? (cur.price / first.px - 1) : null;
      const spanDays = rows.length > 1 ? (rows[0].ms - first.ms) / 86400000 : 0;
      now.innerHTML = `
        <p class="hist-sum">기록 <b>${rows.length}회</b> · ${spanDays < 1 ? "하루 안" : spanDays.toFixed(1) + "일"} · 최초 기록 대비 <b class="${retCls(fromFirst)}">${fromFirst === null ? "–" : fmtRet(fromFirst)}</b></p>
        <div class="hist-wrap"><table class="hist-table">
          <thead><tr><th scope="col">기록 시각</th><th scope="col" class="num">가격</th><th scope="col">신호</th><th scope="col" class="num">점수</th><th scope="col" class="num">홀더</th><th scope="col" class="num">거래량</th><th scope="col" class="num">회전</th></tr></thead>
          <tbody>${histRowsHtml(rows, 12, cur ? cur.price : null, false)}</tbody>
        </table></div>
        <p class="m-note">가격 옆 ▲▼는 최초 기록 대비, 홀더·거래량 옆은 바로 앞(아래) 기록 대비입니다. 최근 12회만 표시합니다${rows.length > 12 ? ` (전체 ${rows.length}회)` : ""}.</p>`;
    } catch (err) {
      const now = document.getElementById("m-hist-body");
      if (now) now.innerHTML = `<p class="m-note">이력을 불러오지 못했습니다 (${esc(err.message)}).</p>`;
    }
  }

  /* ---------- 성과 검증: 코인별 이력 검색 ---------- */
  function coinHistoryLabel(key) {
    const t = state.tokens.find((x) => tokenKey(x) === key);
    return t ? `${t.symbol} · ${t.name}` : symOfKey(key);
  }

  async function renderCoinHistory(key) {
    const box = $("#hist-coin");
    const status = $("#hist-status");
    if (!box) return;
    if (!key) { box.innerHTML = ""; if (status) status.textContent = ""; return; }
    if (status) status.textContent = "불러오는 중…";
    box.innerHTML = `<p class="perf-sub">기록을 불러오는 중…</p>`;
    try {
      const rows = await loadTokenHistory(key);
      if (!rows.length) {
        box.innerHTML = `<p class="perf-sub">이 코인이 잡힌 기록이 아직 없습니다.</p>`;
        if (status) status.textContent = "";
        return;
      }
      const curPx = currentMap().get(key);
      const first = rows[rows.length - 1];
      const last = rows[0];
      const fromFirst = curPx && first.px > 0 ? curPx / first.px - 1 : null;
      const prices = rows.map((r) => r.px).filter((p) => p > 0);
      const hi = prices.length ? Math.max(...prices) : null;
      const lo = prices.length ? Math.min(...prices) : null;
      const spanDays = (last.ms - first.ms) / 86400000;
      const holdersDelta = first.hld > 0 && last.hld != null ? (last.hld / first.hld - 1) : null;
      if (status) status.textContent = `${rows.length}회 기록`;
      box.innerHTML = `
        <div class="hist-coin-head">
          <b class="hc-name">${esc(coinHistoryLabel(key))}</b>
          <span class="hc-chip">기록 ${rows.length}회</span>
          <span class="hc-chip">기간 ${spanDays < 1 ? "하루 안" : spanDays.toFixed(1) + "일"}</span>
          <span class="hc-chip">최초 대비 <b class="${retCls(fromFirst)}">${fromFirst === null ? "–" : fmtRet(fromFirst)}</b></span>
          <span class="hc-chip">최고 ${hi === null ? "–" : fmtPrice(hi)} · 최저 ${lo === null ? "–" : fmtPrice(lo)}</span>
          <span class="hc-chip">홀더 ${holdersDelta === null ? "–" : fmtDelta(holdersDelta * 100)}</span>
        </div>
        <div class="perf-table-wrap perf-scroll"><table class="perf-table hist-table">
          <thead><tr><th scope="col">기록 시각</th><th scope="col" class="num">가격</th><th scope="col">신호</th><th scope="col" class="num">점수</th><th scope="col" class="num">유통</th><th scope="col" class="num">홀더</th><th scope="col" class="num">거래량</th><th scope="col" class="num">회전</th><th scope="col" class="num">최초 대비</th><th scope="col" class="num">그때→지금</th></tr></thead>
          <tbody>${histRowsHtml(rows, 400, curPx === undefined ? null : curPx, "perf")}</tbody>
        </table></div>`;
    } catch (err) {
      box.innerHTML = `<p class="perf-sub">이력을 불러오지 못했습니다 (${esc(err.message)}).</p>`;
      if (status) status.textContent = "";
    }
  }

  function findCoinByQuery(q) {
    const s = String(q || "").trim();
    if (!s) return null;
    const up = s.toUpperCase();
    const list = state.tokens;
    return list.find((t) => String(t.symbol).toUpperCase() === up)
      || list.find((t) => String(t.name || "").toUpperCase() === up)
      || list.find((t) => String(t.name || "").toUpperCase().includes(up))
      || list.find((t) => String(t.symbol).toUpperCase().includes(up))
      || null;
  }

  function buildCoinDatalist() {
    const dl = $("#hist-coin-list");
    if (!dl) return;
    const seen = new Set();
    const out = [];
    state.tokens.forEach((t) => {
      const sym = String(t.symbol || "");
      if (!sym || seen.has(sym)) return;
      seen.add(sym);
      out.push(`<option value="${esc(sym)}">${esc(t.name || "")}</option>`);
    });
    dl.innerHTML = out.join("");
  }

  /* ---------- 3) 지금 시점 수동 기록(localStorage) ---------- */
  function flagsOfToken(t) {
    let f = 0;
    const ratio = t.ratio;
    const eq = eq1b(t);
    if (ratio !== null && ratio !== undefined && eq !== null) {
      if (ratio <= 0.25 && eq <= 0.20) f |= F_CORE;
      if (ratio <= 0.30 && eq <= 0.25) f |= F_LOOSE;
    }
    if (isStockCoin(t)) f |= F_STOCK;
    if ((t.announcements || []).length) {
      f |= F_NOTICE;
      if (hasDelist(t)) f |= F_DELIST;
    }
    (t.badges || []).forEach((b) => {
      f |= { whale: F_WHALE, tge: F_TGE, airdrop: F_AIRDROP, hot: F_HOT, backer: F_BACKER }[b.k] || 0;
    });
    return f;
  }

  function loadShots() {
    try {
      const raw = JSON.parse(localStorage.getItem(SHOT_KEY) || "[]");
      return Array.isArray(raw) ? raw : [];
    } catch (e) { return []; }
  }

  function saveShots(list) {
    try { localStorage.setItem(SHOT_KEY, JSON.stringify(list.slice(0, SHOT_MAX))); }
    catch (e) { /* 저장 공간이 없으면 화면만 갱신 */ }
  }

  function recordShot() {
    const rows = state.tokens
      .filter((t) => !isStockCoin(t) && t.price > 0)   // 주식 코인은 성과 측정에서 제외
      .map((t) => [tokenKey(t), t.price, SIG_TO_CODE[getTradePlan(t).key] || "w", flagsOfToken(t)]);
    if (!rows.length) {
      $("#shot-status").textContent = "기록할 시세가 아직 없습니다. 잠시 후 다시 눌러 주세요.";
      return;
    }
    const list = loadShots();
    list.unshift({
      id: "s" + Date.now(),
      t: Date.now(),
      asof: (state.meta && state.meta.as_of_kst) || kstStamp(new Date()),
      live: !!state.liveAt,
      rows,
    });
    saveShots(list);
    $("#shot-status").textContent = `✅ ${rows.length}종목을 이 브라우저에 기록했습니다.`;
    renderShots();
  }

  function shotStats(rows, cur) {
    const bySig = { all: [], buy: [], watch: [], chase: [], careful: [] };
    rows.forEach((r) => {
      const now = cur.get(r[0]);
      if (now === undefined || !r[1]) return;
      const ret = now / r[1] - 1;
      bySig.all.push(ret);
      const sig = SIG_FROM_CODE[r[2]];
      if (bySig[sig]) bySig[sig].push(ret);
    });
    const pack = (a) => a.length ? {
      n: a.length,
      avg: a.reduce((x, y) => x + y, 0) / a.length,
      win: a.filter((x) => x > 0).length / a.length,
    } : null;
    return { all: pack(bySig.all), buy: pack(bySig.buy), watch: pack(bySig.watch),
      chase: pack(bySig.chase), careful: pack(bySig.careful) };
  }

  function renderShots() {
    const box = $("#shot-list");
    if (!box) return;
    const list = loadShots();
    if (!list.length) {
      box.innerHTML = `<p class="perf-sub">아직 기록이 없습니다. 위 버튼을 누르면 지금 화면의 신호·가격을 저장합니다.</p>`;
      return;
    }
    const cur = currentMap();
    box.innerHTML = list.map((shot) => {
      const st = shotStats(shot.rows || [], cur);
      const when = new Date(shot.t);
      const stamp = kstStamp(when).slice(0, 16);
      const chip = (k, label) => {
        const s = st[k];
        if (!s) return "";
        return `<span class="shot-chip"><b>${label}</b> ${s.n}건 · 승률 ${fmtWin(s.win)} · 평균 <span class="${retCls(s.avg)}">${fmtRet(s.avg)}</span></span>`;
      };
      const detail = (shot.rows || [])
        .filter((r) => !(r[3] & F_STOCK))
        .map((r) => ({ key: r[0], p: r[1], sig: SIG_FROM_CODE[r[2]] || "watch", flags: r[3], now: cur.get(r[0]) }))
        .filter((r) => r.now !== undefined)
        .map((r) => Object.assign(r, { ret: r.now / r.p - 1 }))
        .sort((a, b) => b.ret - a.ret).slice(0, 200);
      return `<div class="shot-card" data-shot="${esc(shot.id)}">
        <div class="shot-head">
          <b>📸 ${esc(stamp)}</b>
          <span class="perf-dim">${(shot.rows || []).length}종목 · 기준 ${esc(String(shot.asof || "").replace(" KST", ""))}${shot.live ? " · 실시간" : ""}</span>
          <button type="button" class="ghost ghost-reset" data-shot-del="${esc(shot.id)}" aria-label="이 기록 삭제">삭제</button>
        </div>
        <div class="shot-stats">${chip("all", "전체")}${chip("buy", "🟢 매수검토")}${chip("watch", "🟡 관망")}</div>
        ${Date.now() - shot.t < 15 * 60 * 1000 ? '<p class="perf-sub">방금 기록이라 수익률이 0%입니다. 시간이 지난 뒤 이 화면을 다시 열면 그 시점 대비 수익률이 채워집니다.</p>' : ""}
        <details><summary>코인별 수익률 보기 (${detail.length}종목)</summary>
          <div class="perf-table-wrap"><table class="perf-table">
            <thead><tr><th scope="col">코인</th><th scope="col">신호</th><th scope="col" class="num">기록 가격</th><th scope="col" class="num">지금 가격</th><th scope="col" class="num">수익률</th></tr></thead>
            <tbody>${detail.map((r) => `<tr>
              <th scope="row">${esc(symOfKey(r.key))}</th>
              <td><span class="sig sig-${r.sig}">${SIG_LBL[r.sig]}</span></td>
              <td class="num">${fmtPrice(r.p)}</td>
              <td class="num">${fmtPrice(r.now)}</td>
              <td class="num ${retCls(r.ret)}"><b>${fmtRet(r.ret)}</b></td>
            </tr>`).join("")}</tbody>
          </table></div>
        </details>
      </div>`;
    }).join("");
  }

  function refreshPerfLive() {
    if (state.view !== "perf" || !perfState.loaded) return;
    renderSnapshot();
    renderShots();
    if (perfState.histKey) renderCoinHistory(perfState.histKey);
  }

  /* ---------- 📋 신규 · 이탈 ----------
     scripts/update_data.py 가 매 갱신마다 docs/data/changes.json 을 만든다.
       added   — 최근 30일 안에 알파 활성 목록에 새로 들어온 코인(편입일·시세·점수·신호)
       removed — 알파 목록에서 빠진 코인(오프라인·매도 불가·완전 제거) + 이탈일·공지
     신규 코인은 지금 활성 목록(state.tokens)에 있으므로 누르면 기존 상세 모달이 열린다.
     이탈 코인은 목록에서 빠져 state.tokens 에 없으므로 상태·마지막 시세·공지를 카드에 바로 보여 준다. */
  const CHANGES_URL = "data/changes.json";
  const CHANGES_V = "20261221a";
  const chgState = { loaded: false, loading: null, data: null, filter: "all", q: "" };
  const CHG_SIG = {
    buy: { t: "🟢 매수검토", c: "buy" },
    watch: { t: "🟡 관망", c: "watch" },
    chase: { t: "🔥 추격금지", c: "chase" },
    careful: { t: "⛔ 주의", c: "careful" },
  };

  function chgShortDate(iso) {
    if (!iso) return "–";
    const d = fmtDate(iso);
    const nowY = new Date(Date.now() + 9 * 3600 * 1000).toISOString().slice(0, 4);
    return d.slice(0, 4) === nowY ? d.slice(5) : d;
  }

  function chgMatch(it, q) {
    if (!q) return true;
    const needle = q.toLowerCase().replace(/\s+/g, "");
    const hay = [it.symbol, it.name, it.contract, it.alphaId, it.key].join(" ").toLowerCase();
    return hay.includes(needle);
  }

  function chgNoticeHtml(it) {
    const a = (it.notices || [])[0];
    if (!a) return "";
    return `<a class="chg-notice" href="${esc(a.url || "#")}" target="_blank" rel="noopener" title="${esc(a.title || "")}">📢 ${esc(a.date || "")} · ${esc(a.title || "")} ↗</a>`;
  }

  function chgAddedHtml(a) {
    // 실시간 새로고침 뒤에는 state.tokens 의 최신 값으로 보여 준다(없으면 changes.json 값)
    const live = findToken(a.symbol, a.contract);
    const t = live || a;
    const chg = num(t.change24h);
    const chgCls = chg > 0 ? "up" : chg < 0 ? "down" : "";
    const sigKey = live ? getTradePlan(live).key : a.signal;
    const sig = CHG_SIG[sigKey] || CHG_SIG.watch;
    const sc = live && live.score ? num(live.score.total) : num(a.score);
    const notice = chgNoticeHtml(a);
    return `<div class="chg-item added" role="button" tabindex="0" data-type="added" data-active="1" data-sym="${esc(a.symbol)}" data-contract="${esc(a.contract || "")}">
      <div class="chg-coin">${iconHtml(t)}<div class="chg-txt">
        <div class="chg-sym">${esc(a.symbol)} <span class="chain ${chainClass(t.chain || a.chain)}">${esc(t.chain || a.chain || "기타")}</span></div>
        <div class="chg-name">${esc(a.name || t.name || "")}</div>
      </div></div>
      <div class="chg-state"><span class="chg-badge added">🆕 신규</span><span class="chg-date">${chgShortDate(a.addedAt)} 편입</span></div>
      <div class="chg-price"><b>${fmtPrice(num(t.price))}</b><span class="chg-chg ${chgCls}">${chg ? (chg > 0 ? "▲" : "▼") + Math.abs(chg).toFixed(1) + "%" : "–"}</span></div>
      <div class="chg-liq"><span class="chg-k">유동성</span><b>${fmtUsd(num(t.liquidity))}</b></div>
      <div class="chg-meta"><span class="chg-sig ${sig.c}">${sig.t}</span><span class="chg-score">${sc ? sc.toFixed(0) + "점" : "–"}</span></div>
      ${notice ? `<div class="chg-extra">${notice}</div>` : ""}
    </div>`;
  }

  function chgRemovedHtml(r) {
    const chg = num(r.change24h);
    const chgCls = chg > 0 ? "up" : chg < 0 ? "down" : "";
    const stCls = { delisted: "delisted", offsell: "offsell", offline: "offline" }[r.status] || "offline";
    const whenMain = r.removedAt ? `${chgShortDate(r.removedAt)} 이탈` : "이탈일 미상";
    const whenSub = r.removedAt && r.lastSeenAt ? `<span class="chg-date-sub"> · 마지막 확인 ${chgShortDate(r.lastSeenAt)}</span>` : "";
    const notice = chgNoticeHtml(r);
    const addr = r.contract ? ` · <span class="chg-addr" title="${esc(r.contract)}">${esc(r.contract.slice(0, 6) + "…" + r.contract.slice(-4))}</span>` : "";
    return `<div class="chg-item removed" data-type="removed" data-sym="${esc(r.symbol)}" data-contract="${esc(r.contract || "")}">
      <div class="chg-coin">${iconHtml(r)}<div class="chg-txt">
        <div class="chg-sym">${esc(r.symbol)} ${r.chain ? `<span class="chain ${chainClass(r.chain)}">${esc(r.chain)}</span>` : ""}</div>
        <div class="chg-name">${esc(r.name || "")}${addr}</div>
      </div></div>
      <div class="chg-state"><span class="chg-badge ${stCls}">${esc(r.statusLabel || "알파 목록 제외")}</span><span class="chg-date" title="${esc(r.lastSeenAt ? "마지막 확인 " + r.lastSeenAt : "")}">${esc(whenMain)}${whenSub}</span></div>
      <div class="chg-price"><b>${fmtPrice(r.price)}</b><span class="chg-chg ${chgCls}">${chg ? (chg > 0 ? "▲" : "▼") + Math.abs(chg).toFixed(1) + "%" : "–"}</span></div>
      <div class="chg-liq"><span class="chg-k">유동성</span><b>${fmtUsd(r.liquidity)}</b></div>
      <div class="chg-meta">${r.alphaId ? `<span class="chg-alpha">${esc(r.alphaId)}</span>` : ""}</div>
      ${notice ? `<div class="chg-extra">${notice}</div>` : ""}
    </div>`;
  }

  function chgOldBlock(oldItems, openDefault) {
    if (!oldItems.length) return "";
    const since = (chgState.data && chgState.data.meta && chgState.data.meta.tracking_since) || "";
    return `<details class="chg-old"${openDefault ? " open" : ""}>
      <summary>📦 기록 시작 전 오프라인 · ${oldItems.length}종목 <span class="chg-old-sub">(이탈 날짜 확인 불가 · 현재 상태만)</span></summary>
      <p class="chg-old-note">첫 기록(${esc(chgShortDate(since))}) 전에 이미 알파 목록에서 빠져 있어 이탈 날짜는 확인되지 않습니다. 바이낸스 API의 현재 상태(offline · offsell · fullyDelisted)와 마지막 시세만 보여 줍니다. 검색으로도 찾을 수 있습니다.</p>
      <div class="chg-items">${oldItems.map(chgRemovedHtml).join("")}</div>
    </details>`;
  }

  function renderChgMeta() {
    const el = $("#chg-meta");
    const m = (chgState.data && chgState.data.meta) || {};
    if (!el) return;
    el.innerHTML = `기준 <b>${esc(m.as_of_kst || "–")}</b> · 신규 편입 = 최근 ${m.added_window_days || 30}일 · ` +
      `이탈 ${m.removed_count || 0}종목(날짜 확인 ${m.removed_dated || 0} · 기록 전 ${m.removed_undated || 0}) · ` +
      `기록 시작 ${esc(chgShortDate(m.tracking_since))} · <span class="perf-dim">바이낸스 알파 API 원본 + 스냅샷 히스토리 비교</span>`;
  }

  function syncChgControls() {
    document.querySelectorAll(".chg-seg").forEach((b) => {
      const on = b.dataset.chg === chgState.filter;
      b.classList.toggle("active", on);
      b.setAttribute("aria-pressed", String(on));
    });
  }

  function ensureChanges() {
    if (chgState.loaded) { renderChanges(); return Promise.resolve(); }
    if (chgState.loading) return chgState.loading;
    chgState.loading = (async () => {
      try {
        const data = await fetchJSON(CHANGES_URL + "?v=" + CHANGES_V);
        chgState.data = data;
        chgState.loaded = true;
        renderChgMeta();
        syncChgControls();
        renderChanges();
      } catch (err) {
        const el = $("#chg-meta");
        if (el) el.textContent = "신규·이탈 데이터를 불러오지 못했습니다 (" + err.message + "). 잠시 후 다시 열어 주세요.";
        const list = $("#chg-list");
        if (list) list.innerHTML = `<div class="empty">데이터를 불러오지 못했습니다 (${esc(err.message)}).</div>`;
      } finally {
        chgState.loading = null;
      }
    })();
    return chgState.loading;
  }

  function renderChanges() {
    const el = $("#chg-list");
    if (!el || !chgState.loaded || !chgState.data) return;
    const d = chgState.data;
    const meta = d.meta || {};
    const q = chgState.q;
    const f = chgState.filter;
    const added = (d.added || []).filter((x) => chgMatch(x, q));
    const removedAll = (d.removed || []).filter((x) => chgMatch(x, q));
    const removedDated = removedAll.filter((x) => x.removedAt);
    const removedOld = removedAll.filter((x) => !x.removedAt);
    const nAll = $("#chg-n-all"); if (nAll) nAll.textContent = String((meta.added_count || 0) + (meta.removed_count || 0));
    const nAdded = $("#chg-n-added"); if (nAdded) nAdded.textContent = String(meta.added_count || 0);
    const nRemoved = $("#chg-n-removed"); if (nRemoved) nRemoved.textContent = String(meta.removed_count || 0);
    const win = meta.added_window_days || 30;
    const head = (title, n) => `<div class="list-head chg-head"><h2>${title}</h2><span class="list-count">${n}종목</span></div>`;
    const addedHead = `🆕 신규 편입 <span class="chg-cond">최근 ${win}일</span>`;
    const addedEmpty = `<div class="empty">최근 ${win}일 안에 새로 편입된 코인이 없습니다.</div>`;
    const datedEmpty = `<div class="empty">기록 기간 안에 알파 목록에서 빠진 코인이 없습니다.</div>`;
    let html = "";
    if (q) {
      const parts = [];
      if (f === "all" || f === "added") parts.push(...added.map(chgAddedHtml));
      if (f === "all" || f === "removed") {
        parts.push(...removedDated.map(chgRemovedHtml));
        parts.push(...removedOld.map(chgRemovedHtml));
      }
      html = head(`🔎 검색 결과 <span class="chg-q-txt">“${esc(q)}”</span>`, parts.length) +
        (parts.length ? `<div class="chg-items">${parts.join("")}</div>`
                      : `<div class="empty">“${esc(q)}”에 해당하는 코인을 찾지 못했습니다.<br>심볼·이름·컨트랙트 주소 일부로 다시 검색해 보세요.</div>`);
    } else if (f === "added") {
      html = head(addedHead, added.length) +
        (added.length ? `<div class="chg-items">${added.map(chgAddedHtml).join("")}</div>` : addedEmpty);
    } else if (f === "removed") {
      html = head("🚫 최근 이탈 · 제외", removedDated.length) +
        (removedDated.length ? `<div class="chg-items">${removedDated.map(chgRemovedHtml).join("")}</div>` : datedEmpty) +
        chgOldBlock(removedOld, true);
    } else {
      html = head(addedHead, added.length) +
        (added.length ? `<div class="chg-items">${added.map(chgAddedHtml).join("")}</div>` : addedEmpty) +
        head("🚫 최근 이탈 · 제외", removedDated.length) +
        (removedDated.length ? `<div class="chg-items">${removedDated.map(chgRemovedHtml).join("")}</div>` : datedEmpty) +
        chgOldBlock(removedOld, false);
    }
    el.innerHTML = html;
  }

  /* ---------- 시작 ---------- */
  // 콘솔에서 현재 상태를 확인하거나 점수 계산을 검증할 때 쓰는 읽기용 핸들
  window.AlphaScreener = {
    get tokens() { return state.tokens; },
    get meta() { return state.meta; },
    get snapshotMeta() { return state.snapshotMeta; },
    get liveAt() { return state.liveAt; },
    score: computeToken,
    refresh: refreshLive,
    // 공지 매칭을 검증할 때 쓰는 읽기용 함수(같은 규칙을 스크립트와 공유하는지 확인)
    matchAnnouncements: matchAnnouncements,
    mergeNotices: mergeNotices,
    // 매수·매도 시점 기준(검증용): getTradePlan(token)
    getTradePlan: getTradePlan,
    // 분류 필터 검증용: isStockCoin(token), state는 getter로만
    isStockCoin: isStockCoin,
    get kind() { return state.kind; },
    // 화면 확인용(읽기·이동만): open('SYMBOL', contract) 로 상세 창, view('perf') 로 성과 검증 탭
    open: openModal,
    view: setView,
  };

  /* 코인 페이지(/coin/SYM/)의 [스크리너에서 열기] 링크는 ?coin=SYM(&c=컨트랙트)로 들어온다.
     같은 심볼이 둘 이상이면 c 로 구분한다. 주소를 읽은 뒤에는 지우지 않고 그대로 둔다(공유·뒤로가기 대비). */
  function openFromQuery() {
    let qs;
    try { qs = new URLSearchParams(location.search); } catch (e) { return; }
    const wantSym = String(qs.get("coin") || "").trim().toUpperCase();
    if (!wantSym) return;
    const wantC = String(qs.get("c") || "").trim().toLowerCase();
    let hit = null;
    if (wantC) hit = state.tokens.find((t) => String(t.contract || "").toLowerCase() === wantC) || null;
    if (!hit) hit = state.tokens.find((t) => String(t.symbol || "").toUpperCase() === wantSym) || null;
    if (hit) openModal(hit.symbol, hit.contract);
  }

  async function init() {
    try {
      const res = await fetch("data/alpha.json", { cache: "no-store" });
      if (!res.ok) throw new Error("HTTP " + res.status);
      const data = await res.json();
      state.meta = data.meta;
      state.snapshotMeta = data.meta;
      state.snapshotTokens = data.tokens || [];
      state.tokens = data.tokens || [];
      state.coinPages = new Set(((data.meta && data.meta.coinPages) || []).map((s) => String(s).toUpperCase()));
      setStatus("snap", "기준 " + (data.meta.as_of_kst || "").replace(" KST", ""));
      updateAsOf();
      updateStats(data.meta);
      bind();
      syncControls();
      renderCounts();
      render();
      // 코인 페이지(/coin/SYM/)의 '스크리너에서 열기'로 들어오면 그 코인 상세 창을 바로 연다
      openFromQuery();
      // 스냅샷을 먼저 그려 빈 화면을 없앤 뒤, 곧바로 브라우저에서 실시간 시세를 받아 패치한다
      const autoBox = $("#live-auto");
      let savedAuto = false;
      try { savedAuto = localStorage.getItem(AUTO_KEY) === "1"; } catch (e) { savedAuto = false; }
      if (autoBox) autoBox.checked = savedAuto;
      setAuto(savedAuto);
      refreshLive();
    } catch (err) {
      setStatus("warn", "기준 데이터를 불러오지 못했습니다");
      $("#list").innerHTML = `<div class="empty">데이터를 불러오지 못했습니다 (${esc(err.message)}).<br>잠시 후 새로고침해 주세요.</div>`;
      // 스냅샷이 없어도 실시간 시세로 화면을 채울 수 있으면 채운다
      bind();
      setAuto(false);
      refreshLive();
    }
  }

  init();
})();
