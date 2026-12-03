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
  };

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

  function refreshIcons() {
    if (window.lucide && typeof window.lucide.createIcons === "function") {
      window.lucide.createIcons();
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
    const resp = await fetch(url, { ...opts, headers, credentials: "same-origin" });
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
    if (initData) {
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
          handleDeepLink(res.data.start_param);
          renderAccountView();
          loadContinueWatchingHome();
          loadNotifications();
          return;
        }
      } catch (_) {
        showNotice("تعذر الاتصال بالخادم للتحقق من الجلسة", "إعادة المحاولة", () => location.reload());
      }
    } else {
      // Check if an existing HttpOnly session cookie exists
      try {
        const meRes = await apiFetch("/api/auth/me");
        if (meRes.ok && meRes.data.status === "success") {
          state.user = meRes.data.user;
          state.preferences = meRes.data.preferences || state.preferences;
          state.libraryIds = meRes.data.library_ids || state.libraryIds;
          state.authChecked = true;
          handleDeepLink("");
          renderAccountView();
          loadContinueWatchingHome();
          loadNotifications();
          return;
        }
      } catch (_) {}

      showNotice(
        "أنت تتصفح في وضع المعاينة. افتح التطبيق من داخل تليجرام لتفعيل المشاهدة ومزامنة مكتبتك.",
        "فتح البوت",
        () => window.open("https://t.me/zxeeabot", "_blank")
      );
    }

    state.authChecked = true;
    handleDeepLink("");
    renderAccountView();
  }

  function handleDeepLink(startParam) {
    const qs = new URLSearchParams(window.location.search);
    const param = startParam || qs.get("startapp") || qs.get("movie") || qs.get("tab") || "";
    if (!param) return;

    if (param === "account" || qs.get("tab") === "account") {
      switchView("account");
    } else if (param === "library" || qs.get("tab") === "library") {
      switchView("library");
    } else if (/^(movie_|ep_)?\d+$/.test(param)) {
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

    if (viewName === "explore" && state.explore.items.length === 0) {
      loadExploreMovies(true);
    } else if (viewName === "library") {
      loadLibraryView();
    } else if (viewName === "account") {
      renderAccountView();
      loadNotifications();
    } else if (viewName === "admin") {
      loadAdminDashboard();
    }

    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  // ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  // 3. SHARED CARD RENDERER (SAFE HTML ESCAPED)
  // ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  function buildMediaCardHtml(m, compact = false) {
    const title = escapeHtml(m.arabic_title || m.title || "بدون عنوان");
    const poster = safeUrl(m.poster_url || m.backdrop_url);
    const isSeries = Number(m.is_series) === 1;
    const widthCls = compact ? "w-32 sm:w-40 shrink-0" : "w-full";
    const ratingBadge = m.rating
      ? `<span class="ltr-num flex items-center gap-0.5 rounded bg-black/75 px-1.5 py-0.5 text-[10px] font-bold text-amber-300"><i data-lucide="star" class="h-2.5 w-2.5 fill-amber-400 text-amber-400"></i>${escapeHtml(m.rating)}</span>`
      : "";
    const metaSub = isSeries
      ? `${escapeHtml(m.seasons_count || 1)} مواسم`
      : [m.release_year, m.duration_str].filter(Boolean).map(escapeHtml).join(" • ");
    const progressBar = m.progress_pct > 0
      ? `<div class="absolute inset-x-0 bottom-0 h-1 bg-white/20"><div class="h-full bg-crimson" style="width:${Math.min(100, Number(m.progress_pct))}%"></div></div>`
      : "";

    return `
      <div role="button" tabindex="0" data-media-id="${Number(m.id)}" class="media-card ${widthCls} cursor-pointer space-y-1.5 text-right">
        <div class="media-poster-frame">
          ${poster ? `<img src="${escapeHtml(poster)}" alt="${title}" loading="lazy" class="h-full w-full object-cover" onerror="this.style.display='none'">` : ""}
          <div class="absolute inset-0 -z-10 flex flex-col items-center justify-center p-2 text-center bg-elevated">
            <i data-lucide="${isSeries ? "tv" : "film"}" class="h-7 w-7 text-zinc-500 mb-1"></i>
            <span class="text-[11px] font-semibold text-zinc-400 line-clamp-2">${title}</span>
          </div>
          <div class="absolute top-2 right-2 left-2 flex items-center justify-between gap-1">
            <span class="rounded bg-black/75 px-1.5 py-0.5 text-[10px] font-bold text-zinc-200 ltr-num">${isSeries ? "مسلسل" : escapeHtml(m.quality || "HD")}</span>
            ${ratingBadge}
          </div>
          ${progressBar}
        </div>
        <h3 class="text-xs font-bold text-white line-clamp-1">${title}</h3>
        ${metaSub ? `<p class="text-[10px] text-zinc-400 ltr-num text-right">${metaSub}</p>` : ""}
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
          if (el) el.innerHTML = (newRes.data.items || []).map((m) => buildMediaCardHtml(m, true)).join("");
          refreshIcons();
        }
      })
      .catch(() => { anyFail = true; });

    const renderMovies = apiFetch("/api/movies?page=1&limit=12&type=movies&sort=featured")
      .then((movRes) => {
        if (movRes.ok) {
          const el = document.getElementById("homeMoviesRow");
          if (el) el.innerHTML = (movRes.data.items || []).map((m) => buildMediaCardHtml(m, true)).join("");
          refreshIcons();
        }
      })
      .catch(() => { anyFail = true; });

    const renderSeries = apiFetch("/api/series?page=1&limit=12")
      .then((serRes) => {
        if (serRes.ok) {
          const el = document.getElementById("homeSeriesRow");
          if (el) el.innerHTML = (serRes.data.items || []).map((m) => buildMediaCardHtml(m, true)).join("");
          refreshIcons();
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
      refreshIcons();
    } else {
      sec.classList.add("hidden");
    }
  }

  function renderHeroCarousel() {
    const slides = document.getElementById("heroSlides");
    const dots = document.getElementById("heroDots");
    if (!slides || state.featured.length === 0) return;

    slides.innerHTML = state.featured.map((m, idx) => {
      const title = escapeHtml(m.arabic_title || m.title);
      const bg = safeUrl(m.backdrop_url || m.poster_url);
      const desc = escapeHtml(m.description || "");
      return `
        <div data-hero-idx="${idx}" class="hero-slide absolute inset-0 transition-opacity duration-500 ${idx === 0 ? "opacity-100 z-10" : "opacity-0 z-0 pointer-events-none"}">
          ${bg ? `<img src="${escapeHtml(bg)}" alt="${title}" class="h-full w-full object-cover opacity-80" onerror="this.style.opacity='0'">` : ""}
          <div class="absolute inset-0 bg-gradient-to-t from-surface via-surface/75 to-transparent"></div>
          <div class="absolute bottom-7 right-5 left-5 max-w-2xl space-y-2">
            <div class="flex flex-wrap items-center gap-2 text-[11px]">
              <span class="rounded bg-crimson px-2 py-0.5 font-bold text-white">مقترح لك</span>
              ${m.rating ? `<span class="ltr-num rounded bg-amberc/20 border border-amberc/30 px-2 py-0.5 font-bold text-amber-300">★ ${escapeHtml(m.rating)}</span>` : ""}
              ${m.release_year ? `<span class="ltr-num text-zinc-300 font-semibold">${escapeHtml(m.release_year)}</span>` : ""}
            </div>
            <h2 class="text-xl sm:text-3xl font-black text-white leading-tight line-clamp-2">${title}</h2>
            ${desc ? `<p class="text-xs sm:text-sm text-zinc-300 line-clamp-2 max-w-xl">${desc}</p>` : ""}
            <div class="pt-1 flex items-center gap-2.5">
              <button type="button" data-hero-play="${Number(m.id)}" class="btn-primary flex items-center gap-1.5 rounded-xl px-4 py-2 text-xs">
                <i data-lucide="play" class="h-3.5 w-3.5 fill-white"></i>
                <span>مشاهدة الآن</span>
              </button>
              <button type="button" data-media-id="${Number(m.id)}" class="btn-secondary flex items-center gap-1.5 rounded-xl px-4 py-2 text-xs">
                <i data-lucide="info" class="h-3.5 w-3.5"></i>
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
    refreshIcons();

    if (state.heroTimer) clearInterval(state.heroTimer);
    state.heroTimer = setInterval(() => goToHero((state.heroIdx + 1) % state.featured.length), 6500);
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
    const loadMoreBtn = document.getElementById("exploreLoadMoreBtn");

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
        const newItems = res.data.items || [];
        state.explore.items = reset ? newItems : state.explore.items.concat(newItems);
        state.explore.total = res.data.total || 0;
        state.explore.hasMore = Boolean(res.data.has_more);
        state.explore.page += 1;

        const cntEl = document.getElementById("exploreResultCount");
        if (cntEl) cntEl.textContent = `${state.explore.total.toLocaleString("ar-EG")} عمل متاح`;

        if (grid) {
          if (state.explore.items.length === 0) {
            grid.innerHTML = "";
            empty?.classList.remove("hidden");
            empty?.classList.add("flex");
          } else {
            empty?.classList.add("hidden");
            empty?.classList.remove("flex");
            grid.innerHTML = state.explore.items.map((m) => buildMediaCardHtml(m, false)).join("");
          }
        }
        if (loadMoreBtn) {
          loadMoreBtn.classList.toggle("hidden", !state.explore.hasMore);
        }
        refreshIcons();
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
      }
    }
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

    const bgEl = document.getElementById("modalBackdrop");
    const posterEl = document.getElementById("modalPoster");
    const bgSrc = safeUrl(m.backdrop_url || m.poster_url);
    const pSrc = safeUrl(m.poster_url || m.backdrop_url);
    bgEl.style.opacity = bgSrc ? "0.8" : "0";
    bgEl.src = bgSrc || "";
    posterEl.style.display = pSrc ? "block" : "none";
    posterEl.src = pSrc || "";

    document.getElementById("modalTitle").textContent = m.title || "بدون عنوان";
    const arEl = document.getElementById("modalArabicTitle");
    arEl.textContent = m.arabic_title && m.arabic_title !== m.title ? m.arabic_title : "";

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

    const descEl = document.getElementById("modalDescription");
    const descSection = document.getElementById("modalDescSection");
    if (m.description) {
      descEl.textContent = m.description;
      descSection.classList.remove("hidden");
    } else {
      descEl.textContent = "لا يتوفر وصف مفصل لهذا العمل في قاعدة البيانات حالياً.";
      descSection.classList.remove("hidden");
    }

    // Cast & Director: show ONLY real DB entries (NO fake pool!)
    const castSec = document.getElementById("modalCastSection");
    const castListEl = document.getElementById("modalCastList");
    const dirEl = document.getElementById("modalDirectorBadge");
    const hasRealCast = Array.isArray(m.cast) && m.cast.length > 0;
    const hasRealDirector = Boolean(m.director);
    if (hasRealCast || hasRealDirector) {
      castSec.classList.remove("hidden");
      dirEl.textContent = hasRealDirector ? `إخراج: ${m.director}` : "";
      castListEl.innerHTML = hasRealCast
        ? m.cast.map((c) => {
            const av = safeUrl(c.avatar || c.profile_url);
            const nm = escapeHtml(c.name || "");
            const ch = escapeHtml(c.character || "");
            return `
              <div class="shrink-0 w-24 rounded-xl border border-white/10 bg-elevated p-2 text-center">
                <div class="mx-auto mb-1.5 h-12 w-12 overflow-hidden rounded-full bg-surface flex items-center justify-center border border-white/15">
                  ${av ? `<img src="${escapeHtml(av)}" alt="${nm}" class="h-full w-full object-cover" onerror="this.style.display='none'">` : ""}
                  <span class="text-xs font-bold text-zinc-400">${escapeHtml(nm.charAt(0) || "★")}</span>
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

    updateLibraryButtons(m.id);

    // Series Episodes
    const epSec = document.getElementById("modalEpisodesSection");
    if (isSeries) {
      epSec.classList.remove("hidden");
      await loadSeriesEpisodes(m.series_title || m.title);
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
      startPlaybackForMedia(m.id, m.watch_progress?.position_sec || 0);
    } else if (autoPlay && isSeries && state.currentEpisodes.length > 0) {
      const ep0 = state.currentEpisodes[0];
      startPlaybackForMedia(ep0.id, ep0.progress?.position_sec || 0);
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
              <span class="text-xs font-bold text-white truncate">${escapeHtml(ep.title)}</span>
            </div>
            <div class="mt-1 flex items-center gap-2 text-[10px] text-zinc-400 ltr-num">
              <span>${escapeHtml(ep.quality || "HD")}</span>
              ${statusBadge}
            </div>
          </div>
          <button type="button" data-play-ep-id="${Number(ep.id)}" data-resume-sec="${Number(prog?.position_sec || 0)}" class="btn-primary shrink-0 flex items-center gap-1 rounded-xl px-3 py-1.5 text-xs">
            <i data-lucide="play" class="h-3.5 w-3.5 fill-white"></i>
            <span>تشغيل</span>
          </button>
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
  // 7. SIGNED STREAM PLAYER & PROGRESS TRACKING
  // ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  async function startPlaybackForMedia(mediaId, resumeAtSec = 0) {
    haptic("medium");
    const wrapper = document.getElementById("modalPlayerWrapper");
    const video = document.getElementById("modalVideoPlayer");
    const spinner = document.getElementById("playerSpinner");
    const errOverlay = document.getElementById("playerErrorOverlay");
    const errMsg = document.getElementById("playerErrorMsg");

    if (!wrapper || !video) return;
    wrapper.classList.remove("hidden");
    errOverlay?.classList.add("hidden");
    spinner?.classList.remove("hidden");

    state.currentPlayingMediaId = Number(mediaId);
    const res = await apiFetch(`/api/media/${Number(mediaId)}/stream-url`);
    if (!res.ok || !res.data.stream_url) {
      spinner?.classList.add("hidden");
      errOverlay?.classList.remove("hidden");
      errMsg.textContent = res.status === 401
        ? "المشاهدة المباشرة متاحة داخل تطبيق تليجرام فقط لحماية حسابك والمحتوى."
        : (res.data.message || "مصدر التشغيل غير متاح حالياً.");
      return;
    }

    video.src = res.data.stream_url;
    video.load();
    video.onloadedmetadata = () => {
      if (resumeAtSec > 5 && video.duration && resumeAtSec < video.duration - 10) {
        video.currentTime = resumeAtSec;
      }
    };
    const p = video.play();
    if (p) {
      p.then(() => {
        spinner?.classList.add("hidden");
        updatePlayerPlayIcon(true);
      }).catch(() => {
        spinner?.classList.add("hidden");
        updatePlayerPlayIcon(false);
      });
    }
    wrapper.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }

  function stopPlayer() {
    saveWatchProgressNow();
    const wrapper = document.getElementById("modalPlayerWrapper");
    const video = document.getElementById("modalVideoPlayer");
    if (video) {
      video.pause();
      video.removeAttribute("src");
      video.load();
    }
    state.currentPlayingMediaId = null;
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
          duration_sec: Math.floor(video.duration || 0),
        },
      });
    } catch (_) {}
  }

  function updatePlayerPlayIcon(isPlaying) {
    const icon = document.getElementById("playerPlayIcon");
    if (icon) {
      icon.setAttribute("data-lucide", isPlaying ? "pause" : "play");
      refreshIcons();
    }
  }

  function bindPlayerEvents() {
    const video = document.getElementById("modalVideoPlayer");
    const spinner = document.getElementById("playerSpinner");
    const seekInput = document.getElementById("playerSeekInput");
    if (!video) return;

    video.addEventListener("progress", () => {
      if (video.duration > 0 && video.buffered.length > 0) {
        const end = video.buffered.end(video.buffered.length - 1);
        const pct = Math.min(100, (end / video.duration) * 100);
        const buf = document.getElementById("playerBufferBar");
        if (buf) buf.style.width = `${pct}%`;
      }
    });

    video.addEventListener("timeupdate", () => {
      if (video.duration > 0) {
        const pct = (video.currentTime / video.duration) * 100;
        const bar = document.getElementById("playerProgressBar");
        if (bar) bar.style.width = `${pct}%`;
        if (seekInput) seekInput.value = String(pct.toFixed(1));
        document.getElementById("playerCurTime").textContent = formatTime(video.currentTime);
        document.getElementById("playerDurTime").textContent = formatTime(video.duration);
        if (Date.now() - state.lastProgressSaveTs > 8000) {
          saveWatchProgressNow();
        }
      }
    });

    video.addEventListener("waiting", () => spinner?.classList.remove("hidden"));
    video.addEventListener("playing", () => {
      spinner?.classList.add("hidden");
      updatePlayerPlayIcon(true);
    });
    video.addEventListener("pause", () => {
      updatePlayerPlayIcon(false);
      saveWatchProgressNow();
    });
    video.addEventListener("ended", () => {
      saveWatchProgressNow();
      updatePlayerPlayIcon(false);
    });
    video.addEventListener("error", () => {
      spinner?.classList.add("hidden");
      document.getElementById("playerErrorOverlay")?.classList.remove("hidden");
      document.getElementById("playerErrorMsg").textContent = "تعذر تشغيل مصدر الفيديو أو انقطع الاتصال.";
    });

    if (seekInput) {
      seekInput.addEventListener("input", (e) => {
        if (video.duration > 0) {
          video.currentTime = (parseFloat(e.target.value) / 100) * video.duration;
        }
      });
    }

    document.getElementById("playerPlayPauseBtn")?.addEventListener("click", () => {
      if (video.paused) video.play();
      else video.pause();
    });
    document.getElementById("playerRewindBtn")?.addEventListener("click", () => {
      video.currentTime = Math.max(0, video.currentTime - 10);
    });
    document.getElementById("playerForwardBtn")?.addEventListener("click", () => {
      video.currentTime = Math.min(video.duration || 0, video.currentTime + 10);
    });
    document.getElementById("playerSpeedBtn")?.addEventListener("click", () => {
      state.playerSpeedIdx = (state.playerSpeedIdx + 1) % state.speeds.length;
      const spd = state.speeds[state.playerSpeedIdx];
      video.playbackRate = spd;
      document.getElementById("playerSpeedBtn").textContent = `${spd}x`;
    });
    document.getElementById("playerMuteBtn")?.addEventListener("click", () => {
      video.muted = !video.muted;
      const ic = document.getElementById("playerVolIcon");
      if (ic) {
        ic.setAttribute("data-lucide", video.muted ? "volume-x" : "volume-2");
        refreshIcons();
      }
    });
    document.getElementById("playerFullBtn")?.addEventListener("click", () => {
      const wrap = document.getElementById("modalPlayerWrapper");
      if (!document.fullscreenElement) {
        if (wrap.requestFullscreen) wrap.requestFullscreen();
        else if (video.webkitEnterFullscreen) video.webkitEnterFullscreen();
      } else if (document.exitFullscreen) {
        document.exitFullscreen();
      }
    });
    document.getElementById("playerRetryBtn")?.addEventListener("click", () => {
      if (state.currentPlayingMediaId) startPlaybackForMedia(state.currentPlayingMediaId, video.currentTime || 0);
    });
    document.getElementById("playerOpenBotBtn")?.addEventListener("click", () => {
      const mid = state.currentPlayingMediaId || state.currentModalItem?.id;
      const url = mid ? `https://t.me/zxeeabot?start=movie_${mid}` : "https://t.me/zxeeabot";
      if (tg && tg.openTelegramLink) tg.openTelegramLink(url);
      else window.open(url, "_blank");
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
      showNotice("يرجى فتح التطبيق من داخل تليجرام لحفظ المفضلة وقائمة المشاهدة.", "فتح البوت", () => window.open("https://t.me/zxeeabot", "_blank"));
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
              <i data-lucide="trash-2" class="h-3.5 w-3.5"></i>
            </button>
          </div>
        `).join("");
      } else {
        grid.innerHTML = items.map((m) => buildMediaCardHtml(m, false)).join("");
      }
      refreshIcons();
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
      startPlaybackForMedia(Number(epPlay.getAttribute("data-play-ep-id")), Number(epPlay.getAttribute("data-resume-sec") || 0));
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

  function syncExploreControls() {
    document.querySelectorAll(".type-pill").forEach((b) => {
      const on = b.getAttribute("data-type") === state.explore.type;
      b.className = `type-pill rounded-lg py-2 text-xs font-bold ${on ? "bg-crimson text-white" : "text-zinc-400 hover:text-white"}`;
    });
    const sortSel = document.getElementById("exploreSortSelect");
    if (sortSel) sortSel.value = state.explore.sort;
    const yrSel = document.getElementById("exploreYearSelect");
    if (yrSel) yrSel.value = state.explore.year;
  }

  function bootApp() {
    refreshIcons();
    bindPlayerEvents();
    loadHomeScreen();
    initExploreFilters();
    initTelegramAndAuth();

    window.addEventListener("offline", () => showNotice("انقطع الاتصال بالإنترنت. يرجى التحقق من الشبكة."));
    window.addEventListener("online", () => hideNotice());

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
    document.getElementById("exploreLoadMoreBtn")?.addEventListener("click", () => loadExploreMovies(false));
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
    document.getElementById("modalPlayBtn")?.addEventListener("click", () => {
      const m = state.currentModalItem;
      if (!m) return;
      if (Number(m.is_series) === 1 && state.currentEpisodes.length > 0) {
        const ep0 = state.currentEpisodes[0];
        startPlaybackForMedia(ep0.id, ep0.progress?.position_sec || 0);
      } else {
        startPlaybackForMedia(m.id, m.watch_progress?.position_sec || 0);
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
      const shareText = `${m.arabic_title || m.title} عبر سينما جيت @zxeeabot`;
      const tgUrl = `https://t.me/share/url?url=${encodeURIComponent(shareUrl)}&text=${encodeURIComponent(shareText)}`;
      if (tg && tg.openTelegramLink) tg.openTelegramLink(tgUrl);
      else window.open(tgUrl, "_blank");
    });

    document.getElementById("clearHistoryBtn")?.addEventListener("click", async () => {
      if (!confirm("هل تريد مسح سجل المشاهدة بالكامل؟")) return;
      await apiFetch("/api/user/history", { method: "DELETE" });
      loadLibraryView();
    });

    document.getElementById("prefNotifToggle")?.addEventListener("click", async () => {
      if (!state.user) return;
      const next = Number(state.preferences.notifications_enabled) === 1 ? 0 : 1;
      const res = await apiFetch("/api/user/preferences", { method: "POST", body: { notifications_enabled: next } });
      if (res.ok && res.data.preferences) {
        state.preferences = res.data.preferences;
        renderAccountView();
      }
    });

    document.getElementById("showPolicyBtn")?.addEventListener("click", () => {
      document.getElementById("policyModal")?.classList.remove("hidden");
      document.getElementById("policyModal")?.classList.add("flex");
    });
    document.getElementById("policyCloseBtn")?.addEventListener("click", () => {
      document.getElementById("policyModal")?.classList.add("hidden");
      document.getElementById("policyModal")?.classList.remove("flex");
    });
    document.getElementById("policyBackdrop")?.addEventListener("click", () => {
      document.getElementById("policyModal")?.classList.add("hidden");
      document.getElementById("policyModal")?.classList.remove("flex");
    });

    document.getElementById("deleteMyDataBtn")?.addEventListener("click", async () => {
      if (!state.user) return;
      if (!confirm("تحذير: سيتم حذف المفضلة، قائمة المشاهدة، وسجل التقدم نهائياً. هل أنت متأكد؟")) return;
      const res = await apiFetch("/api/user/account-data", { method: "DELETE" });
      if (res.ok) {
        state.user = null;
        state.sessionToken = null;
        state.libraryIds = { favorites: [], watchlist: [] };
        renderAccountView();
        showNotice("تم حذف جميع بياناتك الشخصية بنجاح.");
      }
    });

    // Admin forms
    document.getElementById("adminContentSearch")?.addEventListener("input", () => loadAdminContent());
    document.getElementById("adminUserSearch")?.addEventListener("input", () => loadAdminUsers());
    document.getElementById("adminShowAddFormBtn")?.addEventListener("click", () => {
      document.getElementById("admEditId").value = "";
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
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", bootApp);
  } else {
    bootApp();
  }
})();
