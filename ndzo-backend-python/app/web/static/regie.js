// Console de régie : état du direct, pause, messages et retrait d'une phrase.
// La clé reste dans l'onglet (sessionStorage) et part dans le premier message
// du WebSocket, jamais dans l'adresse.
"use strict";

(() => {
  const MAX_FEED = 100;
  const KEY = "ndzo.regie.key";
  const ERROR_LABELS = {
    overloaded: "serveur en retard",
    not_understood: "phrase ignorée, pas comprise comme de l'anglais",
    asr_failed: "transcription en échec",
    mt_failed: "traduction en échec",
    asr_unavailable: "transcription indisponible",
    mt_unavailable: "traduction indisponible",
  };

  const $ = (id) => document.getElementById(id);
  const room = decodeURIComponent(location.pathname.split("/").filter(Boolean)[1] || "");
  const feed = $("feed");
  const items = new Map(); // id -> <li>

  let ws = null;
  let key = sessionStorage.getItem(KEY) || "";
  let paused = false;
  let retry = 0;

  $("room-name").textContent = room;
  $("link-live").href = `/live/${encodeURIComponent(room)}`;
  $("link-screen").href = `/live/${encodeURIComponent(room)}?mode=ecran`;
  $("link-poster").href = `/live/${encodeURIComponent(room)}/affiche`;

  // --- Connexion ---------------------------------------------------------------

  function setStatus(text, kind) {
    $("status-text").textContent = text;
    $("status").classList.toggle("live", kind === "live");
    $("status").classList.toggle("error", kind === "error");
  }

  function setControls(enabled) {
    // Le micro a sa propre connexion : il reste utilisable.
    document.querySelectorAll("#console button:not(#mic-toggle)").forEach((button) => {
      button.disabled = !enabled;
    });
  }

  function showLogin(error) {
    sessionStorage.removeItem(KEY);
    key = "";
    $("login").hidden = false;
    $("console").hidden = true;
    $("login-error").hidden = !error;
    $("login-error").textContent = error || "";
    setStatus("Déconnecté", null);
    $("key").focus();
  }

  function connect() {
    const scheme = location.protocol === "https:" ? "wss" : "ws";
    const socket = new WebSocket(`${scheme}://${location.host}/ws/regie/${encodeURIComponent(room)}`);
    ws = socket;
    let refused = false;
    setStatus("Connexion…", null);

    socket.onopen = () => socket.send(JSON.stringify({ type: "auth", key }));

    socket.onmessage = (event) => {
      let msg;
      try {
        msg = JSON.parse(event.data);
      } catch {
        return;
      }
      if (msg.type === "error" && msg.code === "invalid_key") {
        refused = true;
        showLogin("Clé refusée. Vérifiez la valeur SOURCE_KEY du serveur.");
      } else if (msg.type === "hello") {
        retry = 0;
        sessionStorage.setItem(KEY, key);
        $("login").hidden = true;
        $("console").hidden = false;
        setControls(true);
        clearFeed(); // l'historique est renvoyé juste après
      } else if (msg.type === "stats") {
        renderStats(msg);
      } else if (msg.type === "caption") {
        renderCaption(msg);
      } else if (msg.type === "delete") {
        removeItem(msg.id);
      } else if (msg.type === "clear") {
        clearFeed();
      }
    };

    socket.onclose = () => {
      if (refused) return;
      setControls(false);
      setStatus("Reconnexion…", "error");
      showAlert("Console déconnectée du serveur. Nouvel essai automatique…");
      const wait = Math.min(10000, 1000 * 2 ** retry);
      retry += 1;
      setTimeout(connect, wait);
    };
  }

  function send(command) {
    if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify(command));
  }

  // --- État ----------------------------------------------------------------------

  function setStat(id, text, level) {
    const el = $(id);
    el.textContent = text;
    el.className = level || "";
  }

  function showAlert(text) {
    $("alert").hidden = !text;
    $("alert").textContent = text || "";
  }

  function renderStats(s) {
    paused = s.paused;
    $("pause").textContent = paused ? "Reprendre" : "Mettre en pause";
    if (!s.live) setStatus("Pas de son", "error");
    else if (paused) setStatus("En pause", null);
    else setStatus("En direct", "live");

    setStat("s-live", s.live ? "Oui" : "Non", s.live ? "good" : "bad");
    setStat("s-listeners", String(s.listeners));

    const latency = s.last_latency_ms;
    const slow = latency === null ? "" : latency > 5000 ? "bad" : latency > 3000 ? "warn" : "good";
    setStat("s-latency", latency === null ? "—" : `${(latency / 1000).toFixed(1)} s`, slow);

    const age = s.last_caption_age_s;
    setStat("s-age", age === null ? "—" : age < 90 ? `il y a ${Math.round(age)} s` : `il y a ${Math.round(age / 60)} min`);
    setStat("s-captions", String(s.captions));

    const errors = Object.entries(s.errors);
    const total = errors.reduce((sum, [, count]) => sum + count, 0);
    setStat("s-errors", String(total), total ? "warn" : "good");
    $("s-errors").title = errors.map(([code, n]) => `${ERROR_LABELS[code] || code} : ${n}`).join("\n");

    if (!s.live) {
      showAlert("Aucun son reçu : démarrez le micro ci-dessous, sur l'appareil relié à la console.");
    } else if (!paused && age !== null && age > 60) {
      showAlert("Aucune phrase depuis plus d'une minute. Si l'orateur parle, vérifiez le micro et la console.");
    } else {
      showAlert("");
    }
  }

  // --- Phrases ---------------------------------------------------------------------

  function textSpan(className, text) {
    const span = document.createElement("span");
    span.className = className;
    span.textContent = text; // jamais interprété comme du HTML
    return span;
  }

  function renderCaption(msg) {
    let li = items.get(msg.id);
    if (!li) {
      li = document.createElement("li");
      items.set(msg.id, li);
      feed.prepend(li); // la plus récente en haut
      while (items.size > MAX_FEED) removeItem(items.keys().next().value);
    }
    const texts = document.createElement("div");
    texts.className = "texts";
    const french = msg.dst || (msg.final ? "(non traduite)" : "(traduction…)");
    texts.append(textSpan("fr", french), textSpan("en", msg.src));

    const remove = document.createElement("button");
    remove.type = "button";
    remove.textContent = "Retirer";
    remove.setAttribute("aria-label", `Retirer la phrase : ${msg.src}`);
    remove.addEventListener("click", () => send({ type: "delete", id: msg.id }));

    const delay = !msg.final ? "en cours…" : msg.latency_ms === undefined ? "" : `${(msg.latency_ms / 1000).toFixed(1)} s`;
    li.replaceChildren(texts, textSpan("meta", delay), remove);
  }

  function removeItem(id) {
    items.get(id)?.remove();
    items.delete(id);
  }

  function clearFeed() {
    items.clear();
    feed.replaceChildren();
  }

  // --- Actions -----------------------------------------------------------------------

  $("login").addEventListener("submit", (event) => {
    event.preventDefault();
    key = $("key").value.trim();
    $("key").value = "";
    $("login-error").hidden = true;
    if (key) connect();
  });

  $("pause").addEventListener("click", () => send({ type: "pause", paused: !paused }));

  $("clear").addEventListener("click", () => {
    if (confirm("Effacer toutes les phrases sur les téléphones et l'écran géant ?")) {
      send({ type: "clear" });
    }
  });

  document.querySelectorAll(".presets button").forEach((button) => {
    button.addEventListener("click", () => {
      $("banner-fr").value = button.dataset.fr;
      $("banner-en").value = button.dataset.en;
    });
  });

  $("banner-send").addEventListener("click", () => {
    send({ type: "banner", fr: $("banner-fr").value, en: $("banner-en").value });
  });

  $("banner-clear").addEventListener("click", () => {
    $("banner-fr").value = "";
    $("banner-en").value = "";
    send({ type: "banner", fr: "", en: "" });
  });

  if (key) connect();
  else showLogin();
})();
