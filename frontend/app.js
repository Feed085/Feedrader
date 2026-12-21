const PRESET_TAGS = [
  "#PlanaSadık",
  "#FOMO",
  "#ErkenÇıkış",
  "#HaberGünü",
  "#LondonSession",
  "#NYSession",
];

const MONTHS_TR = [
  "Ocak",
  "Şubat",
  "Mart",
  "Nisan",
  "Mayıs",
  "Haziran",
  "Temmuz",
  "Ağustos",
  "Eylül",
  "Ekim",
  "Kasım",
  "Aralık",
];

const state = {
  currentMonth: new Date().toISOString().slice(0, 7),
  activeTab: "calendar",
  dashboard: null,
  analytics: null,
  settings: null,
  reminders: [],
  openDayDate: null,
  dayDetail: null,
  deferredInstallPrompt: null,
};

const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => Array.from(document.querySelectorAll(sel));

function fmtMoney(val, showPlus = false) {
  const n = Number(val || 0);
  const absStr = Math.abs(n).toLocaleString("en-US", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
  if (n < 0) return `-$${absStr}`;
  if (n > 0 && showPlus) return `+$${absStr}`;
  return `$${absStr}`;
}

function fmtCompactMoney(val) {
  const n = Number(val || 0);
  const sign = n < 0 ? "-" : "";
  return Number.isInteger(n) ? `${sign}$${Math.abs(n)}` : fmtMoney(n);
}

function fmtDuration(seconds) {
  const s = Math.max(0, Number(seconds || 0));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  if (h >= 24) {
    const d = Math.floor(h / 24);
    return `${d}g ${h % 24}s ${m}dk`;
  }
  if (h > 0) return `${h}s ${m}dk`;
  return `${m}dk`;
}

function fmtLocalTime(isoStr) {
  if (!isoStr) return "—";
  const dt = new Date(isoStr);
  return dt.toLocaleString("tr-TR", {
    day: "2-digit",
    month: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function showToast(msg, type = "info") {
  const container = $("#toast-container");
  const el = document.createElement("div");
  el.className = `toast ${type}`;
  el.textContent = msg;
  container.appendChild(el);
  setTimeout(() => el.remove(), 4000);
}

async function api(url, options = {}) {
  const res = await fetch(url, options);
  const contentType = res.headers.get("content-type") || "";
  const body = contentType.includes("application/json")
    ? await res.json()
    : await res.text();
  if (!res.ok) {
    const errMsg = typeof body === "object" && body?.detail ? body.detail : String(body);
    throw new Error(errMsg || `HTTP ${res.status}`);
  }
  return body;
}

/* -------------------- STATUS & SYNC -------------------- */
async function refreshStatus() {
  try {
    const st = await api("/api/status");
    const pill = $("#mt5-status-pill");
    const txt = $("#mt5-status-text");
    pill.classList.remove("status-idle", "status-ok", "status-warn");
    if (st.mt5?.connected) {
      pill.classList.add("status-ok");
      const acc = st.mt5.account ? ` · ${st.mt5.account.login}` : "";
      txt.textContent = `MT5 Bağlı${acc}`;
    } else {
      pill.classList.add("status-warn");
      txt.textContent = st.has_demo_data ? "Demo Modu" : "MT5 Kapalı";
    }
    $("#last-sync-label").textContent = st.last_sync_time
      ? `Sync: ${fmtLocalTime(st.last_sync_time)}`
      : "Sync: —";

    $("#btn-clear-demo").classList.toggle("hidden", !st.has_demo_data);
    $("#telegram-status-box").textContent = st.telegram_configured
      ? "Telegram Bot Token ve Chat ID (.env) yapılandırılmış."
      : "Telegram bildirimi için .env dosyasına TELEGRAM_BOT_TOKEN ve TELEGRAM_CHAT_ID ekleyin (.env.example).";
  } catch (err) {
    console.error(err);
  }
}

async function runSync(fullResync = false) {
  const btn = $("#btn-sync-now");
  btn.disabled = true;
  try {
    const res = await api(`/api/sync?full_resync=${fullResync}`, { method: "POST" });
    showToast(res.message, res.ok ? "success" : "error");
    await refreshAll();
  } catch (err) {
    showToast(`Senkronizasyon hatası: ${err.message}`, "error");
  } finally {
    btn.disabled = false;
  }
}

/* -------------------- BEM 5-CARD KPI STRIP -------------------- */
function renderBemPanel(bem) {
  // 1. Balance & Eval Target
  $("#bem-balance").textContent = fmtMoney(bem.current_balance);
  const netEl = $("#bem-net-profit");
  netEl.textContent = fmtMoney(bem.total_net_profit, true);
  netEl.className = `kpi-sub-val nums ${bem.total_net_profit >= 0 ? "profit" : "loss"}`;
  $("#bem-profit-remaining").textContent = fmtMoney(bem.profit_remaining);
  const targetPct = Math.max(0, Math.min(100, bem.profit_progress_pct));
  $("#bem-target-bar").style.width = `${targetPct}%`;
  $("#bem-target-pct").textContent = `%${bem.profit_progress_pct.toFixed(1)} (Hedef ${fmtCompactMoney(bem.profit_target)})`;

  // 2. Daily & Weekly DD
  const dailyEl = $("#bem-daily-pnl");
  dailyEl.textContent = fmtMoney(bem.daily_pnl, true);
  dailyEl.className = `kpi-main nums ${bem.daily_pnl < 0 ? "loss" : ""}`;
  $("#bem-daily-limits").textContent = `${fmtCompactMoney(bem.daily_loss_personal)} / ${fmtCompactMoney(bem.daily_loss_bem)}`;
  const weeklyEl = $("#bem-weekly-pnl");
  weeklyEl.textContent = fmtMoney(bem.weekly_pnl, true);
  weeklyEl.className = bem.weekly_pnl < 0 ? "loss" : (bem.weekly_pnl > 0 ? "profit" : "");
  const dailyUsed = bem.daily_pnl < 0 ? Math.min(100, (Math.abs(bem.daily_pnl) / Math.abs(bem.daily_loss_bem || 150)) * 100) : 0;
  $("#bem-daily-bar").style.width = `${dailyUsed}%`;

  const cardDaily = $("#card-daily-loss");
  cardDaily.classList.remove("state-warning", "state-danger");
  const dailyStatus = $("#bem-daily-status");
  if (bem.daily_bem_breached || bem.weekly_limit_breached) {
    cardDaily.classList.add("state-danger");
    dailyStatus.textContent = "Limit Aşıldı";
    dailyStatus.className = "kpi-sub-val nums loss";
  } else if (bem.daily_personal_breached) {
    cardDaily.classList.add("state-warning");
    dailyStatus.textContent = "Kişisel Sınır";
    dailyStatus.className = "kpi-sub-val nums";
  } else {
    dailyStatus.textContent = "Güvenli";
    dailyStatus.className = "kpi-sub-val nums";
  }

  // 3. Max Trailing DD
  const ddEl = $("#bem-trailing-dd");
  ddEl.textContent = fmtMoney(bem.current_trailing_dd);
  ddEl.className = `kpi-main nums ${bem.current_trailing_dd < 0 ? "loss" : ""}`;
  $("#bem-hwm").textContent = fmtMoney(bem.high_water_mark);
  $("#bem-max-dd").textContent = fmtMoney(bem.max_trailing_dd);
  const ddUsed = Math.min(100, (Math.abs(bem.current_trailing_dd) / Math.abs(bem.max_trailing_dd_bem || 300)) * 100);
  $("#bem-dd-bar").style.width = `${ddUsed}%`;
  const cardDd = $("#card-trailing-dd");
  cardDd.classList.remove("state-warning", "state-danger");
  if (bem.trailing_dd_bem_breached) {
    cardDd.classList.add("state-danger");
    $("#bem-dd-status").textContent = "BEM İhlal";
  } else if (bem.trailing_dd_personal_breached) {
    cardDd.classList.add("state-warning");
    $("#bem-dd-status").textContent = "Kişisel Alarm";
  } else {
    $("#bem-dd-status").textContent = `Max ${fmtCompactMoney(bem.max_trailing_dd_bem)}`;
  }

  // 4. Consistency (%35) — integrated cleanly into card
  $("#bem-consistency-pct").textContent = `%${bem.consistency_pct.toFixed(1)}`;
  $("#bem-best-day").textContent = fmtMoney(bem.best_day_profit, true);
  const cBar = $("#bem-consistency-bar");
  cBar.style.width = `${Math.min(100, bem.consistency_pct)}%`;
  cBar.className = `progress-fill ${bem.consistency_violated ? "fill-red" : "fill-neutral"}`;

  const cardCons = $("#card-consistency");
  cardCons.classList.remove("state-warning", "state-danger");
  if (bem.consistency_violated) {
    cardCons.classList.add("state-danger");
    $("#bem-consistency-foot").innerHTML = `<span class="loss">Min. kâr: <strong>${fmtMoney(bem.required_min_total_profit)}</strong></span><span>+${fmtMoney(bem.additional_profit_needed)} ek</span>`;
  } else {
    $("#bem-consistency-foot").innerHTML = `<span>Kural uyumlu</span><span>${bem.best_day_date || "—"}</span>`;
  }

  // 5. Trades & Risk
  $("#bem-trade-count").textContent = `${bem.trade_count} / ${bem.recommended_trades_min}`;
  $("#bem-win-rate").textContent = `%${bem.win_rate}`;
  $("#bem-pf").textContent = bem.profit_factor ?? "—";
  $("#bem-consec-loss").textContent = `${bem.current_losing_streak}/${bem.consecutive_loss_limit}`;
  const riskEl = $("#bem-risk-violations");
  riskEl.textContent = bem.risk_violation_count;
  riskEl.className = bem.risk_violation_count > 0 ? "loss" : "";
  const tradePct = Math.min(100, (bem.trade_count / Math.max(1, bem.recommended_trades_target)) * 100);
  $("#bem-trades-bar").style.width = `${tradePct}%`;

  const cardStreak = $("#card-streaks");
  cardStreak.classList.remove("state-warning", "state-danger");
  if (bem.consecutive_loss_breached) {
    cardStreak.classList.add("state-danger");
  } else if (bem.risk_violation_count > 0) {
    cardStreak.classList.add("state-warning");
  }

  // Compact single-line critical alerts strip (only for DD/Streak breaches)
  const alerts = [];
  if (bem.daily_bem_breached) {
    alerts.push({ level: "danger", text: `BEM Günlük Limit aşıldı (${fmtMoney(bem.daily_pnl)})` });
  } else if (bem.daily_personal_breached) {
    alerts.push({ level: "warning", text: `Kişisel Günlük Limit (${fmtCompactMoney(bem.daily_loss_personal)}) aşıldı` });
  }
  if (bem.weekly_limit_breached) {
    alerts.push({ level: "danger", text: `Haftalık Limit aşıldı (${fmtMoney(bem.weekly_pnl)})` });
  }
  if (bem.consecutive_loss_breached) {
    alerts.push({ level: "danger", text: `${bem.current_losing_streak} üst üste kayıp — ara ver, intikam işlemi açma` });
  }

  const banner = $("#bem-alerts-banner");
  if (alerts.length) {
    banner.innerHTML = alerts.map((a) => `<div class="alert-pill ${a.level}">${a.text}</div>`).join("");
    banner.classList.remove("hidden");
  } else {
    banner.classList.add("hidden");
    banner.innerHTML = "";
  }
}

/* -------------------- CALENDAR HEATMAP -------------------- */
function renderCalendar(cal, todayIso) {
  const [y, m] = cal.month.split("-").map(Number);
  $("#calendar-month-title").textContent = `${MONTHS_TR[m - 1]} ${y}`;

  const s = cal.summary;
  const mNetEl = $("#month-net");
  mNetEl.textContent = fmtMoney(s.net_profit, true);
  mNetEl.className = s.net_profit > 0 ? "profit" : (s.net_profit < 0 ? "loss" : "");
  $("#month-wr").textContent = `%${s.win_rate} (${s.trade_count})`;
  $("#month-pf").textContent = s.profit_factor ?? "—";
  $("#month-best").textContent = s.best_day ? `${s.best_day.date.slice(8)} (${fmtMoney(s.best_day.net_profit, true)})` : "—";
  $("#month-worst").textContent = s.worst_day ? `${s.worst_day.date.slice(8)} (${fmtMoney(s.worst_day.net_profit, true)})` : "—";

  const grid = $("#calendar-grid");
  grid.innerHTML = "";

  cal.weeks.forEach((week) => {
    const row = document.createElement("div");
    row.className = "calendar-week-row";

    week.days.forEach((d) => {
      const cell = document.createElement("div");
      const classes = ["day-cell"];
      if (!d.in_month) classes.push("out-month");
      if (d.date === todayIso) classes.push("is-today");
      if (d.in_month && d.trade_count > 0) {
        if (d.tone === "profit") classes.push(`heat-profit-${d.heat_level}`);
        else if (d.tone === "loss") classes.push(`heat-loss-${d.heat_level}`);
      }
      cell.className = classes.join(" ");

      const markers = [];
      if (d.has_risk_violation) markers.push(`<span class="marker-dot marker-risk" title="Risk Limiti İhlali"></span>`);
      if (d.has_note) markers.push(`<span class="marker-dot marker-note" title="Not var"></span>`);
      if (d.has_screenshot) markers.push(`<span class="marker-dot marker-ss" title="Ekran görüntüsü var"></span>`);

      const netStr = d.trade_count > 0 ? fmtMoney(d.net_profit, true) : "";
      const netCls = d.trade_count > 0 ? (d.net_profit >= 0 ? "profit" : "loss") : "muted-text";

      cell.innerHTML = `
        <div class="day-top">
          <span class="day-num">${d.day}</span>
          <div class="day-markers">${markers.join("")}</div>
        </div>
        <div>
          <div class="day-net ${netCls}">${d.in_month ? netStr : ""}</div>
          <div class="day-count">${d.in_month && d.trade_count > 0 ? `${d.trade_count} trade` : ""}</div>
        </div>
      `;

      if (d.in_month) {
        cell.addEventListener("click", () => openDayModal(d.date));
      }
      row.appendChild(cell);
    });

    const w = week.weekly_total;
    const wCell = document.createElement("div");
    wCell.className = "week-total-cell";
    const wCls = w.trade_count > 0 ? (w.net_profit >= 0 ? "profit" : "loss") : "muted-text";
    wCell.innerHTML = `
      <div class="week-total-val ${wCls}">${w.trade_count > 0 ? fmtMoney(w.net_profit, true) : "$0.00"}</div>
      <div class="week-total-sub">${w.trade_count} trade · ${w.wins}W/${w.losses}L</div>
    `;
    row.appendChild(wCell);
    grid.appendChild(row);
  });
}

async function loadDashboard() {
  const data = await api(`/api/dashboard?month=${state.currentMonth}`);
  state.dashboard = data;
  renderBemPanel(data.bem);
  renderCalendar(data.calendar, data.bem.today);
}

/* -------------------- DAY DETAIL DRAWER -------------------- */
function renderTagChips(container, selectedTags, onChange) {
  const allTags = Array.from(new Set([...PRESET_TAGS, ...(selectedTags || [])]));
  container.innerHTML = "";
  allTags.forEach((tag) => {
    const chip = document.createElement("button");
    chip.type = "button";
    const active = selectedTags.includes(tag);
    chip.className = `tag-chip ${active ? "selected" : ""}`;
    chip.textContent = tag;
    chip.addEventListener("click", () => {
      const next = active ? selectedTags.filter((t) => t !== tag) : [...selectedTags, tag];
      onChange(next);
    });
    container.appendChild(chip);
  });
}

function openLightbox(src, caption = "") {
  $("#lightbox-img").src = src;
  $("#lightbox-caption").textContent = caption;
  $("#lightbox-modal").classList.remove("hidden");
}

function renderScreenshotThumbs(container, screenshots) {
  container.innerHTML = "";
  screenshots.forEach((ss) => {
    const wrap = document.createElement("div");
    wrap.className = "ss-thumb-wrap";
    wrap.innerHTML = `
      <img src="${ss.url}" alt="${ss.original_name}" title="${ss.original_name}" />
      <button class="ss-del-btn" title="Sil">✕</button>
    `;
    wrap.querySelector("img").addEventListener("click", () => openLightbox(ss.url, ss.original_name));
    wrap.querySelector(".ss-del-btn").addEventListener("click", async (e) => {
      e.stopPropagation();
      try {
        await api(`/api/screenshots/${ss.id}`, { method: "DELETE" });
        showToast("Ekran görüntüsü silindi.", "success");
        await openDayModal(state.openDayDate);
        await loadDashboard();
      } catch (err) {
        showToast(err.message, "error");
      }
    });
    container.appendChild(wrap);
  });
}

async function uploadScreenshots(files, { tradeId = null, date = null }) {
  for (const file of Array.from(files)) {
    const form = new FormData();
    form.append("file", file);
    if (tradeId !== null) form.append("trade_id", String(tradeId));
    if (date !== null) form.append("date", date);
    await api("/api/screenshots", { method: "POST", body: form });
  }
  showToast(`${files.length} ekran görüntüsü kaydedildi.`, "success");
  await openDayModal(state.openDayDate);
  await loadDashboard();
}

function bindDropzone(dropzoneEl, fileInputEl, targetMeta) {
  dropzoneEl.onclick = () => fileInputEl.click();
  fileInputEl.onchange = async () => {
    if (fileInputEl.files.length) {
      try {
        await uploadScreenshots(fileInputEl.files, targetMeta);
      } catch (err) {
        showToast(err.message, "error");
      }
      fileInputEl.value = "";
    }
  };
  dropzoneEl.ondragover = (e) => {
    e.preventDefault();
    dropzoneEl.classList.add("dragover");
  };
  dropzoneEl.ondragleave = () => dropzoneEl.classList.remove("dragover");
  dropzoneEl.ondrop = async (e) => {
    e.preventDefault();
    dropzoneEl.classList.remove("dragover");
    if (e.dataTransfer?.files?.length) {
      try {
        await uploadScreenshots(e.dataTransfer.files, targetMeta);
      } catch (err) {
        showToast(err.message, "error");
      }
    }
  };
}

async function openDayModal(dateStr) {
  state.openDayDate = dateStr;
  const detail = await api(`/api/day/${dateStr}`);
  state.dayDetail = detail;

  $("#day-modal-title").textContent = `${dateStr} · Gün Detayı`;
  const netCls = detail.net_profit >= 0 ? "profit" : "loss";
  $("#day-modal-stats").innerHTML = `
    <span>Net: <strong class="${netCls}">${fmtMoney(detail.net_profit, true)}</strong></span>
    <span>İşlem: <strong>${detail.trade_count}</strong> (${detail.wins}W / ${detail.losses}L)</span>
    <span>Win Rate: <strong>%${detail.win_rate}</strong></span>
  `;

  $("#day-note-input").value = detail.daily_note.note || "";
  let dayTags = [...(detail.daily_note.tags || [])];
  const dayTagPicker = $("#day-tag-picker");
  const refreshDayChips = () => {
    renderTagChips(dayTagPicker, dayTags, (next) => {
      dayTags = next;
      refreshDayChips();
    });
  };
  refreshDayChips();

  $("#day-custom-tag").onkeydown = (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      let val = e.target.value.trim();
      if (!val) return;
      if (!val.startsWith("#")) val = `#${val}`;
      if (!dayTags.includes(val)) dayTags.push(val);
      e.target.value = "";
      refreshDayChips();
    }
  };

  $("#btn-save-day-note").onclick = async () => {
    try {
      await api(`/api/day/${dateStr}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ note: $("#day-note-input").value, tags: dayTags }),
      });
      showToast("Gün notu kaydedildi.", "success");
      await loadDashboard();
    } catch (err) {
      showToast(err.message, "error");
    }
  };

  bindDropzone($("#day-dropzone"), $("#day-file-input"), { date: dateStr });
  renderScreenshotThumbs($("#day-screenshots-grid"), detail.day_screenshots || []);

  const listEl = $("#day-trades-list");
  listEl.innerHTML = "";
  if (!detail.trades.length) {
    listEl.innerHTML = `<div class="info-box">Bu güne atanmış kapanmış işlem bulunmuyor.</div>`;
  } else {
    detail.trades.forEach((t) => {
      const card = document.createElement("div");
      card.className = `trade-card ${t.risk_violated ? "risk-violated" : ""}`;
      const pnlCls = t.net_profit >= 0 ? "profit" : "loss";
      const commSwap = Number(t.commission || 0) + Number(t.swap || 0) + Number(t.fee || 0);

      card.innerHTML = `
        <div class="trade-header">
          <div class="trade-title-group">
            <strong class="nums">${t.symbol}</strong>
            <span class="dir-badge dir-${t.direction}">${t.direction}</span>
            <span class="muted-text nums">${t.volume} lot</span>
            <span class="muted-text">${t.session}</span>
            ${t.deal_count > 2 ? `<span class="partial-badge">${t.deal_count} parça</span>` : ""}
            ${t.risk_violated ? `<span class="risk-badge">Risk İhlali &gt;$${detail.risk_limit}</span>` : ""}
          </div>
          <div class="nums ${pnlCls}" style="font-size:15px;font-weight:600;">
            ${fmtMoney(t.net_profit, true)} ${t.rr_ratio != null ? `<span class="muted-text">(${t.rr_ratio}R)</span>` : ""}
          </div>
        </div>
        <div class="trade-meta-grid">
          <div class="trade-meta-item"><span>Giriş → Çıkış</span><strong>${t.entry_price} → ${t.exit_price}</strong></div>
          <div class="trade-meta-item"><span>Açılış → Kapanış</span><strong>${fmtLocalTime(t.open_time)} → ${fmtLocalTime(t.close_time)}</strong></div>
          <div class="trade-meta-item"><span>Süre</span><strong>${fmtDuration(t.duration_seconds)}</strong></div>
          <div class="trade-meta-item"><span>Brüt / Kom+Swap</span><strong>${fmtMoney(t.gross_profit, true)} / ${fmtMoney(commSwap, true)}</strong></div>
        </div>
        <div class="trade-journal-editor">
          <div class="tag-picker" id="trade-tags-${t.id}"></div>
          <div class="trade-inputs-row">
            <label style="font-size:11px;color:var(--text-muted)">İşlem Notu
              <input type="text" id="trade-note-${t.id}" value="${(t.notes || "").replace(/"/g, "&quot;")}" placeholder="Giriş sebebi, hata veya gözlem..." />
            </label>
            <label style="font-size:11px;color:var(--text-muted)">Risk ($)
              <input type="number" step="0.01" id="trade-risk-${t.id}" value="${t.risk_amount ?? ""}" placeholder="45" />
            </label>
            <label style="font-size:11px;color:var(--text-muted)">R:R
              <input type="number" step="0.1" id="trade-rr-${t.id}" value="${t.rr_ratio ?? ""}" placeholder="2.0" />
            </label>
            <button class="btn btn-primary btn-sm" id="btn-save-trade-${t.id}">Kaydet</button>
          </div>
          <div class="dropzone" id="trade-dz-${t.id}" style="padding:8px;">
            <input type="file" id="trade-file-${t.id}" accept=".png,.jpg,.jpeg,.webp" multiple hidden />
            <span>Ekran görüntüsü sürükle-bırak veya seç</span>
          </div>
          <div class="ss-grid" id="trade-ss-${t.id}"></div>
        </div>
      `;

      listEl.appendChild(card);

      let tradeTags = [...(t.tags || [])];
      const tagBox = $(`#trade-tags-${t.id}`);
      const refreshTradeChips = () => {
        renderTagChips(tagBox, tradeTags, (next) => {
          tradeTags = next;
          refreshTradeChips();
        });
      };
      refreshTradeChips();

      $(`#btn-save-trade-${t.id}`).onclick = async () => {
        const riskVal = $(`#trade-risk-${t.id}`).value;
        const rrVal = $(`#trade-rr-${t.id}`).value;
        try {
          await api(`/api/trades/${t.id}`, {
            method: "PUT",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              notes: $(`#trade-note-${t.id}`).value,
              tags: tradeTags,
              risk_amount: riskVal === "" ? null : Number(riskVal),
              rr_ratio: rrVal === "" ? null : Number(rrVal),
            }),
          });
          showToast("İşlem güncellendi.", "success");
          await openDayModal(dateStr);
          await loadDashboard();
        } catch (err) {
          showToast(err.message, "error");
        }
      };

      bindDropzone($(`#trade-dz-${t.id}`), $(`#trade-file-${t.id}`), {
        tradeId: t.id,
        date: dateStr,
      });
      renderScreenshotThumbs($(`#trade-ss-${t.id}`), t.screenshots || []);
    });
  }

  $("#day-modal").classList.remove("hidden");
}

/* -------------------- ANALYTICS -------------------- */
function renderStatBars(container, rows) {
  if (!rows.length) {
    container.innerHTML = `<div class="muted-text">Henüz veri yok.</div>`;
    return;
  }
  const maxAbs = Math.max(...rows.map((r) => Math.abs(r.net_profit)), 50);
  container.innerHTML = rows
    .map((r) => {
      const pct = Math.min(100, (Math.abs(r.net_profit) / maxAbs) * 100);
      const cls = r.net_profit >= 0 ? "profit" : "loss";
      const bg = r.net_profit >= 0 ? "#10b981" : "#ef4444";
      return `
        <div class="stat-row">
          <div>
            <strong>${r.label}</strong>
            <div class="muted-text nums" style="font-size:11px">${r.trade_count} işlem · %${r.win_rate} WR</div>
          </div>
          <div class="stat-bar-track">
            <div class="stat-bar-fill" style="width:${pct}%;background:${bg}"></div>
          </div>
          <div class="nums ${cls}" style="text-align:right;font-weight:600">${fmtMoney(r.net_profit, true)}</div>
        </div>
      `;
    })
    .join("");
}

function renderStatsTable(container, rows, colLabel) {
  if (!rows.length) {
    container.innerHTML = `<div class="muted-text">Henüz kayıt bulunmuyor.</div>`;
    return;
  }
  container.innerHTML = `
    <table class="data-table">
      <thead>
        <tr>
          <th>${colLabel}</th>
          <th>İşlem</th>
          <th>Win Rate</th>
          <th>PF</th>
          <th>Net Kâr/Zarar</th>
        </tr>
      </thead>
      <tbody>
        ${rows
          .map((r) => {
            const cls = r.net_profit >= 0 ? "profit" : "loss";
            return `
              <tr>
                <td><strong>${r.label}</strong></td>
                <td>${r.trade_count}</td>
                <td>%${r.win_rate}</td>
                <td>${r.profit_factor ?? "—"}</td>
                <td class="${cls}"><strong>${fmtMoney(r.net_profit, true)}</strong></td>
              </tr>
            `;
          })
          .join("")}
      </tbody>
    </table>
  `;
}

function drawEquityCurve(points) {
  const canvas = $("#equity-canvas");
  const dpr = window.devicePixelRatio || 1;
  const width = canvas.parentElement.clientWidth || 900;
  const height = 210;
  canvas.width = width * dpr;
  canvas.height = height * dpr;
  const ctx = canvas.getContext("2d");
  ctx.scale(dpr, dpr);
  ctx.clearRect(0, 0, width, height);

  if (!points || points.length < 2) {
    ctx.fillStyle = "#71717a";
    ctx.font = "12px Inter, sans-serif";
    ctx.fillText("Eğri için en az 1 kapanmış işlem gerekiyor.", 20, height / 2);
    return;
  }

  const vals = points.flatMap((p) => [p.balance, p.hwm]);
  const minV = Math.min(...vals) - 25;
  const maxV = Math.max(...vals) + 25;
  const span = Math.max(10, maxV - minV);
  const pad = { top: 18, right: 18, bottom: 24, left: 64 };
  const plotW = width - pad.left - pad.right;
  const plotH = height - pad.top - pad.bottom;

  const xOf = (i) => pad.left + (i / (points.length - 1)) * plotW;
  const yOf = (v) => pad.top + ((maxV - v) / span) * plotH;

  ctx.strokeStyle = "#1c1c21";
  ctx.lineWidth = 1;
  ctx.fillStyle = "#71717a";
  ctx.font = "11px Inter, sans-serif";
  for (let i = 0; i <= 4; i++) {
    const v = minV + (span * i) / 4;
    const y = yOf(v);
    ctx.beginPath();
    ctx.moveTo(pad.left, y);
    ctx.lineTo(width - pad.right, y);
    ctx.stroke();
    ctx.fillText(`$${v.toFixed(0)}`, 8, y + 4);
  }

  ctx.save();
  ctx.setLineDash([4, 4]);
  ctx.strokeStyle = "#71717a";
  ctx.lineWidth = 1.25;
  ctx.beginPath();
  points.forEach((p, i) => {
    const x = xOf(i);
    const y = yOf(p.hwm);
    if (i === 0) ctx.moveTo(x, y);
    else ctx.lineTo(x, y);
  });
  ctx.stroke();
  ctx.restore();

  ctx.strokeStyle = "#10b981";
  ctx.lineWidth = 2;
  ctx.beginPath();
  points.forEach((p, i) => {
    const x = xOf(i);
    const y = yOf(p.balance);
    if (i === 0) ctx.moveTo(x, y);
    else ctx.lineTo(x, y);
  });
  ctx.stroke();
}

async function loadAnalytics() {
  const data = await api("/api/analytics");
  state.analytics = data;
  drawEquityCurve(data.equity_curve);
  renderStatBars($("#analytics-weekdays"), data.by_weekday);
  renderStatBars($("#analytics-sessions"), data.by_session);
  renderStatsTable($("#analytics-symbols"), data.by_symbol, "Sembol");
  renderStatsTable($("#analytics-tags"), data.by_tag, "Etiket");
}

/* -------------------- SETTINGS & REMINDERS -------------------- */
async function loadSettings() {
  const s = await api("/api/settings");
  state.settings = s;
  const form = $("#settings-form");
  Object.entries(s).forEach(([k, v]) => {
    const el = form.elements.namedItem(k);
    if (!el) return;
    if (el.type === "checkbox") el.checked = Boolean(v);
    else el.value = v ?? "";
  });
}

async function loadReminders() {
  const list = await api("/api/reminders");
  state.reminders = list;
  const box = $("#reminders-list");
  if (!list.length) {
    box.innerHTML = `<div class="muted-text">Henüz hatırlatıcı yok.</div>`;
    return;
  }
  box.innerHTML = "";
  list.forEach((r) => {
    const hh = String(r.hour).padStart(2, "0");
    const mm = String(r.minute).padStart(2, "0");
    const item = document.createElement("div");
    item.className = "reminder-item";
    item.innerHTML = `
      <div>
        <div class="reminder-title">${r.name} ${r.enabled ? "" : `<span class="muted-text">(Pasif)</span>`}</div>
        <div class="reminder-meta">${r.cron_days} · ${hh}:${mm} · ${r.timezone}</div>
        <div class="reminder-msg">${r.message}</div>
      </div>
      <div class="reminder-actions">
        <button class="btn btn-xs btn-secondary" data-action="toggle">${r.enabled ? "Duraklat" : "Aktifleştir"}</button>
        <button class="btn btn-xs btn-ghost" data-action="test">Test Et</button>
        <button class="btn btn-xs btn-danger" data-action="delete">Sil</button>
      </div>
    `;
    item.querySelector('[data-action="toggle"]').onclick = async () => {
      await api(`/api/reminders/${r.id}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ enabled: !r.enabled }),
      });
      await loadReminders();
    };
    item.querySelector('[data-action="test"]').onclick = async () => {
      const res = await api(`/api/reminders/${r.id}/test`, { method: "POST" });
      const tg = res.channels?.telegram;
      showToast(tg?.ok ? "Test hatırlatıcı gönderildi." : (tg?.detail || "Masaüstü testi tetiklendi."), tg?.ok ? "success" : "info");
    };
    item.querySelector('[data-action="delete"]').onclick = async () => {
      await api(`/api/reminders/${r.id}`, { method: "DELETE" });
      showToast("Hatırlatıcı silindi.", "success");
      await loadReminders();
    };
    box.appendChild(item);
  });
}

/* -------------------- AI SIGNALS -------------------- */
function renderSignalBreakdownTable(container, rows, colLabel) {
  if (!rows || !rows.length) {
    container.innerHTML = `<div class="muted-text">Henüz sonuçlanan sinyal yok.</div>`;
    return;
  }
  container.innerHTML = `
    <table class="data-table">
      <thead>
        <tr>
          <th>${colLabel}</th>
          <th>Sinyal</th>
          <th>TP / SL</th>
          <th>Win Rate</th>
          <th>Net R</th>
        </tr>
      </thead>
      <tbody>
        ${rows
          .map((r) => {
            const cls = r.net_r > 0 ? "profit" : (r.net_r < 0 ? "loss" : "");
            return `
              <tr>
                <td><strong>${r.label}</strong></td>
                <td>${r.total}</td>
                <td>${r.tp_hit} / ${r.sl_hit}</td>
                <td>%${r.win_rate}</td>
                <td class="${cls}"><strong>${r.net_r > 0 ? "+" : ""}${r.net_r.toFixed(1)}R</strong></td>
              </tr>
            `;
          })
          .join("")}
      </tbody>
    </table>
  `;
}

async function loadSignals() {
  const data = await api("/api/signals");
  const badge = $("#sig-status-badge");
  badge.classList.remove("status-idle", "status-ok", "status-warn");
  badge.classList.add(data.enabled ? "status-ok" : "status-warn");
  badge.textContent = data.enabled ? "İzleyici Aktif" : "Duraklatıldı";
  $("#btn-toggle-signals").textContent = data.enabled ? "Duraklat" : "Aktifleştir";
  $("#sig-meta-lbl").textContent = `${data.symbol} · Eşik ≥${data.min_score} · Her ${data.scan_interval_min} dk · Risk %${data.risk_pct}`;
  $("#sig-journal-path").textContent = data.journal_path;

  const st = data.stats;
  $("#sig-total").textContent = st.total;
  $("#sig-pending").textContent = `${st.pending} aktif`;
  $("#sig-wl").textContent = `${st.tp_hit} TP / ${st.sl_hit} SL`;
  $("#sig-expired").textContent = `${st.expired} exp`;
  $("#sig-winrate").textContent = `%${st.win_rate.toFixed(1)}`;
  const rEl = $("#sig-net-r");
  rEl.textContent = `${st.net_r > 0 ? "+" : ""}${st.net_r.toFixed(1)}R`;
  rEl.className = `kpi-main nums ${st.net_r > 0 ? "profit" : (st.net_r < 0 ? "loss" : "")}`;
  $("#sig-net-usd").textContent = fmtMoney(st.net_usd, true);

  const best = st.by_combo && st.by_combo[0];
  $("#sig-best-combo").textContent = best ? best.label : "—";
  $("#sig-best-combo-wr").textContent = best ? `%${best.win_rate} Win Rate (${best.tp_hit}/${best.sl_hit})` : "Henüz veri yok";

  renderSignalBreakdownTable($("#sig-combos-table"), st.by_combo, "Kombinasyon");
  renderSignalBreakdownTable($("#sig-sessions-table"), st.by_session, "Seans");

  const listEl = $("#sig-list-table");
  if (!data.signals || !data.signals.length) {
    listEl.innerHTML = `<div class="muted-text">Henüz AI sinyali kaydedilmedi. MT5 açıkken otomatik taranır veya "Şimdi Tara" ile tetikleyebilirsiniz.</div>`;
    return;
  }
  listEl.innerHTML = `
    <table class="data-table">
      <thead>
        <tr>
          <th>Tarih</th>
          <th>Yön</th>
          <th>Puan</th>
          <th>Giriş / SL / TP</th>
          <th>Lot</th>
          <th>Süre</th>
          <th>Sonuç</th>
          <th>Durum</th>
        </tr>
      </thead>
      <tbody>
        ${data.signals
          .map((s) => {
            const pnlR = s.pnl_r != null ? `${s.pnl_r > 0 ? "+" : ""}${Number(s.pnl_r).toFixed(1)}R` : "—";
            const pnlUsd = s.pnl_usd != null ? fmtMoney(s.pnl_usd, true) : "";
            const cls = s.pnl_r > 0 ? "profit" : (s.pnl_r < 0 ? "loss" : "muted-text");
            const dur = s.duration_minutes != null ? fmtDuration(s.duration_minutes * 60) : "—";
            return `
              <tr>
                <td>${fmtLocalTime(s.created_at)}</td>
                <td><span class="dir-badge dir-${s.direction}">${s.direction}</span></td>
                <td><strong>${s.score}</strong></td>
                <td>${Number(s.entry).toFixed(2)} / ${Number(s.sl).toFixed(2)} / ${Number(s.tp).toFixed(2)}</td>
                <td>${Number(s.lot).toFixed(2)}</td>
                <td>${dur}</td>
                <td class="${cls}"><strong>${pnlR}</strong> ${pnlUsd}</td>
                <td><span class="sig-badge sig-${s.status}">${s.status}</span></td>
              </tr>
            `;
          })
          .join("")}
      </tbody>
    </table>
  `;
}

async function refreshAll() {
  await Promise.all([refreshStatus(), loadDashboard()]);
  if (state.activeTab === "analytics") await loadAnalytics();
  if (state.activeTab === "signals") await loadSignals();
  if (state.activeTab === "settings") {
    await loadSettings();
    await loadReminders();
  }
}

/* -------------------- INIT & EVENTS -------------------- */
function shiftMonth(delta) {
  const [y, m] = state.currentMonth.split("-").map(Number);
  const dt = new Date(Date.UTC(y, m - 1 + delta, 1));
  state.currentMonth = dt.toISOString().slice(0, 7);
  loadDashboard();
}

function initEvents() {
  $$(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const tab = btn.dataset.tab;
      state.activeTab = tab;
      $$(".tab-btn").forEach((b) => b.classList.toggle("active", b === btn));
      $$(".tab-content").forEach((c) => c.classList.toggle("active", c.id === `tab-${tab}`));
      if (tab === "analytics") await loadAnalytics();
      if (tab === "signals") await loadSignals();
      if (tab === "settings") {
        await loadSettings();
        await loadReminders();
      }
    });
  });

  $("#btn-scan-signals").onclick = async () => {
    const btn = $("#btn-scan-signals");
    btn.disabled = true;
    try {
      const res = await api("/api/signals/scan", { method: "POST" });
      showToast(res.message, res.ok ? "success" : "info");
      await loadSignals();
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      btn.disabled = false;
    }
  };

  $("#btn-toggle-signals").onclick = async () => {
    try {
      const res = await api("/api/signals/toggle", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({}),
      });
      showToast(res.enabled ? "AI sinyal izleyicisi aktif." : "AI sinyal izleyicisi duraklatıldı.", "success");
      await loadSignals();
    } catch (err) {
      showToast(err.message, "error");
    }
  };

  $("#btn-sync-now").onclick = () => runSync(false);
  $("#btn-full-resync").onclick = () => runSync(true);

  $("#btn-seed-demo").onclick = async () => {
    try {
      const res = await api("/api/demo/seed", { method: "POST" });
      showToast(res.message, "success");
      await refreshAll();
    } catch (err) {
      showToast(err.message, "error");
    }
  };

  $("#btn-clear-demo").onclick = async () => {
    try {
      const res = await api("/api/demo/clear", { method: "DELETE" });
      showToast(`${res.deleted_trades} örnek işlem temizlendi.`, "success");
      await refreshAll();
    } catch (err) {
      showToast(err.message, "error");
    }
  };

  $("#btn-prev-month").onclick = () => shiftMonth(-1);
  $("#btn-next-month").onclick = () => shiftMonth(1);
  $("#btn-today-month").onclick = () => {
    state.currentMonth = new Date().toISOString().slice(0, 7);
    loadDashboard();
  };

  $("#btn-close-day-modal").onclick = () => $("#day-modal").classList.add("hidden");
  $("#day-modal").onclick = (e) => {
    if (e.target.id === "day-modal") $("#day-modal").classList.add("hidden");
  };

  $("#btn-close-lightbox").onclick = () => $("#lightbox-modal").classList.add("hidden");
  $("#lightbox-modal").onclick = (e) => {
    if (e.target.id === "lightbox-modal") $("#lightbox-modal").classList.add("hidden");
  };

  $("#settings-form").onsubmit = async (e) => {
    e.preventDefault();
    const form = e.target;
    const payload = {};
    for (const el of form.elements) {
      if (!el.name) continue;
      if (el.type === "checkbox") payload[el.name] = el.checked;
      else if (el.type === "number") payload[el.name] = Number(el.value);
      else payload[el.name] = el.value;
    }
    try {
      await api("/api/settings", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      showToast("Ayarlar kaydedildi.", "success");
      await loadDashboard();
    } catch (err) {
      showToast(err.message, "error");
    }
  };

  $("#btn-test-notif").onclick = async () => {
    try {
      const res = await api("/api/notifications/test", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({}),
      });
      const tg = res.channels?.telegram;
      const desk = res.channels?.desktop;
      const msg = `Masaüstü: ${desk?.ok ? "OK" : desk?.detail || "Atlandı"} | Telegram: ${tg?.ok ? "OK" : tg?.detail || "Atlandı"}`;
      showToast(msg, tg?.ok || desk?.ok ? "success" : "info");
    } catch (err) {
      showToast(err.message, "error");
    }
  };

  $("#reminder-form").onsubmit = async (e) => {
    e.preventDefault();
    const f = e.target;
    const payload = {
      name: f.name.value.trim(),
      timezone: f.timezone.value,
      cron_days: f.cron_days.value,
      hour: Number(f.hour.value),
      minute: Number(f.minute.value),
      message: f.message.value.trim(),
      send_telegram: f.send_telegram.checked,
      send_desktop: f.send_desktop.checked,
      enabled: true,
    };
    try {
      await api("/api/reminders", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      f.reset();
      f.send_telegram.checked = true;
      f.send_desktop.checked = true;
      showToast("Hatırlatıcı eklendi.", "success");
      await loadReminders();
    } catch (err) {
      showToast(err.message, "error");
    }
  };

  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/sw.js").catch(() => {});
  }
  window.addEventListener("beforeinstallprompt", (e) => {
    e.preventDefault();
    state.deferredInstallPrompt = e;
    $("#btn-install-pwa").classList.remove("hidden");
  });
  $("#btn-install-pwa").onclick = async () => {
    if (!state.deferredInstallPrompt) return;
    state.deferredInstallPrompt.prompt();
    await state.deferredInstallPrompt.userChoice;
    state.deferredInstallPrompt = null;
    $("#btn-install-pwa").classList.add("hidden");
  };

  window.addEventListener("resize", () => {
    if (state.activeTab === "analytics" && state.analytics) {
      drawEquityCurve(state.analytics.equity_curve);
    }
  });
}

document.addEventListener("DOMContentLoaded", async () => {
  initEvents();
  await refreshAll();
});
