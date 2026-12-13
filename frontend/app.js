const apiBaseInput = document.getElementById("apiBase");
if (window.APP_CONFIG && window.APP_CONFIG.apiBase) {
  apiBaseInput.value = window.APP_CONFIG.apiBase;
}

function apiBase() {
  return apiBaseInput.value.replace(/\/+$/, "");
}

// ---- tabs ----
document.querySelectorAll(".tab-btn").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".tab-btn").forEach((b) => b.classList.remove("active"));
    document.querySelectorAll(".tab-panel").forEach((p) => p.classList.remove("active"));
    btn.classList.add("active");
    document.getElementById(`tab-${btn.dataset.tab}`).classList.add("active");
  });
});

// ---- aroundme ----
const aroundmeForm = document.getElementById("aroundmeForm");
const aroundmeStatus = document.getElementById("aroundmeStatus");
const aroundmeTable = document.getElementById("aroundmeTable");
const aroundmeTbody = aroundmeTable.querySelector("tbody");
const sortSelect = document.getElementById("sort");
const fuelField = document.getElementById("fuelField");
const priceCol = document.getElementById("priceCol");

const fuelSelect = document.getElementById("fuel");

// "Elettrico" in the fuel picker searches EV charging stations (PUN) instead
// of fuel stations: the API allows only sort=distance and no self filter
// there, and adds the potenza filter (ac | dc < 150 kW | hpc >= 150 kW)
const ELETTRICO = "Elettrico";
const EV_PREFIX = "ev-";

function isElettrico() {
  return fuelSelect.value === ELETTRICO;
}

function updateSearchMode() {
  const ev = isElettrico();
  fuelField.classList.toggle("hidden", !ev && sortSelect.value === "alpha");
  document.getElementById("sortField").classList.toggle("mode-off", ev);
  document.getElementById("selfField").classList.toggle("mode-off", ev);
  document.getElementById("potenzaField").classList.toggle("mode-off", !ev);
}

sortSelect.addEventListener("change", updateSearchMode);
fuelSelect.addEventListener("change", updateSearchMode);
updateSearchMode(); // browsers may restore the selects on reload

// ---- short/advanced search form ----
const advancedToggle = document.getElementById("advancedToggle");
const advancedFields = aroundmeForm.querySelectorAll(".advanced");

advancedToggle.addEventListener("click", () => {
  const expand = advancedFields[0].classList.contains("hidden");
  advancedFields.forEach((el) => el.classList.toggle("hidden", !expand));
  advancedToggle.textContent = expand ? "Ricerca semplice" : "Ricerca avanzata";
});

document.getElementById("geoBtn").addEventListener("click", () => locateUser({ search: false }));

function locateUser({ search }) {
  if (!navigator.geolocation) {
    setStatus(
      aroundmeStatus,
      "Il browser non supporta la geolocalizzazione. Inserisci indirizzo o coordinate manualmente per trovare i distributori vicino a te.",
      "warning"
    );
    return;
  }
  navigator.geolocation.getCurrentPosition(
    async (pos) => {
      const lat = pos.coords.latitude;
      const lon = pos.coords.longitude;
      document.getElementById("lat").value = lat.toFixed(6);
      document.getElementById("lon").value = lon.toFixed(6);
      try {
        const address = await reverseGeocode(lat, lon);
        if (address) addressInput.value = address;
      } catch (_) {
        // reverse geocode is best-effort, ignore failures
      }
      if (search) await runAroundmeSearch();
    },
    () => {
      setStatus(
        aroundmeStatus,
        "Non abbiamo potuto accedere alla tua posizione. Condividila per vedere subito i distributori di carburante più vicini a te, oppure inserisci indirizzo o coordinate manualmente.",
        "warning"
      );
    }
  );
}

// try to locate the user and run a default search as soon as the page loads
locateUser({ search: true });

// ---- address autocomplete + geocoding (OpenStreetMap Nominatim) ----
const NOMINATIM_SEARCH_URL = "https://nominatim.openstreetmap.org/search";
const NOMINATIM_REVERSE_URL = "https://nominatim.openstreetmap.org/reverse";

const addressInput = document.getElementById("address");
const addressSuggestions = document.getElementById("addressSuggestions");
let addressDebounceTimer = null;
let addressAbortController = null;

addressInput.addEventListener("input", () => {
  const q = addressInput.value.trim();
  clearTimeout(addressDebounceTimer);
  if (q.length < 3) {
    hideAddressSuggestions();
    return;
  }
  addressDebounceTimer = setTimeout(() => searchAddress(q), 400);
});

document.addEventListener("click", (e) => {
  if (!addressInput.contains(e.target) && !addressSuggestions.contains(e.target)) {
    hideAddressSuggestions();
  }
});

async function searchAddress(q) {
  if (addressAbortController) addressAbortController.abort();
  addressAbortController = new AbortController();

  const params = new URLSearchParams({ format: "json", q, addressdetails: "1", limit: "5" });

  try {
    const res = await fetch(`${NOMINATIM_SEARCH_URL}?${params}`, {
      signal: addressAbortController.signal,
      headers: { Accept: "application/json" },
    });
    const data = await res.json();
    renderAddressSuggestions(data);
  } catch (err) {
    if (err.name !== "AbortError") hideAddressSuggestions();
  }
}

function renderAddressSuggestions(results) {
  addressSuggestions.innerHTML = "";
  if (!results || results.length === 0) {
    hideAddressSuggestions();
    return;
  }
  for (const r of results) {
    const li = document.createElement("li");
    li.textContent = r.display_name;
    li.addEventListener("click", () => {
      document.getElementById("lat").value = parseFloat(r.lat).toFixed(6);
      document.getElementById("lon").value = parseFloat(r.lon).toFixed(6);
      addressInput.value = r.display_name;
      hideAddressSuggestions();
    });
    addressSuggestions.appendChild(li);
  }
  addressSuggestions.classList.remove("hidden");
}

function hideAddressSuggestions() {
  addressSuggestions.classList.add("hidden");
  addressSuggestions.innerHTML = "";
}

async function reverseGeocode(lat, lon) {
  const params = new URLSearchParams({ format: "json", lat, lon });
  const res = await fetch(`${NOMINATIM_REVERSE_URL}?${params}`, {
    headers: { Accept: "application/json" },
  });
  const data = await res.json();
  return data.display_name || null;
}

function setStatus(el, msg, variant = false) {
  el.textContent = msg;
  el.classList.toggle("error", variant === true || variant === "error");
  el.classList.toggle("warning", variant === "warning");
}

aroundmeForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  await runAroundmeSearch();
});

["radius", "sort", "order", "fuel", "self", "potenza"].forEach((id) => {
  document.getElementById(id).addEventListener("change", () => {
    const lat = document.getElementById("lat").value.trim();
    const lon = document.getElementById("lon").value.trim();
    if (lat && lon) runAroundmeSearch();
  });
});

async function runAroundmeSearch() {
  const lat = document.getElementById("lat").value.trim();
  const lon = document.getElementById("lon").value.trim();
  const radius = document.getElementById("radius").value;
  const ev = isElettrico();
  const sort = ev ? "distance" : sortSelect.value;
  const order = document.getElementById("order").value;
  const fuel = fuelSelect.value;
  const self = document.getElementById("self").value;
  const potenza = document.getElementById("potenza").value;

  const params = new URLSearchParams({ lat, lon, radius, sort, order });
  if (ev || sort === "price") params.set("fuel", fuel);
  if (self && !ev) params.set("self", self);
  if (potenza && ev) params.set("potenza", potenza);

  aroundmeTable.classList.add("hidden");
  cheapestCard.classList.add("hidden");
  setStatus(aroundmeStatus, "Ricerca in corso...");

  try {
    const res = await fetch(`${apiBase()}/aroundme?${params}`);
    const data = await res.json();
    if (!res.ok) {
      setStatus(
        aroundmeStatus,
        ev && res.status === 503
          ? "Colonnine di ricarica non disponibili, riprova più tardi."
          : data.error || "Errore.",
        true
      );
      return;
    }
    data.elettrico = ev; // the response doesn't echo fuel
    lastAroundmeData = data;
    lastAroundmeCenter = { lat: parseFloat(lat), lon: parseFloat(lon) };
    renderAroundme(data);
    resetToTableView();
    if (document.querySelector('.view-btn[data-view="map"]').classList.contains("active")) {
      showAroundmeMap(lastAroundmeData, lastAroundmeCenter.lat, lastAroundmeCenter.lon);
    }
  } catch (err) {
    setStatus(aroundmeStatus, `Impossibile contattare l'API: ${err.message}`, true);
  }
}

let lastAroundmeData = null;
let lastAroundmeCenter = null;

function resetToTableView() {
  document.querySelectorAll(".view-btn[data-view]").forEach((b) => b.classList.remove("active"));
  document.querySelector('.view-btn[data-view="table"]').classList.add("active");
  updateCheapestHint();
  document.getElementById("aroundmeMap").classList.add("hidden");
}

function renderAroundme(data) {
  aroundmeTbody.innerHTML = "";
  // last column: price (sort=price) or, for charging stations, max power
  const showLast = data.elettrico || data.sort === "price";
  priceCol.textContent = data.elettrico ? "Potenza max (kW)" : "Prezzo";
  priceCol.classList.toggle("hidden", !showLast);

  if (data.results.length === 0) {
    setStatus(
      aroundmeStatus,
      data.elettrico
        ? "Nessuna colonnina di ricarica trovata nel raggio indicato."
        : "Nessun impianto trovato nel raggio indicato."
    );
    return;
  }
  const what = data.elettrico ? "colonnine di ricarica" : "impianti";
  setStatus(aroundmeStatus, `${data.count} ${what} entro ${formatNumber(data.radiusKm)} km.`);
  renderCheapest(data); // none for charging stations: they have no prezzo

  data.results.forEach((it, idx) => {
    const tr = document.createElement("tr");
    tr.className = "row-clickable";
    tr.dataset.id = it.idImpianto;
    tr.title = it.nomeImpianto || "";
    tr.innerHTML = `
      <td class="row-num">${idx + 1}</td>
      <td><span class="brand-cell">${brandBadge(it)}${escapeHtml(it.bandiera || "")}</span></td>
      <td>${escapeHtml(it.comune || "")}</td>
      <td>${formatNumber(it.distanceKm)}</td>
      <td class="${showLast ? "" : "hidden"}">${formatNumber(data.elettrico ? it.potenzaMaxKw : it.prezzo)}</td>
    `;
    aroundmeTbody.appendChild(tr);
  });

  aroundmeTbody.querySelectorAll(".row-clickable").forEach((tr) => {
    tr.addEventListener("click", () => {
      document.querySelector('[data-tab="gestore"]').click();
      document.getElementById("idImpianto").value = tr.dataset.id;
      gestoreForm.requestSubmit();
    });
  });

  aroundmeTable.classList.remove("hidden");
}

// ---- "Il più economico in zona" ----
// Same rule and content as the mobile apps (MyPBKit NearbySearchResult.cheapest,
// CheapestStationCard): the lowest price, ties to the nearest; its rank is its
// position in the results. None with alphabetical sort (no prices), nor when
// `limit` cut the most expensive ones off a descending list: the real cheapest
// isn't among them. The web doesn't send `limit` today; the rule is kept anyway.
const cheapestCard = document.getElementById("cheapestCard");
let cheapestId = null;

// "0,94 km" / "12,5 km", as in the apps (MyPBFormat.distance)
function formatDistance(km) {
  return km.toLocaleString("it-IT", { maximumFractionDigits: km < 10 ? 2 : 1 }) + " km";
}

function cheapestOf(data) {
  const truncated = (data.total ?? data.count) > data.count;
  if (truncated && data.order === "desc") return null;
  let best = null;
  data.results.forEach((it, idx) => {
    if (it.prezzo === null || it.prezzo === undefined) return;
    if (
      !best ||
      it.prezzo < best.item.prezzo ||
      (it.prezzo === best.item.prezzo && it.distanceKm < best.item.distanceKm)
    ) {
      best = { rank: idx + 1, item: it };
    }
  });
  return best;
}

// MIMIT registry strings are mostly ALL CAPS: "VIA ROMA 1" -> "Via Roma 1";
// mixed-case strings (brands like "Api-Ip") are kept (MyPBFormat.displayCase)
function displayCase(text) {
  if (!text || text !== text.toLocaleUpperCase("it-IT")) return text || "";
  let out = "";
  let capitalizeNext = true;
  for (const ch of text.toLocaleLowerCase("it-IT")) {
    out += capitalizeNext ? ch.toLocaleUpperCase("it-IT") : ch;
    capitalizeNext = !/\p{L}/u.test(ch);
  }
  return out;
}

// the brand, except for unbranded "Pompe Bianche", where every row would
// read the same: those show the station name (Station.listTitle)
function listTitle(it) {
  const brand = (it.bandiera || "").trim();
  if (brand && brand.toLowerCase() !== "pompe bianche") return brand;
  return displayCase(it.nomeImpianto) || brand || `Impianto ${it.idImpianto}`;
}

function renderCheapest(data) {
  const best = cheapestOf(data);
  cheapestId = best ? best.item.idImpianto : null;
  cheapestCard.classList.toggle("hidden", !best);
  if (!best) return;

  const { rank, item } = best;
  const address = [item.indirizzo, item.comune]
    .map((s) => displayCase((s || "").trim()))
    .filter(Boolean)
    .join(", ");
  const details = [`N. ${rank}`, formatDistance(item.distanceKm), address].filter(Boolean).join(" · ");
  const price = `${formatPrice(item.prezzo)} €`;

  const name = cheapestCard.querySelector(".cheapest-name");
  name.innerHTML = brandBadge(item); // built from escaped values
  const title = document.createElement("span");
  title.className = "cheapest-title";
  title.textContent = listTitle(item);
  name.append(title);
  cheapestCard.querySelector(".cheapest-details").textContent = details;
  cheapestCard.querySelector(".cheapest-price").textContent = price;
  cheapestCard.dataset.id = item.idImpianto;
  cheapestCard.setAttribute(
    "aria-label",
    `Il più economico in zona: ${listTitle(item)}, ${price}, ${details}`
  );
  updateCheapestHint();
}

function isMapView() {
  return document.querySelector('.view-btn[data-view="map"]').classList.contains("active");
}

// table: opens "Dettagli e prezzi", like the apps' list; map: shows its pin
// and popup, like the apps' map
function updateCheapestHint() {
  cheapestCard.title = isMapView() ? "Mostra sulla mappa" : "Apri dettagli e prezzi";
}

function openCheapest() {
  if (!cheapestId) return;
  const marker = isMapView() && aroundmeMarkerById.get(cheapestId);
  if (marker) {
    aroundmeMapObj.setView(marker.getLatLng(), Math.max(aroundmeMapObj.getZoom(), 15));
    marker.openPopup();
    return;
  }
  document.querySelector('[data-tab="gestore"]').click();
  document.getElementById("idImpianto").value = cheapestId;
  gestoreForm.requestSubmit();
}

cheapestCard.addEventListener("click", openCheapest);
cheapestCard.addEventListener("keydown", (e) => {
  if (e.key === "Enter" || e.key === " ") {
    e.preventDefault();
    openCheapest();
  }
});

// ---- gestore ----
const gestoreForm = document.getElementById("gestoreForm");
const gestoreStatus = document.getElementById("gestoreStatus");
const gestoreDetail = document.getElementById("gestoreDetail");

gestoreForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  const id = document.getElementById("idImpianto").value.trim();
  gestoreDetail.classList.add("hidden");
  setStatus(gestoreStatus, "Ricerca in corso...");

  try {
    const res = await fetch(`${apiBase()}/gestore/${encodeURIComponent(id)}`);
    const data = await res.json();
    if (!res.ok) {
      setStatus(gestoreStatus, data.error || "Errore.", true);
      return;
    }
    setStatus(gestoreStatus, "");
    renderGestore(data);
  } catch (err) {
    setStatus(gestoreStatus, `Impossibile contattare l'API: ${err.message}`, true);
  }
});

function renderGestore(data) {
  if (String(data.idImpianto).startsWith(EV_PREFIX)) {
    renderRicarica(data);
    return;
  }
  document.getElementById("storico").classList.remove("hidden");
  const rows = (data.prezzi || [])
    .map(
      (p) => `
      <tr>
        <td>${escapeHtml(p.carburante)}</td>
        <td>${formatNumber(p.prezzo)}</td>
        <td>${p.isSelf === "1" ? "Self" : "Servito"}</td>
        <td>${escapeHtml(p.dataComunicazione)}</td>
      </tr>`
    )
    .join("");

  document.getElementById("gestoreInfo").innerHTML = `
    <h2>${escapeHtml(data.nomeImpianto || "")}</h2>
    <dl>
      <dt>idImpianto</dt><dd>${escapeHtml(data.idImpianto)}</dd>
      <dt>Gestore</dt><dd>${escapeHtml(data.gestore || "")}</dd>
      <dt>Bandiera</dt><dd><span class="brand-cell">${brandBadge(data)}${escapeHtml(data.bandiera || "")}</span></dd>
      <dt>Tipo impianto</dt><dd>${escapeHtml(data.tipoImpianto || "")}</dd>
      <dt>Indirizzo</dt><dd>${escapeHtml(data.indirizzo || "")}</dd>
      <dt>Comune</dt><dd>${escapeHtml(data.comune || "")} (${escapeHtml(data.provincia || "")})</dd>
      <dt>Coordinate</dt><dd>${escapeHtml(data.latitudine)}, ${escapeHtml(data.longitudine)}</dd>
    </dl>
    <div class="wrap-x">
      <table class="results-table">
        <thead>
          <tr><th>Carburante</th><th>Prezzo</th><th>Tipo</th><th>Comunicato il</th></tr>
        </thead>
        <tbody>${rows || '<tr><td colspan="4">Nessun prezzo disponibile.</td></tr>'}</tbody>
      </table>
    </div>
  `;
  gestoreDetail.classList.remove("hidden");
  showGestoreMap(data);
  openStorico(data.idImpianto);
}

// ---- EV charging station detail (idImpianto "ev-<PUN locationId>") ----
// The PUN has no station name: nome, gestore and bandiera are all the
// operator, so only one is shown. No prices and no history (the API answers
// 404 to /storico): the connectors take the prices' place.
function renderRicarica(data) {
  const rows = (data.connettori || [])
    .map(
      (c) => `
      <tr>
        <td>${escapeHtml(presaLabel(c.presa))}</td>
        <td>${escapeHtml(c.corrente || "")}</td>
        <td>${formatNumber(c.potenzaKw)}</td>
        <td>${formatNumber(c.quanti)}</td>
      </tr>`
    )
    .join("");

  document.getElementById("gestoreInfo").innerHTML = `
    <h2>${escapeHtml(data.nomeImpianto || "Colonnina di ricarica")}</h2>
    <dl>
      <dt>idImpianto</dt><dd>${escapeHtml(data.idImpianto)}</dd>
      <dt>Operatore</dt><dd><span class="brand-cell">${brandBadge(data)}${escapeHtml(data.gestore || "")}</span></dd>
      <dt>Indirizzo</dt><dd>${escapeHtml(data.indirizzo || "")}</dd>
      <dt>Comune</dt><dd>${escapeHtml(data.comune || "")}${data.provincia ? ` (${escapeHtml(data.provincia)})` : ""}</dd>
      <dt>Coordinate</dt><dd>${escapeHtml(data.latitudine)}, ${escapeHtml(data.longitudine)}</dd>
    </dl>
    <div class="wrap-x">
      <table class="results-table">
        <thead>
          <tr><th>Presa</th><th>Corrente</th><th>Potenza (kW)</th><th>Quante</th></tr>
        </thead>
        <tbody>${rows || '<tr><td colspan="4">Nessun connettore disponibile.</td></tr>'}</tbody>
      </table>
    </div>
  `;
  storico.id = null;
  storico.request++; // drop a history response still in flight
  document.getElementById("storico").classList.add("hidden");
  gestoreDetail.classList.remove("hidden");
  showGestoreMap(data);
}

// OCPI connector standards (PUN "standard") -> the names drivers know
const PRESE = {
  IEC_62196_T1: "Tipo 1",
  IEC_62196_T1_COMBO: "CCS Combo 1",
  IEC_62196_T2: "Tipo 2",
  IEC_62196_T2_COMBO: "CCS Combo 2",
  IEC_62196_T3A: "Tipo 3A",
  IEC_62196_T3C: "Tipo 3C",
  CHADEMO: "CHAdeMO",
  CHAOJI: "ChaoJi",
  GBT_AC: "GB/T AC",
  GBT_DC: "GB/T DC",
  DOMESTIC_F: "Schuko",
  DOMESTIC_L: "Presa italiana",
  TESLA_R: "Tesla",
  TESLA_S: "Tesla",
  NACS: "NACS (Tesla)",
  IEC_60309_2_single_16: "CEE monofase",
  IEC_60309_2_three_16: "CEE trifase 16 A",
  IEC_60309_2_three_32: "CEE trifase 32 A",
  IEC_60309_2_three_64: "CEE trifase 64 A",
};

function presaLabel(standard) {
  if (!standard) return "Non indicata";
  return PRESE[standard] || standard;
}

// ---- price history ("Andamento prezzi", gestore tab) ----
// GET /gestore/<id>/storico: one series per (carburante, isSelf) with a
// point per day and its statistiche. On days without data the API carries
// the last recorded price (dataPrezzo = the day it comes from), so prezzo is
// null only before the first known price. The chart shows one fuel at a time
// (fuels sit far apart on a price scale, a shared axis would flatten the
// variations that matter), self and servito as two step lines: a price holds
// until the next change; carried stretches are dashed.
const storicoEl = {
  status: document.getElementById("storicoStatus"),
  body: document.getElementById("storicoBody"),
  fuel: document.getElementById("storicoFuel"),
  fuelField: document.querySelector("#storico .storico-fuel"),
  custom: document.getElementById("storicoCustom"),
  dal: document.getElementById("storicoDal"),
  al: document.getElementById("storicoAl"),
  partial: document.getElementById("storicoPartial"),
  chartBox: document.getElementById("storicoChartBox"),
  canvas: document.getElementById("storicoCanvas"),
  statsBody: document.getElementById("storicoStatsBody"),
  dataHead: document.getElementById("storicoDataHead"),
  dataBody: document.getElementById("storicoDataBody"),
};
const STORICO_MAX_GIORNI = 365; // same limit as the API for custom ranges
const FUEL_ORDER = ["Benzina", "Gasolio", "GPL", "Metano"];
const storico = {
  id: null,
  periodo: "anno",
  dal: null,
  al: null,
  data: null,
  fuel: null,
  request: 0, // id of the latest request: older responses are dropped
  chart: null,
};

function openStorico(idImpianto) {
  storico.id = idImpianto;
  storico.data = null;
  storicoEl.body.classList.add("hidden");
  loadStorico();
}

document.querySelectorAll("#storico [data-periodo]").forEach((btn) => {
  btn.addEventListener("click", () => {
    setPeriodoButtons(btn.dataset.periodo);
    if (btn.dataset.periodo === "custom") {
      showCustomRange();
      return; // loads on "Mostra"
    }
    storicoEl.custom.classList.add("hidden");
    storico.periodo = btn.dataset.periodo;
    loadStorico();
  });
});

function setPeriodoButtons(periodo) {
  document.querySelectorAll("#storico [data-periodo]").forEach((b) => {
    const on = b.dataset.periodo === periodo;
    b.classList.toggle("active", on);
    b.setAttribute("aria-pressed", String(on));
  });
}

function showCustomRange() {
  const today = new Date();
  storicoEl.dal.min = storicoEl.al.min = isoDay(addDays(today, -STORICO_MAX_GIORNI));
  storicoEl.dal.max = storicoEl.al.max = isoDay(today);
  if (!storicoEl.dal.value) storicoEl.dal.value = isoDay(addDays(today, -30));
  if (!storicoEl.al.value) storicoEl.al.value = isoDay(today);
  storicoEl.custom.classList.remove("hidden");
  storicoEl.dal.focus();
}

storicoEl.custom.addEventListener("submit", (e) => {
  e.preventDefault(); // min/max/required are checked by the browser first
  if (storicoEl.dal.value > storicoEl.al.value) {
    setStatus(storicoEl.status, "La data iniziale deve precedere quella finale.", true);
    return;
  }
  storico.periodo = "custom";
  storico.dal = storicoEl.dal.value;
  storico.al = storicoEl.al.value;
  loadStorico();
});

storicoEl.fuel.addEventListener("change", () => {
  storico.fuel = storicoEl.fuel.value;
  renderStorico();
});

// the chart reads its colors from CSS: redraw when the OS theme changes
window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => {
  if (storico.data) renderStorico();
});

async function loadStorico() {
  if (!storico.id) return;
  const req = ++storico.request;
  const params = new URLSearchParams({ periodo: storico.periodo });
  if (storico.periodo === "custom") {
    params.set("dal", storico.dal);
    params.set("al", storico.al);
  }
  // keep the previous render, dimmed, while the new period loads
  storicoEl.body.classList.add("loading");
  if (!storico.data) setStatus(storicoEl.status, "Caricamento dello storico...");
  try {
    const res = await fetch(
      `${apiBase()}/gestore/${encodeURIComponent(storico.id)}/storico?${params}`
    );
    const data = await res.json().catch(() => ({}));
    if (req !== storico.request) return;
    if (!res.ok) {
      showStoricoMessage(
        res.status === 503
          ? "Storico prezzi non disponibile, riprova più tardi."
          : data.error || `Errore ${res.status}.`,
        true
      );
      return;
    }
    storico.data = data;
    renderStorico();
  } catch (err) {
    if (req !== storico.request) return;
    showStoricoMessage(`Impossibile contattare l'API: ${err.message}`, true);
  } finally {
    if (req === storico.request) storicoEl.body.classList.remove("loading");
  }
}

function showStoricoMessage(msg, isError = false) {
  storico.data = null;
  storicoEl.body.classList.add("hidden");
  setStatus(storicoEl.status, msg, isError);
}

function renderStorico() {
  const serie = storico.data.serie || [];
  if (!serie.length) {
    // giorniDisponibili = 0: no MIMIT data at all for the period (e.g. a
    // quarter not yet published), not a station without prices
    showStoricoMessage(
      storico.data.giorniDisponibili === 0
        ? "Per questo periodo i prezzi MIMIT non sono ancora disponibili: " +
            "l'archivio storico viene pubblicato a fine trimestre."
        : "Nessun prezzo registrato per questo impianto nel periodo scelto."
    );
    storicoEl.fuel.replaceChildren();
    storicoEl.fuelField.classList.add("hidden");
    return;
  }
  storicoEl.fuelField.classList.remove("hidden");

  const fuels = [...new Set(serie.map((s) => s.carburante))].sort(compareFuels);
  if (!fuels.includes(storico.fuel)) storico.fuel = fuels[0];
  storicoEl.fuel.replaceChildren(
    ...fuels.map((f) => new Option(f, f, false, f === storico.fuel))
  );

  // self first: the color follows the entity (self/servito), never the order
  const sel = serie
    .filter((s) => s.carburante === storico.fuel)
    .sort((a, b) => Number(b.isSelf === "1") - Number(a.isSelf === "1"));

  setStatus(storicoEl.status, "");
  storicoEl.body.classList.remove("hidden");
  renderStoricoPartial(sel);
  renderStoricoChart(sel);
  renderStoricoStats(sel);
  renderStoricoTable(sel);
}

function compareFuels(a, b) {
  const ia = FUEL_ORDER.indexOf(a), ib = FUEL_ORDER.indexOf(b);
  if (ia !== -1 || ib !== -1) return (ia === -1 ? 99 : ia) - (ib === -1 ? 99 : ib);
  return a.localeCompare(b, "it");
}

const seriesName = (s) => (s.isSelf === "1" ? "Self" : "Servito");
const seriesColorVar = (s) => (s.isSelf === "1" ? "--series-self" : "--series-servito");
const fuelUnit = (fuel) => (/metano|gnl|lng/i.test(fuel) ? "€/kg" : "€/l");

function formatPrice(n) {
  if (n === null || n === undefined) return "—";
  return n.toLocaleString("it-IT", { minimumFractionDigits: 3, maximumFractionDigits: 3 });
}

// a point whose price was recorded on an earlier day (carried by the API)
const isCarried = (p) => p.prezzo !== null && p.dataPrezzo != null && p.dataPrezzo !== p.data;

function renderStoricoPartial(sel) {
  const st = sel.map((s) => s.statistiche);
  const conDati = Math.max(...st.map((x) => x.giorniConDati));
  const totali = st[0].giorniTotali;
  const partial = conDati < totali;
  // days before the first known price have no value at all
  const uncovered = st.some((x) => (x.giorniCoperti ?? x.giorniConDati) < totali);
  storicoEl.partial.classList.toggle("hidden", !partial);
  storicoEl.partial.textContent = partial
    ? `Dati parziali: ${conDati} ${conDati === 1 ? "giorno" : "giorni"} su ${totali} ${conDati === 1 ? "ha" : "hanno"} un prezzo registrato. ` +
      "Negli altri vale l'ultimo prezzo registrato (linea tratteggiata)" +
      (uncovered ? "; prima del primo prezzo registrato non ci sono dati." : ".")
    : "";
}

function renderStoricoChart(sel) {
  if (storico.chart) {
    storico.chart.destroy();
    storico.chart = null;
  }
  if (typeof Chart === "undefined") {
    // library blocked or offline: statistics and the daily table still work
    storicoEl.chartBox.classList.add("hidden");
    storicoEl.partial.classList.remove("hidden");
    storicoEl.partial.textContent =
      "Grafico non disponibile: i prezzi sono nella tabella qui sotto.";
    return;
  }
  storicoEl.chartBox.classList.remove("hidden");
  Chart.defaults.font.family = "Roboto, system-ui, sans-serif";

  const css = getComputedStyle(document.documentElement);
  const tok = (name) => css.getPropertyValue(name).trim();
  const ink = {
    text: tok("--text"),
    muted: tok("--muted"),
    grid: tok("--chart-grid"),
    axis: tok("--chart-axis"),
    surface: tok("--panel"),
    border: tok("--border"),
  };
  const labels = sel[0].punti.map((p) => p.data);
  const longRange = labels.length > 62;
  const unit = fuelUnit(storico.fuel);

  const datasets = sel.map((s) => {
    const values = s.punti.map((p) => p.prezzo);
    const carried = s.punti.map(isCarried);
    let last = -1;
    values.forEach((v, i) => { if (v !== null) last = i; });
    const color = tok(seriesColorVar(s));
    return {
      label: seriesName(s),
      data: values,
      punti: s.punti,
      lastIndex: last,
      borderColor: color,
      backgroundColor: color,
      borderWidth: 2,
      borderJoinStyle: "round",
      borderCapStyle: "round",
      stepped: "before", // horizontal at the day's price, then the jump
      spanGaps: false, // only before the first known price
      // the stretch drawn at a carried day's price is dashed: same price,
      // but nobody recorded it that day
      segment: { borderDash: (ctx) => (carried[ctx.p1DataIndex] ? [4, 4] : undefined) },
      // dots only where the line can't show the value on its own: the last
      // price (end marker) and isolated days with no neighbour to join
      pointRadius: (ctx) => {
        const i = ctx.dataIndex;
        if (values[i] === null) return 0;
        const isolated = values[i - 1] == null && values[i + 1] == null;
        return i === last || isolated ? 5 : 0;
      },
      pointHoverRadius: 5,
      pointBorderWidth: 2,
      pointHoverBorderWidth: 2,
      pointBorderColor: ink.surface, // 2px surface ring
      pointHoverBorderColor: ink.surface,
    };
  });

  storico.chart = new Chart(storicoEl.canvas, {
    type: "line",
    data: { labels, datasets },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      animation: false,
      interaction: { mode: "index", intersect: false },
      layout: { padding: { top: 4, right: 52 } },
      scales: {
        x: {
          grid: { display: false },
          border: { color: ink.axis },
          ticks: {
            color: ink.muted,
            maxRotation: 0,
            autoSkipPadding: 16,
            callback: (_, i) => formatDayTick(labels[i], longRange),
          },
        },
        y: {
          grace: "8%",
          grid: { color: ink.grid, tickLength: 0 },
          border: { display: false },
          ticks: {
            color: ink.muted,
            maxTicksLimit: 6,
            padding: 8,
            callback: (v) =>
              v.toLocaleString("it-IT", { minimumFractionDigits: 2, maximumFractionDigits: 3 }),
          },
          title: { display: true, text: unit, color: ink.muted },
        },
      },
      plugins: {
        legend: {
          display: datasets.length > 1, // one series: the stats table names it
          position: "top",
          align: "start",
          labels: {
            color: ink.muted,
            usePointStyle: true,
            pointStyle: "line",
            boxWidth: 16,
            // the line key wears the series color (by default it would take
            // the point border, which is the surface-colored ring)
            generateLabels: (chart) =>
              Chart.defaults.plugins.legend.labels.generateLabels(chart).map((item) => ({
                ...item,
                strokeStyle: chart.data.datasets[item.datasetIndex].borderColor,
                fillStyle: chart.data.datasets[item.datasetIndex].borderColor,
              })),
          },
        },
        tooltip: {
          backgroundColor: ink.surface,
          borderColor: ink.border,
          borderWidth: 1,
          titleColor: ink.muted,
          bodyColor: ink.text,
          titleFont: { weight: "normal" },
          bodyFont: { weight: "bold" },
          padding: 10,
          usePointStyle: true,
          callbacks: {
            title: (items) => formatDayLong(labels[items[0].dataIndex]),
            // the value leads, the series name follows
            label: (item) => `${formatPrice(item.raw)} ${unit}  ${item.dataset.label}`,
            afterLabel: (item) => {
              const p = item.dataset.punti[item.dataIndex];
              return isCarried(p) ? `nessun dato: ultimo prezzo del ${formatDayShort(p.dataPrezzo)}` : "";
            },
            labelPointStyle: () => ({ pointStyle: "line", rotation: 0 }),
            labelColor: (item) => ({
              borderColor: item.dataset.borderColor,
              backgroundColor: item.dataset.borderColor,
              borderWidth: 2,
            }),
          },
        },
      },
    },
    plugins: [crosshairPlugin(ink), endLabelsPlugin(ink)],
  });

  const summary = sel
    .map((s) => {
      const st = s.statistiche;
      return st.ultimo === null
        ? `${seriesName(s)}: nessun dato`
        : `${seriesName(s)} da ${formatPrice(st.primo)} a ${formatPrice(st.ultimo)} ${unit}`;
    })
    .join("; ");
  storicoEl.canvas.setAttribute(
    "aria-label",
    `Andamento del prezzo di ${storico.fuel} dal ${formatDayLong(labels[0])} al ${formatDayLong(labels[labels.length - 1])}: ${summary}. I valori giorno per giorno sono nella tabella sotto il grafico.`
  );
}

// vertical hairline at the hovered day, under the lines
function crosshairPlugin(ink) {
  return {
    id: "crosshair",
    beforeDatasetsDraw(chart) {
      const active = chart.tooltip && chart.tooltip.getActiveElements();
      if (!active || !active.length) return;
      const x = active[0].element.x;
      const { ctx, chartArea } = chart;
      ctx.save();
      ctx.strokeStyle = ink.axis;
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(x, chartArea.top);
      ctx.lineTo(x, chartArea.bottom);
      ctx.stroke();
      ctx.restore();
    },
  };
}

// latest price beside each end marker, in text ink; when the two series end
// too close to label both, labels are skipped (legend + tooltip carry them)
function endLabelsPlugin(ink) {
  return {
    id: "endLabels",
    afterDatasetsDraw(chart) {
      const items = [];
      chart.data.datasets.forEach((ds, i) => {
        if (ds.lastIndex < 0 || !chart.isDatasetVisible(i)) return;
        const pt = chart.getDatasetMeta(i).data[ds.lastIndex];
        items.push({ x: pt.x, y: pt.y, text: formatPrice(ds.data[ds.lastIndex]) });
      });
      if (items.length === 2 && Math.abs(items[0].y - items[1].y) < 16) return;
      const { ctx } = chart;
      ctx.save();
      ctx.font = "500 12px Roboto, system-ui, sans-serif";
      ctx.fillStyle = ink.text;
      ctx.textBaseline = "middle";
      items.forEach((it) => ctx.fillText(it.text, it.x + 10, it.y));
      ctx.restore();
    },
  };
}

function renderStoricoStats(sel) {
  const unit = fuelUnit(storico.fuel);
  // value on the first line, its date / percentage on a smaller second one,
  // so the table stays narrow enough for a phone
  const withDay = (value, day) =>
    value === null ? cell("—") : cell2(`${formatPrice(value)} ${unit}`, `il ${formatDayShort(day)}`);
  const variazione = (st) => {
    if (st.variazioneAssoluta === null) return cell("—");
    if (st.variazioneAssoluta === 0) return cell("invariato");
    const sign = st.variazioneAssoluta > 0 ? "+" : "−";
    const arrow = st.variazioneAssoluta > 0 ? "▲" : "▼";
    const abs = formatPrice(Math.abs(st.variazioneAssoluta));
    const perc = Math.abs(st.variazionePerc).toLocaleString("it-IT", { maximumFractionDigits: 2 });
    return cell2(`${arrow} ${sign}${abs} ${unit}`, `${sign}${perc}%`);
  };
  storicoEl.statsBody.replaceChildren(
    ...sel.map((s) => {
      const st = s.statistiche;
      const tr = document.createElement("tr");
      const name = document.createElement("td");
      const key = document.createElement("span");
      key.className = "series-key";
      key.style.background = `var(${seriesColorVar(s)})`;
      name.append(key, seriesName(s));
      tr.append(
        name,
        withDay(st.min, st.dataMin),
        withDay(st.max, st.dataMax),
        cell(st.media === null ? "—" : `${formatPrice(st.media)} ${unit}`),
        variazione(st)
      );
      return tr;
    })
  );
}

function renderStoricoTable(sel) {
  const unit = fuelUnit(storico.fuel);
  const head = document.createElement("tr");
  head.append(cell("Data", "th"), ...sel.map((s) => cell(`${seriesName(s)} (${unit})`, "th")));
  storicoEl.dataHead.replaceChildren(head);
  const days = sel[0].punti.map((p) => p.data);
  const rows = [];
  for (let i = days.length - 1; i >= 0; i--) { // newest first
    const tr = document.createElement("tr");
    tr.append(
      cell(formatDayFull(days[i])),
      ...sel.map((s) => {
        const p = s.punti[i];
        const td = cell(formatPrice(p.prezzo));
        if (isCarried(p)) {
          td.classList.add("carried");
          td.title = `Nessun dato: ultimo prezzo del ${formatDayFull(p.dataPrezzo)}`;
        }
        return td;
      })
    );
    rows.push(tr);
  }
  storicoEl.dataBody.replaceChildren(...rows);
}

function cell2(main, sub) {
  const td = document.createElement("td");
  const a = document.createElement("span");
  const b = document.createElement("span");
  a.textContent = main;
  b.textContent = sub;
  b.className = "cell-sub";
  td.append(a, b);
  return td;
}

function cell(text, tag = "td") {
  const el = document.createElement(tag);
  el.textContent = text; // API values are data, never markup
  return el;
}

// ---- dates (API days are "yyyy-mm-dd") ----
function isoDay(d) {
  const p = (n) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
}

function addDays(d, n) {
  const x = new Date(d);
  x.setDate(x.getDate() + n);
  return x;
}

function dayToDate(iso) {
  const [y, m, d] = iso.split("-").map(Number);
  return new Date(y, m - 1, d);
}

const formatDayShort = (iso) => `${iso.slice(8, 10)}/${iso.slice(5, 7)}`;
const formatDayFull = (iso) => `${iso.slice(8, 10)}/${iso.slice(5, 7)}/${iso.slice(0, 4)}`;
const formatDayLong = (iso) =>
  dayToDate(iso).toLocaleDateString("it-IT", { weekday: "short", day: "numeric", month: "long", year: "numeric" });

function formatDayTick(iso, longRange) {
  if (!longRange) return formatDayShort(iso);
  return dayToDate(iso).toLocaleDateString("it-IT", { day: "numeric", month: "short" });
}

// ---- maps (Leaflet + OpenStreetMap tiles) ----
const OSM_TILE_URL = "https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png";
const OSM_ATTRIBUTION = '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors';

let aroundmeMapObj = null;
let aroundmeMarkers = [];
const aroundmeMarkerById = new Map(); // idImpianto -> marker, for the cheapest card
let gestoreMapObj = null;

function initMap(elId) {
  const map = L.map(elId);
  L.tileLayer(OSM_TILE_URL, { attribution: OSM_ATTRIBUTION, maxZoom: 19 }).addTo(map);
  return map;
}

// table/map toggle of the aroundme tab only ([data-view]: the price
// history period buttons share the .view-btn style, not this behaviour)
document.querySelectorAll(".view-btn[data-view]").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".view-btn[data-view]").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    const isMap = btn.dataset.view === "map";
    updateCheapestHint();
    aroundmeTable.classList.toggle("hidden", isMap || !lastAroundmeData || lastAroundmeData.results.length === 0);
    document.getElementById("aroundmeMap").classList.toggle("hidden", !isMap);
    if (isMap && lastAroundmeData) {
      showAroundmeMap(lastAroundmeData, lastAroundmeCenter.lat, lastAroundmeCenter.lon);
      setTimeout(() => aroundmeMapObj && aroundmeMapObj.invalidateSize(), 0);
    }
  });
});

// links that open turn-by-turn driving directions to lat/lon in Google Maps / Apple Maps
function navigationLinks(lat, lon) {
  const dest = `${lat},${lon}`;
  const google = `https://www.google.com/maps/dir/?api=1&destination=${dest}&travelmode=driving`;
  const apple = `https://maps.apple.com/?daddr=${dest}&dirflg=d`;
  return `
    <div class="popup-nav">
      <span>Portami qui:</span>
      <a href="${google}" target="_blank" rel="noopener">Google Maps</a>
      <a href="${apple}" target="_blank" rel="noopener">Apple Maps</a>
    </div>
  `;
}

function showAroundmeMap(data, centerLat, centerLon) {
  if (!aroundmeMapObj) {
    aroundmeMapObj = initMap("aroundmeMap");
  }
  aroundmeMarkers.forEach((m) => aroundmeMapObj.removeLayer(m));
  aroundmeMarkers = [];
  aroundmeMarkerById.clear();

  const bounds = [];

  const centerMarker = L.circleMarker([centerLat, centerLon], {
    radius: 8,
    color: "#2563eb",
    fillColor: "#2563eb",
    fillOpacity: 0.9,
  })
    .addTo(aroundmeMapObj)
    .bindPopup("Posizione di ricerca");
  aroundmeMarkers.push(centerMarker);
  bounds.push([centerLat, centerLon]);

  data.results.forEach((it, idx) => {
    const lat = parseFloat(it.latitudine);
    const lon = parseFloat(it.longitudine);
    if (Number.isNaN(lat) || Number.isNaN(lon)) return;

    let priceLine = "";
    if (data.elettrico && it.potenzaMaxKw != null) {
      priceLine = `<div class="popup-price">Fino a ${formatNumber(it.potenzaMaxKw)} kW</div>`;
    } else if (data.sort === "price" && it.prezzo != null) {
      priceLine = `<div class="popup-price">€ ${formatNumber(it.prezzo)}</div>`;
    }

    // the cheapest station's pin is green, as in the apps
    const isCheapest = it.idImpianto === cheapestId;
    const pinStyle = isCheapest
      ? "fill:var(--cheapest-pin); stroke:#fff; stroke-width:2;"
      : "fill:#2563eb; stroke:#fff; stroke-width:1.5;";
    const numberIcon = L.divIcon({
      className: "marker-pin",
      html: `
        <svg width="26" height="34" viewBox="0 0 26 34">
          <path
            d="M13 33 C13 33 25 19.5 25 13 C25 5.8 19.8 0.75 13 0.75 C6.2 0.75 1 5.8 1 13 C1 19.5 13 33 13 33 Z"
            style="${pinStyle}"
          />
          <text
            x="13" y="17.5"
            style="fill:#fff; font-weight:700; font-size:12px; font-family:sans-serif; text-anchor:middle; dominant-baseline:middle;"
          >${idx + 1}</text>
        </svg>
      `,
      iconSize: [26, 34],
      iconAnchor: [13, 33],
      popupAnchor: [0, -33],
    });

    const marker = L.marker([lat, lon], {
      icon: numberIcon,
      zIndexOffset: isCheapest ? 1000 : 0, // on top of nearby pins
      title: isCheapest ? `${idx + 1}, il più economico` : undefined,
    })
      .addTo(aroundmeMapObj)
      .bindPopup(`
        <strong>#${idx + 1} &mdash; ${escapeHtml(data.elettrico ? "Colonnina di ricarica" : it.nomeImpianto || "")}</strong><br>
        <span class="brand-cell">${brandBadge(it)}${escapeHtml(it.bandiera || "")}</span><br>
        ${data.elettrico ? "" : `${escapeHtml(it.gestore || "")}<br>`}
        ${escapeHtml(it.comune || "")} &mdash; ${formatNumber(it.distanceKm)} km
        ${priceLine}
        <br><button class="popup-link-btn" data-id="${escapeHtml(it.idImpianto)}">${data.elettrico ? "Dettagli e prese" : "Dettagli e prezzi"}</button>
        ${navigationLinks(lat, lon)}
      `);
    aroundmeMarkers.push(marker);
    aroundmeMarkerById.set(it.idImpianto, marker);
    bounds.push([lat, lon]);
  });

  if (bounds.length) {
    aroundmeMapObj.fitBounds(bounds, { padding: [30, 30] });
  } else {
    aroundmeMapObj.setView([centerLat, centerLon], 13);
  }
}

// popup "Dettagli e prezzi" button -> jump to gestore tab and fetch full data
document.addEventListener("click", (e) => {
  if (!e.target.classList.contains("popup-link-btn")) return;
  document.querySelector('[data-tab="gestore"]').click();
  document.getElementById("idImpianto").value = e.target.dataset.id;
  gestoreForm.requestSubmit();
});

function showGestoreMap(data) {
  const lat = parseFloat(data.latitudine);
  const lon = parseFloat(data.longitudine);
  if (Number.isNaN(lat) || Number.isNaN(lon)) return;

  if (!gestoreMapObj) {
    gestoreMapObj = initMap("gestoreMap");
  } else {
    gestoreMapObj.eachLayer((layer) => {
      if (layer instanceof L.Marker) gestoreMapObj.removeLayer(layer);
    });
  }
  gestoreMapObj.setView([lat, lon], 15);
  L.marker([lat, lon])
    .addTo(gestoreMapObj)
    .bindPopup(`<strong>${escapeHtml(data.nomeImpianto || "")}</strong>${navigationLinks(lat, lon)}`)
    .openPopup();
  setTimeout(() => gestoreMapObj.invalidateSize(), 0);
}

// ---- install prompt (add to home screen) ----
if ("serviceWorker" in navigator) {
  navigator.serviceWorker.register("sw.js").catch(() => {
    // installability is best-effort; ignore registration failures
  });
}

(function setupInstallBanner() {
  const DISMISS_KEY = "installBannerDismissed";
  const banner = document.getElementById("installBanner");
  const installBtn = document.getElementById("installBtn");
  const dismissBtn = document.getElementById("installDismissBtn");
  const bannerText = document.getElementById("installBannerText");

  const isStandalone =
    window.matchMedia("(display-mode: standalone)").matches || window.navigator.standalone === true;
  if (isStandalone || localStorage.getItem(DISMISS_KEY)) return;

  const isIos = /iphone|ipad|ipod/i.test(window.navigator.userAgent);

  function showBanner() {
    banner.classList.remove("hidden");
  }

  function dismiss() {
    banner.classList.add("hidden");
    localStorage.setItem(DISMISS_KEY, "1");
  }

  dismissBtn.addEventListener("click", dismiss);

  if (isIos) {
    // Safari has no beforeinstallprompt event; show manual instructions.
    bannerText.textContent = 'Installa MyPB: tocca Condividi, poi "Aggiungi a Home".';
    installBtn.classList.add("hidden");
    showBanner();
    return;
  }

  let deferredPrompt = null;
  window.addEventListener("beforeinstallprompt", (e) => {
    e.preventDefault();
    deferredPrompt = e;
    showBanner();
  });

  installBtn.addEventListener("click", async () => {
    if (!deferredPrompt) return;
    deferredPrompt.prompt();
    await deferredPrompt.userChoice;
    deferredPrompt = null;
    dismiss();
  });

  window.addEventListener("appinstalled", dismiss);
})();

// ---- prices update status (footer) ----
(async function loadPricesStatus() {
  const el = document.getElementById("pricesStatus");
  try {
    const res = await fetch(`${apiBase()}/status`);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();

    const parts = [];
    const estrazione = parseItalianOrIsoDate(data.dataEstrazione);
    if (data.dataEstrazione) {
      parts.push(`Prezzi aggiornati al ${estrazione ? estrazione.toLocaleDateString("it-IT") : data.dataEstrazione}`);
    }
    if (data.ultimaComunicazione) {
      parts.push(`ultima comunicazione ${data.ultimaComunicazione}`);
    }
    const ricarica = data.ricaricaAggiornataAl ? new Date(data.ricaricaAggiornataAl) : null;
    if (ricarica && !Number.isNaN(ricarica.getTime())) {
      parts.push(`Colonnine aggiornate al ${ricarica.toLocaleDateString("it-IT")}`);
    }
    if (!parts.length) return;

    el.textContent = parts.join(" · ");
    el.classList.remove("hidden");
  } catch (err) {
    el.textContent = "Stato aggiornamento prezzi non disponibile";
    el.classList.add("error");
    el.classList.remove("hidden");
  }
})();

// accepts "yyyy-mm-dd..." or "dd/mm/yyyy...", returns a Date (local midnight) or null
function parseItalianOrIsoDate(str) {
  if (!str) return null;
  let m = /^(\d{4})-(\d{2})-(\d{2})/.exec(str);
  if (m) return new Date(+m[1], m[2] - 1, +m[3]);
  m = /^(\d{2})\/(\d{2})\/(\d{4})/.exec(str);
  if (m) return new Date(+m[3], m[2] - 1, +m[1]);
  return null;
}

function escapeHtml(str) {
  return String(str ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[c]));
}

// ---- brand logos ----
// The API sends bandieraLogo (a file served at <apiBase>/logos/<file>) or
// null. Brands without a logo, or whose logo fails to load, get a circle
// with their initial, coloured by a hash of the brand name so the same
// brand always gets the same colour.
function brandHue(name) {
  let h = 0;
  for (const ch of name) h = (h * 31 + ch.codePointAt(0)) >>> 0;
  return h % 360;
}

function brandFallback(bandiera) {
  const name = String(bandiera || "").trim();
  const initial = name ? [...name][0].toUpperCase() : "?";
  return `<span class="brand-logo brand-fallback" style="--brand-hue:${brandHue(name.toLowerCase())}" aria-hidden="true">${escapeHtml(initial)}</span>`;
}

// fixed-width slot so brand names line up whatever the logo's aspect ratio
function brandBadge(it) {
  if (!it.bandieraLogo) return `<span class="brand-slot">${brandFallback(it.bandiera)}</span>`;
  const src = `${apiBase()}/logos/${encodeURIComponent(it.bandieraLogo)}`;
  return `<span class="brand-slot"><img class="brand-logo" src="${escapeHtml(src)}" alt="" loading="lazy" data-bandiera="${escapeHtml(it.bandiera || "")}"></span>`;
}

// image errors don't bubble, so listen in the capture phase
document.addEventListener("error", (e) => {
  const img = e.target;
  if (img instanceof HTMLImageElement && img.classList.contains("brand-logo")) {
    img.outerHTML = brandFallback(img.dataset.bandiera);
  }
}, true);

// formats prices/distances with the Italian decimal comma (e.g. 1.959 -> "1,959")
function formatNumber(n) {
  if (n === null || n === undefined || n === "") return "-";
  const num = typeof n === "number" ? n : parseFloat(n);
  if (Number.isNaN(num)) return escapeHtml(n);
  return num.toLocaleString("it-IT", { maximumFractionDigits: 3 });
}
