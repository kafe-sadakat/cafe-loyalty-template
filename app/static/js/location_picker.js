/*
 * Müdür paneli → Ayarlar → "İşletme Konumu ve Türü" (docs/LOCATION.md).
 * Harici kütüphane yok: OpenStreetMap karolarıyla küçük, sürüklenebilir harita. İğne hep haritanın ORTASINDADIR;
 * müdür haritayı kaydırıp iğneyi işletmenin kapısına getirir. Yalnızca karolar tile.openstreetmap.org'dan gelir
 * (CSP bu sayfada yalnızca o adrese izin verir). "Konumumu kullan" tarayıcı konumunu yalnızca bu forma yazar.
 */
(function () {
  "use strict";

  const TILE = 256;
  const TILE_URL = "https://tile.openstreetmap.org/{z}/{x}/{y}.png";
  const MIN_Z = 5;
  const MAX_Z = 19;
  const TR_CENTER = { lat: 39.0, lng: 35.2, z: 6 };
  const BOUNDS = { latMin: 35.8, latMax: 42.2, lngMin: 25.6, lngMax: 44.9 };

  const $ = (id) => document.getElementById(id);
  const say = (msg, type) => (window.toast ? window.toast(msg, type) : alert(msg));

  let provinces = [];
  const state = { lat: TR_CENTER.lat, lng: TR_CENTER.lng, z: TR_CENTER.z, hasPin: false };
  let mapEl = null;
  let tilesEl = null;
  let rafPending = false;
  let started = false;

  // ---------- Web Mercator ----------
  function project(lat, lng, z) {
    const scale = TILE * Math.pow(2, z);
    const s = Math.sin((Math.max(-85.0511, Math.min(85.0511, lat)) * Math.PI) / 180);
    return {
      x: ((lng + 180) / 360) * scale,
      y: (0.5 - Math.log((1 + s) / (1 - s)) / (4 * Math.PI)) * scale,
    };
  }
  function unproject(x, y, z) {
    const scale = TILE * Math.pow(2, z);
    const lng = (x / scale) * 360 - 180;
    const n = Math.PI - (2 * Math.PI * y) / scale;
    const lat = (180 / Math.PI) * Math.atan(0.5 * (Math.exp(n) - Math.exp(-n)));
    return { lat, lng };
  }

  function render() {
    rafPending = false;
    if (!mapEl) return;
    const w = mapEl.clientWidth;
    const h = mapEl.clientHeight;
    if (!w || !h) return;
    const z = state.z;
    const n = Math.pow(2, z);
    const c = project(state.lat, state.lng, z);
    const left = c.x - w / 2;
    const top = c.y - h / 2;
    const x0 = Math.floor(left / TILE);
    const x1 = Math.floor((left + w) / TILE);
    const y0 = Math.floor(top / TILE);
    const y1 = Math.floor((top + h) / TILE);
    const frag = document.createDocumentFragment();
    for (let tx = x0; tx <= x1; tx++) {
      for (let ty = y0; ty <= y1; ty++) {
        if (ty < 0 || ty >= n) continue;
        const wx = ((tx % n) + n) % n;
        const img = document.createElement("img");
        img.alt = "";
        img.draggable = false;
        img.decoding = "async";
        // OSM karo kuralı geçerli bir Referer ister; belge "no-referrer" olduğundan yalnızca karoda köken gönderilir.
        img.referrerPolicy = "strict-origin-when-cross-origin";
        img.src = TILE_URL.replace("{z}", z).replace("{x}", wx).replace("{y}", ty);
        img.style.cssText = "position:absolute;width:" + TILE + "px;height:" + TILE + "px;left:" +
          Math.round(tx * TILE - left) + "px;top:" + Math.round(ty * TILE - top) + "px;user-select:none;pointer-events:none";
        frag.appendChild(img);
      }
    }
    tilesEl.replaceChildren(frag);
    updateCoords();
  }
  function schedule() {
    if (!rafPending) {
      rafPending = true;
      requestAnimationFrame(render);
    }
  }

  function inTurkey(lat, lng) {
    return lat >= BOUNDS.latMin && lat <= BOUNDS.latMax && lng >= BOUNDS.lngMin && lng <= BOUNDS.lngMax;
  }

  function setView(lat, lng, z, hasPin) {
    state.lat = lat;
    state.lng = lng;
    if (z != null) state.z = Math.max(MIN_Z, Math.min(MAX_Z, z));
    if (hasPin != null) state.hasPin = hasPin;
    schedule();
  }

  function updateCoords() {
    const el = $("loc-coords");
    const pin = $("loc-pin");
    if (pin) pin.style.opacity = state.hasPin ? "1" : "0.55";
    if (!el) return;
    if (!state.hasPin) {
      el.textContent = "İğne henüz konmadı: haritayı sürükleyip iğneyi işletmenin kapısına getirin.";
      return;
    }
    const warn = inTurkey(state.lat, state.lng) ? "" : " ⚠️ Türkiye dışında";
    el.textContent = "İğne: " + state.lat.toFixed(6) + ", " + state.lng.toFixed(6) + warn;
  }

  // ---------- Etkileşim ----------
  function bindMap() {
    let drag = null;
    mapEl.addEventListener("pointerdown", (e) => {
      if (e.target.closest("button")) return;
      mapEl.setPointerCapture(e.pointerId);
      const c = project(state.lat, state.lng, state.z);
      drag = { id: e.pointerId, sx: e.clientX, sy: e.clientY, cx: c.x, cy: c.y, moved: false };
      mapEl.style.cursor = "grabbing";
    });
    mapEl.addEventListener("pointermove", (e) => {
      if (!drag || drag.id !== e.pointerId) return;
      const dx = e.clientX - drag.sx;
      const dy = e.clientY - drag.sy;
      if (Math.abs(dx) + Math.abs(dy) > 3) drag.moved = true;
      const p = unproject(drag.cx - dx, drag.cy - dy, state.z);
      state.lat = Math.max(-85, Math.min(85, p.lat));
      state.lng = ((p.lng + 540) % 360) - 180;
      schedule();
    });
    const end = (e) => {
      if (!drag || drag.id !== e.pointerId) return;
      if (drag.moved) state.hasPin = true;
      drag = null;
      mapEl.style.cursor = "grab";
      updateCoords();
    };
    mapEl.addEventListener("pointerup", end);
    mapEl.addEventListener("pointercancel", end);
    mapEl.addEventListener("wheel", (e) => {
      e.preventDefault();
      setView(state.lat, state.lng, state.z + (e.deltaY < 0 ? 1 : -1));
    }, { passive: false });
    mapEl.addEventListener("dblclick", (e) => {
      e.preventDefault();
      setView(state.lat, state.lng, state.z + 1);
    });
    $("loc-zoom-in").addEventListener("click", () => setView(state.lat, state.lng, state.z + 1));
    $("loc-zoom-out").addEventListener("click", () => setView(state.lat, state.lng, state.z - 1));
    window.addEventListener("resize", schedule);
  }

  // ---------- Google Haritalar bağlantısı / "41.0, 29.0" ----------
  function parseCoords(text) {
    const t = String(text || "").trim();
    if (!t) return null;
    const pats = [
      /!3d(-?\d{1,2}\.\d+)!4d(-?\d{1,3}\.\d+)/, // yer işareti (en doğru)
      /[?&](?:q|ll|query|center|destination|daddr)=(-?\d{1,2}\.\d+)\s*(?:,|%2C)\s*(-?\d{1,3}\.\d+)/i,
      /@(-?\d{1,2}\.\d+),(-?\d{1,3}\.\d+)/,
      /^(-?\d{1,2}[.,]\d+)\s*[,; ]\s*(-?\d{1,3}[.,]\d+)$/,
    ];
    for (const re of pats) {
      const m = t.match(re);
      if (m) {
        const lat = parseFloat(m[1].replace(",", "."));
        const lng = parseFloat(m[2].replace(",", "."));
        if (isFinite(lat) && isFinite(lng)) return { lat, lng };
      }
    }
    return null;
  }

  function useLink() {
    const raw = $("loc-gmaps").value;
    if (/maps\.app\.goo\.gl|goo\.gl\/maps/i.test(raw)) {
      say("Kısa bağlantıdan konum okunamıyor. Bağlantıyı tarayıcıda açıp adres çubuğundaki uzun adresi yapıştırın ya da iğneyi haritada taşıyın.", "error");
      return;
    }
    const p = parseCoords(raw);
    if (!p) {
      say("Bağlantıda konum bulunamadı. Google Haritalar'da işletmeyi açıp adres çubuğundaki bağlantıyı yapıştırın.", "error");
      return;
    }
    if (!inTurkey(p.lat, p.lng)) {
      say("Bu konum Türkiye sınırları dışında görünüyor.", "error");
      return;
    }
    setView(p.lat, p.lng, 17, true);
    say("Konum bağlantıdan alındı. İğneyi gerekirse ince ayarlayın, sonra Kaydet'e basın.", "ok");
  }

  function useMyLocation() {
    if (!("geolocation" in navigator)) {
      say("Bu tarayıcı konum desteklemiyor. İğneyi haritada taşıyın.", "error");
      return;
    }
    const btn = $("loc-gps");
    btn.disabled = true;
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        btn.disabled = false;
        const c = pos.coords;
        if (!inTurkey(c.latitude, c.longitude)) {
          say("Bulunan konum Türkiye dışında. İğneyi haritada taşıyın.", "error");
          return;
        }
        setView(c.latitude, c.longitude, 18, true);
        say("Konumunuz alındı (yaklaşık ±" + Math.round(c.accuracy) + " m). Gerekirse iğneyi kapıya kaydırın.", "ok");
      },
      (err) => {
        btn.disabled = false;
        say(err && err.code === 1
          ? "Konum izni verilmedi. Tarayıcı ayarlarından izin verin ya da iğneyi haritada taşıyın."
          : "Konum alınamadı. İşletmedeyken tekrar deneyin ya da iğneyi haritada taşıyın.", "error");
      },
      { enableHighAccuracy: true, timeout: 12000, maximumAge: 0 },
    );
  }

  // ---------- İl / ilçe ----------
  function fillCities(selected) {
    const sel = $("loc-city");
    sel.replaceChildren(new Option("İl seçin", ""));
    provinces.forEach((p) => sel.add(new Option(p.il, p.il, false, p.il === selected)));
  }
  function fillDistricts(city, selected) {
    const sel = $("loc-district");
    sel.replaceChildren(new Option(city ? "İlçe seçin" : "Önce il seçin", ""));
    const p = provinces.find((x) => x.il === city);
    sel.disabled = !p;
    if (p) p.ilceler.forEach((d) => sel.add(new Option(d, d, false, d === selected)));
  }

  function fill(loc) {
    loc = loc || {};
    $("loc-sector").value = loc.sector || "";
    fillCities(loc.city || "");
    fillDistricts(loc.city || "", loc.district || "");
    $("loc-address").value = loc.address || "";
    if (loc.lat != null && loc.lng != null) {
      setView(loc.lat, loc.lng, 17, true);
    } else {
      const p = provinces.find((x) => x.il === loc.city);
      if (p) setView(p.lat, p.lng, 12, false);
      else setView(TR_CENTER.lat, TR_CENTER.lng, TR_CENTER.z, false);
    }
    $("loc-missing").classList.toggle("hidden", !!(loc.city && loc.district && loc.lat != null));
  }

  // İl değiştiyse ve iğne o ile uzaksa (~60 km+) iğneyi kaldırıp haritayı yeni ile taşır.
  function pinNear(p) {
    const dLat = (state.lat - p.lat) * 111;
    const dLng = (state.lng - p.lng) * 111 * Math.cos((p.lat * Math.PI) / 180);
    return Math.sqrt(dLat * dLat + dLng * dLng) < 60;
  }

  async function save(e) {
    e.preventDefault();
    const city = $("loc-city").value;
    const district = $("loc-district").value;
    if (city && !district) {
      say("İlçe seçin.", "error");
      return;
    }
    if (city && state.hasPin && !inTurkey(state.lat, state.lng)) {
      say("İğne Türkiye sınırları dışında. Haritayı işletmenin üzerine taşıyın.", "error");
      return;
    }
    const withPin = !!(city && state.hasPin);
    const body = {
      sector: $("loc-sector").value,
      city: city,
      district: district,
      address: $("loc-address").value.trim(),
      lat: withPin ? Number(state.lat.toFixed(6)) : null,
      lng: withPin ? Number(state.lng.toFixed(6)) : null,
    };
    const res = await window.api("api/admin/location", { method: "POST", body: body });
    if (res.status === "success") {
      fill(res.location);
      say(city && !withPin
        ? "Kaydedildi. İğne konmadığı için işletme uygulamanın haritasında görünmez."
        : (res.message || "Konum kaydedildi"), "ok");
    } else {
      say(res.message || "Konum kaydedilemedi", "error");
    }
  }

  async function clearLocation() {
    const msg = "İşletmenin il, ilçe, adres ve harita konumu silinsin mi? Uygulamada konumsuz görünür.";
    const ok = window.confirmBox ? await window.confirmBox(msg, "Sil") : confirm(msg);
    if (!ok) return;
    const res = await window.api("api/admin/location", { method: "POST", body: { sector: $("loc-sector").value } });
    if (res.status === "success") {
      fill(res.location);
      say("Konum kaldırıldı", "ok");
    } else say(res.message || "Konum kaldırılamadı", "error");
  }

  async function init() {
    if (started || !$("card-location")) return;
    started = true;
    mapEl = $("loc-map");
    tilesEl = $("loc-tiles");
    bindMap();
    $("loc-city").addEventListener("change", () => {
      const city = $("loc-city").value;
      fillDistricts(city, "");
      const p = provinces.find((x) => x.il === city);
      if (p && !(state.hasPin && pinNear(p))) setView(p.lat, p.lng, 12, false);
    });
    $("loc-gps").addEventListener("click", useMyLocation);
    $("loc-gmaps-use").addEventListener("click", useLink);
    $("loc-gmaps").addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); useLink(); } });
    $("loc-clear").addEventListener("click", clearLocation);
    $("location-form").addEventListener("submit", save);
    try {
      const res = await fetch(window.APP_BASE + "static/data/tr_il_ilce.json", { credentials: "same-origin" });
      provinces = await res.json();
    } catch (err) {
      say("İl / ilçe listesi yüklenemedi. Sayfayı yenileyin.", "error");
      return;
    }
    const res = await window.api("api/admin/location");
    fill(res.status === "success" ? res.location : {});
  }

  // Ayarlar sekmesi gizliyken harita genişliği 0'dır: kart görünür olunca başlat / yeniden çiz.
  function whenVisible() {
    const card = $("card-location");
    if (!card) return;
    if (typeof IntersectionObserver === "function") {
      new IntersectionObserver((entries) => {
        if (entries.some((en) => en.isIntersecting)) { init(); schedule(); }
      }).observe(card);
    } else {
      init();
    }
  }

  window.LocationPicker = { init: init, parseCoords: parseCoords };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", whenVisible);
  else whenVisible();
})();
