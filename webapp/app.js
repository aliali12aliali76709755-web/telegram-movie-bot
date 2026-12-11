(function () {
  "use strict";

  const tg = window.Telegram && window.Telegram.WebApp ? window.Telegram.WebApp : null;

  const state = {
    view: "home",
    authChecked: false,
    sessionToken: null,
    user: null, // { id, first_name, username, role, permissions, is_admin }
    preferences: { language: "ar", theme: "dark", notifications_enabled: 1 },
    libraryIds: { favorites: [], watchlist: [] },
    featured: [],
    heroIdx: 0,
    heroTimer: null,
    explore: {
      items: [],
      page: 1,
      limit: 24,
      total: 0,
      hasMore: true,
      loading: false,
      reqSeq: 0,
      abortCtrl: null,
      query: "",
      type: "all",
      genre: "الكل",
      year: "",
      sort: "featured",
    },
    librarySubTab: "favorite",
    adminSubTab: "content",
    currentModalItem: null,
    currentPlayingMediaId: null,
    currentEpisodes: [],
    currentSeason: null,
    lastProgressSaveTs: 0,
    playerSpeedIdx: 1,
    speeds: [0.75, 1.0, 1.25, 1.5, 2.0],
    controlsHideTimer: null,
    centerHideTimer: null,
    lastHoverRevealTs: 0,
    isSeeking: false,
    pendingSeekPct: null,
    playbackSeq: 0,
    iconsBooted: false,
  };

  function cleanDisplayTitle(str) {
    if (!str) return "";
    let s = String(str);
    s = s.replace(/[\u{1F3AC}\u{1F4FA}\u{1F37F}\u{2728}\u{1F525}\u{1F31F}\u{1F4E2}]/gu, " ");
    s = s.replace(/\*\*|__|~~|`/g, "");
    s = s.replace(/https?:\/\/\S+/gi, " ");
    s = s.replace(/@[A-Za-z0-9_]{3,}/g, " ");
    s = s.replace(/\b(?:FaselHD|MyCima|WeCima|EgyBest|ArabSeed|Akwam|Cima4u|CimaNow|Shahed4u)\b/gi, " ");
    s = s.replace(/^(?:مشاهدة|تحميل|فيلم|فلم|مسلسل)\s*[:\-–|]\s*/i, "");
    s = s.replace(/\s*\|\s*(?:فاصل\s*إعلاني|ويسيما|ماي\s*سيما|عرب\s*سيد|ايجي\s*بست|حصريا).*$/i, "");
    s = s.replace(/\s+/g, " ").trim();
    s = s.replace(/\((\d{4})$/, "($1)");
    return s;
  }

  function hasLatinText(str) {
    return /[A-Za-z]/.test(str || "");
  }

  function resolveBilingualTitles(m) {
    const t = cleanDisplayTitle(m?.title || m?.series_title || "");
    const ar = cleanDisplayTitle(m?.arabic_title || "");
    let primary = t || ar || "بدون عنوان";
    let secondary = "";
    if (ar && hasLatinText(t) && ar.toLowerCase() !== t.toLowerCase()) {
      primary = t;
      secondary = ar;
    } else if (hasLatinText(ar) && !hasLatinText(t) && t) {
      primary = ar;
      secondary = t;
    } else if (ar && ar !== primary) {
      secondary = ar;
    }
    return { primary, secondary };
  }

  function dedupeMediaList(items) {
    if (!Array.isArray(items)) return [];
    const out = [];
    const seen = new Set();
    for (const m of items) {
      if (!m) continue;
      const isSer = Number(m.is_series) === 1;
      const key = m.tmdb_id
        ? `${isSer ? "S" : "M"}:${m.tmdb_id}`
        : `${isSer ? "S" : "M"}:${cleanDisplayTitle(m.series_title || m.title || "").replace(/\(\d{4}\)?/g, "").toLowerCase().trim()}:${m.release_year || ""}`;
      if (seen.has(key)) continue;
      seen.add(key);
      out.push(m);
    }
    return out;
  }

  function cleanDisplayDescription(str) {
    if (!str) return "";
    let s = String(str);
    s = s.replace(/https?:\/\/\S+/gi, " ");
    s = s.replace(/(?:https?:\/\/)?(?:t\.me|telegram\.me|\.me|me)\/\S+/gi, " ");
    s = s.replace(/@[A-Za-z0-9_]{3,}/g, " ");
    s = s.replace(/(?:لمشاهدة\s+أحدث\s+الأفلام|للمزيد\s+من\s+الأفلام|تابعونا\s+على|اشترك\s+في\s+القناة|حصريا\s+على\s+موقع)[^.\n]*/gi, " ");
    s = s.replace(/\b(?:FaselHD|MyCima|WeCima|EgyBest|ArabSeed|Akwam|Cima4u|CimaNow)\b/gi, " ");
    s = s.replace(/\*\*|__|~~|`/g, "");
    return s.replace(/\s+/g, " ").trim();
  }

  function getCastInitials(name) {
    const clean = String(name || "").trim();
    if (!clean) return "★";
    const parts = clean.split(/\s+/).filter(Boolean);
    if (parts.length >= 2) {
      return (parts[0].charAt(0) + parts[1].charAt(0)).toUpperCase();
    }
    return clean.slice(0, 2).toUpperCase();
  }

  function escapeHtml(str) {
    if (str === null || str === undefined) return "";
    return String(str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function safeUrl(url) {
    if (!url || typeof url !== "string") return "";
    const trimmed = url.trim();
    if (/^https:\/\//i.test(trimmed) || trimmed.startsWith("/")) return trimmed;
    return "";
  }

  function haptic(type = "light") {
    try {
      if (tg && tg.HapticFeedback) {
        tg.HapticFeedback.impactOccurred(type);
      }
    } catch (_) {}
  }

  function refreshIcons(force = false) {
    if (!force && state.iconsBooted) return;
    if (window.lucide && typeof window.lucide.createIcons === "function") {
      window.lucide.createIcons();
      state.iconsBooted = true;
    }
  }

  function showNotice(text, actionLabel = "", actionFn = null) {
    const bar = document.getElementById("globalNoticeBanner");
    const txt = document.getElementById("globalNoticeText");
    const btn = document.getElementById("globalNoticeActionBtn");
    if (!bar || !txt) return;
    txt.textContent = text;
    bar.classList.remove("hidden");
    if (btn && actionLabel && actionFn) {
      btn.textContent = actionLabel;
      btn.classList.remove("hidden");
      btn.onclick = actionFn;
    } else if (btn) {
      btn.classList.add("hidden");
    }
  }

  function hideNotice() {
    document.getElementById("globalNoticeBanner")?.classList.add("hidden");
  }

  async function apiFetch(url, opts = {}) {
    const headers = Object.assign({}, opts.headers || {});
    if (state.sessionToken) {
      headers["Authorization"] = `Bearer ${state.sessionToken}`;
    }
    if (opts.body && typeof opts.body === "object" && !(opts.body instanceof FormData)) {
      headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(opts.body);
    }
    const timeoutMs = Number(opts.timeoutMs || 15000);
    const timeoutCtrl = typeof AbortController !== "undefined" ? new AbortController() : null;
    const callerSignal = opts.signal;
    let onCallerAbort = null;
    if (timeoutCtrl && callerSignal) {
      if (callerSignal.aborted) {
        timeoutCtrl.abort(callerSignal.reason);
      } else {
        onCallerAbort = () => timeoutCtrl.abort(callerSignal.reason);
        callerSignal.addEventListener("abort", onCallerAbort, { once: true });
      }
    }
    const timer = timeoutCtrl ? setTimeout(() => timeoutCtrl.abort(), timeoutMs) : null;
    let resp;
    try {
      resp = await fetch(url, {
        ...opts,
        headers,
        credentials: "same-origin",
        signal: timeoutCtrl ? timeoutCtrl.signal : callerSignal,
      });
    } finally {
      if (timer) clearTimeout(timer);
      if (callerSignal && onCallerAbort) {
        callerSignal.removeEventListener("abort", onCallerAbort);
      }
    }
    const data = await resp.json().catch((err) => {
      console.error("apiFetch json error:", url, err);
      return { status: "error", message: "استجابة غير متوقعة" };
    });
    if (resp.status === 401 && data.code === "INVALID_OR_EXPIRED_SESSION") {
      state.user = null;
      state.sessionToken = null;
    }
    return { ok: resp.ok, status: resp.status, data };
  }

  // ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  // 1. TELEGRAM WEBAPP INIT & SERVER AUTH
  // ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  function lockToTelegramOnly(reason = "") {
    state.user = null;
    state.sessionToken = null;
    state.authChecked = true;
    document.getElementById("appHeader")?.classList.add("hidden");
    document.getElementById("appMain")?.classList.add("hidden");
    document.getElementById("bottomDock")?.classList.add("hidden");
    document.getElementById("movieModal")?.classList.add("hidden");
    const gate = document.getElementById("telegramOnlyGate");
    if (gate) {
      gate.classList.remove("hidden");
      gate.classList.add("flex");
      const reasonEl = document.getElementById("telegramOnlyGateReason");
      if (reasonEl && reason) reasonEl.textContent = reason;
    }
    return false;
  }

  function unlockTelegramApp() {
    const gate = document.getElementById("telegramOnlyGate");
    if (gate) {
      gate.classList.add("hidden");
      gate.classList.remove("flex");
    }
    document.getElementById("appHeader")?.classList.remove("hidden");
    document.getElementById("appMain")?.classList.remove("hidden");
    document.getElementById("bottomDock")?.classList.remove("hidden");
  }

  async function initTelegramAndAuth() {
    if (tg) {
      try {
        tg.ready();
        tg.expand();
        if (tg.setHeaderColor) tg.setHeaderColor("#090b10");
        if (tg.setBackgroundColor) tg.setBackgroundColor("#090b10");
        if (tg.BackButton) {
          tg.BackButton.onClick(() => {
            const modal = document.getElementById("movieModal");
            if (modal && !modal.classList.contains("hidden")) {
              closeModal();
            } else if (state.view !== "home") {
              switchView("home");
            }
          });
        }
      } catch (_) {}
    }

    const initData = tg && tg.initData ? tg.initData : "";
    if (!initData) {
      return lockToTelegramOnly("افتح التطبيق المصغر من داخل بوت تليجرام فقط — التصفح والمشاهدة خارج تليجرام غير متاحين.");
    }

    try {
      const res = await apiFetch("/api/auth/telegram", {
        method: "POST",
        body: { init_data: initData },
      });
      if (res.ok && res.data.status === "success") {
        state.sessionToken = res.data.token;
        state.user = res.data.user;
        state.preferences = res.data.preferences || state.preferences;
        state.libraryIds = res.data.library_ids || state.libraryIds;
        state.authChecked = true;
        unlockTelegramApp();
        handleDeepLink(res.data.start_param);
        renderAccountView();
        loadContinueWatchingHome();
        loadNotifications();
        return true;
      }
      return lockToTelegramOnly(res.data?.message || "تعذر التحقق من جلسة تليجرام. أعد فتح التطبيق من داخل البوت.");
    } catch (_) {
      return lockToTelegramOnly("تعذر الاتصال بالخادم للتحقق من جلسة تليجرام. حاول مرة أخرى من داخل البوت.");
    }
  }

  function handleDeepLink(startParam) {
    const qs = new URLSearchParams(window.location.search);
    const param = startParam || qs.get("startapp") || qs.get("movie") || qs.get("tab") || "";
    if (!param) return;

    if (param === "account" || qs.get("tab") === "account") {
      switchView("account");
    } else if (param === "library" || qs.get("tab") === "library") {
      switchView("library");
    } else if (/^(movie_|series_|ep_)?\d+$/.test(param)) {
      const mid = parseInt(param.replace(/\D+/g, ""), 10);
      if (mid > 0) openMovieDetails(mid);
    }
  }

  // ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  // 2. NAVIGATION & VIEWS
  // ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  function switchView(viewName) {
    haptic();
    state.view = viewName;

    document.querySelectorAll(".app-view").forEach((el) => el.classList.add("hidden"));
    document.getElementById(`view-${viewName}`)?.classList.remove("hidden");

    document.querySelectorAll(".dock-btn").forEach((btn) => {
      const active = btn.getAttribute("data-nav") === viewName;
      btn.className = `dock-btn flex flex-col items-center gap-1 ${active ? "text-crimson font-bold" : "text-zinc-400 hover:text-white"}`;
    });

    if (tg && tg.BackButton) {
      if (viewName === "home") tg.BackButton.hide();
      else tg.BackButton.show();
    }

    if (viewName === "explore") {
      if (state.explore.items.length === 0) loadExploreMovies(true);
      else setTimeout(() => checkExploreSentinelTrigger(), 80);
    } else if (viewName === "library") {
      loadLibraryView();
    } else if (viewName === "account") {
      renderAccountView();
      loadNotifications();
      loadPlatformStatus();
    } else if (viewName === "admin") {
      loadAdminDashboard();
    }

    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  // ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  // 3. SHARED CARD RENDERER (SAFE HTML ESCAPED)
  // ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  function buildMediaCardHtml(m, compact = false) {
    const { primary, secondary } = resolveBilingualTitles(m);
    const title = escapeHtml(primary);
    const arSub = secondary ? escapeHtml(secondary) : "";
    const poster = safeUrl(m.poster_url || m.backdrop_url);
    const isSeries = Number(m.is_series) === 1;
    const widthCls = compact ? "w-32 sm:w-40 shrink-0" : "w-full";
    const ratingBadge = m.rating
      ? `<span class="ltr-num flex items-center gap-0.5 rounded bg-black/75 px-1.5 py-0.5 text-[10px] font-bold text-amber-300"><svg class="h-2.5 w-2.5 fill-amber-400 text-amber-400" viewBox="0 0 24 24"><polygon points="12 2 15.09 8.26 22 9.27 17 14.14 18.18 21.02 12 17.77 5.82 21.02 7 14.14 2 9.27 8.91 8.26 12 2"/></svg>${escapeHtml(m.rating)}</span>`
      : "";
    const metaSub = isSeries
      ? `${escapeHtml(m.seasons_count || 1)} مواسم`
      : [m.release_year, m.duration_str].filter(Boolean).map(escapeHtml).join(" • ");
    const progressBar = m.progress_pct > 0
      ? `<div class="absolute inset-x-0 bottom-0 h-1 bg-white/20"><div class="h-full bg-crimson" style="width:${Math.min(100, Number(m.progress_pct))}%"></div></div>`
      : "";
    const fallbackIconSvg = isSeries
      ? `<svg class="h-7 w-7 text-zinc-500 mb-1" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="2" y="7" width="20" height="15" rx="2" ry="2"/><polyline points="17 2 12 7 7 2"/></svg>`
      : `<svg class="h-7 w-7 text-zinc-500 mb-1" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="2" y="2" width="20" height="20" rx="2.18" ry="2.18"/><line x1="7" y1="2" x2="7" y2="22"/><line x1="17" y1="2" x2="17" y2="22"/><line x1="2" y1="12" x2="22" y2="12"/><line x1="2" y1="7" x2="7" y2="7"/><line x1="2" y1="17" x2="7" y2="17"/><line x1="17" y1="17" x2="22" y2="17"/><line x1="17" y1="7" x2="22" y2="7"/></svg>`;

    return `
      <div role="button" tabindex="0" data-media-id="${Number(m.id)}" class="media-card ${widthCls} cursor-pointer space-y-1 text-right">
        <div class="media-poster-frame">
          ${poster ? `<img src="${escapeHtml(poster)}" alt="${title}" loading="lazy" decoding="async" class="h-full w-full object-cover" onerror="this.style.display='none'">` : ""}
          <div class="absolute inset-0 -z-10 flex flex-col items-center justify-center p-2 text-center bg-elevated">
            ${fallbackIconSvg}
            <span class="text-[11px] font-semibold text-zinc-400 line-clamp-2">${title}</span>
          </div>
          <div class="absolute top-2 right-2 left-2 flex items-center justify-between gap-1">
            <span class="rounded bg-black/75 px-1.5 py-0.5 text-[10px] font-bold text-zinc-200 ltr-num">${isSeries ? "مسلسل" : escapeHtml(m.quality || "HD")}</span>
            ${ratingBadge}
          </div>
          ${progressBar}
        </div>
        <h3 class="text-xs font-bold text-white line-clamp-1">${title}</h3>
        ${arSub ? `<p class="text-[11px] font-semibold text-zinc-400 line-clamp-1">${arSub}</p>` : ""}
        ${metaSub ? `<p class="text-[10px] text-zinc-500 ltr-num text-right">${metaSub}</p>` : ""}
      </div>
    `;
  }

  // ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  // 4. HOME SCREEN
  // ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  async function loadHomeScreen() {
    let anyFail = false;
    const renderFeatured = apiFetch("/api/featured?limit=6")
      .then((featRes) => {
        if (featRes.ok && featRes.data.items && featRes.data.items.length) {
          state.featured = featRes.data.items;
          renderHeroCarousel();
        }
      })
      .catch(() => { anyFail = true; });

    const renderNewest = apiFetch("/api/movies?page=1&limit=12&sort=newest")
      .then((newRes) => {
        if (newRes.ok) {
          const el = document.getElementById("homeNewestRow");
          if (el) el.innerHTML = dedupeMediaList(newRes.data.items || []).map((m) => buildMediaCardHtml(m, true)).join("");
        }
      })
      .catch(() => { anyFail = true; });

    const renderMovies = apiFetch("/api/movies?page=1&limit=12&type=movies&sort=featured")
      .then((movRes) => {
        if (movRes.ok) {
          const el = document.getElementById("homeMoviesRow");
          if (el) el.innerHTML = dedupeMediaList(movRes.data.items || []).map((m) => buildMediaCardHtml(m, true)).join("");
        }
      })
      .catch(() => { anyFail = true; });

    const renderSeries = apiFetch("/api/series?page=1&limit=12")
      .then((serRes) => {
        if (serRes.ok) {
          const el = document.getElementById("homeSeriesRow");
          if (el) el.innerHTML = dedupeMediaList(serRes.data.items || []).map((m) => buildMediaCardHtml(m, true)).join("");
        }
      })
      .catch(() => { anyFail = true; });

    await Promise.allSettled([renderFeatured, renderNewest, renderMovies, renderSeries]);
    if (anyFail) {
      showNotice("تعذر تحميل بعض أقسام الرئيسية. تأكد من اتصالك بالإنترنت.", "تحديث", () => loadHomeScreen());
    }
  }

  async function loadContinueWatchingHome() {
    if (!state.user) return;
    const res = await apiFetch("/api/user/continue-watching");
    const sec = document.getElementById("homeContinueSection");
    const row = document.getElementById("homeContinueRow");
    if (!sec || !row) return;
    if (res.ok && res.data.items && res.data.items.length > 0) {
      sec.classList.remove("hidden");
      row.innerHTML = res.data.items.map((m) => buildMediaCardHtml(m, true)).join("");
    } else {
      sec.classList.add("hidden");
    }
  }

  function renderHeroCarousel() {
    const slides = document.getElementById("heroSlides");
    const dots = document.getElementById("heroDots");
    const prevBtn = document.getElementById("heroPrevBtn");
    const nextBtn = document.getElementById("heroNextBtn");
    if (!slides || state.featured.length === 0) return;

    state.heroIdx = 0;
    const multi = state.featured.length > 1;
    if (prevBtn) prevBtn.classList.toggle("sm:flex", multi);
    if (nextBtn) nextBtn.classList.toggle("sm:flex", multi);

    slides.innerHTML = state.featured.map((m, idx) => {
      const { primary, secondary } = resolveBilingualTitles(m);
      const title = escapeHtml(primary || "عمل مميز");
      const arSub = secondary ? escapeHtml(secondary) : "";
      const bg = safeUrl(m.backdrop_url || m.poster_url);
      const desc = escapeHtml(cleanDisplayDescription(m.description || ""));
      return `
        <div data-hero-idx="${idx}" class="hero-slide absolute inset-0 transition-opacity duration-500 ${idx === 0 ? "opacity-100 z-10" : "opacity-0 z-0 pointer-events-none"}">
          ${bg ? `<img src="${escapeHtml(bg)}" alt="${title}" decoding="async" class="h-full w-full object-cover opacity-80" onerror="this.style.opacity='0'">` : ""}
          <div class="absolute inset-0 bg-gradient-to-t from-surface via-surface/75 to-transparent"></div>
          <div class="absolute bottom-7 right-5 left-5 max-w-2xl space-y-2">
            <div class="flex flex-wrap items-center gap-2 text-[11px]">
              <span class="rounded bg-crimson px-2 py-0.5 font-bold text-white">مقترح لك</span>
              ${m.rating ? `<span class="ltr-num rounded bg-amberc/20 border border-amberc/30 px-2 py-0.5 font-bold text-amber-300">★ ${escapeHtml(m.rating)}</span>` : ""}
              ${m.release_year ? `<span class="ltr-num text-zinc-300 font-semibold">${escapeHtml(m.release_year)}</span>` : ""}
            </div>
            <h2 class="text-xl sm:text-3xl font-black text-white leading-tight line-clamp-2">${title}</h2>
            ${arSub ? `<p class="text-xs sm:text-sm font-semibold text-zinc-300 line-clamp-1">${arSub}</p>` : ""}
            ${desc ? `<p class="text-xs sm:text-sm text-zinc-300 line-clamp-2 max-w-xl">${desc}</p>` : ""}
            <div class="pt-1 flex items-center gap-2.5">
              <button type="button" data-hero-play="${Number(m.id)}" class="btn-primary flex items-center gap-1.5 rounded-xl px-4 py-2 text-xs">
                <svg class="h-3.5 w-3.5 fill-white" viewBox="0 0 24 24"><polygon points="6 3 20 12 6 21 6 3"/></svg>
                <span>مشاهدة الآن</span>
              </button>
              <button type="button" data-media-id="${Number(m.id)}" class="btn-secondary flex items-center gap-1.5 rounded-xl px-4 py-2 text-xs">
                <svg class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10"/><line x1="12" y1="16" x2="12" y2="12"/><line x1="12" y1="8" x2="12.01" y2="8"/></svg>
                <span>التفاصيل</span>
              </button>
            </div>
          </div>
        </div>
      `;
    }).join("");

    if (dots) {
      dots.innerHTML = state.featured.map((_, idx) => `
        <button type="button" data-hero-dot="${idx}" class="h-1.5 rounded-full transition-all ${idx === 0 ? "w-6 bg-crimson" : "w-2 bg-white/30"}"></button>
      `).join("");
    }

    if (state.heroTimer) clearInterval(state.heroTimer);
    state.heroTimer = setInterval(() => {
      if (document.hidden || state.view !== "home") return;
      const modalOpen = !document.getElementById("movieModal")?.classList.contains("hidden");
      if (modalOpen) return;
      goToHero((state.heroIdx + 1) % state.featured.length);
    }, 6500);
  }

  function goToHero(idx) {
    if (!state.featured[idx] || idx === state.heroIdx) return;
    document.querySelectorAll(".hero-slide").forEach((s, i) => {
      const on = i === idx;
      s.classList.toggle("opacity-100", on);
      s.classList.toggle("z-10", on);
      s.classList.toggle("opacity-0", !on);
      s.classList.toggle("z-0", !on);
      s.classList.toggle("pointer-events-none", !on);
    });
    state.heroIdx = idx;
    const dots = document.getElementById("heroDots")?.children;
    if (dots) {
      for (let i = 0; i < dots.length; i++) {
        dots[i].className = `h-1.5 rounded-full transition-all ${i === idx ? "w-6 bg-crimson" : "w-2 bg-white/30"}`;
      }
    }
  }

  // ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  // 5. EXPLORE & SEARCH
  // ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  async function initExploreFilters() {
    try {
      const [gRes, yRes] = await Promise.all([apiFetch("/api/genres"), apiFetch("/api/years")]);
      const gBar = document.getElementById("exploreGenresBar");
      if (gBar && gRes.ok) {
        const list = [{ genre: "الكل" }, ...(gRes.data.genres || [])];
        gBar.innerHTML = list.map((g) => `
          <button type="button" data-genre="${escapeHtml(g.genre)}" class="genre-pill shrink-0 rounded-xl px-3.5 py-1.5 text-xs font-semibold border ${g.genre === state.explore.genre ? "bg-crimson border-crimson text-white" : "bg-surface border-white/10 text-zinc-300"}">
            ${escapeHtml(g.genre)}
          </button>
        `).join("");
      }
      const ySel = document.getElementById("exploreYearSelect");
      if (ySel && yRes.ok) {
        const yrs = yRes.data.years || [];
        ySel.innerHTML = `<option value="">كل السنوات</option>` + yrs.map((y) => `<option value="${Number(y)}">${Number(y)}</option>`).join("");
      }
    } catch (_) {}
  }

  async function loadExploreMovies(reset = false) {
    if (!reset && state.explore.loading) return;
    if (reset) {
      if (state.explore.abortCtrl) {
        try { state.explore.abortCtrl.abort(); } catch (_) {}
      }
      state.explore.page = 1;
      state.explore.items = [];
      state.explore.hasMore = true;
    }
    if (!state.explore.hasMore && !reset) return;

    const mySeq = ++state.explore.reqSeq;
    const ctrl = typeof AbortController !== "undefined" ? new AbortController() : null;
    state.explore.abortCtrl = ctrl;
    state.explore.loading = true;
    const grid = document.getElementById("exploreGrid");
    const empty = document.getElementById("exploreEmptyState");
    const spinner = document.getElementById("exploreInfiniteSpinner");
    const endMsg = document.getElementById("exploreEndMsg");
    spinner?.classList.remove("hidden");
    endMsg?.classList.add("hidden");

    if (reset && grid) {
      grid.innerHTML = Array.from({ length: 12 }).map(() => `<div class="skeleton aspect-[2/3] rounded-xl"></div>`).join("");
      empty?.classList.add("hidden");
    }

    try {
      const qs = new URLSearchParams({
        page: String(state.explore.page),
        limit: String(state.explore.limit),
        sort: state.explore.sort,
        type: state.explore.type,
      });
      if (state.explore.query) qs.set("query", state.explore.query);
      if (state.explore.genre && state.explore.genre !== "الكل") qs.set("genre", state.explore.genre);
      if (state.explore.year) qs.set("year", state.explore.year);

      const res = await apiFetch(`/api/movies?${qs.toString()}`, ctrl ? { signal: ctrl.signal } : {});
      if (mySeq !== state.explore.reqSeq) return;
      if (res.ok && res.data.status === "success") {
        const prevCount = reset ? 0 : state.explore.items.length;
        const newItems = res.data.items || [];
        state.explore.items = dedupeMediaList(reset ? newItems : state.explore.items.concat(newItems));
        state.explore.total = res.data.total || 0;
        state.explore.hasMore = Boolean(res.data.has_more);
        state.explore.page += 1;

        const cntEl = document.getElementById("exploreResultCount");
        if (cntEl) cntEl.textContent = `${state.explore.total.toLocaleString("ar-EG")} عمل متاح`;

        if (grid) {
          if (state.explore.items.length === 0) {
            grid.innerHTML = "";
            const et = document.getElementById("exploreEmptyTitle");
            const ed = document.getElementById("exploreEmptyDesc");
            if (et) et.textContent = "لا توجد نتائج مطابقة";
            if (ed) ed.textContent = "جرّب تعديل كلمات البحث أو إعادة ضبط الفلاتر";
            empty?.classList.remove("hidden");
            empty?.classList.add("flex");
          } else {
            empty?.classList.add("hidden");
            empty?.classList.remove("flex");
            if (reset) {
              grid.innerHTML = state.explore.items.map((m) => buildMediaCardHtml(m, false)).join("");
            } else if (state.explore.items.length > prevCount) {
              const addedHtml = state.explore.items.slice(prevCount).map((m) => buildMediaCardHtml(m, false)).join("");
              grid.insertAdjacentHTML("beforeend", addedHtml);
            }
          }
        }
        if (!state.explore.hasMore && state.explore.items.length > 0) {
          endMsg?.classList.remove("hidden");
        } else {
          endMsg?.classList.add("hidden");
        }
      } else {
        throw new Error(res.data.message || "Error");
      }
    } catch (err) {
      if (err && err.name === "AbortError") return;
      if (mySeq !== state.explore.reqSeq) return;
      if (reset && grid) grid.innerHTML = "";
      if (empty) {
        document.getElementById("exploreEmptyTitle").textContent = "تعذر تحميل النتائج";
        document.getElementById("exploreEmptyDesc").textContent = "حدث خطأ في الاتصال. اضغط لإعادة المحاولة.";
        empty.classList.remove("hidden");
        empty.classList.add("flex");
      }
    } finally {
      if (mySeq === state.explore.reqSeq) {
        state.explore.loading = false;
        spinner?.classList.add("hidden");
        setTimeout(() => checkExploreSentinelTrigger(), 60);
      }
    }
  }

  function checkExploreSentinelTrigger() {
    if (state.view !== "explore" || state.explore.loading || !state.explore.hasMore) return;
    const sentinel = document.getElementById("exploreInfiniteSentinel");
    if (!sentinel) return;
    const rect = sentinel.getBoundingClientRect();
    if (rect.top <= window.innerHeight + 500) {
      loadExploreMovies(false);
    }
  }

  function setupExploreInfiniteScroll() {
    const sentinel = document.getElementById("exploreInfiniteSentinel");
    if (sentinel && "IntersectionObserver" in window) {
      const obs = new IntersectionObserver((entries) => {
        if (entries.some((en) => en.isIntersecting)) {
          if (state.view === "explore" && state.explore.hasMore && !state.explore.loading) {
            loadExploreMovies(false);
          }
        }
      }, { root: null, rootMargin: "450px 0px" });
      obs.observe(sentinel);
    }
    window.addEventListener("scroll", () => checkExploreSentinelTrigger(), { passive: true });
  }

  // ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  // 6. DETAILS MODAL, CAST, SEASONS & EPISODES, SIMILAR
  // ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  async function openMovieDetails(mediaId, autoPlay = false) {
    haptic();
    stopPlayer();
    const modal = document.getElementById("movieModal");
    if (!modal) return;

    const res = await apiFetch(`/api/movie/${Number(mediaId)}`);
    if (!res.ok || !res.data.movie) {
      showNotice("تعذر العثور على تفاصيل هذا العمل.");
      return;
    }

    const m = res.data.movie;
    state.currentModalItem = m;

    const panel = modal.querySelector(".modal-panel");
    if (panel) panel.scrollTop = 0;

    const bgEl = document.getElementById("modalBackdrop");
    const posterEl = document.getElementById("modalPoster");
    const bgSrc = safeUrl(m.backdrop_url || m.poster_url);
    const pSrc = safeUrl(m.poster_url || m.backdrop_url);
    bgEl.style.opacity = bgSrc ? "0.8" : "0";
    bgEl.src = bgSrc || "";
    posterEl.style.display = pSrc ? "block" : "none";
    posterEl.src = pSrc || "";

    const { primary, secondary } = resolveBilingualTitles(m);
    document.getElementById("modalTitle").textContent = primary;
    const arEl = document.getElementById("modalArabicTitle");
    arEl.textContent = secondary && secondary !== primary ? secondary : "";

    document.getElementById("modalQualityBadge").textContent = m.quality || "HD";
    const yrEl = document.getElementById("modalYearBadge");
    if (m.release_year) {
      yrEl.textContent = m.release_year;
      yrEl.classList.remove("hidden");
    } else yrEl.classList.add("hidden");

    const ratBadge = document.getElementById("modalRatingBadge");
    if (m.rating) {
      document.getElementById("modalRatingVal").textContent = m.rating;
      ratBadge.classList.remove("hidden");
      ratBadge.classList.add("inline-flex");
    } else {
      ratBadge.classList.add("hidden");
      ratBadge.classList.remove("inline-flex");
    }

    const ageEl = document.getElementById("modalAgeBadge");
    if (m.age_rating) {
      ageEl.textContent = m.age_rating;
      ageEl.classList.remove("hidden");
    } else ageEl.classList.add("hidden");

    const isSeries = Number(m.is_series) === 1;
    document.getElementById("modalTypeBadge").textContent = isSeries ? "مسلسل" : "فيلم";
    document.getElementById("modalDuration").textContent = isSeries ? `${m.episodes_count || "-"} حلقة` : (m.duration_str || "غير محدد");
    document.getElementById("modalSize").textContent = m.size_str || m.quality || "HD";
    document.getElementById("modalLanguage").textContent = m.language || "متعدد / مترجم";

    const genresEl = document.getElementById("modalGenresList");
    const genresArr = Array.isArray(m.genres) ? m.genres : [];
    genresEl.innerHTML = genresArr.map((g) => `<span class="rounded-lg bg-white/5 border border-white/10 px-2.5 py-1 text-[11px] text-zinc-300">${escapeHtml(g)}</span>`).join("");

    // Render available quality variants for movies with multiple uploaded qualities
    const variantsSec = document.getElementById("modalVariantsSection");
    const variantsListEl = document.getElementById("modalVariantsList");
    const variants = !isSeries && Array.isArray(m.variants) ? m.variants : [];
    if (variantsSec && variantsListEl) {
      if (variants.length > 1) {
        variantsSec.classList.remove("hidden");
        const renderVariantPills = (activeId) => {
          variantsListEl.innerHTML = variants.map((v) => {
            const isSel = Number(v.id) === Number(activeId);
            const cls = isSel
              ? "variant-pill rounded-lg border border-crimson bg-crimson/20 px-3 py-1.5 text-xs font-extrabold text-white transition"
              : "variant-pill rounded-lg border border-white/10 bg-elevated px-3 py-1.5 text-xs font-bold text-zinc-300 hover:border-white/30 transition";
            return `<button type="button" class="${cls}" data-variant-id="${v.id}"><span class="ltr-num">${escapeHtml(v.quality || "HD")}</span> <span class="text-[10px] text-zinc-400 ltr-num">(${escapeHtml(v.size_str || "HD")})</span></button>`;
          }).join("");
          variantsListEl.querySelectorAll(".variant-pill").forEach((btn) => {
            btn.addEventListener("click", () => {
              const chosen = variants.find((v) => Number(v.id) === Number(btn.dataset.variantId));
              if (!chosen || !state.currentModalItem) return;
              state.currentModalItem.id = chosen.id;
              state.currentModalItem.quality = chosen.quality || "HD";
              state.currentModalItem.size_str = chosen.size_str || "HD";
              document.getElementById("modalQualityBadge").textContent = chosen.quality || "HD";
              document.getElementById("modalSize").textContent = chosen.size_str || chosen.quality || "HD";
              if (chosen.duration_str) {
                document.getElementById("modalDuration").textContent = chosen.duration_str;
              }
              const dlBtnEl = document.getElementById("modalDownloadBtn");
              if (dlBtnEl) delete dlBtnEl.dataset.downloadUrl;
              renderVariantPills(chosen.id);
            });
          });
        };
        renderVariantPills(m.id);
      } else {
        variantsSec.classList.add("hidden");
        variantsListEl.innerHTML = "";
      }
    }

    const descEl = document.getElementById("modalDescription");
    const descSection = document.getElementById("modalDescSection");
    const descToggleBtn = document.getElementById("modalDescToggleBtn");
    const cleanedDesc = cleanDisplayDescription(m.description || m.full_synopsis || m.english_description || "");
    if (cleanedDesc) {
      descEl.textContent = cleanedDesc;
      descSection.classList.remove("hidden");
      if (descToggleBtn) {
        if (cleanedDesc.length > 260) {
          descEl.classList.add("line-clamp-4");
          descToggleBtn.textContent = "عرض المزيد";
          descToggleBtn.setAttribute("aria-expanded", "false");
          descToggleBtn.classList.remove("hidden");
        } else {
          descEl.classList.remove("line-clamp-4");
          descToggleBtn.classList.add("hidden");
        }
      }
    } else {
      descEl.textContent = "لا يتوفر وصف مفصل لهذا العمل في قاعدة البيانات حالياً.";
      descEl.classList.remove("line-clamp-4");
      descToggleBtn?.classList.add("hidden");
      descSection.classList.remove("hidden");
    }

    // Cast & Director: show ONLY real DB entries with real profile_url images (NO fake stock photos!)
    const castSec = document.getElementById("modalCastSection");
    const castListEl = document.getElementById("modalCastList");
    const dirEl = document.getElementById("modalDirectorBadge");
    const rawCast = Array.isArray(m.cast) ? m.cast : [];
    const hasRealCast = rawCast.length > 0;
    const hasRealDirector = Boolean(m.director);
    if (hasRealCast || hasRealDirector) {
      castSec.classList.remove("hidden");
      dirEl.textContent = hasRealDirector ? `إخراج: ${cleanDisplayTitle(m.director)}` : "";
      castListEl.innerHTML = hasRealCast
        ? rawCast.map((entry) => {
            const c = typeof entry === "string" ? { name: entry, character: "", profile_url: "" } : (entry || {});
            const rawName = String(c.name || "").trim();
            if (!rawName) return "";
            const av = safeUrl(c.profile_url || c.avatar);
            const nm = escapeHtml(rawName);
            const ch = escapeHtml(String(c.character || "").trim());
            const initials = escapeHtml(getCastInitials(rawName));
            const fallbackCls = av ? "hidden " : "";
            return `
              <div class="shrink-0 w-24 sm:w-28 rounded-xl border border-white/10 bg-elevated p-2 text-center">
                <div class="cast-avatar-frame mx-auto mb-1.5 h-16 w-16 overflow-hidden rounded-full bg-surface border border-white/15 relative">
                  ${av ? `<img src="${escapeHtml(av)}" alt="${nm}" loading="lazy" class="h-full w-full object-cover object-top" onerror="this.classList.add('hidden'); if(this.nextElementSibling) this.nextElementSibling.classList.remove('hidden');">` : ""}
                  <span class="${fallbackCls}flex h-full w-full items-center justify-center text-xs font-extrabold text-zinc-300 bg-surface">${initials}</span>
                </div>
                <p class="text-[11px] font-bold text-white line-clamp-1">${nm}</p>
                ${ch ? `<p class="text-[10px] text-zinc-400 line-clamp-1">${ch}</p>` : ""}
              </div>
            `;
          }).join("")
        : "";
    } else {
      castSec.classList.add("hidden");
    }

    // Play Button text (support resume if watch_progress exists)
    const playText = document.getElementById("modalPlayText");
    if (isSeries) {
      playText.textContent = "تشغيل الحلقة الأولى / استعراض الحلقات";
    } else if (m.watch_progress && m.watch_progress.position_sec >= 10 && !m.watch_progress.completed) {
      playText.textContent = `استئناف المشاهدة (${formatTime(m.watch_progress.position_sec)})`;
    } else {
      playText.textContent = "تشغيل ومشاهدة الآن";
    }

    const dlText = document.getElementById("modalDownloadText");
    if (dlText) dlText.textContent = isSeries ? "تحميل الحلقة" : "تحميل";
    const dlBtn = document.getElementById("modalDownloadBtn");
    if (dlBtn) delete dlBtn.dataset.downloadUrl;

    updateLibraryButtons(m.id);

    // Series Episodes
    const epSec = document.getElementById("modalEpisodesSection");
    if (isSeries) {
      epSec.classList.remove("hidden");
      await loadSeriesEpisodes(m.series_title || m.title);
      if (state.currentEpisodes.length > 0) {
        document.getElementById("modalDuration").textContent = `${state.currentEpisodes.length} حلقة`;
      }
    } else {
      epSec.classList.add("hidden");
      state.currentEpisodes = [];
    }

    // Similar Works
    loadSimilarMedia(m.id);

    modal.classList.remove("hidden");
    modal.classList.add("flex");
    if (tg && tg.BackButton) tg.BackButton.show();
    refreshIcons();

    if (autoPlay && !isSeries) {
      startPlaybackForMedia(m.id, m.watch_progress?.position_sec || 0, cleanArTitle || cleanTitle);
    } else if (autoPlay && isSeries && state.currentEpisodes.length > 0) {
      const epResume = state.currentEpisodes.find((e) => e.progress && !e.progress.completed && e.progress.position_sec >= 10) || state.currentEpisodes[0];
      startPlaybackForMedia(epResume.id, epResume.progress?.position_sec || 0, epResume.title);
    }
  }

  function closeModal() {
    stopPlayer();
    const modal = document.getElementById("movieModal");
    if (modal) {
      modal.classList.add("hidden");
      modal.classList.remove("flex");
    }
    state.currentModalItem = null;
    if (tg && tg.BackButton && state.view === "home") {
      tg.BackButton.hide();
    }
  }

  async function loadSeriesEpisodes(seriesTitle) {
    const listEl = document.getElementById("modalEpisodesList");
    const tabsEl = document.getElementById("modalSeasonsTabs");
    const badgeEl = document.getElementById("episodesTotalBadge");
    if (!listEl || !tabsEl) return;
    listEl.innerHTML = `<div class="text-center text-xs text-zinc-400 py-4">جاري تحميل الحلقات...</div>`;

    const res = await apiFetch(`/api/series/${encodeURIComponent(seriesTitle)}/episodes`);
    if (!res.ok || !res.data.episodes || res.data.episodes.length === 0) {
      listEl.innerHTML = `<div class="text-center text-xs text-zinc-400 py-4">لا تتوفر حلقات متاحة حالياً.</div>`;
      tabsEl.innerHTML = "";
      return;
    }

    state.currentEpisodes = res.data.episodes;
    if (badgeEl) badgeEl.textContent = `${state.currentEpisodes.length} حلقة`;
    const seasons = [...new Set(state.currentEpisodes.map((e) => Number(e.season_num || 1)))].sort((a, b) => a - b);
    state.currentSeason = seasons[0];

    tabsEl.innerHTML = seasons.map((s) => `
      <button type="button" data-season-tab="${s}" class="season-tab-btn shrink-0 rounded-lg px-3 py-1.5 text-xs font-bold ${s === state.currentSeason ? "bg-crimson text-white" : "bg-elevated text-zinc-300 border border-white/10"}">
        الموسم ${s}
      </button>
    `).join("");

    renderSeasonEpisodes(state.currentSeason);
  }

  function renderSeasonEpisodes(seasonNum) {
    state.currentSeason = Number(seasonNum);
    document.querySelectorAll(".season-tab-btn").forEach((b) => {
      const on = Number(b.getAttribute("data-season-tab")) === state.currentSeason;
      b.className = `season-tab-btn shrink-0 rounded-lg px-3 py-1.5 text-xs font-bold ${on ? "bg-crimson text-white" : "bg-elevated text-zinc-300 border border-white/10"}`;
    });
    const listEl = document.getElementById("modalEpisodesList");
    const eps = state.currentEpisodes.filter((e) => Number(e.season_num || 1) === state.currentSeason);
    listEl.innerHTML = eps.map((ep) => {
      const prog = ep.progress;
      const epCleanTitle = cleanDisplayTitle(ep.title) || `الحلقة ${ep.episode_num || 1}`;
      let statusBadge = "";
      if (prog && prog.completed) {
        statusBadge = `<span class="text-[10px] font-bold text-emerald-400">تمت المشاهدة</span>`;
      } else if (prog && prog.position_sec >= 10) {
        statusBadge = `<span class="text-[10px] font-semibold text-amberc ltr-num">${formatTime(prog.position_sec)}</span>`;
      }
      return `
        <div class="flex items-center justify-between gap-2 rounded-xl border border-white/10 bg-elevated p-3">
          <div class="min-w-0">
            <div class="flex items-center gap-2">
              <span class="rounded bg-crimson/20 px-2 py-0.5 text-[10px] font-bold text-red-300 ltr-num">E${String(ep.episode_num || 1).padStart(2, "0")}</span>
              <span class="text-xs font-bold text-white truncate">${escapeHtml(epCleanTitle)}</span>
            </div>
            <div class="mt-1 flex items-center gap-2 text-[10px] text-zinc-400 ltr-num">
              <span>${escapeHtml(ep.quality || "HD")}</span>
              ${statusBadge}
            </div>
          </div>
          <div class="flex shrink-0 items-center gap-1.5">
            <button type="button" data-download-ep-id="${Number(ep.id)}" data-ep-title="${escapeHtml(epCleanTitle)}" title="تحميل الحلقة" class="btn-secondary flex items-center gap-1 rounded-xl px-2.5 py-1.5 text-xs">
              <svg class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg>
              <span class="hidden sm:inline">تحميل</span>
            </button>
            <button type="button" data-play-ep-id="${Number(ep.id)}" data-ep-title="${escapeHtml(epCleanTitle)}" data-resume-sec="${Number(prog?.position_sec || 0)}" class="btn-primary flex items-center gap-1 rounded-xl px-3 py-1.5 text-xs">
              <svg class="h-3.5 w-3.5 fill-white" viewBox="0 0 24 24"><polygon points="6 3 20 12 6 21 6 3"/></svg>
              <span>تشغيل</span>
            </button>
          </div>
        </div>
      `;
    }).join("");
    refreshIcons();
  }

  async function loadSimilarMedia(mediaId) {
    const sec = document.getElementById("modalSimilarSection");
    const list = document.getElementById("modalSimilarList");
    if (!sec || !list) return;
    const res = await apiFetch(`/api/media/${Number(mediaId)}/similar`);
    if (res.ok && res.data.items && res.data.items.length > 0) {
      sec.classList.remove("hidden");
      list.innerHTML = res.data.items.map((m) => buildMediaCardHtml(m, true)).join("");
      refreshIcons();
    } else {
      sec.classList.add("hidden");
    }
  }

  // ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  // 7. SIGNED STREAM PLAYER, 2S AUTO-HIDE CONTROLS & IN-APP DOWNLOAD
  // ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  function clearControlsHideTimer() {
    if (state.controlsHideTimer) {
      clearTimeout(state.controlsHideTimer);
      state.controlsHideTimer = null;
    }
    if (state.centerHideTimer) {
      clearTimeout(state.centerHideTimer);
      state.centerHideTimer = null;
    }
  }

  function hidePlayerControls(forceHideAll = false) {
    clearControlsHideTimer();
    const wrapper = document.getElementById("modalPlayerWrapper");
    const video = document.getElementById("modalVideoPlayer");
    if (!wrapper) return;
    wrapper.classList.add("center-hidden");
    if (!forceHideAll && video && (video.paused || video.ended)) return;
    wrapper.classList.add("controls-hidden");
  }

  function showPlayerControls(autoHide = true, delayMs = 2000) {
    clearControlsHideTimer();
    const wrapper = document.getElementById("modalPlayerWrapper");
    const video = document.getElementById("modalVideoPlayer");
    if (!wrapper) return;
    wrapper.classList.remove("controls-hidden", "center-hidden");
    if (!autoHide) return;
    if (video && !video.paused && !video.ended) {
      state.controlsHideTimer = setTimeout(() => {
        hidePlayerControls(true);
      }, delayMs);
    } else if (video && video.paused) {
      // Auto-dismiss giant center pause button after ~2s so frame stays unobstructed
      state.centerHideTimer = setTimeout(() => {
        wrapper.classList.add("center-hidden");
      }, delayMs);
    }
  }

  function togglePlayerControls() {
    const wrapper = document.getElementById("modalPlayerWrapper");
    if (!wrapper) return;
    const isHidden = wrapper.classList.contains("controls-hidden");
    if (isHidden) {
      showPlayerControls(true, 2200);
    } else {
      hidePlayerControls(true);
    }
  }

  async function downloadMedia(mediaId, labelTitle = "", triggerBtn = null) {
    haptic("light");
    const mid = Number(mediaId);
    if (!mid) return;

    const origHtml = triggerBtn ? triggerBtn.innerHTML : null;
    if (triggerBtn) triggerBtn.disabled = true;

    try {
      const res = await apiFetch(`/api/media/${mid}/stream-url?download=1`);
      if (!res.ok || !res.data.stream_url) {
        if (res.status === 401) {
          showNotice("التحميل المباشر متاح داخل تطبيق تليجرام فقط لحماية حسابك والمحتوى.");
        } else {
          showNotice(res.data.message || "مصدر التحميل غير متاح حالياً.");
        }
        return;
      }

      const dlUrl = res.data.download_url || res.data.stream_url;
      if (triggerBtn) {
        triggerBtn.dataset.downloadUrl = dlUrl;
        triggerBtn.setAttribute("data-download-url", dlUrl);
      }

      const fullUrl = new URL(dlUrl, window.location.origin).href;
      const fallbackName = res.data.filename || `${(cleanDisplayTitle(labelTitle) || "CinemaJet_" + mid).replace(/[\\/:*?"<>|]+/g, "_")}.mp4`;

      const a = document.createElement("a");
      a.href = fullUrl;
      a.setAttribute("download", fallbackName);
      a.rel = "noopener";
      a.style.display = "none";
      document.body.appendChild(a);
      a.click();
      setTimeout(() => a.remove(), 250);
    } catch (_) {
      showNotice("تعذر بدء التحميل، يرجى المحاولة مرة أخرى.");
    } finally {
      if (triggerBtn) {
        triggerBtn.disabled = false;
        if (origHtml !== null) triggerBtn.innerHTML = origHtml;
      }
    }
  }

  async function startPlaybackForMedia(mediaId, resumeAtSec = 0, labelTitle = "") {
    haptic("medium");
    const wrapper = document.getElementById("modalPlayerWrapper");
    const video = document.getElementById("modalVideoPlayer");
    const spinner = document.getElementById("playerSpinner");
    const errOverlay = document.getElementById("playerErrorOverlay");
    const errMsg = document.getElementById("playerErrorMsg");
    const titleEl = document.getElementById("playerMediaTitle");

    if (!wrapper || !video) return;
    wrapper.classList.remove("hidden");
    errOverlay?.classList.add("hidden");
    spinner?.classList.remove("hidden");
    showPlayerControls(false);

    if (titleEl) {
      const { primary } = resolveBilingualTitles(state.currentModalItem);
      titleEl.textContent = cleanDisplayTitle(labelTitle) || primary || "";
    }

    const progBar = document.getElementById("playerProgressBar");
    const bufBar = document.getElementById("playerBufferBar");
    const thumbEl = document.getElementById("playerScrubThumb");
    const seekTip = document.getElementById("playerSeekTooltip");
    const seekInput = document.getElementById("playerSeekInput");
    if (progBar) progBar.style.width = "0%";
    if (bufBar) bufBar.style.width = "0%";
    if (thumbEl) thumbEl.style.left = "0%";
    if (seekTip) seekTip.classList.add("hidden");
    if (seekInput) seekInput.value = "0";
    document.getElementById("playerCurTime").textContent = "00:00";
    document.getElementById("playerDurTime").textContent = "00:00";

    const playSeq = ++state.playbackSeq;
    state.currentPlayingMediaId = Number(mediaId);
    state.currentStreamUrl = null;
    state.triedMpegts = false;
    destroyMpegtsPlayer();
    const res = await apiFetch(`/api/media/${Number(mediaId)}/stream-url`);
    if (playSeq !== state.playbackSeq) return;
    if (!res.ok || !res.data.stream_url) {
      spinner?.classList.add("hidden");
      errOverlay?.classList.remove("hidden");
      errMsg.textContent = res.status === 401
        ? "المشاهدة المباشرة متاحة داخل تطبيق تليجرام فقط لحماية حسابك والمحتوى."
        : (res.data.message || "مصدر التشغيل غير متاح حالياً.");
      return;
    }

    state.currentStreamUrl = res.data.stream_url;
    video.src = res.data.stream_url;
    video.load();
    video.onloadedmetadata = () => {
      if (playSeq !== state.playbackSeq) return;
      const finDur = getFiniteDuration(video);
      if (finDur > 0) {
        document.getElementById("playerDurTime").textContent = formatTime(finDur);
      }
      if (resumeAtSec > 5 && finDur > 0 && resumeAtSec < finDur - 10) {
        video.currentTime = resumeAtSec;
      }
    };
    const p = video.play();
    if (p) {
      p.then(() => {
        if (playSeq !== state.playbackSeq) return;
        spinner?.classList.add("hidden");
        updatePlayerPlayIcon(true);
        showPlayerControls(true, 1800);
      }).catch(() => {
        if (playSeq !== state.playbackSeq) return;
        spinner?.classList.add("hidden");
        updatePlayerPlayIcon(false);
        showPlayerControls(false);
      });
    }
    wrapper.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }

  function destroyMpegtsPlayer() {
    if (state.mpegtsPlayer) {
      try { state.mpegtsPlayer.pause(); } catch (_) {}
      try { state.mpegtsPlayer.unload(); } catch (_) {}
      try { state.mpegtsPlayer.detachMediaElement(); } catch (_) {}
      try { state.mpegtsPlayer.destroy(); } catch (_) {}
      state.mpegtsPlayer = null;
    }
  }

  function stopPlayer() {
    state.playbackSeq++;
    state.isSeeking = false;
    state.pendingSeekPct = null;
    state.currentStreamUrl = null;
    state.triedMpegts = false;
    clearControlsHideTimer();
    saveWatchProgressNow();
    destroyMpegtsPlayer();
    const wrapper = document.getElementById("modalPlayerWrapper");
    const video = document.getElementById("modalVideoPlayer");
    if (video) {
      video.pause();
      video.removeAttribute("src");
      video.load();
    }
    state.currentPlayingMediaId = null;
    updatePlayerPlayIcon(false);
    clearPlayerFullscreenClasses();
    wrapper?.classList.remove("controls-hidden", "center-hidden");
    wrapper?.classList.add("hidden");
  }

  async function saveWatchProgressNow() {
    if (!state.user || !state.currentPlayingMediaId) return;
    const video = document.getElementById("modalVideoPlayer");
    if (!video || !video.currentTime || video.currentTime < 3) return;
    state.lastProgressSaveTs = Date.now();
    try {
      await apiFetch("/api/user/progress", {
        method: "POST",
        body: {
          media_id: state.currentPlayingMediaId,
          position_sec: Math.floor(video.currentTime),
          duration_sec: Math.floor(getFiniteDuration(video)),
        },
      });
    } catch (_) {}
  }

  function updatePlayerPlayIcon(isPlaying) {
    document.getElementById("playerPlaySvg")?.classList.toggle("hidden", isPlaying);
    document.getElementById("playerPauseSvg")?.classList.toggle("hidden", !isPlaying);
    document.getElementById("playerCenterPlaySvg")?.classList.toggle("hidden", isPlaying);
    document.getElementById("playerCenterPauseSvg")?.classList.toggle("hidden", !isPlaying);
  }

  function getFiniteDuration(video) {
    return video && Number.isFinite(video.duration) && video.duration > 0 ? video.duration : 0;
  }

  function clearPlayerFullscreenClasses() {
    const wrap = document.getElementById("modalPlayerWrapper");
    if (wrap) {
      wrap.classList.remove("player-app-fullscreen", "player-app-landscape");
    }
    document.body.classList.remove("overflow-hidden", "player-fullscreen-active");
    try {
      if (screen.orientation && typeof screen.orientation.unlock === "function") {
        screen.orientation.unlock();
      }
    } catch (_) {}
  }

  async function togglePlayerFullscreen(wrap, video) {
    if (!wrap) return;
    const inCssMode = wrap.classList.contains("player-app-fullscreen") || wrap.classList.contains("player-app-landscape");
    const inNativeFs = Boolean(document.fullscreenElement || document.webkitFullscreenElement);

    if (inNativeFs || inCssMode) {
      clearPlayerFullscreenClasses();
      if (document.fullscreenElement && document.exitFullscreen) {
        try { await document.exitFullscreen(); } catch (_) {}
      } else if (document.webkitFullscreenElement && document.webkitExitFullscreen) {
        try { document.webkitExitFullscreen(); } catch (_) {}
      }
      if (tg && typeof tg.exitFullscreen === "function") {
        try { tg.exitFullscreen(); } catch (_) {}
      }
      return;
    }

    if (tg && typeof tg.requestFullscreen === "function") {
      try { tg.requestFullscreen(); } catch (_) {}
    }

    const isPortrait = window.innerHeight > window.innerWidth;
    if (isPortrait) {
      if (wrap.requestFullscreen && screen.orientation && typeof screen.orientation.lock === "function") {
        try {
          await wrap.requestFullscreen();
          await screen.orientation.lock("landscape");
          if (window.innerWidth >= window.innerHeight) {
            return;
          }
          await document.exitFullscreen().catch(() => {});
        } catch (_) {
          if (document.fullscreenElement) {
            try { await document.exitFullscreen(); } catch (__) {}
          }
        }
      }
      wrap.classList.add("player-app-landscape");
      document.body.classList.add("overflow-hidden", "player-fullscreen-active");
      return;
    }

    if (wrap.requestFullscreen) {
      try {
        await wrap.requestFullscreen();
        return;
      } catch (_) {}
    } else if (wrap.webkitRequestFullscreen) {
      try {
        wrap.webkitRequestFullscreen();
        return;
      } catch (_) {}
    }

    wrap.classList.add("player-app-fullscreen");
    document.body.classList.add("overflow-hidden", "player-fullscreen-active");
  }

  function bindPlayerEvents() {
    const wrapper = document.getElementById("modalPlayerWrapper");
    const video = document.getElementById("modalVideoPlayer");
    const spinner = document.getElementById("playerSpinner");
    const seekInput = document.getElementById("playerSeekInput");
    const scrubWrap = document.getElementById("playerScrubberWrap");
    const seekTip = document.getElementById("playerSeekTooltip");
    if (!video) return;

    function updateScrubUi(pctNorm, durSec, showTooltip = false) {
      const clamped = Math.max(0, Math.min(1, Number(pctNorm) || 0));
      const pct = clamped * 100;
      const bar = document.getElementById("playerProgressBar");
      const thumb = document.getElementById("playerScrubThumb");
      if (bar) bar.style.width = `${pct.toFixed(3)}%`;
      if (thumb) thumb.style.left = `${pct.toFixed(3)}%`;
      if (seekInput && !state.isSeeking) seekInput.value = String(Math.round(pct * 10));
      if (seekTip) {
        if (showTooltip && durSec > 0) {
          seekTip.textContent = formatTime(clamped * durSec);
          seekTip.style.left = `${Math.max(6, Math.min(94, pct)).toFixed(2)}%`;
          seekTip.classList.remove("hidden");
        } else {
          seekTip.classList.add("hidden");
        }
      }
    }

    function pctFromPointer(clientX, clientY) {
      const target = scrubWrap || seekInput;
      if (!target) return 0;
      const rect = target.getBoundingClientRect();
      if (wrapper && wrapper.classList.contains("player-app-landscape")) {
        if (!rect.height) return 0;
        return Math.max(0, Math.min(1, (clientY - rect.top) / rect.height));
      }
      if (!rect.width) return 0;
      return Math.max(0, Math.min(1, (clientX - rect.left) / rect.width));
    }

    video.addEventListener("progress", () => {
      const finDur = getFiniteDuration(video);
      if (finDur > 0 && video.buffered.length > 0) {
        const end = video.buffered.end(video.buffered.length - 1);
        const pct = Math.min(100, (end / finDur) * 100);
        const buf = document.getElementById("playerBufferBar");
        if (buf) buf.style.width = `${pct.toFixed(2)}%`;
      }
    });

    video.addEventListener("timeupdate", () => {
      const finDur = getFiniteDuration(video);
      if (finDur > 0 && !state.isSeeking) {
        updateScrubUi(video.currentTime / finDur, finDur, false);
        document.getElementById("playerCurTime").textContent = formatTime(video.currentTime);
        document.getElementById("playerDurTime").textContent = formatTime(finDur);
        if (Date.now() - state.lastProgressSaveTs > 8000) {
          saveWatchProgressNow();
        }
      }
    });

    video.addEventListener("waiting", () => spinner?.classList.remove("hidden"));
    video.addEventListener("canplay", () => spinner?.classList.add("hidden"));
    video.addEventListener("play", () => {
      updatePlayerPlayIcon(true);
      showPlayerControls(true, 1600);
    });
    video.addEventListener("playing", () => {
      spinner?.classList.add("hidden");
      updatePlayerPlayIcon(true);
      showPlayerControls(true, 1600);
    });
    video.addEventListener("pause", () => {
      updatePlayerPlayIcon(false);
      showPlayerControls(true, 2000);
      saveWatchProgressNow();
    });
    video.addEventListener("ended", () => {
      saveWatchProgressNow();
      updatePlayerPlayIcon(false);
      showPlayerControls(false);
    });
    video.addEventListener("error", () => {
      if (!state.currentPlayingMediaId) return;
      const errCode = video.error ? video.error.code : 0;
      if (
        (errCode === 3 || errCode === 4) &&
        !state.triedMpegts &&
        state.currentStreamUrl &&
        window.mpegts &&
        typeof window.mpegts.isSupported === "function" &&
        window.mpegts.isSupported()
      ) {
        state.triedMpegts = true;
        const seqNow = state.playbackSeq;
        spinner?.classList.remove("hidden");
        try {
          destroyMpegtsPlayer();
          video.removeAttribute("src");
          const player = window.mpegts.createPlayer(
            { type: "mpegts", isLive: false, url: state.currentStreamUrl },
            { enableWorker: false, lazyLoad: true, lazyLoadMaxDuration: 60 }
          );
          state.mpegtsPlayer = player;
          player.on(window.mpegts.Events.ERROR, () => {
            if (seqNow !== state.playbackSeq) return;
            spinner?.classList.add("hidden");
            showPlayerControls(false);
            document.getElementById("playerErrorOverlay")?.classList.remove("hidden");
            document.getElementById("playerErrorMsg").textContent = "تعذر تشغيل مصدر الفيديو أو انقطع الاتصال.";
          });
          player.attachMediaElement(video);
          player.load();
          const mp = video.play();
          if (mp && typeof mp.catch === "function") mp.catch(() => {});
          return;
        } catch (_) {}
      }
      spinner?.classList.add("hidden");
      showPlayerControls(false);
      document.getElementById("playerErrorOverlay")?.classList.remove("hidden");
      document.getElementById("playerErrorMsg").textContent = "تعذر تشغيل مصدر الفيديو أو انقطع الاتصال.";
    });

    // Single tap on video surface toggles controls & center button cleanly (works when playing OR paused)
    video.addEventListener("click", (e) => {
      e.stopPropagation();
      if (wrapper && !wrapper.classList.contains("controls-hidden") && (Date.now() - (state.lastHoverRevealTs || 0)) < 350) {
        // Mouse pointer moved onto hidden player just before clicking: keep revealed instead of flickering hidden->shown->hidden
        showPlayerControls(true, 2200);
        return;
      }
      togglePlayerControls();
    });

    // Center play/pause overlay toggle
    document.getElementById("playerCenterToggleBtn")?.addEventListener("click", (e) => {
      e.stopPropagation();
      if (video.paused || video.ended) {
        const p = video.play();
        if (p && typeof p.catch === "function") p.catch(() => {});
        showPlayerControls(true, 1200);
      } else {
        video.pause();
        showPlayerControls(true, 2000);
      }
    });

    // Keep controls alive while tapping inside bottom/top control bars
    document.getElementById("playerControls")?.addEventListener("click", (e) => {
      e.stopPropagation();
      showPlayerControls(true, 2400);
    });
    document.getElementById("playerTopBar")?.addEventListener("click", (e) => {
      e.stopPropagation();
      showPlayerControls(true, 2400);
    });

    if (wrapper) {
      let lastMoveTs = 0;
      wrapper.addEventListener("pointermove", (e) => {
        if (e.pointerType !== "mouse") return;
        const now = Date.now();
        if (now - lastMoveTs < 180) return;
        lastMoveTs = now;
        if (wrapper.classList.contains("controls-hidden")) {
          state.lastHoverRevealTs = now;
        }
        showPlayerControls(true, 2200);
      });
    }

    // YouTube-style LTR Scrubber: visual scrub & timestamp preview while dragging, single HTTP Range seek on release
    const scrubEl = scrubWrap || seekInput;
    if (scrubEl) {
      scrubEl.addEventListener("pointerdown", (e) => {
        e.stopPropagation();
        state.isSeeking = true;
        scrubWrap?.classList.add("is-seeking");
        try { scrubEl.setPointerCapture(e.pointerId); } catch (_) {}
        const pctNorm = pctFromPointer(e.clientX, e.clientY);
        state.pendingSeekPct = pctNorm;
        const dur = getFiniteDuration(video);
        updateScrubUi(pctNorm, dur, dur > 0);
        if (dur > 0) {
          document.getElementById("playerCurTime").textContent = formatTime(pctNorm * dur);
        }
        showPlayerControls(false);
      });

      scrubEl.addEventListener("pointermove", (e) => {
        const dur = getFiniteDuration(video);
        if (state.isSeeking) {
          const pctNorm = pctFromPointer(e.clientX, e.clientY);
          state.pendingSeekPct = pctNorm;
          updateScrubUi(pctNorm, dur, dur > 0);
          if (dur > 0) {
            document.getElementById("playerCurTime").textContent = formatTime(pctNorm * dur);
          }
        } else if (e.pointerType === "mouse" && dur > 0 && seekTip) {
          const pctNorm = pctFromPointer(e.clientX, e.clientY);
          seekTip.textContent = formatTime(pctNorm * dur);
          seekTip.style.left = `${Math.max(6, Math.min(94, pctNorm * 100)).toFixed(2)}%`;
          seekTip.classList.remove("hidden");
        }
      });

      const finishPointerSeek = () => {
        if (!state.isSeeking) return;
        state.isSeeking = false;
        scrubWrap?.classList.remove("is-seeking");
        const dur = getFiniteDuration(video);
        if (dur > 0 && state.pendingSeekPct !== null) {
          const targetTime = state.pendingSeekPct * dur;
          if (Number.isFinite(targetTime)) {
            video.currentTime = targetTime;
            updateScrubUi(state.pendingSeekPct, dur, false);
            document.getElementById("playerCurTime").textContent = formatTime(targetTime);
          }
        } else {
          seekTip?.classList.add("hidden");
        }
        state.pendingSeekPct = null;
        showPlayerControls(true, 2200);
      };

      scrubEl.addEventListener("pointerup", finishPointerSeek);
      scrubEl.addEventListener("pointercancel", finishPointerSeek);
      scrubEl.addEventListener("pointerleave", () => {
        if (!state.isSeeking) seekTip?.classList.add("hidden");
      });
    }

    if (seekInput) {
      seekInput.addEventListener("change", (e) => {
        const finDur = getFiniteDuration(video);
        if (!state.isSeeking && finDur > 0) {
          const pctNorm = Math.max(0, Math.min(1, (parseFloat(e.target.value) || 0) / 1000));
          const targetTime = pctNorm * finDur;
          if (Number.isFinite(targetTime)) {
            video.currentTime = targetTime;
            updateScrubUi(pctNorm, finDur, false);
            document.getElementById("playerCurTime").textContent = formatTime(targetTime);
          }
        }
      });
    }

    document.getElementById("playerPlayPauseBtn")?.addEventListener("click", (e) => {
      e.stopPropagation();
      if (video.paused || video.ended) {
        const p = video.play();
        if (p && typeof p.catch === "function") p.catch(() => {});
      } else {
        video.pause();
      }
      showPlayerControls(true);
    });
    document.getElementById("playerRewindBtn")?.addEventListener("click", (e) => {
      e.stopPropagation();
      video.currentTime = Math.max(0, video.currentTime - 10);
      showPlayerControls(true);
    });
    document.getElementById("playerForwardBtn")?.addEventListener("click", (e) => {
      e.stopPropagation();
      const finDur = getFiniteDuration(video);
      video.currentTime = finDur > 0 ? Math.min(finDur, (video.currentTime || 0) + 10) : (video.currentTime || 0) + 10;
      showPlayerControls(true);
    });
    document.getElementById("playerSpeedBtn")?.addEventListener("click", (e) => {
      e.stopPropagation();
      state.playerSpeedIdx = (state.playerSpeedIdx + 1) % state.speeds.length;
      const spd = state.speeds[state.playerSpeedIdx];
      video.playbackRate = spd;
      document.getElementById("playerSpeedBtn").textContent = `${spd}x`;
      showPlayerControls(true);
    });
    document.getElementById("playerMuteBtn")?.addEventListener("click", (e) => {
      e.stopPropagation();
      video.muted = !video.muted;
      document.getElementById("playerVolOnSvg")?.classList.toggle("hidden", video.muted);
      document.getElementById("playerVolOffSvg")?.classList.toggle("hidden", !video.muted);
      showPlayerControls(true);
    });
    document.getElementById("playerFullBtn")?.addEventListener("click", async (e) => {
      e.stopPropagation();
      const wrap = document.getElementById("modalPlayerWrapper");
      await togglePlayerFullscreen(wrap, video);
      showPlayerControls(true);
    });
    const onPlayerDownload = (e) => {
      e.stopPropagation();
      const mid = state.currentPlayingMediaId || state.currentModalItem?.id;
      const title = document.getElementById("playerMediaTitle")?.textContent || state.currentModalItem?.title || "";
      if (mid) downloadMedia(mid, title, e.currentTarget);
      showPlayerControls(true);
    };
    document.getElementById("playerDownloadBtn")?.addEventListener("click", onPlayerDownload);
    document.getElementById("playerTopDownloadBtn")?.addEventListener("click", onPlayerDownload);

    document.getElementById("playerRetryBtn")?.addEventListener("click", () => {
      if (state.currentPlayingMediaId) startPlaybackForMedia(state.currentPlayingMediaId, video.currentTime || 0);
    });
  }

  function formatTime(sec) {
    if (!sec || isNaN(sec)) return "00:00";
    const s = Math.floor(sec);
    const h = Math.floor(s / 3600);
    const m = Math.floor((s % 3600) / 60);
    const rem = s % 60;
    const pad = (n) => (n < 10 ? `0${n}` : String(n));
    return h > 0 ? `${h}:${pad(m)}:${pad(rem)}` : `${pad(m)}:${pad(rem)}`;
  }

  // ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  // 8. LIBRARY (FAVORITES / WATCHLIST / CONTINUE / HISTORY)
  // ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  function updateLibraryButtons(mediaId) {
    const isFav = state.libraryIds.favorites.includes(mediaId);
    const isWl = state.libraryIds.watchlist.includes(mediaId);
    const favText = document.getElementById("modalFavText");
    const wlText = document.getElementById("modalWatchlistText");
    if (favText) favText.textContent = isFav ? "في المفضلة" : "المفضلة";
    if (wlText) wlText.textContent = isWl ? "في قائمتي" : "قائمتي";
  }

  async function toggleLibrary(mediaId, listType) {
    haptic();
    if (!state.user) {
      showNotice("يرجى فتح التطبيق من داخل تليجرام لحفظ المفضلة وقائمة المشاهدة.");
      return;
    }
    const res = await apiFetch("/api/user/library/toggle", {
      method: "POST",
      body: { media_id: mediaId, list_type: listType },
    });
    if (res.ok && res.data.status === "success") {
      const key = listType === "favorite" ? "favorites" : "watchlist";
      if (res.data.active) {
        if (!state.libraryIds[key].includes(mediaId)) state.libraryIds[key].unshift(mediaId);
      } else {
        state.libraryIds[key] = state.libraryIds[key].filter((id) => id !== mediaId);
      }
      updateLibraryButtons(mediaId);
      if (state.view === "library") loadLibraryView();
    }
  }

  async function loadLibraryView() {
    const prompt = document.getElementById("libraryAuthPrompt");
    const grid = document.getElementById("libraryGrid");
    const empty = document.getElementById("libraryEmpty");
    const clearBtn = document.getElementById("clearHistoryBtn");

    document.querySelectorAll(".lib-tab-btn").forEach((b) => {
      const on = b.getAttribute("data-libtab") === state.librarySubTab;
      b.className = `lib-tab-btn rounded-lg py-2 text-xs font-bold ${on ? "bg-crimson text-white" : "text-zinc-400"}`;
    });

    if (!state.user) {
      prompt?.classList.remove("hidden");
      grid.innerHTML = "";
      empty?.classList.add("hidden");
      clearBtn?.classList.add("hidden");
      return;
    }
    prompt?.classList.add("hidden");
    clearBtn?.classList.toggle("hidden", state.librarySubTab !== "history");

    let url = "/api/user/library?type=favorite";
    if (state.librarySubTab === "watchlist") url = "/api/user/library?type=watchlist";
    else if (state.librarySubTab === "continue") url = "/api/user/continue-watching";
    else if (state.librarySubTab === "history") url = "/api/user/history";

    const res = await apiFetch(url);
    const items = (res.ok && res.data.items) ? res.data.items : [];
    if (items.length === 0) {
      grid.innerHTML = "";
      empty?.classList.remove("hidden");
    } else {
      empty?.classList.add("hidden");
      if (state.librarySubTab === "history") {
        grid.innerHTML = items.map((m) => `
          <div class="relative">
            ${buildMediaCardHtml(m, false)}
            <button type="button" data-del-history="${Number(m.id)}" title="إزالة من السجل" class="absolute top-2 left-2 z-20 flex h-7 w-7 items-center justify-center rounded-full bg-black/80 text-zinc-200 hover:bg-crimson">
              <svg class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="3 6 5 6 21 6"/><path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/></svg>
            </button>
          </div>
        `).join("");
      } else {
        grid.innerHTML = items.map((m) => buildMediaCardHtml(m, false)).join("");
      }
    }
  }

  // ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  // 9. ACCOUNT & SETTINGS & NOTIFICATIONS
  // ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  function renderAccountView() {
    const nameEl = document.getElementById("accountName");
    const metaEl = document.getElementById("accountMeta");
    const roleEl = document.getElementById("accountRoleBadge");
    const admBtn = document.getElementById("openAdminPanelBtn");
    const notifBtn = document.getElementById("prefNotifToggle");

    if (state.user) {
      nameEl.textContent = state.user.first_name || state.user.username || `مستخدم #${state.user.id}`;
      metaEl.textContent = `${state.user.username ? "@" + state.user.username + " • " : ""}ID: ${state.user.id}`;
      if (state.user.is_admin) {
        roleEl.textContent = `الصلاحية: ${state.user.role}`;
        roleEl.classList.remove("hidden");
        admBtn.classList.remove("hidden");
      } else {
        roleEl.classList.add("hidden");
        admBtn.classList.add("hidden");
      }
    } else {
      nameEl.textContent = "زائر (خارج تليجرام)";
      metaEl.textContent = "افتح المنصة من بوت تليجرام لتوثيق الجلسة";
      roleEl.classList.add("hidden");
      admBtn.classList.add("hidden");
    }

    if (notifBtn) {
      const on = Number(state.preferences.notifications_enabled) === 1;
      notifBtn.textContent = on ? "مفعلة" : "معطلة";
    }
  }

  async function loadNotifications() {
    if (!state.user) return;
    const res = await apiFetch("/api/user/notifications");
    const listEl = document.getElementById("notificationsList");
    const dot = document.getElementById("headerNotifDot");
    if (!listEl || !res.ok) return;
    const items = res.data.items || [];
    if (dot) dot.classList.toggle("hidden", items.length === 0);
    if (items.length === 0) {
      listEl.innerHTML = `<p class="text-xs text-zinc-400">لا توجد إشعارات حالياً.</p>`;
      return;
    }
    listEl.innerHTML = items.map((n) => `
      <div class="rounded-xl border border-white/10 bg-elevated p-3 space-y-1">
        <div class="flex items-center justify-between">
          <span class="text-xs font-bold text-white">${escapeHtml(n.title)}</span>
          <span class="text-[10px] text-zinc-500 ltr-num">${escapeHtml(n.created_at || "")}</span>
        </div>
        <p class="text-xs text-zinc-300">${escapeHtml(n.message)}</p>
      </div>
    `).join("");
  }

  // ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  // 10. ADMIN RBAC DASHBOARD
  // ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  async function loadAdminDashboard() {
    if (!state.user || !state.user.is_admin) {
      switchView("account");
      return;
    }
    document.getElementById("adminRoleSubtitle").textContent = `الدور الإداري الموثق على الخادم: ${state.user.role}`;
    const ov = await apiFetch("/api/admin/overview");
    if (ov.ok && ov.data.status === "success") {
      const cat = ov.data.catalog || {};
      const integ = ov.data.integrity || {};
      const uo = integ.users_overview || {};
      document.getElementById("adminStatsGrid").innerHTML = [
        { label: "إجمالي الأعمال", val: cat.total || 0 },
        { label: "المستخدمون", val: uo.total || 0 },
        { label: "بدون غلاف", val: integ.missing_poster || 0 },
        { label: "بدون ملف فيديو", val: integ.missing_target_msg_id || 0 },
      ].map((c) => `
        <div class="surface-card p-3.5">
          <span class="block text-[11px] text-zinc-400">${c.label}</span>
          <span class="ltr-num text-lg font-black text-white">${Number(c.val).toLocaleString("en-US")}</span>
        </div>
      `).join("");
    }
    switchAdminSubTab(state.adminSubTab);
  }

  function switchAdminSubTab(tab) {
    state.adminSubTab = tab;
    document.querySelectorAll(".adm-tab-btn").forEach((b) => {
      const on = b.getAttribute("data-admtab") === tab;
      b.className = `adm-tab-btn rounded-lg py-2 text-xs font-bold ${on ? "bg-crimson text-white" : "text-zinc-400"}`;
    });
    ["content", "users", "audit"].forEach((t) => {
      document.getElementById(`admin-tab-${t}`)?.classList.toggle("hidden", t !== tab);
    });
    if (tab === "content") loadAdminContent();
    else if (tab === "users") loadAdminUsers();
    else if (tab === "audit") loadAdminAudit();
  }

  async function loadAdminContent() {
    const q = document.getElementById("adminContentSearch")?.value?.trim() || "";
    const qs = new URLSearchParams({ page: "1", limit: "25" });
    if (q) qs.set("query", q);
    const res = await apiFetch(`/api/admin/content?${qs.toString()}`);
    const listEl = document.getElementById("adminContentList");
    if (!listEl || !res.ok) return;
    const items = res.data.items || [];
    listEl.innerHTML = items.map((m) => `
      <div class="surface-card p-3 flex items-center justify-between gap-2 text-xs">
        <div class="min-w-0">
          <div class="flex items-center gap-2">
            <span class="ltr-num text-[10px] text-zinc-400">#${Number(m.id)}</span>
            <span class="font-bold text-white truncate">${escapeHtml(m.title)}</span>
            <span class="rounded bg-white/10 px-1.5 py-0.5 text-[10px] text-zinc-300">${escapeHtml(m.status || "published")}</span>
          </div>
        </div>
        <div class="flex shrink-0 gap-1.5">
          <button type="button" data-adm-preview="${Number(m.id)}" class="btn-secondary rounded-lg px-2.5 py-1 text-[11px]">معاينة</button>
          <button type="button" data-adm-edit="${Number(m.id)}" class="btn-secondary rounded-lg px-2.5 py-1 text-[11px]">تعديل</button>
          <button type="button" data-adm-del="${Number(m.id)}" class="rounded-lg bg-rose-500/20 px-2.5 py-1 text-[11px] text-rose-300">حذف</button>
        </div>
      </div>
    `).join("") || `<p class="text-xs text-zinc-400">لا توجد عناصر.</p>`;
  }

  async function loadAdminUsers() {
    const q = document.getElementById("adminUserSearch")?.value?.trim() || "";
    const qs = new URLSearchParams({ page: "1", limit: "25" });
    if (q) qs.set("query", q);
    const res = await apiFetch(`/api/admin/users?${qs.toString()}`);
    const listEl = document.getElementById("adminUsersList");
    if (!listEl || !res.ok) return;
    listEl.innerHTML = (res.data.items || []).map((u) => `
      <div class="surface-card p-3 flex flex-wrap items-center justify-between gap-2 text-xs">
        <div>
          <span class="font-bold text-white">${escapeHtml(u.first_name || u.username || "User")}</span>
          <span class="ltr-num text-zinc-400">(#${Number(u.user_id)})</span>
          <span class="mr-1 rounded bg-white/10 px-1.5 py-0.5 text-[10px] text-amber-300">${escapeHtml(u.role || "user")}</span>
          ${u.is_blocked ? `<span class="rounded bg-rose-500/20 px-1.5 py-0.5 text-[10px] text-rose-300">محظور</span>` : ""}
        </div>
        <button type="button" data-adm-ban-uid="${Number(u.user_id)}" data-adm-ban-next="${u.is_blocked ? 0 : 1}" class="btn-secondary rounded-lg px-3 py-1 text-[11px]">
          ${u.is_blocked ? "رفع الحظر" : "حظر"}
        </button>
      </div>
    `).join("") || `<p class="text-xs text-zinc-400">لا يوجد مستخدمون.</p>`;
  }

  async function loadAdminAudit() {
    const res = await apiFetch("/api/admin/audit-logs?page=1&limit=30");
    const listEl = document.getElementById("adminAuditList");
    if (!listEl || !res.ok) return;
    listEl.innerHTML = (res.data.items || []).map((a) => `
      <div class="surface-card p-3 text-xs space-y-1">
        <div class="flex items-center justify-between">
          <span class="font-bold text-white">${escapeHtml(a.action)}</span>
          <span class="ltr-num text-[10px] text-zinc-400">${escapeHtml(a.created_at || "")}</span>
        </div>
        <p class="text-[11px] text-zinc-400">المدير: ${Number(a.actor_id)} (${escapeHtml(a.actor_role)}) • الهدف: ${escapeHtml(a.target_type)} ${escapeHtml(a.target_id)}</p>
      </div>
    `).join("") || `<p class="text-xs text-zinc-400">سجل النشاطات فارغ.</p>`;
  }

  // ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  // 11. GLOBAL EVENT DELEGATION & BOOTSTRAP
  // ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  let searchDebounce = null;

  document.addEventListener("click", async (e) => {
    const navBtn = e.target.closest("[data-nav]");
    if (navBtn) {
      switchView(navBtn.getAttribute("data-nav"));
      return;
    }

    const mediaCard = e.target.closest("[data-media-id]");
    if (mediaCard && !e.target.closest("[data-del-history]")) {
      openMovieDetails(Number(mediaCard.getAttribute("data-media-id")));
      return;
    }

    const heroPlay = e.target.closest("[data-hero-play]");
    if (heroPlay) {
      openMovieDetails(Number(heroPlay.getAttribute("data-hero-play")), true);
      return;
    }

    const heroDot = e.target.closest("[data-hero-dot]");
    if (heroDot) {
      goToHero(Number(heroDot.getAttribute("data-hero-dot")));
      return;
    }

    const expType = e.target.closest("[data-explore-type]");
    if (expType) {
      state.explore.type = expType.getAttribute("data-explore-type");
      switchView("explore");
      syncExploreControls();
      loadExploreMovies(true);
      return;
    }

    const expSort = e.target.closest("[data-explore-sort]");
    if (expSort) {
      state.explore.sort = expSort.getAttribute("data-explore-sort");
      switchView("explore");
      syncExploreControls();
      loadExploreMovies(true);
      return;
    }

    const libSubShortcut = e.target.closest("[data-lib-sub]");
    if (libSubShortcut) {
      state.librarySubTab = libSubShortcut.getAttribute("data-lib-sub");
      switchView("library");
      return;
    }

    const typePill = e.target.closest("[data-type]");
    if (typePill) {
      state.explore.type = typePill.getAttribute("data-type");
      syncExploreControls();
      loadExploreMovies(true);
      return;
    }

    const genrePill = e.target.closest("[data-genre]");
    if (genrePill) {
      state.explore.genre = genrePill.getAttribute("data-genre");
      document.querySelectorAll(".genre-pill").forEach((p) => {
        const on = p.getAttribute("data-genre") === state.explore.genre;
        p.className = `genre-pill shrink-0 rounded-xl px-3.5 py-1.5 text-xs font-semibold border ${on ? "bg-crimson border-crimson text-white" : "bg-surface border-white/10 text-zinc-300"}`;
      });
      loadExploreMovies(true);
      return;
    }

    const seasonBtn = e.target.closest("[data-season-tab]");
    if (seasonBtn) {
      renderSeasonEpisodes(Number(seasonBtn.getAttribute("data-season-tab")));
      return;
    }

    const epPlay = e.target.closest("[data-play-ep-id]");
    if (epPlay) {
      startPlaybackForMedia(
        Number(epPlay.getAttribute("data-play-ep-id")),
        Number(epPlay.getAttribute("data-resume-sec") || 0),
        epPlay.getAttribute("data-ep-title") || ""
      );
      return;
    }

    const epDownload = e.target.closest("[data-download-ep-id]");
    if (epDownload) {
      downloadMedia(
        Number(epDownload.getAttribute("data-download-ep-id")),
        epDownload.getAttribute("data-ep-title") || "",
        epDownload
      );
      return;
    }

    const libTab = e.target.closest("[data-libtab]");
    if (libTab) {
      state.librarySubTab = libTab.getAttribute("data-libtab");
      loadLibraryView();
      return;
    }

    const delHist = e.target.closest("[data-del-history]");
    if (delHist) {
      const mid = Number(delHist.getAttribute("data-del-history"));
      await apiFetch(`/api/user/history/${mid}`, { method: "DELETE" });
      loadLibraryView();
      return;
    }

    const admTab = e.target.closest("[data-admtab]");
    if (admTab) {
      switchAdminSubTab(admTab.getAttribute("data-admtab"));
      return;
    }

    const admPrev = e.target.closest("[data-adm-preview]");
    if (admPrev) {
      openMovieDetails(Number(admPrev.getAttribute("data-adm-preview")));
      return;
    }

    const admEdit = e.target.closest("[data-adm-edit]");
    if (admEdit) {
      const mid = Number(admEdit.getAttribute("data-adm-edit"));
      const res = await apiFetch(`/api/movie/${mid}`);
      if (res.ok && res.data.movie) {
        const m = res.data.movie;
        document.getElementById("admEditId").value = m.id;
        const fTitle = document.getElementById("admFormTitle");
        if (fTitle) fTitle.textContent = `تعديل عمل #${m.id}`;
        document.getElementById("admFieldTitle").value = m.title || "";
        document.getElementById("admFieldArTitle").value = m.arabic_title || "";
        document.getElementById("admFieldPoster").value = m.poster_url || "";
        document.getElementById("admFieldYear").value = m.release_year || "";
        document.getElementById("admFieldRating").value = m.rating || "";
        document.getElementById("admFieldStatus").value = m.status || "published";
        document.getElementById("admFieldGenres").value = (m.genres || []).join(", ");
        document.getElementById("admFieldDirector").value = m.director || "";
        document.getElementById("admFieldDesc").value = m.description || "";
        document.getElementById("adminContentForm").classList.remove("hidden");
      }
      return;
    }

    const admDel = e.target.closest("[data-adm-del]");
    if (admDel) {
      const mid = Number(admDel.getAttribute("data-adm-del"));
      if (!confirm(`هل أنت متأكد من حذف العمل #${mid}؟`)) return;
      let res = await apiFetch(`/api/admin/content/${mid}`, { method: "DELETE" });
      if (res.status === 409 && confirm("هذا العمل مرتبط بسجل مشاهدة مستخدمين. هل تريد الحذف النهائي مع السجلات؟")) {
        res = await apiFetch(`/api/admin/content/${mid}?force=1`, { method: "DELETE" });
      }
      if (res.ok) loadAdminContent();
      else alert(res.data.message || "تعذر الحذف");
      return;
    }

    const admBan = e.target.closest("[data-adm-ban-uid]");
    if (admBan) {
      const uid = Number(admBan.getAttribute("data-adm-ban-uid"));
      const blocked = Number(admBan.getAttribute("data-adm-ban-next")) === 1;
      const res = await apiFetch(`/api/admin/users/${uid}/block`, { method: "POST", body: { blocked } });
      if (res.ok) loadAdminUsers();
      else alert(res.data.message || "تعذر التحديث");
    }
  });

  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      const wrap = document.getElementById("modalPlayerWrapper");
      const aboutM = document.getElementById("aboutModal");
      const movieM = document.getElementById("movieModal");
      if (wrap && (wrap.classList.contains("player-app-landscape") || wrap.classList.contains("player-app-fullscreen"))) {
        clearPlayerFullscreenClasses();
        return;
      }
      if (aboutM && !aboutM.classList.contains("hidden")) {
        closeAboutModal();
      } else if (movieM && !movieM.classList.contains("hidden")) {
        closeModal();
      }
      return;
    }
    if ((e.key === "Enter" || e.key === " ") && e.target?.matches("[data-media-id]")) {
      e.preventDefault();
      openMovieDetails(Number(e.target.getAttribute("data-media-id")));
    }
  });

  async function loadPlatformStatus() {
    try {
      const res = await apiFetch("/status");
      if (!res.ok || !res.data) return;
      const stats = res.data.stats || {};
      const movies = Number(stats.total_movies || 0).toLocaleString("en-US");
      const series = Number(stats.total_series || 0).toLocaleString("en-US");
      const total = Number(stats.total || 0).toLocaleString("en-US");
      const transferred = Number(stats.transferred || 0).toLocaleString("en-US");
      const botConnected = res.data.bot === "connected";
      const statusLabel = botConnected ? "متصل ويعمل" : "جاهز (واجهة الويب)";

      const setTxt = (id, val) => {
        const el = document.getElementById(id);
        if (el) el.textContent = val;
      };
      setTxt("aboutStatMovies", movies);
      setTxt("aboutStatSeries", series);
      setTxt("aboutStatTotal", total);
      setTxt("aboutStatTransferred", transferred);
      setTxt("aboutBotStatus", statusLabel);

      setTxt("aboutModalMovies", movies);
      setTxt("aboutModalSeries", series);
      setTxt("aboutModalTotal", total);
      setTxt("aboutModalTransferred", transferred);
      setTxt("aboutModalStatus", `${statusLabel} • قاعدة البيانات: ${res.data.database || "متصلة"}`);
    } catch (_) {}
  }

  function openAboutModal() {
    haptic();
    const modal = document.getElementById("aboutModal");
    if (!modal) return;
    modal.classList.remove("hidden");
    modal.classList.add("flex");
    loadPlatformStatus();
  }

  function closeAboutModal() {
    const modal = document.getElementById("aboutModal");
    if (!modal) return;
    modal.classList.add("hidden");
    modal.classList.remove("flex");
  }

  function syncExploreControls() {
    document.querySelectorAll(".type-pill").forEach((b) => {
      const on = b.getAttribute("data-type") === state.explore.type;
      b.className = `type-pill rounded-lg py-2 text-xs font-bold ${on ? "bg-crimson text-white" : "text-zinc-400 hover:text-white"}`;
    });
    document.querySelectorAll(".genre-pill").forEach((p) => {
      const on = p.getAttribute("data-genre") === state.explore.genre;
      p.className = `genre-pill shrink-0 rounded-xl px-3.5 py-1.5 text-xs font-semibold border ${on ? "bg-crimson border-crimson text-white" : "bg-surface border-white/10 text-zinc-300"}`;
    });
    document.getElementById("exploreClearSearchBtn")?.classList.toggle("hidden", !state.explore.query);
    const sortSel = document.getElementById("exploreSortSelect");
    if (sortSel) sortSel.value = state.explore.sort;
    const yrSel = document.getElementById("exploreYearSelect");
    if (yrSel) yrSel.value = state.explore.year;
  }

  async function bootApp() {
    refreshIcons();
    bindPlayerEvents();

    window.addEventListener("offline", () => showNotice("انقطع الاتصال بالإنترنت. يرجى التحقق من الشبكة."));
    window.addEventListener("online", () => hideNotice());

    document.getElementById("headerAboutBtn")?.addEventListener("click", openAboutModal);
    document.getElementById("accountOpenAboutModalBtn")?.addEventListener("click", openAboutModal);
    document.getElementById("aboutCloseBtn")?.addEventListener("click", closeAboutModal);
    document.getElementById("aboutBackdrop")?.addEventListener("click", closeAboutModal);

    document.getElementById("heroPrevBtn")?.addEventListener("click", () => {
      if (state.featured.length) goToHero((state.heroIdx - 1 + state.featured.length) % state.featured.length);
    });
    document.getElementById("heroNextBtn")?.addEventListener("click", () => {
      if (state.featured.length) goToHero((state.heroIdx + 1) % state.featured.length);
    });

    document.getElementById("exploreSearchInput")?.addEventListener("input", (e) => {
      const q = e.target.value.trim();
      document.getElementById("exploreClearSearchBtn")?.classList.toggle("hidden", !q);
      if (searchDebounce) clearTimeout(searchDebounce);
      searchDebounce = setTimeout(() => {
        state.explore.query = q;
        loadExploreMovies(true);
      }, 280);
    });
    document.getElementById("exploreClearSearchBtn")?.addEventListener("click", () => {
      document.getElementById("exploreSearchInput").value = "";
      document.getElementById("exploreClearSearchBtn").classList.add("hidden");
      state.explore.query = "";
      loadExploreMovies(true);
    });
    document.getElementById("exploreSortSelect")?.addEventListener("change", (e) => {
      state.explore.sort = e.target.value;
      loadExploreMovies(true);
    });
    document.getElementById("exploreYearSelect")?.addEventListener("change", (e) => {
      state.explore.year = e.target.value;
      loadExploreMovies(true);
    });
    document.getElementById("exploreResetBtn")?.addEventListener("click", () => {
      document.getElementById("exploreSearchInput").value = "";
      state.explore.query = "";
      state.explore.type = "all";
      state.explore.genre = "الكل";
      state.explore.year = "";
      state.explore.sort = "featured";
      syncExploreControls();
      loadExploreMovies(true);
    });

    document.getElementById("modalCloseBtn")?.addEventListener("click", closeModal);
    document.getElementById("modalBackdropClose")?.addEventListener("click", closeModal);
    document.getElementById("modalDescToggleBtn")?.addEventListener("click", () => {
      const descEl = document.getElementById("modalDescription");
      const btn = document.getElementById("modalDescToggleBtn");
      if (!descEl || !btn) return;
      const expanded = !descEl.classList.contains("line-clamp-4");
      descEl.classList.toggle("line-clamp-4", expanded);
      btn.textContent = expanded ? "عرض المزيد" : "عرض أقل";
      btn.setAttribute("aria-expanded", String(!expanded));
    });
    document.getElementById("modalPlayBtn")?.addEventListener("click", () => {
      const m = state.currentModalItem;
      if (!m) return;
      if (Number(m.is_series) === 1) {
        if (state.currentEpisodes.length > 0) {
          const epResume = state.currentEpisodes.find((e) => e.progress && !e.progress.completed && e.progress.position_sec >= 10) || state.currentEpisodes[0];
          startPlaybackForMedia(epResume.id, epResume.progress?.position_sec || 0, epResume.title);
        } else {
          document.getElementById("modalEpisodesSection")?.scrollIntoView({ behavior: "smooth", block: "nearest" });
          showNotice("لا توجد حلقات قابلة للتشغيل لهذا المسلسل حالياً.");
        }
      } else {
        startPlaybackForMedia(m.id, m.watch_progress?.position_sec || 0, cleanDisplayTitle(m.arabic_title) || cleanDisplayTitle(m.title));
      }
    });
    document.getElementById("modalDownloadBtn")?.addEventListener("click", (e) => {
      const m = state.currentModalItem;
      if (!m) return;
      if (Number(m.is_series) === 1) {
        const activeEp = state.currentEpisodes.find((ep) => Number(ep.id) === Number(state.currentPlayingMediaId)) || state.currentEpisodes[0];
        if (activeEp) {
          downloadMedia(activeEp.id, activeEp.title, e.currentTarget);
        } else {
          showNotice("اختر الحلقة المطلوبة من قائمة الحلقات للتحميل.");
        }
      } else {
        downloadMedia(m.id, cleanDisplayTitle(m.arabic_title) || cleanDisplayTitle(m.title), e.currentTarget);
      }
    });
    document.getElementById("modalFavBtn")?.addEventListener("click", () => {
      if (state.currentModalItem) toggleLibrary(state.currentModalItem.id, "favorite");
    });
    document.getElementById("modalWatchlistBtn")?.addEventListener("click", () => {
      if (state.currentModalItem) toggleLibrary(state.currentModalItem.id, "watchlist");
    });
    document.getElementById("modalShareBtn")?.addEventListener("click", () => {
      const m = state.currentModalItem;
      if (!m) return;
      const shareUrl = `https://t.me/zxeeabot?start=movie_${m.id}`;
      const { primary } = resolveBilingualTitles(m);
      const shareText = `${primary} عبر سينما جيت @zxeeabot`;
      const tgUrl = `https://t.me/share/url?url=${encodeURIComponent(shareUrl)}&text=${encodeURIComponent(shareText)}`;
      if (tg && tg.openTelegramLink) tg.openTelegramLink(tgUrl);
    });

    document.getElementById("clearHistoryBtn")?.addEventListener("click", async () => {
      if (!confirm("هل تريد مسح سجل المشاهدة بالكامل؟")) return;
      await apiFetch("/api/user/history", { method: "DELETE" });
      loadLibraryView();
    });

    document.getElementById("prefNotifToggle")?.addEventListener("click", async () => {
      if (!state.user) {
        showNotice("يرجى فتح التطبيق من داخل تليجرام لتعديل تفضيلات الإشعارات.");
        return;
      }
      const next = Number(state.preferences.notifications_enabled) === 1 ? 0 : 1;
      const res = await apiFetch("/api/user/preferences", { method: "POST", body: { notifications_enabled: next } });
      if (res.ok && res.data.preferences) {
        state.preferences = res.data.preferences;
        renderAccountView();
      }
    });

    // Admin forms (debounced search inputs)
    let admContentDebounce = null;
    let admUserDebounce = null;
    document.getElementById("adminContentSearch")?.addEventListener("input", () => {
      if (admContentDebounce) clearTimeout(admContentDebounce);
      admContentDebounce = setTimeout(() => loadAdminContent(), 250);
    });
    document.getElementById("adminUserSearch")?.addEventListener("input", () => {
      if (admUserDebounce) clearTimeout(admUserDebounce);
      admUserDebounce = setTimeout(() => loadAdminUsers(), 250);
    });
    document.getElementById("adminShowAddFormBtn")?.addEventListener("click", () => {
      document.getElementById("admEditId").value = "";
      const fTitle = document.getElementById("admFormTitle");
      if (fTitle) fTitle.textContent = "إضافة عمل جديد";
      document.getElementById("adminContentForm").reset();
      document.getElementById("adminContentForm").classList.remove("hidden");
    });
    document.getElementById("admFormCancelBtn")?.addEventListener("click", () => {
      document.getElementById("adminContentForm").classList.add("hidden");
    });
    document.getElementById("adminContentForm")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      const editId = document.getElementById("admEditId").value;
      const payload = {
        title: document.getElementById("admFieldTitle").value,
        arabic_title: document.getElementById("admFieldArTitle").value,
        poster_url: document.getElementById("admFieldPoster").value,
        release_year: document.getElementById("admFieldYear").value || null,
        rating: document.getElementById("admFieldRating").value || null,
        status: document.getElementById("admFieldStatus").value,
        genres: document.getElementById("admFieldGenres").value,
        director: document.getElementById("admFieldDirector").value,
        description: document.getElementById("admFieldDesc").value,
      };
      const res = editId
        ? await apiFetch(`/api/admin/content/${editId}`, { method: "PUT", body: payload })
        : await apiFetch("/api/admin/content", { method: "POST", body: payload });
      if (res.ok) {
        document.getElementById("adminContentForm").classList.add("hidden");
        loadAdminContent();
      } else {
        alert(res.data.message || "تعذر حفظ العمل");
      }
    });

    document.getElementById("adminNotifForm")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      const res = await apiFetch("/api/admin/notifications", {
        method: "POST",
        body: {
          title: document.getElementById("admNotifTitle").value,
          message: document.getElementById("admNotifMsg").value,
        },
      });
      if (res.ok) {
        document.getElementById("adminNotifForm").reset();
        loadAdminAudit();
        loadNotifications();
      } else {
        alert(res.data.message || "تعذر النشر");
      }
    });

    const authOk = await initTelegramAndAuth();
    if (authOk) {
      setupExploreInfiniteScroll();
      loadHomeScreen();
      initExploreFilters();
      loadPlatformStatus();
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", bootApp);
  } else {
    bootApp();
  }
})();
