/* 바이낸스 알파코인 스크리너 — 데이터 렌더·필터·정렬·상세 모달 */
(function () {
  "use strict";

  const $ = (s) => document.querySelector(s);
  const state = {
    tokens: [],
    meta: null,
    preset: "core",
    chain: "all",
    q: "",
    sort: "score",
    maxFloat: 25,
    maxEqPrice: 0.2,
    maxPrice: Number.POSITIVE_INFINITY,
    minScore: 0,
  };

  const PRESETS = {
    core: { maxFloat: 25, maxEqPrice: 0.2, maxPrice: Number.POSITIVE_INFINITY, title: "핵심 기준 통과 코인" },
    loose: { maxFloat: 30, maxEqPrice: 0.25, maxPrice: Number.POSITIVE_INFINITY, title: "여유 기준(그 언저리) 통과 코인" },
    all: { maxFloat: 100, maxEqPrice: Number.POSITIVE_INFINITY, maxPrice: Number.POSITIVE_INFINITY, title: "전체 활성 코인" },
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

  function fmtPct(r) {
    if (r === null || r === undefined) return "–";
    const v = r * 100;
    return (v < 10 ? v.toFixed(1) : v.toFixed(0)) + "%";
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

  function badgesHtml(list, limit) {
    if (!list || !list.length) return "";
    const shown = limit ? list.slice(0, limit) : list;
    const rest = list.length - shown.length;
    const html = shown.map((b) => `<span class="bdg ${b.k}" title="${b.w}점 가점">${BADGE_LBL[b.k] || esc(b.t)}${b.w ? " +" + b.w : ""}</span>`).join("");
    return html + (rest > 0 ? `<span class="bdg more" title="${esc(list.slice(limit).map((b) => b.t).join(", "))}">+${rest}</span>` : "");
  }

  /* ---------- 1B 환산 가격 ---------- */
  // 1B(10억 개) 기준 환산 가격 = price × totalSupply ÷ 1e9 = FDV ÷ 1e9
  function eq1b(t) {
    if (t.eqPrice1B !== null && t.eqPrice1B !== undefined) return t.eqPrice1B;
    if (!t.totalSupply || t.totalSupply <= 0) return null;
    return t.price * (t.totalSupply / 1e9);
  }

  /* ---------- 필터 ---------- */
  function passes(t) {
    if (state.chain !== "all" && t.chainGroup !== state.chain) return false;
    if (state.q) {
      const q = state.q.toLowerCase();
      if (!(t.symbol.toLowerCase().includes(q) || (t.name || "").toLowerCase().includes(q) || (t.contract || "").toLowerCase().includes(q))) return false;
    }
    if (t.ratio === null) return false;
    if (t.ratio * 100 > state.maxFloat) return false;
    const eq = eq1b(t);
    if (eq === null || eq > state.maxEqPrice) return false;
    if (t.price > state.maxPrice) return false;
    if (t.score.total < state.minScore) return false;
    return true;
  }

  function sorted(arr) {
    const a = arr.slice();
    const cmp = {
      score: (x, y) => y.score.total - x.score.total,
      new: (x, y) => (y.days ?? 1e9) * -1 - (x.days ?? 1e9) * -1 || 0,
      float: (x, y) => (x.ratio ?? 9) - (y.ratio ?? 9),
      price: (x, y) => (x.price || 9e9) - (y.price || 9e9),
      eq: (x, y) => (eq1b(x) ?? 9e9) - (eq1b(y) ?? 9e9),
      vol: (x, y) => y.volume24h - x.volume24h,
      mcap: (x, y) => y.marketCap - x.marketCap,
    }[state.sort];
    a.sort(state.sort === "new" ? (x, y) => (x.days ?? 1e9) - (y.days ?? 1e9) : cmp);
    return a;
  }

  /* ---------- 렌더 ---------- */
  function rowHtml(t, i) {
    const chg = t.change24h || 0;
    const chgCls = chg > 0 ? "up" : chg < 0 ? "down" : "";
    const fr = t.ratio === null ? 0 : Math.min(100, t.ratio * 100);
    const fb = fr <= 10 ? "" : fr <= 25 ? "mid" : "high";
    return `<div class="row" role="button" tabindex="0" data-sym="${esc(t.symbol)}">
      <div class="rk">${i + 1}</div>
      <div class="coin">
        ${iconHtml(t)}
        <div class="coin-txt">
          <div class="coin-sym">${esc(t.symbol)} <span class="chg ${chgCls}">${chg ? (chg > 0 ? "▲" : "▼") + Math.abs(chg).toFixed(1) + "%" : ""}</span></div>
          <div class="coin-name">${esc(t.name)}</div>
        </div>
      </div>
      <div><span class="chain ${chainClass(t.chain)}">${esc(t.chain)}</span></div>
      <div class="score">
        <span class="score-v">${t.score.total.toFixed(0)}</span>
        <span class="score-bar"><i style="width:${Math.min(100, (t.score.total / 115) * 100).toFixed(0)}%"></i></span>
      </div>
      <div class="cell-n">${fmtPct(t.ratio)}</div>
      <div class="cell-n">${fmtPrice(t.price)}</div>
      <div class="cell-n col-eq"><b>${fmtPrice(eq1b(t))}</b></div>
      <div class="cell-n col-mcap">${fmtUsd(t.marketCap)}</div>
      <div class="cell-n">${fmtUsd(t.volume24h)}</div>
      <div class="col-since cell-n"><small>${fmtDays(t.days)}</small></div>
      <div class="badges">${badgesHtml(t.badges, 2)}</div>
    </div>`;
  }

  function cardHtml(t, i) {
    const chg = t.change24h || 0;
    const chgCls = chg > 0 ? "up" : chg < 0 ? "down" : "";
    return `<button type="button" class="card" data-sym="${esc(t.symbol)}">
      <div class="c-top">
        ${iconHtml(t)}
        <div class="c-txt">
          <div class="c-sym">${esc(t.symbol)} <span class="chain ${chainClass(t.chain)}">${esc(t.chain)}</span></div>
          <div class="c-name">${esc(t.name)} · <span class="chg ${chgCls}">${chg ? (chg > 0 ? "▲" : "▼") + Math.abs(chg).toFixed(1) + "%" : "–"}</span></div>
        </div>
        <div class="c-score"><b>${t.score.total.toFixed(0)}</b><span>추천점수</span></div>
      </div>
      <div class="c-mid">
        <div><div class="c-k">유통비율</div><div class="c-v">${fmtPct(t.ratio)}</div></div>
        <div><div class="c-k">1B 환산가</div><div class="c-v">${fmtPrice(eq1b(t))}</div></div>
        <div><div class="c-k">실제 가격</div><div class="c-v">${fmtPrice(t.price)}</div></div>
        <div><div class="c-k">시총</div><div class="c-v">${fmtUsd(t.marketCap)}</div></div>
        <div><div class="c-k">24h 거래량</div><div class="c-v">${fmtUsd(t.volume24h)}</div></div>
        <div><div class="c-k">상장</div><div class="c-v">${fmtDays(t.days)}</div></div>
      </div>
      <div class="c-bot">
        <div class="badges">${badgesHtml(t.badges)}</div>
      </div>
    </button>`;
  }

  function render() {
    const rows = sorted(state.tokens.filter(passes));
    const base = PRESETS[state.preset] ? PRESETS[state.preset].title : "직접 설정한 조건";
    $("#list-title").textContent = (state.chain !== "all" ? `[${state.chain}] ` : "") + base;
    $("#list-count").textContent = `${rows.length}종목`;
    if (!rows.length) {
      $("#list").innerHTML = `<div class="empty">조건에 맞는 코인이 없습니다. 조건을 조금 풀어 보세요.</div>`;
      return;
    }
    $("#list").innerHTML =
      `<div class="thead">
        <div>#</div><div>코인</div><div>체인</div><div>추천점수</div><div class="cell-n">유통비율</div>
        <div class="cell-n">실제 가격</div><div class="cell-n col-eq">1B 환산가</div><div class="cell-n col-mcap">시총</div><div class="cell-n">24h 거래량</div>
        <div class="col-since cell-n">상장</div><div style="text-align:right">호재</div>
      </div>
      <div class="cards">${rows.map(cardHtml).join("")}</div>
      ${rows.map(rowHtml).join("")}`;
  }

  function renderCounts() {
    const all = state.tokens;
    const inChain = (t) => state.chain === "all" || t.chainGroup === state.chain;
    const core = all.filter((t) => inChain(t) && t.ratio !== null && t.ratio <= 0.25 && eq1b(t) !== null && eq1b(t) <= 0.2).length;
    const loose = all.filter((t) => inChain(t) && t.ratio !== null && t.ratio <= 0.3 && eq1b(t) !== null && eq1b(t) <= 0.25).length;
    $("#cnt-core").textContent = core;
    $("#cnt-loose").textContent = loose;
    $("#cnt-all").textContent = all.filter(inChain).length;
    $("#chain-all").textContent = all.length;
    $("#chain-bsc").textContent = all.filter((t) => t.chainGroup === "BSC").length;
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

  function openModal(sym) {
    const t = state.tokens.find((x) => x.symbol === sym);
    if (!t) return;
    lastFocus = document.activeElement;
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
    $("#m-body").innerHTML = `
      <div class="m-head">
        ${iconHtml(t)}
        <div>
          <div class="m-title" id="m-title">${esc(t.symbol)} <span class="chain ${chainClass(t.chain)}">${esc(t.chain)}</span></div>
          <div class="m-name">${esc(t.name)} <span>· 상장 ${fmtDate(t.listedAt)} (${fmtDays(t.days)} 경과)</span></div>
        </div>
        <div class="m-score"><b>${s.total.toFixed(0)}</b><span>추천점수 / 100+가점</span></div>
      </div>
      <div class="m-body">
        <div class="m-sec">
          <h3>점수 breakdown</h3>
          <div class="brk">
            ${brkRow("신규성", s.new, 35)}
            ${brkRow("저유통", s.float, 35)}
            ${brkRow("저가격·가성비", s.price, 30)}
            <div class="brk-row" style="grid-template-columns:88px 1fr;color:var(--muted);font-size:11.5px;margin-top:-2px">
              <span></span><span>└ 1B 환산가 ${s.priceLow.toFixed(0)}/18 · 시총÷FDV ${s.burden.toFixed(0)}/12</span>
            </div>
          </div>
          <div class="brk" style="margin-top:12px">
            <div class="brk-row" style="grid-template-columns:1fr auto"><span class="brk-lbl" style="font-size:12px;color:var(--muted)">호재 가점</span><span class="brk-v">+${s.bonus}</span></div>
            ${bonusRows.join("")}
          </div>
          <div class="brk-total"><span>기본 ${s.base.toFixed(0)} + 가점 ${s.bonus}</span><b>${s.total.toFixed(0)}점</b></div>
        </div>

        <div class="m-sec">
          <h3>지표</h3>
          <div class="metrics">
            <div class="metric hi"><div class="metric-k">1B 환산가</div><div class="metric-v">${fmtPrice(eq1b(t))}</div></div>
            <div class="metric"><div class="metric-k">실제 개당 가격</div><div class="metric-v">${fmtPrice(t.price)}</div></div>
            <div class="metric"><div class="metric-k">24h 변동</div><div class="metric-v ${t.change24h > 0 ? "chg up" : t.change24h < 0 ? "chg down" : ""}">${t.change24h > 0 ? "+" : ""}${(t.change24h || 0).toFixed(1)}%</div></div>
            <div class="metric"><div class="metric-k">유통비율</div><div class="metric-v">${fmtPct(t.ratio)}</div></div>
            <div class="metric"><div class="metric-k">시가총액</div><div class="metric-v">${fmtUsd(t.marketCap)}</div></div>
            <div class="metric"><div class="metric-k">FDV (완전희석)</div><div class="metric-v">${fmtUsd(t.fdv)}</div></div>
            <div class="metric"><div class="metric-k">24h 거래량</div><div class="metric-v">${fmtUsd(t.volume24h)}</div></div>
            <div class="metric"><div class="metric-k">유동성</div><div class="metric-v">${fmtUsd(t.liquidity)}</div></div>
            <div class="metric"><div class="metric-k">보유자수</div><div class="metric-v">${t.holders ? t.holders.toLocaleString("en-US") : "–"}</div></div>
            <div class="metric"><div class="metric-k">24h 거래건수</div><div class="metric-v">${t.count24h ? t.count24h.toLocaleString("en-US") : "–"}</div></div>
            <div class="metric hi"><div class="metric-k">총발행량</div><div class="metric-v">${fmtNum(t.totalSupply)}${t.totalSupply ? ` <small>(${(t.totalSupply / 1e9).toFixed(2)}B)</small>` : ""}</div></div>
            <div class="metric"><div class="metric-k">유통량</div><div class="metric-v">${fmtNum(t.circulatingSupply)}</div></div>
            <div class="metric"><div class="metric-k">거래량÷시총</div><div class="metric-v">${(t.volMcap * 100).toFixed(1)}%</div></div>
          </div>
          <p class="m-note">1B 환산가 = 실제 개당 가격 × 총발행량 ÷ 10억 개(1B) = FDV ÷ 1B. 발행량이 다른 코인끼리 같은 잣대로 비교하는 값입니다(예: 0.06B 발행 · $0.66 → 1B 환산 $0.04).</p>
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
          </div>
          <p class="m-note">점수는 이 사이트의 개인 기준으로 계산한 값이며 투자 권유가 아닙니다. 상장 폐지·유동성 급감·컨트랙트 위험이 있는 코인이 있으니 직접 확인하세요.</p>
        </div>
      </div>`;
    const modal = $("#modal");
    modal.hidden = false;
    document.body.style.overflow = "hidden";
    $("#m-close").focus();
  }

  function closeModal() {
    $("#modal").hidden = true;
    document.body.style.overflow = "";
    if (lastFocus && lastFocus.focus) lastFocus.focus();
  }

  /* ---------- 이벤트 ---------- */
  function syncControls() {
    document.querySelectorAll(".preset").forEach((b) => b.classList.toggle("active", b.dataset.preset === state.preset));
    document.querySelectorAll(".chip").forEach((b) => b.classList.toggle("active", b.dataset.chain === state.chain));
    $("#max-float").value = state.maxFloat;
    $("#max-eq-price").value = Number.isFinite(state.maxEqPrice) ? state.maxEqPrice : "";
    $("#max-price").value = Number.isFinite(state.maxPrice) ? state.maxPrice : "";
    $("#min-score").value = state.minScore;
  }

  function setPreset(p) {
    state.preset = p;
    state.maxFloat = PRESETS[p].maxFloat;
    state.maxEqPrice = PRESETS[p].maxEqPrice;
    state.maxPrice = PRESETS[p].maxPrice;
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
    document.querySelectorAll(".preset").forEach((b) =>
      b.addEventListener("click", () => setPreset(b.dataset.preset))
    );
    document.querySelectorAll(".chip").forEach((b) =>
      b.addEventListener("click", () => {
        state.chain = b.dataset.chain;
        syncControls();
        renderCounts();
        render();
      })
    );
    $("#q").addEventListener("input", debounce((e) => { state.q = e.target.value.trim(); render(); }, 160));
    $("#sort").addEventListener("change", (e) => { state.sort = e.target.value; render(); });
    $("#toggle-cond").addEventListener("click", () => {
      const box = $("#cond-box");
      box.hidden = !box.hidden;
      $("#toggle-cond").setAttribute("aria-expanded", String(!box.hidden));
    });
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
      state.minScore = 0; $("#min-score").value = 0;
      setPreset("core");
      renderCounts();
    });

    $("#list").addEventListener("click", (e) => {
      const el = e.target.closest("[data-sym]");
      if (el) openModal(el.dataset.sym);
    });
    $("#list").addEventListener("keydown", (e) => {
      if (e.key !== "Enter" && e.key !== " ") return;
      const el = e.target.closest(".row[data-sym]");
      if (el) { e.preventDefault(); openModal(el.dataset.sym); }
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
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && !$("#modal").hidden) closeModal();
    });
  }

  /* ---------- 시작 ---------- */
  async function init() {
    try {
      const res = await fetch("data/alpha.json", { cache: "no-store" });
      if (!res.ok) throw new Error("HTTP " + res.status);
      const data = await res.json();
      state.meta = data.meta;
      state.tokens = data.tokens;
      $("#status").textContent = "기준 " + (data.meta.as_of_kst || "").replace(" KST", "");
      $("#as-of").textContent = "기준 시각 " + (data.meta.as_of_kst || "–");
      $("#st-count").textContent = data.meta.count + "종목";
      $("#st-core").textContent = data.meta.core + "종목";
      $("#st-bsc").textContent = Math.round((data.meta.bsc / data.meta.count) * 100) + "%";
      $("#st-ratio").textContent = data.meta.avg_ratio != null ? (data.meta.avg_ratio * 100).toFixed(1) + "%" : "–";
      bind();
      syncControls();
      renderCounts();
      render();
    } catch (err) {
      $("#status").textContent = "데이터를 불러오지 못했습니다";
      $("#list").innerHTML = `<div class="empty">데이터를 불러오지 못했습니다 (${esc(err.message)}).<br>잠시 후 새로고침해 주세요.</div>`;
    }
  }

  init();
})();
