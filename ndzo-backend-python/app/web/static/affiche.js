// Affiche l'adresse en clair sous le QR code (pour qui ne peut pas scanner).
"use strict";
document.getElementById("url").textContent = location.href.replace(/\/affiche\/?$/, "");
