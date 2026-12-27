(function () {
  "use strict";

  const THEME_KEY = "jobtracker_theme";
  const SAVED_KEY = "jobtracker_saved_jobs_v1";
  const UNKNOWN_VALS = new Set(["", "উল্লেখ নেই", "N/A", "n/a", "-", "null", "None"]);

  const state = {
    summaries: { days: {} },
    status: { tags: [], sites: [] },
    selectedDate: "",
    selectedSession: "Morning",
    selectedTag: "ALL",
    onlySaved: false,
    searchQuery: "",
    savedIds: loadSavedSet(),
    deferredInstallPrompt: null,
  };

  const els = {
    metaTheme: document.getElementById("meta-theme-color"),
    statusToggle: document.getElementById("status-toggle"),
    statusDot: document.getElementById("status-dot"),
    statusPillText: document.getElementById("status-pill-text"),
    statusPanel: document.getElementById("status-panel"),
    statusClose: document.getElementById("status-close"),
    statusSiteList: document.getElementById("status-site-list"),
    statusMetaFooter: document.getElementById("status-meta-footer"),
    installBtn: document.getElementById("install-btn"),
    refreshBtn: document.getElementById("refresh-btn"),
    themeToggle: document.getElementById("theme-toggle"),
    lastUpdatedText: document.getElementById("last-updated-text"),
    aiStatusNote: document.getElementById("ai-status-note"),
    tabMorning: document.getElementById("tab-morning"),
    tabAfternoon: document.getElementById("tab-afternoon"),
    countMorning: document.getElementById("count-morning"),
    countAfternoon: document.getElementById("count-afternoon"),
    dateSelect: document.getElementById("date-select"),
    searchInput: document.getElementById("search-input"),
    searchClear: document.getElementById("search-clear"),
    tagChips: document.getElementById("tag-chips"),
    overviewCard: document.getElementById("overview-card"),
    overviewTitle: document.getElementById("overview-title"),
    overviewText: document.getElementById("overview-text"),
    resultsSummary: document.getElementById("results-summary"),
    jobsGrid: document.getElementById("jobs-grid"),
    emptyState: document.getElementById("empty-state"),
    emptyTitle: document.getElementById("empty-title"),
    emptyDesc: document.getElementById("empty-desc"),
    emptyResetBtn: document.getElementById("empty-reset-btn"),
  };

  function getTodayIST() {
    try {
      const parts = new Intl.DateTimeFormat("en-CA", {
        timeZone: "Asia/Kolkata",
        year: "numeric",
        month: "2-digit",
        day: "2-digit",
      }).formatToParts(new Date());
      const map = Object.fromEntries(parts.map((p) => [p.type, p.value]));
      return `${map.year}-${map.month}-${map.day}`;
    } catch (_) {
      return new Date().toISOString().slice(0, 10);
    }
  }

  function getDefaultSessionIST() {
    const params = new URLSearchParams(window.location.search);
    const paramSession = params.get("session");
    if (paramSession === "Morning" || paramSession === "Afternoon") {
      return paramSession;
    }
    try {
      const hourStr = new Intl.DateTimeFormat("en-GB", {
        timeZone: "Asia/Kolkata",
        hour: "2-digit",
        hour12: false,
      }).format(new Date());
      const hour = Number.parseInt(hourStr, 10);
      return hour >= 13 ? "Afternoon" : "Morning";
    } catch (_) {
      return "Morning";
    }
  }

  function loadSavedSet() {
    try {
      const raw = localStorage.getItem(SAVED_KEY);
      const parsed = raw ? JSON.parse(raw) : [];
      return new Set(Array.isArray(parsed) ? parsed : []);
    } catch (_) {
      return new Set();
    }
  }

  function persistSavedSet() {
    try {
      localStorage.setItem(SAVED_KEY, JSON.stringify(Array.from(state.savedIds)));
    } catch (_) {}
  }

  function isSafeHttpUrl(url) {
    if (!url || typeof url !== "string") return false;
    try {
      const parsed = new URL(url, window.location.href);
      return parsed.protocol === "http:" || parsed.protocol === "https:";
    } catch (_) {
      return false;
    }
  }

  function isKnownValue(val) {
    return typeof val === "string" && !UNKNOWN_VALS.has(val.trim());
  }

  function formatDateLabel(dateStr, todayIst) {
    if (!dateStr) return "";
    let pretty = dateStr;
    try {
      const dt = new Date(`${dateStr}T00:00:00+05:30`);
      pretty = new Intl.DateTimeFormat("bn-IN", {
        day: "numeric",
        month: "short",
        year: "numeric",
      }).format(dt);
    } catch (_) {}
    if (dateStr === todayIst) return `আজ (${pretty})`;
    return pretty;
  }

  function clearEl(el) {
    while (el.firstChild) el.removeChild(el.firstChild);
  }

  function makeEl(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = text;
    return node;
  }

  function applyTheme(theme) {
    document.documentElement.setAttribute("data-theme", theme);
    if (els.metaTheme) {
      els.metaTheme.setAttribute("content", theme === "dark" ? "#0F1419" : "#0F5257");
    }
    try {
      localStorage.setItem(THEME_KEY, theme);
    } catch (_) {}
  }

  async function fetchJsonFresh(url) {
    const resp = await fetch(url, { cache: "no-store" });
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    return resp.json();
  }

  async function loadData(showSpin) {
    if (showSpin) els.refreshBtn.classList.add("spinning");
    try {
      const [summariesRes, statusRes] = await Promise.allSettled([
        fetchJsonFresh("./data/summaries.json"),
        fetchJsonFresh("./data/status.json"),
      ]);

      if (summariesRes.status === "fulfilled" && summariesRes.value && typeof summariesRes.value === "object") {
        state.summaries = summariesRes.value;
      }
      if (statusRes.status === "fulfilled" && statusRes.value && typeof statusRes.value === "object") {
        state.status = statusRes.value;
      }

      const todayIst = getTodayIST();
      const days = state.summaries.days || {};
      const availableDates = Object.keys(days).sort((a, b) => b.localeCompare(a));

      if (!state.selectedDate || (state.selectedDate !== todayIst && !availableDates.includes(state.selectedDate))) {
        if (days[todayIst]) {
          state.selectedDate = todayIst;
        } else if (availableDates.length > 0) {
          state.selectedDate = availableDates[0];
        } else {
          state.selectedDate = todayIst;
        }
      }

      // If selected date only has one session populated, pick it smoothly on initial load.
      if (!showSpin && days[state.selectedDate]) {
        const dayObj = days[state.selectedDate];
        const params = new URLSearchParams(window.location.search);
        if (!params.get("session")) {
          const curHas = dayObj[state.selectedSession] && (dayObj[state.selectedSession].jobs || []).length > 0;
          const other = state.selectedSession === "Morning" ? "Afternoon" : "Morning";
          const otherHas = dayObj[other] && (dayObj[other].jobs || []).length > 0;
          if (!curHas && otherHas) {
            state.selectedSession = other;
          }
        }
      }

      renderStatus();
      renderDateOptions(availableDates, todayIst);
      renderTagChips();
      renderContent();
    } finally {
      if (showSpin) {
        setTimeout(() => els.refreshBtn.classList.remove("spinning"), 350);
      }
    }
  }

  function renderStatus() {
    const st = state.status || {};
    const sites = Array.isArray(st.sites) ? st.sites : [];
    const okCount = sites.filter((s) => s.status === "ok").length;
    const errCount = sites.filter((s) => s.status === "error").length;
    const pendingCount = sites.filter((s) => s.status === "pending").length;
    const total = sites.length;

    els.statusDot.className = "status-dot";
    if (total === 0 || pendingCount === total) {
      els.statusDot.classList.add("warn");
      els.statusPillText.textContent = `${total}টি সাইট অপেক্ষায়`;
    } else if (errCount > 0) {
      els.statusDot.classList.add("err");
      els.statusPillText.textContent = `${okCount}/${total} সক্রিয় (${errCount} ত্রুটি)`;
    } else if (okCount === total) {
      els.statusDot.classList.add("ok");
      els.statusPillText.textContent = `${okCount}/${total} সাইট সক্রিয়`;
    } else {
      els.statusDot.classList.add("warn");
      els.statusPillText.textContent = `${okCount}/${total} সাইট ঠিক আছে`;
    }

    const updated = st.last_updated_ist || state.summaries.last_updated_ist || "";
    els.lastUpdatedText.textContent = updated
      ? `সর্বশেষ আপডেট: ${updated}`
      : "সর্বশেষ আপডেট: এখনো প্রথম রান হয়নি";

    if (st.ai_status === "missing_api_key") {
      els.aiStatusNote.textContent = "GEMINI_API_KEY সেট করা নেই — GitHub Secrets-এ যোগ করুন";
    } else if (st.ai_status === "error" || st.ai_status === "partial") {
      els.aiStatusNote.textContent = "AI সারসংক্ষেপে আংশিক সমস্যা হয়েছে (বিস্তারিত স্ট্যাটাসে)";
    } else {
      els.aiStatusNote.textContent = "";
    }

    clearEl(els.statusSiteList);
    const statusLabels = {
      ok: "ঠিক আছে",
      partial: "আংশিক",
      empty: "খালি",
      pending: "অপেক্ষায়",
      error: "ত্রুটি",
    };

    sites.forEach((site) => {
      const card = makeEl("div", "status-site-card");
      const top = makeEl("div", "status-site-top");
      top.appendChild(makeEl("span", "status-site-name", site.name || site.id || "সাইট"));
      const badgeCls = ["ok", "partial", "empty", "pending", "error"].includes(site.status)
        ? site.status
        : "pending";
      top.appendChild(
        makeEl("span", `status-badge ${badgeCls}`, statusLabels[badgeCls] || site.status)
      );
      card.appendChild(top);

      const meta = `ট্যাগ: ${site.tag || "—"} • সংগ্রহ: ${site.fetched_count ?? 0} • নতুন: ${site.new_count ?? 0}`;
      card.appendChild(makeEl("div", "status-site-meta", meta));
      if (site.error) {
        card.appendChild(makeEl("div", "status-site-error", String(site.error)));
      }
      els.statusSiteList.appendChild(card);
    });

    clearEl(els.statusMetaFooter);
    const footerParts = [
      `শেষ সেশন: ${st.session === "Afternoon" ? "বিকেল (Afternoon)" : "সকাল (Morning)"}`,
      `নতুন বিজ্ঞপ্তি: ${st.new_count ?? 0}টি`,
      `AI স্ট্যাটাস: ${st.ai_status || "idle"}`,
      `নোটিফিকেশন: ${st.notification_status || "disabled"}`,
    ];
    footerParts.forEach((txt) => els.statusMetaFooter.appendChild(makeEl("span", "", txt)));
    if (st.ai_error) {
      els.statusMetaFooter.appendChild(
        makeEl("span", "status-site-error", `AI বার্তা: ${st.ai_error}`)
      );
    }
  }

  function renderDateOptions(availableDates, todayIst) {
    clearEl(els.dateSelect);
    const dates = availableDates.slice();
    if (!dates.includes(todayIst)) {
      dates.unshift(todayIst);
    }
    dates.forEach((d) => {
      const opt = document.createElement("option");
      opt.value = d;
      opt.textContent = formatDateLabel(d, todayIst);
      if (d === state.selectedDate) opt.selected = true;
      els.dateSelect.appendChild(opt);
    });
  }

  function collectAllTags() {
    const tags = [];
    const seen = new Set();

    const add = (t) => {
      const clean = typeof t === "string" ? t.trim() : "";
      if (clean && !seen.has(clean)) {
        seen.add(clean);
        tags.push(clean);
      }
    };

    // Primary source: active tags exported from root config.json into status.json
    (Array.isArray(state.status.tags) ? state.status.tags : []).forEach(add);

    // Keep older archived tags visible if any retained job still carries them
    const days = state.summaries.days || {};
    Object.values(days).forEach((dayObj) => {
      ["Morning", "Afternoon"].forEach((sess) => {
        const jobs = (dayObj && dayObj[sess] && dayObj[sess].jobs) || [];
        jobs.forEach((j) => add(j.tag));
      });
    });

    return tags;
  }

  function renderTagChips() {
    clearEl(els.tagChips);
    const tags = collectAllTags();

    const allBtn = makeEl("button", `chip${state.selectedTag === "ALL" && !state.onlySaved ? " active" : ""}`, "সব");
    allBtn.type = "button";
    allBtn.addEventListener("click", () => {
      state.selectedTag = "ALL";
      state.onlySaved = false;
      renderTagChips();
      renderContent();
    });
    els.tagChips.appendChild(allBtn);

    tags.forEach((tag) => {
      const btn = makeEl("button", `chip${state.selectedTag === tag && !state.onlySaved ? " active" : ""}`, tag);
      btn.type = "button";
      btn.addEventListener("click", () => {
        state.selectedTag = tag;
        state.onlySaved = false;
        renderTagChips();
        renderContent();
      });
      els.tagChips.appendChild(btn);
    });

    const savedBtn = makeEl(
      "button",
      `chip chip-saved${state.onlySaved ? " active" : ""}`,
      `সংরক্ষিত (${state.savedIds.size})`
    );
    savedBtn.type = "button";
    savedBtn.addEventListener("click", () => {
      state.onlySaved = !state.onlySaved;
      if (state.onlySaved) state.selectedTag = "ALL";
      renderTagChips();
      renderContent();
    });
    els.tagChips.appendChild(savedBtn);
  }

  function getSessionBucket(dateStr, sessionName) {
    const days = state.summaries.days || {};
    const dayObj = days[dateStr];
    if (!dayObj || !dayObj[sessionName]) {
      return { jobs: [], session_overview: "", updated_at_ist: "" };
    }
    const bucket = dayObj[sessionName];
    return {
      jobs: Array.isArray(bucket.jobs) ? bucket.jobs : [],
      session_overview: typeof bucket.session_overview === "string" ? bucket.session_overview : "",
      updated_at_ist: bucket.updated_at_ist || "",
    };
  }

  function matchesSearch(job, query) {
    if (!query) return true;
    const haystack = [
      job.title_bn,
      job.organization,
      job.qualification,
      job.location,
      job.vacancies,
      job.last_date,
      job.tag,
      job.source_name,
      Array.isArray(job.key_points_bn) ? job.key_points_bn.join(" ") : "",
    ]
      .filter(Boolean)
      .join(" ")
      .toLowerCase();
    return haystack.includes(query);
  }

  function renderJobCard(job) {
    const id = job.id || job.url || "";
    const isSaved = state.savedIds.has(id);

    const card = makeEl("article", `job-card${isSaved ? " is-saved" : ""}`);

    const top = makeEl("div", "card-top");
    const orgWrap = makeEl("div", "card-org-wrap");
    orgWrap.appendChild(makeEl("div", "card-org", isKnownValue(job.organization) ? job.organization : "সরকারি সংস্থা"));
    if (job.tag) {
      orgWrap.appendChild(makeEl("span", "card-tag", job.tag));
    }
    top.appendChild(orgWrap);

    const saveLabel = makeEl("label", `save-label${isSaved ? " checked" : ""}`);
    const checkbox = document.createElement("input");
    checkbox.type = "checkbox";
    checkbox.checked = isSaved;
    checkbox.setAttribute("aria-label", "দেখা হয়েছে বা সংরক্ষণ করুন");
    const saveText = makeEl("span", "", isSaved ? "দেখা হয়েছে" : "Save / দেখা");
    checkbox.addEventListener("change", () => {
      if (checkbox.checked) {
        state.savedIds.add(id);
        card.classList.add("is-saved");
        saveLabel.classList.add("checked");
        saveText.textContent = "দেখা হয়েছে";
      } else {
        state.savedIds.delete(id);
        card.classList.remove("is-saved");
        saveLabel.classList.remove("checked");
        saveText.textContent = "Save / দেখা";
      }
      persistSavedSet();
      renderTagChips();
      if (state.onlySaved) renderContent();
    });
    saveLabel.appendChild(checkbox);
    saveLabel.appendChild(saveText);
    top.appendChild(saveLabel);
    card.appendChild(top);

    card.appendChild(makeEl("h3", "card-title", job.title_bn || "নতুন সরকারি চাকরির বিজ্ঞপ্তি"));

    const pills = makeEl("div", "meta-pills");
    const qualVal = isKnownValue(job.qualification) ? job.qualification : "উল্লেখ নেই";
    pills.appendChild(makeEl("span", "pill pill-qual", `যোগ্যতা: ${qualVal}`));

    if (isKnownValue(job.vacancies)) {
      pills.appendChild(makeEl("span", "pill", `শূন্যপদ: ${job.vacancies}`));
    }
    if (isKnownValue(job.location)) {
      pills.appendChild(makeEl("span", "pill", `স্থান: ${job.location}`));
    }
    const lastDateVal = isKnownValue(job.last_date) ? job.last_date : "উল্লেখ নেই";
    pills.appendChild(makeEl("span", "pill pill-deadline", `শেষ তারিখ: ${lastDateVal}`));
    card.appendChild(pills);

    if (Array.isArray(job.key_points_bn) && job.key_points_bn.length > 0) {
      const ul = makeEl("ul", "card-bullets");
      job.key_points_bn.forEach((pt) => {
        if (typeof pt === "string" && pt.trim()) {
          ul.appendChild(makeEl("li", "", pt.trim()));
        }
      });
      card.appendChild(ul);
    }

    const footer = makeEl("div", "card-footer");
    const srcParts = [];
    if (job.source_name) srcParts.push(job.source_name);
    if (job.posted_date) srcParts.push(job.posted_date);
    footer.appendChild(makeEl("span", "card-source", srcParts.join(" • ")));

    if (isSafeHttpUrl(job.url)) {
      const link = makeEl("a", "btn-view", "বিস্তারিত দেখুন ↗");
      link.href = job.url;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      footer.appendChild(link);
    }
    card.appendChild(footer);

    return card;
  }

  function renderContent() {
    const morning = getSessionBucket(state.selectedDate, "Morning");
    const afternoon = getSessionBucket(state.selectedDate, "Afternoon");

    els.countMorning.textContent = String(morning.jobs.length);
    els.countAfternoon.textContent = String(afternoon.jobs.length);

    const isMorning = state.selectedSession === "Morning";
    els.tabMorning.classList.toggle("active", isMorning);
    els.tabMorning.setAttribute("aria-selected", String(isMorning));
    els.tabAfternoon.classList.toggle("active", !isMorning);
    els.tabAfternoon.setAttribute("aria-selected", String(!isMorning));

    const activeBucket = isMorning ? morning : afternoon;

    if (activeBucket.session_overview) {
      els.overviewCard.hidden = false;
      els.overviewTitle.textContent = isMorning
        ? "সকালের আপডেটের মূল চিত্র"
        : "বিকেলের আপডেটের মূল চিত্র";
      els.overviewText.textContent = activeBucket.session_overview;
    } else {
      els.overviewCard.hidden = true;
    }

    const q = state.searchQuery.trim().toLowerCase();
    const filtered = activeBucket.jobs.filter((job) => {
      const id = job.id || job.url || "";
      if (state.onlySaved && !state.savedIds.has(id)) return false;
      if (!state.onlySaved && state.selectedTag !== "ALL" && job.tag !== state.selectedTag) return false;
      return matchesSearch(job, q);
    });

    clearEl(els.jobsGrid);

    const hasFilters = state.onlySaved || state.selectedTag !== "ALL" || Boolean(q);
    if (activeBucket.jobs.length > 0) {
      els.resultsSummary.textContent = hasFilters
        ? `${activeBucket.jobs.length}টির মধ্যে ${filtered.length}টি বিজ্ঞপ্তি দেখানো হচ্ছে`
        : `মোট ${activeBucket.jobs.length}টি নতুন বিজ্ঞপ্তি`;
    } else {
      els.resultsSummary.textContent = "";
    }

    if (filtered.length === 0) {
      els.emptyState.hidden = false;
      if (activeBucket.jobs.length === 0) {
        const hasAnyDays = Object.keys(state.summaries.days || {}).length > 0;
        els.emptyTitle.textContent = hasAnyDays
          ? "এই সেশনে কোনো নতুন বিজ্ঞপ্তি নেই"
          : "প্রথম আপডেটের অপেক্ষায় রয়েছে";
        els.emptyDesc.textContent = hasAnyDays
          ? "অন্য সেশন (সকাল/বিকেল) বা তারিখ বেছে দেখুন। স্বয়ংক্রিয় আপডেট প্রতিদিন সকাল ৮:৩০ ও বিকেল ৫:৩০ (IST)-এ চলে।"
          : "GitHub Actions-এ প্রথম রান শেষ হলে অথবা সকাল ৮:৩০ / বিকেল ৫:৩০ (IST)-এ স্বয়ংক্রিয়ভাবে এখানে বাংলায় চাকরির সারসংক্ষেপ চলে আসবে।";
        els.emptyResetBtn.hidden = true;
      } else {
        els.emptyTitle.textContent = "ফিল্টারের সাথে কোনো বিজ্ঞপ্তি মেলেনি";
        els.emptyDesc.textContent = "অন্য কীওয়ার্ড বা 'সব' ট্যাগ বেছে আবার চেষ্টা করুন।";
        els.emptyResetBtn.hidden = false;
      }
      return;
    }

    els.emptyState.hidden = true;
    filtered.forEach((job) => els.jobsGrid.appendChild(renderJobCard(job)));
  }

  function bindEvents() {
    els.themeToggle.addEventListener("click", () => {
      const current = document.documentElement.getAttribute("data-theme") || "light";
      applyTheme(current === "dark" ? "light" : "dark");
    });

    els.refreshBtn.addEventListener("click", () => loadData(true));

    const togglePanel = (forceOpen) => {
      const willOpen = typeof forceOpen === "boolean" ? forceOpen : els.statusPanel.hidden;
      els.statusPanel.hidden = !willOpen;
      els.statusToggle.setAttribute("aria-expanded", String(willOpen));
    };

    els.statusToggle.addEventListener("click", () => togglePanel());
    els.statusClose.addEventListener("click", () => togglePanel(false));

    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && !els.statusPanel.hidden) togglePanel(false);
    });

    els.tabMorning.addEventListener("click", () => {
      state.selectedSession = "Morning";
      renderContent();
    });

    els.tabAfternoon.addEventListener("click", () => {
      state.selectedSession = "Afternoon";
      renderContent();
    });

    els.dateSelect.addEventListener("change", () => {
      state.selectedDate = els.dateSelect.value;
      renderContent();
    });

    els.searchInput.addEventListener("input", () => {
      state.searchQuery = els.searchInput.value;
      els.searchClear.hidden = !state.searchQuery;
      renderContent();
    });

    els.searchClear.addEventListener("click", () => {
      state.searchQuery = "";
      els.searchInput.value = "";
      els.searchClear.hidden = true;
      els.searchInput.focus();
      renderContent();
    });

    els.emptyResetBtn.addEventListener("click", () => {
      state.selectedTag = "ALL";
      state.onlySaved = false;
      state.searchQuery = "";
      els.searchInput.value = "";
      els.searchClear.hidden = true;
      renderTagChips();
      renderContent();
    });

    // Install prompt for Windows/Mac Taskbar and Android Chrome
    window.addEventListener("beforeinstallprompt", (event) => {
      event.preventDefault();
      state.deferredInstallPrompt = event;
      els.installBtn.hidden = false;
    });

    els.installBtn.addEventListener("click", async () => {
      if (!state.deferredInstallPrompt) return;
      state.deferredInstallPrompt.prompt();
      try {
        await state.deferredInstallPrompt.userChoice;
      } catch (_) {}
      state.deferredInstallPrompt = null;
      els.installBtn.hidden = true;
    });

    window.addEventListener("appinstalled", () => {
      els.installBtn.hidden = true;
      state.deferredInstallPrompt = null;
    });
  }

  function registerServiceWorker() {
    if ("serviceWorker" in navigator) {
      navigator.serviceWorker.register("./sw.js").catch(() => {});
    }
  }

  state.selectedSession = getDefaultSessionIST();
  bindEvents();
  registerServiceWorker();
  loadData(false);
})();
