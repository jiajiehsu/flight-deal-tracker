(() => {
  "use strict";

  const STORAGE_KEYS = {
    theme: "fdr_theme_v1",
    alertSubscriptions: "fdr_alert_subscriptions_v1",
  };

  const PAGE_SIZE = 12;

  const state = {
    catalog: null,
    deals: [],
    filtered: [],
    shownCount: PAGE_SIZE,
    origin: "ALL",
    destination: "ALL",
    days: "ALL",
    tier: "ALL",
    sort: "value",
    search: "",
  };

  function esc(val) {
    return String(val ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function fmtTwd(amount) {
    if (amount === null || amount === undefined || Number.isNaN(Number(amount))) {
      return "資料尚缺";
    }
    return `NT$ ${Math.round(Number(amount)).toLocaleString("en-US")}`;
  }

  function applyAffiliateTracking(url, partnerId) {
    const cfg = window.FLIGHT_SITE_CONFIG?.affiliates?.partners?.[partnerId];
    if (!cfg || !cfg.active || !cfg.trackingParam || !cfg.trackingValue) {
      return url;
    }
    try {
      const parsed = new URL(url);
      parsed.searchParams.set(cfg.trackingParam, cfg.trackingValue);
      return parsed.toString();
    } catch (_) {
      return url;
    }
  }

  function hydrateAffiliateLinks(container) {
    const root = container || document;
    root.querySelectorAll("a[data-affiliate-partner]").forEach((a) => {
      const partner = a.getAttribute("data-affiliate-partner");
      const href = a.getAttribute("href");
      if (partner && href) {
        a.setAttribute("href", applyAffiliateTracking(href, partner));
      }
    });
  }

  function initTheme() {
    const saved = localStorage.getItem(STORAGE_KEYS.theme) || "light";
    document.documentElement.setAttribute("data-theme", saved);
    const btn = document.getElementById("btn-theme-toggle");
    if (!btn) return;
    const syncLabel = (theme) => {
      btn.textContent = theme === "dark" ? "淺色模式" : "深色模式";
    };
    syncLabel(saved);
    btn.addEventListener("click", () => {
      const current = document.documentElement.getAttribute("data-theme") || "light";
      const next = current === "dark" ? "light" : "dark";
      document.documentElement.setAttribute("data-theme", next);
      localStorage.setItem(STORAGE_KEYS.theme, next);
      syncLabel(next);
    });
  }

  function tierMeta(tier) {
    switch (tier) {
      case "steal":
        return { text: "破 -2 SD 破盤價", cls: "badge-steal" };
      case "great":
        return { text: "超值低價 ≤ -1 SD", cls: "badge-great" };
      case "below_avg":
        return { text: "低於年均價", cls: "badge-below" };
      default:
        return { text: "常態參考價", cls: "badge-normal" };
    }
  }

  function renderDealCard(deal, rootPrefix) {
    const { text: tierText, cls: tierCls } = tierMeta(deal.deal_tier);
    const zLabel = deal.z_score !== null && deal.z_score !== undefined
      ? `${deal.z_score >= 0 ? "+" : ""}${Number(deal.z_score).toFixed(2)} SD`
      : "統計中";
    const disc = Number(deal.discount_pct || 0);
    const savingText =
      disc > 0
        ? `低於年均 ${disc.toFixed(1)}%（省 ${fmtTwd(deal.savings)}）`
        : disc < 0
          ? `高於年均 ${Math.abs(disc).toFixed(1)}%`
          : "接近歷史年均價";

    const airlineTxt = deal.airline ? deal.airline : "未提供（依查票頁）";
    const stopsTxt =
      deal.stops === null || deal.stops === undefined
        ? "未提供"
        : deal.stops === 0
          ? "直飛"
          : `轉機 ${deal.stops} 次`;

    const skyUrl = applyAffiliateTracking(deal.partner_skyscanner_url, "skyscanner");
    const tripUrl = applyAffiliateTracking(deal.partner_tripcom_url, "tripcom");

    return `
      <article class="deal-card" data-origin="${esc(deal.origin)}" data-destination="${esc(deal.destination)}" data-days="${esc(deal.trip_days)}" data-tier="${esc(deal.deal_tier)}">
        <div class="deal-card-top">
          <div>
            <div class="deal-route-meta">
              <span class="route-pill tabular">${esc(deal.origin)} → ${esc(deal.destination)}</span>
              <span class="region-pill">${esc(deal.region)}</span>
              <span class="deal-badge ${tierCls}">${esc(tierText)}</span>
            </div>
            <h3 class="deal-title">
              <a href="${esc(rootPrefix)}${esc(deal.slug)}/">${esc(deal.city_zh)} · ${esc(deal.destination_name)}</a>
            </h3>
          </div>
          <div class="deal-price-box tabular">
            <div class="deal-price">${esc(fmtTwd(deal.price))}</div>
            <div class="deal-mean">年均 ${esc(fmtTwd(deal.mean_price))} · ${esc(zLabel)}</div>
          </div>
        </div>
        <div class="deal-details tabular">
          <span>📅 ${esc(deal.outbound_date)} → ${esc(deal.return_date)}（${esc(deal.trip_days)} 天來回）</span>
          <span>📉 ${esc(savingText)}</span>
          <span>✈ 航空：${esc(airlineTxt)} · 轉機：${esc(stopsTxt)}</span>
        </div>
        <div class="deal-actions">
          <a class="btn btn-primary btn-sm" href="${esc(deal.booking_url)}" target="_blank" rel="noopener noreferrer">Google Flights 查票 ↗</a>
          <a class="btn btn-partner btn-sm" data-affiliate-partner="skyscanner" href="${esc(skyUrl)}" target="_blank" rel="sponsored noopener noreferrer">Skyscanner 合作比價 ↗</a>
          <a class="btn btn-partner btn-sm" data-affiliate-partner="tripcom" href="${esc(tripUrl)}" target="_blank" rel="sponsored noopener noreferrer">Trip.com 合作比價 ↗</a>
          <a class="btn btn-ghost btn-sm" href="${esc(rootPrefix)}${esc(deal.slug)}/">航線分析頁 →</a>
        </div>
      </article>
    `;
  }

  function applyDealFilters(resetCount) {
    if (resetCount) state.shownCount = PAGE_SIZE;

    const q = state.search.trim().toLowerCase();
    const tierRank = { steal: 0, great: 1, below_avg: 2, normal: 3 };

    const filtered = state.deals.filter((d) => {
      if (state.origin !== "ALL" && d.origin !== state.origin) return false;
      if (state.destination !== "ALL" && d.destination !== state.destination) return false;
      if (state.days !== "ALL" && String(d.trip_days) !== state.days) return false;
      if (state.tier === "steal" && d.deal_tier !== "steal") return false;
      if (state.tier === "great" && !["steal", "great"].includes(d.deal_tier)) return false;
      if (state.tier === "below_avg" && !["steal", "great", "below_avg"].includes(d.deal_tier)) return false;
      if (q) {
        const hay = `${d.origin} ${d.destination} ${d.destination_name} ${d.city_zh} ${d.city_en} ${d.region} ${d.outbound_date}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });

    filtered.sort((a, b) => {
      if (state.sort === "price_asc") {
        return a.price - b.price || a.outbound_date.localeCompare(b.outbound_date);
      }
      if (state.sort === "date_asc") {
        return a.outbound_date.localeCompare(b.outbound_date) || a.price - b.price;
      }
      if (state.sort === "discount_desc") {
        return (b.discount_pct || 0) - (a.discount_pct || 0) || a.price - b.price;
      }
      return (
        (tierRank[a.deal_tier] ?? 9) - (tierRank[b.deal_tier] ?? 9) ||
        (a.z_score ?? 0) - (b.z_score ?? 0) ||
        a.price - b.price
      );
    });

    state.filtered = filtered;
    renderFilteredDeals();
  }

  function renderFilteredDeals() {
    const listEl = document.getElementById("deals-list");
    const emptyEl = document.getElementById("deals-empty-state");
    const countEl = document.getElementById("deals-result-count");
    const summaryEl = document.getElementById("active-filter-summary");
    const moreBtn = document.getElementById("btn-load-more");
    if (!listEl || !emptyEl) return;

    const rootPrefix = document.body.dataset.root || "./";
    const visible = state.filtered.slice(0, state.shownCount);

    if (countEl) {
      countEl.textContent = `顯示 ${visible.length} / 符合 ${state.filtered.length} 筆（共 ${state.deals.length} 筆）`;
    }

    if (summaryEl) {
      const originLabel = state.origin === "ALL" ? "全部出發地" : `${state.origin} 出發`;
      const destLabel = state.destination === "ALL" ? "全部目的地" : `目的地 ${state.destination}`;
      const daysLabel = state.days === "ALL" ? "" : ` · ${state.days} 天`;
      summaryEl.textContent = `目前條件：${originLabel} · ${destLabel}${daysLabel}`;
    }

    if (state.filtered.length === 0) {
      listEl.innerHTML = "";
      emptyEl.classList.remove("hidden");
      if (moreBtn) moreBtn.classList.add("hidden");

      const originInfo = (state.catalog?.origins || []).find((o) => o.code === state.origin);
      const destInfo = (state.catalog?.destinations || []).find((d) => d.destination === state.destination);

      let title = "沒有符合目前篩選條件的優惠";
      let desc = "請嘗試放寬停留天數、折扣等級或清除關鍵字篩選。";

      if (state.origin !== "ALL" && originInfo && !originInfo.has_data) {
        title = `目前尚無 ${originInfo.code}（${originInfo.name_zh}）出發的票價資料`;
        desc = `本專案目前資料庫尚未納入 ${originInfo.code} 出發航線（0 筆實測紀錄），我們堅持不捏造票價。您可以先訂閱 ${originInfo.code} 降價提醒，或切換瀏覽 TPE（台北桃園）出發優惠。`;
      } else if (state.destination !== "ALL" && destInfo && !destInfo.qualifies) {
        title = `${destInfo.name}（${destInfo.destination}）目前資料尚缺`;
        desc = `${destInfo.reason}。目前無可供篩選的真實票價，歡迎改看其他熱門航線。`;
      }

      emptyEl.innerHTML = `
        <h3>${esc(title)}</h3>
        <p>${esc(desc)}</p>
        <div class="empty-state-actions">
          <button type="button" class="btn btn-primary btn-sm" id="empty-reset-btn">顯示全部最新優惠</button>
          <a class="btn btn-secondary btn-sm" href="#alerts">訂閱降價提醒</a>
        </div>
      `;
      const resetBtn = document.getElementById("empty-reset-btn");
      if (resetBtn) {
        resetBtn.addEventListener("click", resetAllFilters);
      }
      return;
    }

    emptyEl.classList.add("hidden");
    listEl.innerHTML = visible.map((d) => renderDealCard(d, rootPrefix)).join("");

    if (moreBtn) {
      if (state.filtered.length > state.shownCount) {
        moreBtn.classList.remove("hidden");
        moreBtn.textContent = `載入更多優惠（剩餘 ${state.filtered.length - state.shownCount} 筆）`;
      } else {
        moreBtn.classList.add("hidden");
      }
    }
  }

  function resetAllFilters() {
    state.origin = "ALL";
    state.destination = "ALL";
    state.days = "ALL";
    state.tier = "ALL";
    state.sort = "value";
    state.search = "";

    document.querySelectorAll("[data-filter-origin]").forEach((btn) => {
      const isAll = btn.getAttribute("data-filter-origin") === "ALL";
      btn.classList.toggle("active", isAll);
      btn.setAttribute("aria-pressed", String(isAll));
    });
    const setVal = (id, val) => {
      const node = document.getElementById(id);
      if (node) node.value = val;
    };
    setVal("filter-destination", "ALL");
    setVal("filter-days", "ALL");
    setVal("filter-tier", "ALL");
    setVal("filter-sort", "value");
    setVal("filter-search", "");
    applyDealFilters(true);
  }

  async function initHomeDealsExplorer() {
    if (document.body.dataset.page !== "home") return;
    const dealsUrl = document.body.dataset.dealsUrl || "./data/deals.json";

    try {
      const resp = await fetch(dealsUrl, { cache: "no-store" });
      if (resp.ok) {
        const data = await resp.json();
        state.catalog = data;
        state.deals = Array.isArray(data.deals) ? data.deals : [];
      }
    } catch (_) {
      // Keep static server-rendered cards if offline or blocked
    }

    document.querySelectorAll("[data-filter-origin]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const orig = btn.getAttribute("data-filter-origin") || "ALL";
        state.origin = orig;
        document.querySelectorAll("[data-filter-origin]").forEach((other) => {
          const active = other === btn;
          other.classList.toggle("active", active);
          other.setAttribute("aria-pressed", String(active));
        });
        applyDealFilters(true);
      });
    });

    const bindSelect = (id, key) => {
      const node = document.getElementById(id);
      if (!node) return;
      node.addEventListener("change", () => {
        state[key] = node.value;
        applyDealFilters(true);
      });
    };

    bindSelect("filter-destination", "destination");
    bindSelect("filter-days", "days");
    bindSelect("filter-tier", "tier");
    bindSelect("filter-sort", "sort");

    const searchInput = document.getElementById("filter-search");
    if (searchInput) {
      searchInput.addEventListener("input", () => {
        state.search = searchInput.value;
        applyDealFilters(true);
      });
    }

    const resetBtn = document.getElementById("btn-reset-filters");
    if (resetBtn) resetBtn.addEventListener("click", resetAllFilters);

    const moreBtn = document.getElementById("btn-load-more");
    if (moreBtn) {
      moreBtn.addEventListener("click", () => {
        state.shownCount += PAGE_SIZE;
        renderFilteredDeals();
      });
    }

    if (state.deals.length > 0) {
      applyDealFilters(true);
    }
  }

  function initDestinationDaysFilter() {
    if (document.body.dataset.page !== "destination") return;
    const container = document.getElementById("dest-days-filter");
    const tbody = document.getElementById("dest-quotes-body");
    const emptyMsg = document.getElementById("dest-table-empty");
    if (!container || !tbody) return;

    container.querySelectorAll("[data-dest-days]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const targetDays = btn.getAttribute("data-dest-days") || "ALL";
        container.querySelectorAll("[data-dest-days]").forEach((b) => {
          b.classList.toggle("active", b === btn);
        });
        let visibleCount = 0;
        tbody.querySelectorAll("tr[data-dest-row]").forEach((row) => {
          const match = targetDays === "ALL" || row.getAttribute("data-days") === targetDays;
          row.classList.toggle("hidden", !match);
          if (match) visibleCount += 1;
        });
        if (emptyMsg) emptyMsg.classList.toggle("hidden", visibleCount > 0);
      });
    });
  }

  function validateAlertForm(form) {
    const errors = {};
    const emailInput = form.querySelector('input[name="email"]');
    const maxPriceInput = form.querySelector('input[name="max_price"]');
    const consentInput = form.querySelector('input[name="consent"]');
    const originInputs = [...form.querySelectorAll('input[name="alert_origins"]:checked')];
    const destInputs = [...form.querySelectorAll('input[name="alert_destinations"]:checked')];
    const thresholdSelect = form.querySelector('select[name="threshold"]');

    const email = (emailInput?.value || "").trim();
    const emailPattern = /^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/;
    if (!email) {
      errors.email = "請輸入電子郵件地址。";
    } else if (!emailPattern.test(email)) {
      errors.email = "Email 格式不正確，請檢查後重試（例如 you@example.com）。";
    }

    if (originInputs.length === 0) {
      errors.origins = "請至少選擇 1 個出發機場（TPE / KHH / RMQ）。";
    }

    if (destInputs.length === 0) {
      errors.destinations = "請至少選擇 1 個想追蹤的目的地。";
    }

    let maxPrice = null;
    const rawMax = (maxPriceInput?.value || "").trim();
    if (rawMax !== "") {
      const parsed = Number(rawMax);
      if (!Number.isFinite(parsed) || parsed < 1500 || parsed > 200000) {
        errors.max_price = "預算上限請填入 NT$ 1,500 至 200,000 之間的數字。";
      } else {
        maxPrice = Math.round(parsed);
      }
    }

    if (!consentInput?.checked) {
      errors.consent = "請勾選同意隱私權聲明以完成降價提醒登記。";
    }

    return {
      valid: Object.keys(errors).length === 0,
      errors,
      payload: {
        email,
        origins: originInputs.map((i) => i.value),
        destinations: destInputs.map((i) => i.value),
        threshold: thresholdSelect?.value || "1sd",
        max_price: maxPrice,
        created_at: new Date().toISOString(),
      },
    };
  }

  function initAlertForms() {
    document.querySelectorAll("form[data-alert-form]").forEach((form) => {
      form.querySelectorAll("[data-alert-select]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const checkAll = btn.getAttribute("data-alert-select") === "all";
          form.querySelectorAll('input[name="alert_destinations"]').forEach((cb) => {
            cb.checked = checkAll;
          });
        });
      });

      form.addEventListener("submit", async (ev) => {
        ev.preventDefault();
        const result = validateAlertForm(form);

        // Clear previous errors
        form.querySelectorAll("[data-error-for]").forEach((el) => {
          el.textContent = "";
          el.classList.add("hidden");
        });
        form.querySelectorAll("[aria-invalid]").forEach((el) => el.removeAttribute("aria-invalid"));

        const statusEl = form.querySelector("[data-form-status]");
        if (!result.valid) {
          Object.entries(result.errors).forEach(([field, msg]) => {
            const errEl = form.querySelector(`[data-error-for="${field}"]`);
            if (errEl) {
              errEl.textContent = msg;
              errEl.classList.remove("hidden");
            }
            const input = form.querySelector(`[name="${field}"]`);
            if (input) input.setAttribute("aria-invalid", "true");
          });
          if (statusEl) {
            statusEl.textContent = "請先修正表單中標示紅字的欄位後再送出。";
            statusEl.className = "form-status err";
          }
          return;
        }

        const endpoint = (window.FLIGHT_SITE_CONFIG?.alerts?.endpoint || "").trim();
        if (endpoint) {
          try {
            const resp = await fetch(endpoint, {
              method: "POST",
              headers: { "Content-Type": "application/json", Accept: "application/json" },
              body: JSON.stringify(result.payload),
            });
            if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
            if (statusEl) {
              statusEl.innerHTML = `<strong>已成功登記降價提醒！</strong> 已為 <code>${esc(result.payload.email)}</code> 追蹤出發地 <strong>${esc(result.payload.origins.join(", "))}</strong> → 目的地 <strong>${esc(result.payload.destinations.join(", "))}</strong>。`;
              statusEl.className = "form-status ok";
            }
            return;
          } catch (err) {
            if (statusEl) {
              statusEl.textContent = `送出失敗（${err.message}），請稍後再試。`;
              statusEl.className = "form-status err";
            }
            return;
          }
        }

        // Local preview mode (no external service signed up yet)
        try {
          const existing = JSON.parse(localStorage.getItem(STORAGE_KEYS.alertSubscriptions) || "[]");
          existing.push(result.payload);
          localStorage.setItem(STORAGE_KEYS.alertSubscriptions, JSON.stringify(existing.slice(-20)));
        } catch (_) {}

        if (statusEl) {
          const budgetNote = result.payload.max_price ? `（預算上限 ${fmtTwd(result.payload.max_price)}）` : "";
          statusEl.innerHTML =
            `<strong>表單驗證通過，已於本機預覽模式暫存您的追蹤清單！</strong><br />` +
            `Email：<code>${esc(result.payload.email)}</code> ｜ 出發地：<strong>${esc(result.payload.origins.join(" / "))}</strong> ｜ 追蹤目的地：<strong>${esc(result.payload.destinations.join(", "))}</strong>${esc(budgetNote)}。<br />` +
            `<small>註：目前為上線前預覽環境，尚未串接外部寄信服務；站長於正式上線設定 <code>site-config.js</code> 的表單端點後即可啟用自動寄信通知。</small>`;
          statusEl.className = "form-status ok";
        }
      });
    });
  }

  document.addEventListener("DOMContentLoaded", () => {
    initTheme();
    hydrateAffiliateLinks(document);
    initHomeDealsExplorer();
    initDestinationDaysFilter();
    initAlertForms();
  });
})();
