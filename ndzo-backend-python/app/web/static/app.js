// Page des sous-titres Ndzo : se connecte à /ws/listen/{salle}, affiche les
// phrases dans la langue choisie et se reconnecte seule en cas de coupure.
"use strict";

(() => {
  const MAX_CAPTIONS = 120;
  const SIZES = [1.1, 1.35, 1.6, 1.9, 2.3];

  const TEXTS = {
    fr: {
      title: "Sous-titres en direct",
      connecting: "Connexion…",
      live: "En direct",
      waitingSpeaker: "En attente de l'orateur",
      paused: "Pause",
      reconnecting: "Reconnexion…",
      offline: "Hors ligne",
      waiting: "Les sous-titres apparaîtront ici dès que l'orateur parlera.",
      translating: "traduction…",
      backLive: "↓ Revenir au direct",
      noInternet:
        "Pas de connexion internet sur ce téléphone. Les sous-titres restent affichés sur l'écran de la salle.",
      unknownRoom: "Cette adresse ne correspond à aucun événement. Vérifiez le QR code.",
      full: "Trop de connexions en ce moment. Nouvel essai automatique…",
    },
    en: {
      title: "Live captions",
      connecting: "Connecting…",
      live: "Live",
      waitingSpeaker: "Waiting for the speaker",
      paused: "Paused",
      reconnecting: "Reconnecting…",
      offline: "Offline",
      waiting: "Captions will appear here as soon as the speaker starts.",
      translating: "translating…",
      backLive: "↓ Back to live",
      noInternet:
        "This phone has no internet connection. Captions are still shown on the screen in the room.",
      unknownRoom: "This address does not match any event. Please check the QR code.",
      full: "Too many connections right now. Retrying automatically…",
    },
  };

  const params = new URLSearchParams(location.search);
  const screenMode = params.get("mode") === "ecran" || params.get("mode") === "screen";
  const room = decodeURIComponent(location.pathname.split("/").filter(Boolean)[1] || "");

  const $ = (id) => document.getElementById(id);
  const captionsEl = $("captions");
  const statusEl = $("status");
  const statusText = $("status-text");
  const noticeEl = $("notice");
  const backLive = $("back-live");

  const captions = new Map(); // id -> { src, dst, el }
  let srcLang = "en";
  let dstLang = "fr";
  let state = "connecting";
  let retry = 0;
  let followLive = true;
  let banner = null; // { fr, en } envoyé par la régie

  // --- Préférences (gardées sur le téléphone) ---------------------------------

  const stored = (key, fallback) => {
    try {
      return localStorage.getItem(key) ?? fallback;
    } catch {
      return fallback; // navigation privée
    }
  };
  const store = (key, value) => {
    try {
      localStorage.setItem(key, value);
    } catch {
      /* sans conséquence */
    }
  };

  const browserLang = (navigator.language || "fr").toLowerCase().startsWith("fr") ? "fr" : "en";
  let lang = screenMode ? "fr" : stored("ndzo.lang", browserLang);
  let sizeIndex = Number(stored("ndzo.size", "1"));
  if (!(sizeIndex >= 0 && sizeIndex < SIZES.length)) sizeIndex = 1;

  const t = (key) => (TEXTS[lang] || TEXTS.fr)[key];

  // --- Affichage ---------------------------------------------------------------

  function applyTexts() {
    document.documentElement.lang = lang;
    document.title = `Ndzo · ${t("title")}`;
    document.querySelectorAll("[data-i18n]").forEach((el) => {
      el.textContent = t(el.dataset.i18n);
    });
    document.querySelectorAll("[data-lang]").forEach((btn) => {
      btn.setAttribute("aria-checked", String(btn.dataset.lang === lang));
    });
    setState(state);
    captions.forEach(renderCaption);
    renderBanner();
  }

  function applySize() {
    document.documentElement.style.setProperty("--caption-size", `${SIZES[sizeIndex]}rem`);
    $("smaller").disabled = sizeIndex === 0;
    $("bigger").disabled = sizeIndex === SIZES.length - 1;
  }

  function setState(next) {
    state = next;
    const labels = {
      connecting: "connecting",
      live: "live",
      idle: "waitingSpeaker",
      paused: "paused",
      reconnecting: "reconnecting",
      offline: "offline",
    };
    statusText.textContent = t(labels[next] || "connecting");
    statusEl.classList.toggle("live", next === "live");
    statusEl.classList.toggle("error", next === "offline" || next === "reconnecting");
  }

  function showNotice(key) {
    noticeEl.hidden = !key;
    noticeEl.textContent = key ? t(key) : "";
  }

  function renderCaption(caption) {
    const el = caption.el;
    // Phrase en cours : texte provisoire, remplacé au fil de la parole.
    const partial = !caption.final && Boolean(caption.dst);
    el.classList.toggle("partial", partial);
    el.setAttribute("aria-busy", String(partial)); // lu une fois terminé
    el.replaceChildren();
    const main = document.createElement("span");
    main.className = "main";
    // textContent uniquement : aucun texte reçu n'est interprété comme du HTML.
    const wanted = lang === dstLang ? caption.dst : caption.src;
    if (wanted) {
      main.textContent = partial ? `${wanted}…` : wanted;
    } else if (caption.final) {
      main.textContent = caption.src; // traduction en échec : anglais seul
    } else {
      // Traduction pas encore arrivée : on montre l'original en attendant.
      main.textContent = `${caption.src} `;
      const pending = document.createElement("span");
      pending.className = "pending";
      pending.textContent = `(${t("translating")})`;
      main.append(pending);
    }
    el.append(main);
    if (screenMode && caption.dst) {
      const secondary = document.createElement("span");
      secondary.className = "secondary";
      secondary.textContent = partial ? `${caption.src}…` : caption.src;
      el.append(secondary);
    }
  }

  function renderBanner() {
    const el = $("banner");
    if (!banner) {
      el.hidden = true;
      return;
    }
    const other = lang === "fr" ? "en" : "fr";
    const main = screenMode ? banner.fr || banner.en : banner[lang] || banner[other];
    const second = screenMode && banner.fr && banner.en ? banner.en : "";
    el.replaceChildren();
    const mainEl = document.createElement("strong");
    mainEl.textContent = main;
    el.append(mainEl);
    if (second) {
      const secondEl = document.createElement("span");
      secondEl.textContent = second;
      el.append(secondEl);
    }
    el.hidden = false;
  }

  function stateFrom(msg) {
    if (!msg.live) return "idle";
    return msg.paused ? "paused" : "live";
  }

  function clearCaptions() {
    captions.forEach((caption) => caption.el.remove());
    captions.clear();
    if (!$("empty")) {
      const empty = document.createElement("p");
      empty.className = "empty";
      empty.id = "empty";
      empty.textContent = t("waiting");
      empty.dataset.i18n = "waiting";
      captionsEl.append(empty);
    }
  }

  function deleteCaption(id) {
    const caption = captions.get(id);
    if (!caption) return;
    caption.el.remove();
    captions.delete(id);
  }

  function upsertCaption(msg) {
    let caption = captions.get(msg.id);
    if (!caption) {
      $("empty")?.remove();
      const el = document.createElement("p");
      el.className = "caption";
      caption = { el, src: "", dst: null };
      captions.set(msg.id, caption);
      captionsEl.append(el);
      while (captions.size > MAX_CAPTIONS) {
        const [oldest] = captions.keys();
        captions.get(oldest).el.remove();
        captions.delete(oldest);
      }
    }
    caption.src = msg.src;
    caption.dst = msg.dst;
    caption.final = msg.final;
    renderCaption(caption);
    if (followLive) scrollToLive();
  }

  function scrollToLive() {
    captionsEl.scrollTop = captionsEl.scrollHeight;
  }

  // L'utilisateur remonte lire une phrase : on arrête de défiler tout seul.
  captionsEl.addEventListener("scroll", () => {
    const atBottom = captionsEl.scrollHeight - captionsEl.scrollTop - captionsEl.clientHeight < 60;
    followLive = atBottom;
    backLive.hidden = atBottom || screenMode;
  });

  backLive.addEventListener("click", () => {
    followLive = true;
    backLive.hidden = true;
    scrollToLive();
  });

  // --- Connexion ---------------------------------------------------------------

  function connect() {
    const scheme = location.protocol === "https:" ? "wss" : "ws";
    const ws = new WebSocket(`${scheme}://${location.host}/ws/listen/${encodeURIComponent(room)}`);
    let opened = false;

    ws.onopen = () => {
      opened = true;
      retry = 0;
      showNotice(null);
    };

    ws.onmessage = (event) => {
      let msg;
      try {
        msg = JSON.parse(event.data);
      } catch {
        return; // message illisible : on l'ignore sans casser la page
      }
      if (msg.type === "hello") {
        srcLang = msg.src_lang;
        dstLang = msg.dst_lang;
        // Le serveur renvoie l'historique juste après : on repart de zéro pour
        // ne pas garder des phrases effacées par la régie pendant la coupure.
        clearCaptions();
        banner = msg.banner || null;
        renderBanner();
        setState(stateFrom(msg));
      } else if (msg.type === "status") {
        setState(stateFrom(msg));
      } else if (msg.type === "caption" && typeof msg.id === "number") {
        upsertCaption(msg);
      } else if (msg.type === "delete") {
        deleteCaption(msg.id);
      } else if (msg.type === "clear") {
        clearCaptions();
      } else if (msg.type === "banner") {
        banner = msg.banner || null;
        renderBanner();
      }
    };

    ws.onclose = (event) => {
      if (event.code === 1008 && !opened) {
        setState("offline");
        showNotice("unknownRoom");
        return; // salle inconnue : inutile de réessayer
      }
      if (!navigator.onLine) {
        setState("offline");
        showNotice("noInternet");
      } else {
        setState("reconnecting");
        showNotice(event.code === 1013 && !opened ? "full" : null);
      }
      scheduleReconnect();
    };
  }

  function scheduleReconnect() {
    // Attente croissante (1 s, 2 s, 4 s… 20 s max) + part de hasard : après
    // une coupure, les 300 téléphones ne reviennent pas tous à la même seconde.
    const base = Math.min(20000, 1000 * 2 ** retry);
    retry += 1;
    setTimeout(connect, base / 2 + Math.random() * base);
  }

  window.addEventListener("online", () => showNotice(null));
  window.addEventListener("offline", () => {
    setState("offline");
    showNotice("noInternet");
  });

  // --- Écran toujours allumé (si le navigateur le permet) --------------------

  async function keepAwake() {
    if (!("wakeLock" in navigator) || document.visibilityState !== "visible") return;
    try {
      await navigator.wakeLock.request("screen");
    } catch {
      // refusé (mode économie d'énergie) : sans gravité, la page fonctionne
    }
  }
  document.addEventListener("visibilitychange", () => {
    // Le navigateur rend le verrou quand la page passe en arrière-plan.
    if (document.visibilityState === "visible") keepAwake();
  });
  // Certains navigateurs n'accordent le verrou qu'après un geste de l'utilisateur.
  document.addEventListener("pointerdown", keepAwake, { once: true });

  // --- Réglages ----------------------------------------------------------------

  document.querySelectorAll("[data-lang]").forEach((btn) => {
    btn.addEventListener("click", () => {
      lang = btn.dataset.lang;
      store("ndzo.lang", lang);
      applyTexts();
    });
  });

  $("smaller").addEventListener("click", () => {
    sizeIndex = Math.max(0, sizeIndex - 1);
    store("ndzo.size", String(sizeIndex));
    applySize();
  });
  $("bigger").addEventListener("click", () => {
    sizeIndex = Math.min(SIZES.length - 1, sizeIndex + 1);
    store("ndzo.size", String(sizeIndex));
    applySize();
  });

  // --- Démarrage -----------------------------------------------------------------

  if (screenMode) document.documentElement.classList.add("screen");
  applyTexts();
  applySize();
  keepAwake();
  connect();
})();
