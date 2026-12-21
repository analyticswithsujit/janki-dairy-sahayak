// Janki Dairy Sahayak PWA. Plain ES module, no build step. All server text is inserted with textContent.
const $ = (s) => document.querySelector(s);
const el = (tag, props = {}, ...kids) => {
  const n = Object.assign(document.createElement(tag), props);
  for (const k of kids) n.append(k instanceof Node ? k : document.createTextNode(String(k ?? "")));
  return n;
};
const rupees = (p) => "₹" + (p / 100).toLocaleString("en-IN", { maximumFractionDigits: 2 });
let auth = JSON.parse(sessionStorage.getItem("auth") || "null");

async function api(path, opts = {}) {
  const headers = { "Content-Type": "application/json", ...(auth ? { Authorization: `Bearer ${auth.access_token}` } : {}) };
  const r = await fetch(path, { ...opts, headers });
  if (r.status === 401 && auth) { logout(); throw new Error("session expired"); }
  const body = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(body?.detail?.code || body?.detail || r.statusText);
  return body;
}

function table(node, cols, rows) {
  node.replaceChildren(el("tr", {}, ...cols.map(([h]) => el("th", {}, h))),
    ...rows.map((r) => el("tr", {}, ...cols.map(([, f]) => { const v = f(r); return el("td", {}, v); }))));
}

// ---------- catalog (public) ----------
async function loadCatalog() {
  const items = await api("/catalog");
  $("#catalog").replaceChildren(...items.map((p) => el("div", { className: "product" },
    el("strong", {}, p.name_en), el("div", {}, p.name_hi),
    el("div", { className: "price" }, `${rupees(p.price_paise)} / ${p.unit}`))));
}

// ---------- auth ----------
$("#login-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const f = new FormData(e.target);
  try {
    auth = await api("/auth/login", { method: "POST", body: JSON.stringify(Object.fromEntries(f)) });
    sessionStorage.setItem("auth", JSON.stringify(auth));
    render();
  } catch (err) { alertBox(`Login failed: ${err.message}`); }
});
function logout() { auth = null; sessionStorage.removeItem("auth"); render(); }
function alertBox(msg) { say("bot", msg); }

function render() {
  for (const id of ["login", "customer", "shopkeeper", "delivery"]) $("#" + id).classList.add("hidden");
  $("#who").replaceChildren();
  if (!auth) { $("#login").classList.remove("hidden"); return; }
  $("#who").append(el("span", {}, `${auth.display_name} `), el("button", { className: "secondary", onclick: logout }, "Logout"));
  $("#" + auth.role).classList.remove("hidden");
  ({ customer: loadCustomer, shopkeeper: loadShop, delivery: loadDelivery })[auth.role]();
}

// ---------- customer ----------
function say(who, text) {
  const chat = $("#chat");
  chat.append(el("div", { className: `msg ${who}` }, text));
  chat.scrollTop = chat.scrollHeight;
}
async function loadCustomer() {
  const rows = await api("/orders");
  table($("#my-orders"), [["#", (o) => o.id], ["Tareekh", (o) => o.due_date], ["Status", (o) => o.status.replaceAll("_", " ")],
    ["Kul", (o) => rupees(o.total_paise)], ["Advance", (o) => (o.advance_required_paise ? rupees(o.advance_required_paise) : "-")]],
    rows.slice(0, 10));
}
async function sendText(text) {
  say("me", text);
  if (ws && ws.readyState === WebSocket.OPEN) { ws.send(JSON.stringify({ type: "text", text })); return; }
  try {
    const r = await api("/chat", { method: "POST", body: JSON.stringify({ text }) });
    say("bot", r.reply);
    if (r.intent === "order_confirmed") loadCustomer();
  } catch (err) { say("bot", `Error: ${err.message}`); }
}
$("#text-form").addEventListener("submit", (e) => {
  e.preventDefault();
  const t = e.target.text.value.trim();
  if (t) sendText(t);
  e.target.reset();
});
document.querySelectorAll("[data-say]").forEach((b) => b.addEventListener("click", () => sendText(b.dataset.say)));

// ---------- voice: mic -> 16 kHz PCM16 -> WebSocket; MP3 reply chunks -> audio ----------
let ws = null, audioCtx = null, stream = null, node = null, ttsChunks = [], player = null;
const WORKLET = `
class Pcm16 extends AudioWorkletProcessor {
  constructor() { super(); this.ratio = sampleRate / 16000; this.acc = []; this.pos = 0; }
  process(inputs) {
    const ch = inputs[0][0]; if (!ch) return true;
    for (let i = 0; i < ch.length; i++) {          // simple decimation with averaging
      this.pos += 1;
      if (this.pos >= this.ratio) { this.pos -= this.ratio; this.acc.push(ch[i]); }
    }
    if (this.acc.length >= 640) {                   // 40 ms at 16 kHz
      const out = new Int16Array(this.acc.length);
      for (let i = 0; i < this.acc.length; i++) out[i] = Math.max(-1, Math.min(1, this.acc[i])) * 0x7fff;
      this.port.postMessage(out.buffer, [out.buffer]); this.acc = [];
    }
    return true;
  }
}
registerProcessor("pcm16", Pcm16);`;

function openSocket() {
  return new Promise((resolve, reject) => {
    const proto = location.protocol === "https:" ? "wss" : "ws";
    ws = new WebSocket(`${proto}://${location.host}/ws/voice?token=${encodeURIComponent(auth.access_token)}&lang=hinglish`);
    ws.binaryType = "arraybuffer";
    ws.onopen = () => resolve(ws);
    ws.onerror = reject;
    ws.onclose = () => { ws = null; };
    ws.onmessage = (m) => {
      if (m.data instanceof ArrayBuffer) { ttsChunks.push(m.data); return; }
      const ev = JSON.parse(m.data);
      if (ev.type === "speech_start") { $("#partial").textContent = "…"; if (player) player.pause(); }
      if (ev.type === "partial") $("#partial").textContent = ev.text;
      if (ev.type === "final") { $("#partial").textContent = ""; if (ev.text) say("me", ev.text); }
      if (ev.type === "reply") { say("bot", ev.text); ttsChunks = []; if (ev.intent === "order_confirmed") loadCustomer(); }
      if (ev.type === "tts_interrupt") { ttsChunks = []; if (player) player.pause(); }   // customer barged in
      if (ev.type === "tts_end" && ttsChunks.length) {
        player = new Audio(URL.createObjectURL(new Blob(ttsChunks, { type: "audio/mpeg" })));
        player.play().catch(() => {});
      }
      if (ev.type === "error") say("bot", `Error: ${ev.error}`);
    };
  });
}

async function startMic() {
  if (!ws) await openSocket();
  audioCtx = new AudioContext();
  await audioCtx.audioWorklet.addModule(URL.createObjectURL(new Blob([WORKLET], { type: "text/javascript" })));
  stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, channelCount: 1 } });
  node = new AudioWorkletNode(audioCtx, "pcm16");
  node.port.onmessage = (e) => ws && ws.readyState === WebSocket.OPEN && ws.send(e.data);
  audioCtx.createMediaStreamSource(stream).connect(node);
  $("#mic").setAttribute("aria-pressed", "true");
  $("#mic").textContent = "⏹️ Sun rahi hoon… (rokne ke liye dabaiye)";
}
function stopMic() {
  stream?.getTracks().forEach((t) => t.stop());
  node?.disconnect(); audioCtx?.close();
  stream = node = audioCtx = null;
  $("#mic").setAttribute("aria-pressed", "false");
  $("#mic").textContent = "🎙️ Boliye";
}
$("#mic").addEventListener("click", async () => {
  try { if (stream) stopMic(); else await startMic(); } catch (err) { say("bot", `Mic error: ${err.message}`); stopMic(); }
});

// ---------- shopkeeper ----------
$("#excel-btn").addEventListener("click", async () => {
  // A plain link cannot send the login token, so fetch the file and save it from a blob.
  const r = await fetch("/shop/export.xlsx", { headers: { Authorization: `Bearer ${auth.access_token}` } });
  if (!r.ok) return alert("Excel nahi ban paya");
  const a = document.createElement("a");
  a.href = URL.createObjectURL(await r.blob());
  a.download = `janki_orders_${new Date().toISOString().slice(0, 10)}.xlsx`;
  a.click();
  URL.revokeObjectURL(a.href);
});
async function loadShop() {
  const [alerts, settings] = await Promise.all([api("/shop/alerts"), api("/shop/settings")]);
  $("#alerts").replaceChildren(...(alerts.length ? alerts.map((a) => el("div", { className: "alert" },
    el("strong", {}, a.title), el("p", {}, a.call_script || ""),
    a.wa_me_link ? el("a", { href: a.wa_me_link, target: "_blank", rel: "noopener" }, "WhatsApp par bhejiye") : "",
    " ", el("button", { className: "secondary", onclick: async () => { await api(`/shop/alerts/${a.id}/resolve`, { method: "POST" }); loadShop(); } }, "Ho gaya")))
    : [el("p", { className: "hint" }, "Koi alert nahi. Sab orders pakke hain.")]));
  table($("#settings"), [["Niyam", (s) => s.description], ["Value", (s) => JSON.stringify(s.value)]], settings);
  loadCustomers();
  loadPrep();
}
const TIER = { regular: "Regular ⭐", naya: "Naya", normal: "Normal", dhyan_dein: "Dhyan dein", jaankari_baaki: "Jaankari baaki" };
async function loadCustomers() {
  const { tiers, newest } = await api("/shop/customers");
  $("#tiers").replaceChildren(...Object.entries(tiers).map(([t, n]) => el("span", { className: "event" }, `${TIER[t] || t}: ${n}`)));
  table($("#newest"), [["Naam", (c) => c.name], ["Type", (c) => c.segment], ["Grahak", (c) => c.details_done ? TIER[c.tier] : TIER.jaankari_baaki],
    ["Pata", (c) => [c.address || "", c.landmark ? ` (landmark: ${c.landmark})` : ""].join("")],
    ["Area", (c) => c.distance_km != null ? `${c.locality}, ${c.distance_km} km` : c.locality],
    ["Delivery", (c) => (c.delivers_here ? "haan" : "pickup")], ["Phone", (c) => el("a", { href: `tel:${c.phone}` }, c.phone)]], newest);
}
async function loadPrep() {
  $("#prep").replaceChildren(el("tr", {}, el("td", {}, "Forecast ban raha hai…")));
  const { plan, upcoming_events } = await api("/forecast/prep");
  $("#events").replaceChildren(...upcoming_events.map((e) => el("span", { className: "event" }, `${e.date}: ${e.event_name} (${e.days_away} din)`)));
  const byDate = {};
  for (const r of plan) (byDate[r.date] ||= {})[r.item] = r;
  const items = ["ghee", "paneer", "butter", "makhan", "bread"];
  table($("#prep"), [["Tareekh", (d) => d], ...items.map((i) => [i, (d) => {
    const r = byDate[d][i]; return `${r.prep}${i === "bread" ? " pkt" : " kg"} (booked ${r.booked})`;
  }]), ["Tyohaar", (d) => Object.values(byDate[d]).find((r) => r.event)?.event || ""]], Object.keys(byDate));
}
$("#ask-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    const r = await api("/ask", { method: "POST", body: JSON.stringify({ question: e.target.q.value }) });
    $("#ask-out").textContent = r.ok ? `${r.sql}\n\n${JSON.stringify(r.rows, null, 1)}` : `Blocked / not answered: ${r.reason}\n${r.sql || ""}`;
  } catch (err) { $("#ask-out").textContent = err.message; }
});

// ---------- delivery ----------
async function loadDelivery() {
  const today = new Date().toISOString().slice(0, 10);
  const rows = (await api(`/orders?due_date=${today}`)).filter((o) => !["fulfilled", "cancelled", "released"].includes(o.status));
  const act = (o) => {
    const next = o.status === "out_for_delivery" ? "fulfilled" : "out_for_delivery";
    return el("button", { onclick: async () => { await api(`/orders/${o.id}/status`, { method: "POST", body: JSON.stringify({ status: next }) }); loadDelivery(); } },
      next === "fulfilled" ? "Pahuncha diya" : "Nikal gaya");
  };
  table($("#deliveries"), [["#", (o) => o.id], ["Naam", (o) => o.customer_name], ["Pata", (o) => [o.address || o.locality, o.landmark ? ` (landmark: ${o.landmark})` : ""].join("")],
    ["Phone", (o) => el("a", { href: `tel:${o.phone}` }, o.phone)], ["Kul", (o) => rupees(o.total_paise)], ["", act]], rows);
}

if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(() => {});
loadCatalog().catch(() => {});
render();
