"use strict";
(() => {
  const S = {
    data: null,
    tab: "combos",
    band: "6000",
    sect: 0,
    sort: "avg_place",
    query: "",
    emptyOnly: false,
    expandedKey: null,
  };

  const $ = (sel) => document.querySelector(sel);
  const esc = (x) => String(x ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  let toastTimer = null;
  function showToast(msg) {
    const el = $("#toast");
    el.textContent = msg;
    el.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { el.hidden = true; }, 2400);
  }

  async function copyCode(code, label) {
    try {
      await navigator.clipboard.writeText(code);
      showToast(`已复制复盘代码 ${code}（${label}），可直接贴入游戏【战绩 → 战绩代码】`);
    } catch {
      const ta = document.createElement("textarea");
      ta.value = code;
      document.body.appendChild(ta);
      ta.select();
      document.execCommand("copy");
      ta.remove();
      showToast(`已复制复盘代码 ${code}（${label}）`);
    }
  }

  function formatUtcToCn(iso) {
    if (!iso) return "—";
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return iso;
    return d.toLocaleString("zh-CN", { hour12: false });
  }

  function renderMeta() {
    const d = S.data;
    const scan = d.scan || {};
    $("#meta-pills").innerHTML = `
      <span class="pill good">✓ 已修复 8 格空槽普通攻击</span>
      <span class="pill">版本 <strong>${esc(scan.latest_game_version || "S10")}</strong></span>
      <span class="pill">全赛季 <strong>${Number(d.self_records || 0).toLocaleString()}</strong> 条样本</span>
      <span class="pill">近 <strong>${Number(scan.games_scanned || 0).toLocaleString()}</strong> 局还原真实 8 格阵</span>
      <span class="pill">更新 <strong>${esc(formatUtcToCn(d.generated_utc))}</strong></span>
    `;
  }

  function renderSummary() {
    const d = S.data;
    const chars = d.rankings?.chars?.[S.band] || [];
    const combos = d.rankings?.combos?.[S.band] || [];
    const topChar = chars[0];
    const topCombo = combos[0];
    const topWin1 = [...combos].sort((a, b) => b.win1_rate - a.win1_rate)[0];
    let emptyBoards = 0;
    let totalBoards = 0;
    for (const rows of Object.values(d.fixed_boards || {})) {
      for (const r of rows) {
        totalBoards++;
        if (r.has_empty) emptyBoards++;
      }
    }
    $("#summary-strip").innerHTML = `
      <div class="stat-card">
        <div class="k">${S.band}+ 最强单角色</div>
        <div class="v">${topChar ? `${esc(topChar.char_name)} <span class="sect-tag">${esc(topChar.sect_name)}</span>` : "—"}</div>
        <div class="sub">${topChar ? `均名 ${topChar.avg_place} · 吃鸡 ${topChar.win1_rate}% · 前四 ${topChar.top4_rate}%` : ""}</div>
      </div>
      <div class="stat-card">
        <div class="k">${S.band}+ 最强角色 + 副职</div>
        <div class="v">${topCombo ? `${esc(topCombo.char_name)} · ${esc(topCombo.career_name)}` : "—"}</div>
        <div class="sub">${topCombo ? `均名 ${topCombo.avg_place} · 吃鸡 ${topCombo.win1_rate}% · 前四 ${topCombo.top4_rate}%` : ""}</div>
      </div>
      <div class="stat-card">
        <div class="k">${S.band}+ 最高吃鸡率组合</div>
        <div class="v">${topWin1 ? `${esc(topWin1.char_name)} · ${esc(topWin1.career_name)}` : "—"}</div>
        <div class="sub">${topWin1 ? `吃鸡率 ${topWin1.win1_rate}% · 均名 ${topWin1.avg_place} · ${topWin1.graw.toLocaleString()} 场` : ""}</div>
      </div>
      <div class="stat-card">
        <div class="k">真实 8 格成型阵库</div>
        <div class="v">${totalBoards} 套成型阵（含 ${emptyBoards} 套空槽普攻阵）</div>
        <div class="sub">每套附带可直贴游戏的真实 gma 复盘码</div>
      </div>
    `;
  }

  function renderBoardCard(b, titlePrefix = "") {
    const slotsHtml = (b.slots || []).map((sl) => `
      <div class="slot-box${sl.empty ? " empty-slot" : ""}">
        <span class="slot-idx">第 ${sl.slot} 格</span>
        <span class="slot-name">${esc(sl.name)}</span>
        <span class="slot-lv">${sl.empty ? "空槽普攻" : `Lv.${sl.avg_lv || 1}`}</span>
      </div>
    `).join("");

    const replaysHtml = (b.replays || []).map((rep) => `
      <button type="button" class="copy-btn" data-copy-code="${esc(rep.code)}" data-copy-label="第${rep.rank}名 · ${rep.score}分">
        📋 ${esc(rep.code)}<small>第${rep.rank}名 · ${rep.score}分 · R${rep.round}/${rep.total_rounds}</small>
      </button>
    `).join("");

    return `
      <div class="board-card${b.has_empty ? " has-empty" : ""}">
        <div class="board-head">
          <div class="board-head-left">
            ${titlePrefix ? `<strong>${titlePrefix}</strong>` : ""}
            <span class="wr-pill">${b.wr}% 回合胜率 · ${esc(b.tier)}</span>
            <span class="pill">出现 <strong>${b.games}×</strong>（6k:${b.games_6k} / 4k:${b.games_4k}）</span>
            ${b.has_empty ? `<span class="empty-badge">含 ${b.empty_count} 格普通攻击空槽</span>` : ""}
          </div>
          <div class="replay-bar">${replaysHtml || '<span class="pill">暂无复盘码</span>'}</div>
        </div>
        <div class="slots-row">${slotsHtml}</div>
      </div>
    `;
  }

  function sortRows(rows) {
    const out = [...rows];
    const k = S.sort;
    out.sort((a, b) => {
      if (k === "avg_place") return a.avg_place - b.avg_place || b.win1_rate - a.win1_rate;
      return (b[k] || 0) - (a[k] || 0) || a.avg_place - b.avg_place;
    });
    return out;
  }

  function rankClass(idx) {
    return idx === 0 ? "top1" : idx === 1 ? "top2" : idx === 2 ? "top3" : "";
  }

  function placeClass(p) {
    return p <= 3.9 ? "num-good" : p <= 4.35 ? "num-mid" : "num-weak";
  }

  function renderCombos() {
    const q = S.query.trim().toLowerCase();
    let rows = (S.data.rankings?.combos?.[S.band] || []).filter((r) => {
      if (S.sect && r.sect_id !== S.sect) return false;
      if (q) {
        const hay = `${r.char_name} ${r.career_name} ${r.sect_name} ${(r.variants || []).map((v) => v.variant).join(" ")}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
    rows = sortRows(rows);
    if (!rows.length) {
      $("#content").innerHTML = `<div class="empty-msg">当前筛选条件下没有匹配的组合。</div>`;
      return;
    }

    const body = rows.map((r, i) => {
      const boards = S.data.fixed_boards?.[r.key] || [];
      const hasEmptyAny = boards.some((b) => b.has_empty);
      const isOpen = S.expandedKey === r.key;
      const varChips = (r.variants || []).slice(0, 3).map((v) =>
        `<span class="pill">${esc(v.variant)} · ${v.avg_place}名</span>`
      ).join("");
      let html = `
        <tr class="rank-row${isOpen ? " expanded" : ""}" data-expand-key="${esc(r.key)}">
          <td><span class="rank-badge ${rankClass(i)}">${i + 1}</span></td>
          <td><strong>${esc(r.char_name)} · ${esc(r.career_name)}</strong><span class="sect-tag">${esc(r.sect_name)}</span></td>
          <td class="${placeClass(r.avg_place)}">${r.avg_place}</td>
          <td class="num-gold">${r.win1_rate}%</td>
          <td class="num-good">${r.top4_rate}%</td>
          <td><strong>${r.power}</strong></td>
          <td>${r.graw.toLocaleString()}</td>
          <td><div class="mini-chips">${varChips}</div></td>
          <td>${boards.length ? `${boards.length} 套阵${hasEmptyAny ? " · 含空槽" : ""} ${isOpen ? "▴" : "▾"}` : "—"}</td>
        </tr>
      `;
      if (isOpen) {
        html += `
          <tr class="detail-row">
            <td colspan="9">
              <div class="board-list">
                ${boards.length ? boards.map((b) => renderBoardCard(b)).join("") : '<div class="empty-msg">近期分片中暂无该组合的化神期成型阵样本。</div>'}
              </div>
            </td>
          </tr>
        `;
      }
      return html;
    }).join("");

    $("#content").innerHTML = `
      <table class="rank-table">
        <thead>
          <tr>
            <th>#</th><th>角色 · 副职</th><th>平均名次</th><th>吃鸡率</th><th>前四率</th><th>强度分</th><th>场次</th><th>主流分支</th><th>真实8格阵</th>
          </tr>
        </thead>
        <tbody>${body}</tbody>
      </table>
    `;
  }

  function renderChars() {
    const q = S.query.trim().toLowerCase();
    let rows = (S.data.rankings?.chars?.[S.band] || []).filter((r) => {
      if (S.sect && r.sect_id !== S.sect) return false;
      if (q && !`${r.char_name} ${r.sect_name}`.toLowerCase().includes(q)) return false;
      return true;
    });
    rows = sortRows(rows);
    if (!rows.length) {
      $("#content").innerHTML = `<div class="empty-msg">当前筛选条件下没有匹配的角色。</div>`;
      return;
    }

    const body = rows.map((r, i) => {
      const bestHtml = (r.best_careers || []).map((c) =>
        `<button type="button" class="chip-btn" data-jump-combo="${esc(c.key)}">${esc(c.career_name)} (${c.avg_place}名 · ${c.win1_rate}%鸡)</button>`
      ).join("");
      return `
        <tr class="rank-row" data-jump-combo="${esc(r.best_careers?.[0]?.key || "")}">
          <td><span class="rank-badge ${rankClass(i)}">${i + 1}</span></td>
          <td><strong>${esc(r.char_name)}</strong><span class="sect-tag">${esc(r.sect_name)}</span></td>
          <td class="${placeClass(r.avg_place)}">${r.avg_place}</td>
          <td class="num-gold">${r.win1_rate}%</td>
          <td class="num-good">${r.top4_rate}%</td>
          <td><strong>${r.power}</strong></td>
          <td>${r.graw.toLocaleString()}</td>
          <td><div class="mini-chips">${bestHtml}</div></td>
        </tr>
      `;
    }).join("");

    $("#content").innerHTML = `
      <table class="rank-table">
        <thead>
          <tr>
            <th>#</th><th>角色</th><th>平均名次</th><th>吃鸡率</th><th>前四率</th><th>强度分</th><th>总场次</th><th>最强副职 Top 3（点击直达真实8格阵）</th>
          </tr>
        </thead>
        <tbody>${body}</tbody>
      </table>
    `;
  }

  function renderBoards() {
    const q = S.query.trim().toLowerCase();
    const comboMap = {};
    for (const band of ["6000", "4000", "3000"]) {
      for (const c of (S.data.rankings?.combos?.[band] || [])) {
        if (!comboMap[c.key]) comboMap[c.key] = c;
      }
    }
    const flat = [];
    for (const [key, list] of Object.entries(S.data.fixed_boards || {})) {
      const meta = comboMap[key];
      if (S.sect && meta && meta.sect_id !== S.sect) continue;
      for (const b of list) {
        if (S.emptyOnly && !b.has_empty) continue;
        const label = meta ? `${meta.char_name} · ${meta.career_name}` : key;
        if (q) {
          const hay = `${label} ${meta?.sect_name || ""} ${(b.slots || []).map((s) => s.name).join(" ")}`.toLowerCase();
          if (!hay.includes(q)) continue;
        }
        flat.push({ key, label, b });
      }
    }
    flat.sort((a, b) => (b.b.games_6k * 3 + b.b.games) - (a.b.games_6k * 3 + a.b.games) || b.b.wr - a.b.wr);
    if (!flat.length) {
      $("#content").innerHTML = `<div class="empty-msg">没有匹配的真实 8 格成型阵。</div>`;
      return;
    }
    $("#content").innerHTML = `<div class="board-list">${flat.slice(0, 60).map((item) => renderBoardCard(item.b, esc(item.label))).join("")}</div>`;
  }

  function render() {
    if (!S.data) return;
    $("#empty-only-wrap").hidden = S.tab !== "boards";
    renderMeta();
    renderSummary();
    if (S.tab === "combos") renderCombos();
    else if (S.tab === "chars") renderChars();
    else renderBoards();
  }

  document.addEventListener("click", (e) => {
    const copyEl = e.target.closest("[data-copy-code]");
    if (copyEl) {
      e.stopPropagation();
      copyCode(copyEl.dataset.copyCode, copyEl.dataset.copyLabel || "");
      return;
    }
    const jumpEl = e.target.closest("[data-jump-combo]");
    if (jumpEl && jumpEl.dataset.jumpCombo) {
      e.stopPropagation();
      S.tab = "combos";
      S.expandedKey = jumpEl.dataset.jumpCombo;
      document.querySelectorAll("#tab-seg .seg-btn").forEach((b) => b.classList.toggle("active", b.dataset.tab === "combos"));
      render();
      const row = document.querySelector(`[data-expand-key="${CSS.escape(S.expandedKey)}"]`);
      if (row) row.scrollIntoView({ behavior: "smooth", block: "center" });
      return;
    }
    const expEl = e.target.closest("[data-expand-key]");
    if (expEl) {
      const k = expEl.dataset.expandKey;
      S.expandedKey = S.expandedKey === k ? null : k;
      render();
      return;
    }
    const tabBtn = e.target.closest("#tab-seg .seg-btn");
    if (tabBtn) {
      S.tab = tabBtn.dataset.tab;
      document.querySelectorAll("#tab-seg .seg-btn").forEach((b) => b.classList.toggle("active", b === tabBtn));
      render();
      return;
    }
    const bandBtn = e.target.closest("#band-seg .seg-btn");
    if (bandBtn) {
      S.band = bandBtn.dataset.band;
      document.querySelectorAll("#band-seg .seg-btn").forEach((b) => b.classList.toggle("active", b === bandBtn));
      render();
    }
  });

  $("#sect-filter").addEventListener("change", (e) => { S.sect = Number(e.target.value) || 0; render(); });
  $("#sort-select").addEventListener("change", (e) => { S.sort = e.target.value; render(); });
  $("#empty-only").addEventListener("change", (e) => { S.emptyOnly = Boolean(e.target.checked); render(); });
  $("#search-input").addEventListener("input", (e) => { S.query = e.target.value; render(); });

  fetch("data/meta_s10_fixed.json?t=" + Date.now())
    .then((r) => {
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      return r.json();
    })
    .then((json) => { S.data = json; render(); })
    .catch((err) => {
      $("#content").innerHTML = `<div class="empty-msg">加载快照失败：${esc(err.message)}</div>`;
    });
})();
