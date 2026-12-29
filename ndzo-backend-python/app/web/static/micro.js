// Envoi du son depuis la régie : le navigateur remplace le programme de
// capture. Il utilise la même connexion (/ws/source) et la même clé.
"use strict";

(() => {
  const SAMPLE_RATE = 16000;
  const MAX_WAITING = 30; // 3 s de son gardées pendant une coupure réseau
  const MAX_BUFFERED_BYTES = 3 * SAMPLE_RATE * 2;
  const SILENCE_PACKETS = 50; // 5 s sans aucun son : on prévient
  const DEVICE = "ndzo.micro.device";
  const DESK = "ndzo.micro.desk";

  const $ = (id) => document.getElementById(id);
  const room = decodeURIComponent(location.pathname.split("/").filter(Boolean)[1] || "");

  let active = false;
  let ready = false; // le serveur a accepté la connexion
  let ws = null;
  let stream = null;
  let context = null;
  let wakeLock = null;
  let retry = 0;
  let retryTimer = null;
  let waiting = [];
  let silentPackets = 0;

  function show(text, isError) {
    $("mic-info").textContent = text;
    $("mic-info").classList.toggle("bad", Boolean(isError));
  }

  function errorText(error) {
    switch (error.name) {
      case "NotAllowedError":
        return "Micro refusé. Cliquez sur l'icône à gauche de l'adresse, autorisez le micro, puis réessayez.";
      case "NotFoundError":
      case "OverconstrainedError":
        return "Entrée audio introuvable. Vérifiez le branchement et choisissez-la dans la liste.";
      case "NotReadableError":
        return "Entrée audio déjà utilisée par un autre programme. Fermez-le, puis réessayez.";
      default:
        return "Impossible de lire le son ici. Réessayez avec Chrome ou Edge.";
    }
  }

  // --- Choix de l'entrée audio ---------------------------------------------------

  async function listDevices() {
    if (!navigator.mediaDevices) return;
    const devices = await navigator.mediaDevices.enumerateDevices();
    // Sans autorisation, le navigateur cache les noms : on garde le défaut.
    const inputs = devices.filter((d) => d.kind === "audioinput" && d.deviceId && d.label);
    if (!inputs.length) return;
    const wanted = localStorage.getItem(DEVICE) || "";
    $("mic-device").replaceChildren(
      new Option("Micro par défaut", ""),
      ...inputs
        .filter((d) => d.deviceId !== "default" && d.deviceId !== "communications")
        .map((d) => new Option(d.label, d.deviceId)),
    );
    $("mic-device").value = wanted;
    if ($("mic-device").selectedIndex < 0) $("mic-device").value = "";
  }

  // --- Démarrage et arrêt ----------------------------------------------------------

  async function start() {
    if (!navigator.mediaDevices) {
      show("Le micro n'est disponible que sur une adresse en https.", true);
      return;
    }
    active = true;
    $("mic-toggle").disabled = true;
    show("Autorisez le micro si le navigateur le demande…");
    try {
      const deviceId = $("mic-device").value;
      const desk = $("mic-desk").checked;
      stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          ...(deviceId ? { deviceId: { exact: deviceId } } : {}),
          echoCancellation: false,
          // La console règle déjà le son : ces traitements l'abîmeraient.
          noiseSuppression: !desk,
          autoGainControl: !desk,
        },
      });
      context = new AudioContext({ sampleRate: SAMPLE_RATE });
      await context.audioWorklet.addModule("/static/micro-worklet.js");
      const node = new AudioWorkletNode(context, "micro", {
        channelCount: 1, // stéréo mélangée en mono
        channelCountMode: "explicit",
      });
      node.port.onmessage = (event) => onPacket(event.data);
      context.createMediaStreamSource(stream).connect(node);
      node.connect(context.destination); // sortie muette, garde le calcul actif
      await context.resume();
    } catch (error) {
      stop(errorText(error), true);
      return;
    }
    stream.getAudioTracks()[0].addEventListener("ended", () => {
      stop("Entrée audio débranchée. Rebranchez-la, puis redémarrez le micro.", true);
    });
    $("mic-toggle").disabled = false;
    $("mic-toggle").textContent = "Arrêter le micro";
    $("mic-device").disabled = true;
    $("mic-desk").disabled = true;
    silentPackets = 0;
    keepAwake();
    listDevices();
    connect();
  }

  function stop(text, isError) {
    active = false;
    ready = false;
    clearTimeout(retryTimer);
    waiting = [];
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ type: "stop" })); // le serveur finit la phrase
    } else if (ws) {
      ws.close();
    }
    ws = null;
    stream?.getTracks().forEach((track) => track.stop());
    stream = null;
    context?.close();
    context = null;
    wakeLock?.release().catch(() => {});
    wakeLock = null;
    $("mic-toggle").disabled = false;
    $("mic-toggle").textContent = "Démarrer le micro";
    $("mic-device").disabled = false;
    $("mic-desk").disabled = false;
    $("mic-level").style.width = "0";
    show(text || "Micro arrêté.", isError);
  }

  async function keepAwake() {
    try {
      wakeLock = await navigator.wakeLock?.request("screen");
    } catch {
      wakeLock = null; // non bloquant : la veille reste réglée par l'ordinateur
    }
  }

  // --- Envoi du son ------------------------------------------------------------------

  function connect() {
    const scheme = location.protocol === "https:" ? "wss" : "ws";
    const socket = new WebSocket(`${scheme}://${location.host}/ws/source`);
    ws = socket;
    socket.onopen = () => {
      const key = sessionStorage.getItem("ndzo.regie.key") || "";
      socket.send(JSON.stringify({ v: 1, type: "start", key, room }));
    };
    socket.onmessage = (event) => {
      if (socket !== ws) return;
      const msg = JSON.parse(event.data);
      if (msg.type === "ready") {
        ready = true;
        retry = 0;
        waiting.forEach((packet) => socket.send(packet));
        waiting = [];
        show("Micro en direct : parlez en anglais, avec une courte pause entre les phrases.");
      } else if (msg.type === "error" && !ready) {
        stop("Le serveur a refusé le micro. Rechargez la page et reconnectez-vous.", true);
      }
    };
    socket.onclose = (event) => {
      if (socket !== ws || !active) return;
      ready = false;
      if (event.code === 4000) {
        ws = null;
        stop("Le son est maintenant envoyé depuis un autre appareil : ce micro est arrêté.", true);
        return;
      }
      show("Connexion perdue, nouvel essai automatique…", true);
      retryTimer = setTimeout(connect, Math.min(5000, 500 * 2 ** retry));
      retry += 1;
    };
  }

  function onPacket({ pcm, peak }) {
    if (!active) return;
    const decibels = 20 * Math.log10(Math.max(peak, 0.001)); // de -60 à 0
    $("mic-level").style.width = `${Math.round(((decibels + 60) / 60) * 100)}%`;
    $("mic-level").classList.toggle("high", decibels > -1);

    if (!ready) {
      waiting.push(pcm);
      if (waiting.length > MAX_WAITING) waiting.shift();
      return;
    }
    if (ws.bufferedAmount < MAX_BUFFERED_BYTES) ws.send(pcm);

    const wasSilent = silentPackets >= SILENCE_PACKETS;
    silentPackets = decibels <= -55 ? silentPackets + 1 : 0;
    if (silentPackets === SILENCE_PACKETS) {
      show("Aucun son : vérifiez le câble et l'entrée audio choisie.", true);
    } else if (wasSilent && silentPackets === 0) {
      show("Micro en direct.");
    }
  }

  // --- Boutons -------------------------------------------------------------------------

  $("mic-toggle").addEventListener("click", () => (active ? stop() : start()));
  $("mic-device").addEventListener("change", () => {
    localStorage.setItem(DEVICE, $("mic-device").value);
  });
  $("mic-desk").checked = localStorage.getItem(DESK) === "1";
  $("mic-desk").addEventListener("change", () => {
    localStorage.setItem(DESK, $("mic-desk").checked ? "1" : "0");
  });
  navigator.mediaDevices?.addEventListener("devicechange", listDevices);
  document.addEventListener("visibilitychange", () => {
    if (active && document.visibilityState === "visible") keepAwake();
  });
  // Évite de couper le direct en fermant l'onglet par erreur.
  window.addEventListener("beforeunload", (event) => {
    if (active) event.preventDefault();
  });
  listDevices();
})();
