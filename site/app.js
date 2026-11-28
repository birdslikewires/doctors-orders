// Doctor's Orders: renders reviews.json and plays each review from its timestamp.

const $ = (sel, root = document) => root.querySelector(sel);

const IN_CINEMAS_DAYS = 42; // a film released within this many days (or still to come) counts as "in cinemas"

// ---------------------------------------------------------------------------
// Per-device preferences (localStorage can be unavailable, so never rely on it)
// ---------------------------------------------------------------------------

const store = {
  get(key, fallback) {
    try {
      const raw = localStorage.getItem(`do:${key}`);
      return raw === null ? fallback : JSON.parse(raw);
    } catch {
      return fallback;
    }
  },
  set(key, value) {
    try {
      if (value === undefined) localStorage.removeItem(`do:${key}`);
      else localStorage.setItem(`do:${key}`, JSON.stringify(value));
    } catch {
      /* private mode or storage blocked: preferences just won't persist */
    }
  },
};

const state = {
  data: null,
  episodes: new Map(),
  marks: store.get("marks", {}), // { filmKey: { want: true, seen: true } }
  filter: store.get("filter", "all"),
  query: "",
  lead: store.get("lead", 5),
  hideTv: store.get("hideTv", false),
  hideSeen: store.get("hideSeen", false),
  lastVisit: store.get("lastVisit", null),
  privateUrls: new Map(), // episode id -> decrypted audio URL
  current: null, // { review, episode, button }
};

const filmKey = (name) =>
  name
    .normalize("NFKD")
    .replace(/[̀-ͯ]/g, "")
    .toLowerCase()
    .replace(/&/g, " and ")
    .replace(/[^a-z0-9]+/g, " ")
    .trim();

// ---------------------------------------------------------------------------
// Formatting
// ---------------------------------------------------------------------------

const fmtTime = (secs) => {
  secs = Math.max(0, Math.floor(secs || 0));
  const h = Math.floor(secs / 3600);
  const m = Math.floor((secs % 3600) / 60);
  const s = String(secs % 60).padStart(2, "0");
  return h ? `${h}:${String(m).padStart(2, "0")}:${s}` : `${m}:${s}`;
};

const dateFmt = new Intl.DateTimeFormat("en-GB", { weekday: "short", day: "numeric", month: "short", year: "numeric" });
const shortDate = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short" });
const parseDate = (iso) => new Date(`${iso}T12:00:00Z`);

const SHOW_NAMES = { take: "The Take", bonus: "Extra Takes", take2: "Take Two", ultra: "Take Ultra" };

// ---------------------------------------------------------------------------
// Extra Takes decryption (AES-GCM, key from PBKDF2 of the passphrase)
// ---------------------------------------------------------------------------

const b64 = {
  decode: (s) => Uint8Array.from(atob(s), (c) => c.charCodeAt(0)),
  encode: (buf) => btoa(String.fromCharCode(...new Uint8Array(buf))),
};

async function deriveKeyBytes(passphrase, cfg) {
  const base = await crypto.subtle.importKey("raw", new TextEncoder().encode(passphrase), "PBKDF2", false, ["deriveBits"]);
  return crypto.subtle.deriveBits(
    { name: "PBKDF2", hash: "SHA-256", salt: b64.decode(cfg.salt), iterations: cfg.iterations },
    base,
    256,
  );
}

async function openSealed(key, sealed) {
  const bytes = b64.decode(sealed);
  const plain = await crypto.subtle.decrypt({ name: "AES-GCM", iv: bytes.slice(0, 12) }, key, bytes.slice(12));
  return new TextDecoder().decode(plain);
}

async function unlockWith(keyBytes) {
  const cfg = state.data.crypto;
  const key = await crypto.subtle.importKey("raw", keyBytes, "AES-GCM", false, ["decrypt"]);
  if ((await openSealed(key, cfg.check)) !== "doctors-orders") throw new Error("wrong passphrase");
  // Decrypt everything now, so tapping play later starts instantly (iOS needs play() inside the tap).
  state.privateUrls.clear();
  await Promise.all(
    state.data.episodes
      .filter((ep) => ep.enc)
      .map(async (ep) => state.privateUrls.set(ep.id, await openSealed(key, ep.enc))),
  );
}

async function restoreUnlock() {
  const cfg = state.data?.crypto;
  const saved = store.get("key", null);
  if (!cfg || !saved || !crypto.subtle) return;
  try {
    await unlockWith(b64.decode(saved));
  } catch {
    store.set("key", undefined); // the passphrase changed upstream
  }
}

// ---------------------------------------------------------------------------
// Rendering
// ---------------------------------------------------------------------------

function sourceFor(review) {
  const ep = state.episodes.get(review.ep);
  const privateUrl = state.privateUrls.get(ep.id);
  if (privateUrl) return { url: privateUrl, t: review.tx ?? review.t, adFree: ep.source === "main" };
  if (ep.audio) return { url: ep.audio, t: review.t, adFree: false };
  return null;
}

function inCinemas(review) {
  const release = review.vue?.release;
  if (!release) return false;
  const days = (Date.now() - parseDate(release).getTime()) / 86400000;
  return days <= IN_CINEMAS_DAYS;
}

function playLabel(review) {
  const src = sourceFor(review);
  const icon = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M8 5v14l11-7z"/></svg>';
  const lock = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M18 8h-1V6A5 5 0 0 0 7 6v2H6a2 2 0 0 0-2 2v10c0 1.1.9 2 2 2h12a2 2 0 0 0 2-2V10a2 2 0 0 0-2-2ZM9 6a3 3 0 1 1 6 0v2H9V6Z"/></svg>';
  if (!src) return { html: `${lock}<span>Extra Takes</span>`, locked: true, aria: "Unlock Extra Takes in settings to play this" };
  if (src.t == null) return { html: `${icon}<span>Episode</span>`, disabled: false, aria: `Play the episode with ${review.film} from the start` };
  return { html: `${icon}<span>${fmtTime(src.t)}</span>`, disabled: false, aria: `Play the ${review.film} review from ${fmtTime(src.t)}` };
}

function render() {
  const list = $("#list");
  const { reviews } = state.data;
  const epTpl = $("#episode-template");
  const filmTpl = $("#film-template");
  const frag = document.createDocumentFragment();
  let section = null;
  let lastEp = null;

  for (const review of reviews) {
    const ep = state.episodes.get(review.ep);
    if (review.ep !== lastEp) {
      lastEp = review.ep;
      section = epTpl.content.firstElementChild.cloneNode(true);
      section.dataset.ep = ep.id;
      const time = $("time", section);
      time.dateTime = ep.date;
      time.textContent = dateFmt.format(parseDate(ep.date));
      if (state.lastVisit && ep.date > state.lastVisit.slice(0, 10)) $(".new-badge", section).hidden = false;
      const showName = SHOW_NAMES[ep.show];
      const prefixed = ep.show === "take" || filmKey(ep.title).startsWith(filmKey(showName));
      $(".episode-title", section).textContent = prefixed ? ep.title : `${showName}: ${ep.title}`;
      const links = $(".episode-links", section);
      const whole = document.createElement("button");
      whole.type = "button";
      whole.dataset.action = "episode";
      whole.dataset.ep = ep.id;
      whole.textContent = "Play from the start";
      links.append(whole);
      if (ep.apple) {
        const a = document.createElement("a");
        a.href = ep.apple;
        a.target = "_blank";
        a.rel = "noopener";
        a.textContent = "Apple Podcasts";
        links.append(a);
      }
      frag.append(section);
    }

    const li = filmTpl.content.firstElementChild.cloneNode(true);
    const key = filmKey(review.film);
    li.dataset.key = key;
    li._review = review;
    $(".film-name", li).textContent = review.film;

    const badges = $(".badges", li);
    const addBadge = (text, cls = "") => {
      const b = document.createElement("span");
      b.className = `badge ${cls}`;
      b.textContent = text;
      badges.append(b);
    };
    if (review.vue?.release) {
      const release = parseDate(review.vue.release);
      const future = release.getTime() > Date.now();
      addBadge(`${future ? "Out" : "Released"} ${shortDate.format(release)}`, inCinemas(review) ? "cinema" : "");
    }
    if (review.tv) addBadge("TV");
    if (review.reissue) addBadge("Reissue");
    if (ep.show !== "take") addBadge(SHOW_NAMES[ep.show], "extra");
    if (review.approx) addBadge("No timestamp");

    if (review.blurb) $(".blurb", li).textContent = review.blurb;

    const vue = $(".vue", li);
    if (review.vue?.url) {
      vue.href = review.vue.url;
      vue.hidden = false;
      vue.setAttribute("aria-label", `${review.film} at Vue`);
      vue.textContent = "Vue ↗";
    }

    section.querySelector(".films").append(li);
  }

  list.replaceChildren(frag);
  refreshRows();
  applyFilters();
}

function refreshRows() {
  for (const li of document.querySelectorAll(".film")) {
    const review = li._review;
    const marks = state.marks[li.dataset.key] || {};
    const play = $(".play", li);
    const label = playLabel(review);
    play.innerHTML = label.html;
    play.classList.toggle("is-locked", !!label.locked);
    play.setAttribute("aria-label", label.aria);
    play.classList.toggle("is-current", state.current?.review === review);
    $(".want", li).setAttribute("aria-pressed", String(!!marks.want));
    $(".seen", li).setAttribute("aria-pressed", String(!!marks.seen));
    li.classList.toggle("is-seen", !!marks.seen);
  }
}

function applyFilters() {
  const q = filmKey(state.query);
  let shown = 0;
  for (const section of document.querySelectorAll(".episode")) {
    let any = false;
    for (const li of section.querySelectorAll(".film")) {
      const review = li._review;
      const marks = state.marks[li.dataset.key] || {};
      let ok = true;
      if (q && !li.dataset.key.includes(q) && !filmKey(review.blurb || "").includes(q)) ok = false;
      if (state.hideTv && review.tv) ok = false;
      if (state.hideSeen && marks.seen) ok = false;
      if (state.filter === "want" && !marks.want) ok = false;
      if (state.filter === "unseen" && marks.seen) ok = false;
      if (state.filter === "cinema" && !inCinemas(review)) ok = false;
      li.hidden = !ok;
      if (ok) {
        any = true;
        shown++;
      }
    }
    section.hidden = !any;
  }
  let empty = $("#list > .empty");
  if (!shown) {
    if (!empty) {
      empty = document.createElement("p");
      empty.className = "empty";
      $("#list").append(empty);
    }
    empty.textContent =
      state.filter === "want" && !q ? "Star a film to add it to your list." : "Nothing matches.";
  } else if (empty) {
    empty.remove();
  }
  for (const chip of document.querySelectorAll(".chip")) {
    chip.setAttribute("aria-pressed", String(chip.dataset.filter === state.filter));
  }
}

// ---------------------------------------------------------------------------
// Player
// ---------------------------------------------------------------------------

const audio = $("#audio");
const player = $("#player");
let pendingSeek = null;

function play(review, fromStart = false) {
  const ep = state.episodes.get(review.ep);
  const src = sourceFor(review);
  if (!src) return;
  const start = fromStart || src.t == null ? 0 : Math.max(0, src.t - state.lead);

  state.current = { review, episode: ep };
  $("#player-film").textContent = fromStart ? ep.title : review.film;
  const parts = [dateFmt.format(parseDate(ep.date))];
  if (ep.show !== "take") parts.push(SHOW_NAMES[ep.show]);
  if (src.adFree) parts.push("ad-free");
  $("#player-episode").textContent = parts.join(" · ");
  player.hidden = false;
  document.body.classList.add("has-player");

  if (audio.dataset.src !== src.url) {
    audio.dataset.src = src.url;
    audio.src = src.url;
    pendingSeek = start;
    audio.load();
  } else if (audio.readyState >= 1) {
    audio.currentTime = start;
  } else {
    pendingSeek = start;
  }
  audio.play().catch(() => player.classList.add("is-paused"));

  if ("mediaSession" in navigator) {
    navigator.mediaSession.metadata = new MediaMetadata({
      title: fromStart ? ep.title : `${review.film} (review)`,
      artist: "Kermode & Mayo's Take",
      album: dateFmt.format(parseDate(ep.date)),
    });
  }
  refreshRows();
}

audio.addEventListener("loadedmetadata", () => {
  if (pendingSeek != null) {
    audio.currentTime = pendingSeek;
    pendingSeek = null;
  }
});
audio.addEventListener("play", () => player.classList.remove("is-paused"));
audio.addEventListener("pause", () => player.classList.add("is-paused"));
audio.addEventListener("timeupdate", () => {
  const d = audio.duration || state.current?.episode.duration || 0;
  $("#elapsed").textContent = fmtTime(audio.currentTime);
  $("#remaining").textContent = `-${fmtTime(Math.max(0, d - audio.currentTime))}`;
  const scrub = $("#scrub");
  if (!scrub.matches(":active")) {
    scrub.max = String(Math.floor(d) || 100);
    scrub.value = String(Math.floor(audio.currentTime));
  }
});

const skip = (delta) => {
  audio.currentTime = Math.max(0, Math.min((audio.duration || Infinity) - 1, audio.currentTime + delta));
};

$("#toggle").addEventListener("click", () => (audio.paused ? audio.play() : audio.pause()));
$("#back").addEventListener("click", () => skip(-15));
$("#forward").addEventListener("click", () => skip(30));
$("#scrub").addEventListener("input", (e) => (audio.currentTime = Number(e.target.value)));
$("#close-player").addEventListener("click", () => {
  audio.pause();
  player.hidden = true;
  document.body.classList.remove("has-player");
  state.current = null;
  refreshRows();
});

if ("mediaSession" in navigator) {
  navigator.mediaSession.setActionHandler("seekbackward", () => skip(-15));
  navigator.mediaSession.setActionHandler("seekforward", () => skip(30));
  navigator.mediaSession.setActionHandler("play", () => audio.play());
  navigator.mediaSession.setActionHandler("pause", () => audio.pause());
}

// ---------------------------------------------------------------------------
// Interaction
// ---------------------------------------------------------------------------

$("#list").addEventListener("click", (e) => {
  const target = e.target.closest("[data-action], .blurb");
  if (!target) return;
  if (target.classList.contains("blurb")) {
    target.classList.toggle("open");
    return;
  }
  const action = target.dataset.action;
  if (action === "episode") {
    const first = state.data.reviews.find((r) => r.ep === target.dataset.ep);
    if (first && sourceFor(first)) play(first, true);
    else openSettings();
    return;
  }
  const li = target.closest(".film");
  if (!li) return;
  if (action === "play") {
    if (sourceFor(li._review)) play(li._review);
    else openSettings();
  } else if (action === "want" || action === "seen") {
    const marks = { ...(state.marks[li.dataset.key] || {}) };
    marks[action] = !marks[action];
    if (action === "seen" && marks.seen) marks.want = false;
    if (marks.want || marks.seen) state.marks[li.dataset.key] = marks;
    else delete state.marks[li.dataset.key];
    store.set("marks", state.marks);
    refreshRows();
    if (state.filter !== "all" || state.hideSeen) applyFilters();
  }
});

$("#search").addEventListener("input", (e) => {
  state.query = e.target.value;
  applyFilters();
});

for (const chip of document.querySelectorAll(".chip")) {
  chip.addEventListener("click", () => {
    state.filter = chip.dataset.filter;
    store.set("filter", state.filter);
    applyFilters();
    window.scrollTo({ top: 0 });
  });
}

// ---------------------------------------------------------------------------
// Settings
// ---------------------------------------------------------------------------

const dialog = $("#settings");

function syncExtraStatus() {
  const cfg = state.data?.crypto;
  $("#extra-fieldset").hidden = !cfg;
  if (!cfg) return;
  const unlocked = state.privateUrls.size > 0;
  const status = $("#extra-status");
  status.className = `hint${unlocked ? " ok" : ""}`;
  status.textContent = unlocked
    ? `Unlocked on this device: ${state.privateUrls.size} Extra Takes episodes play ad-free.`
    : "Enter the site passphrase to play the ad-free and Take Two episodes. It's kept on this device only.";
  $("#lock").hidden = !unlocked;
  $("#unlock").hidden = unlocked;
  $("#passphrase").closest(".field").hidden = unlocked;
}

function openSettings() {
  $("#lead").value = state.lead;
  $("#hide-tv").checked = state.hideTv;
  $("#hide-seen").checked = state.hideSeen;
  syncExtraStatus();
  dialog.showModal();
}

$("#open-settings").addEventListener("click", openSettings);

$("#unlock").addEventListener("click", async () => {
  const pass = $("#passphrase").value;
  const status = $("#extra-status");
  if (!pass) return;
  if (!crypto.subtle) {
    status.textContent = "This browser can't decrypt here (it needs HTTPS).";
    status.className = "hint bad";
    return;
  }
  status.textContent = "Checking…";
  status.className = "hint";
  try {
    const keyBytes = await deriveKeyBytes(pass, state.data.crypto);
    await unlockWith(keyBytes);
    store.set("key", b64.encode(keyBytes));
    $("#passphrase").value = "";
    syncExtraStatus();
    refreshRows();
  } catch {
    status.textContent = "That passphrase didn't work.";
    status.className = "hint bad";
  }
});

$("#passphrase").addEventListener("keydown", (e) => {
  if (e.key === "Enter") {
    e.preventDefault(); // otherwise the dialog form submits and closes
    $("#unlock").click();
  }
});

$("#lock").addEventListener("click", () => {
  store.set("key", undefined);
  state.privateUrls.clear();
  syncExtraStatus();
  refreshRows();
});

$("#lead").addEventListener("change", (e) => {
  state.lead = Math.max(0, Math.min(120, Number(e.target.value) || 0));
  store.set("lead", state.lead);
});
$("#hide-tv").addEventListener("change", (e) => {
  state.hideTv = e.target.checked;
  store.set("hideTv", state.hideTv);
  applyFilters();
});
$("#hide-seen").addEventListener("change", (e) => {
  state.hideSeen = e.target.checked;
  store.set("hideSeen", state.hideSeen);
  applyFilters();
});

// ---------------------------------------------------------------------------
// Boot
// ---------------------------------------------------------------------------

async function boot() {
  try {
    const res = await fetch("reviews.json", { cache: "no-cache" });
    if (!res.ok) throw new Error(res.statusText);
    state.data = await res.json();
  } catch (err) {
    $("#list").innerHTML = '<p class="empty">Couldn\'t load the reviews. Try again in a moment.</p>';
    console.error(err);
    return;
  }
  for (const ep of state.data.episodes) state.episodes.set(ep.id, ep);
  await restoreUnlock();
  render();
  const updated = new Date(state.data.generated);
  $("#updated").textContent = `${state.data.reviews.length} reviews. Updated ${updated.toLocaleString("en-GB", { dateStyle: "medium", timeStyle: "short" })}.`;
  store.set("lastVisit", state.data.episodes[0]?.date ?? null);
}

boot();
