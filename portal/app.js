/* Arcwell Health portal: one page app for members and providers. Hash routes (#/member/..., #/provider/...).
   The API is /arcwell/api/v1 on the same origin: portal-bff, or the virtual service arcwell-portal-api. */
"use strict";

const API = "api/v1";
const $ = (s, el = document) => el.querySelector(s);
const main = $("#main");
let session = load();
let ref = null;

function load() { try { return JSON.parse(sessionStorage.getItem("aw.session") || "null"); } catch { return null; } }
function save(s) { session = s; try { s ? sessionStorage.setItem("aw.session", JSON.stringify(s)) : sessionStorage.removeItem("aw.session"); } catch { /* private mode */ } }

const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const usd = (c) => "$" + ((c || 0) / 100).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const day = (iso) => iso ? new Date(iso.length === 10 ? iso + "T12:00:00" : iso).toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" }) : "—";
const today = () => new Date().toISOString().slice(0, 10);
const SPEC = { chiropractic: "Chiropractic", physical_therapy: "Physical therapy", acupuncture: "Acupuncture", massage_therapy: "Massage therapy" };
const STATUS = {
  PAID: ["ok", "Paid"], ADJUDICATED: ["info", "Approved"], DENIED: ["bad", "Denied"], PENDED_REVIEW: ["warn", "In clinical review"],
  SENT: ["ok", "Sent"], RETURNED: ["bad", "Returned"], FAILED: ["bad", "Failed"],
};
const chip = (s) => { const [k, t] = STATUS[s] || ["", s]; return `<span class="chip ${k}">${esc(t)}</span>`; };

function toast(msg) {
  const t = $("#toast");
  t.textContent = msg; t.hidden = false;
  clearTimeout(toast.t); toast.t = setTimeout(() => (t.hidden = true), 4200);
}

async function api(path, opts = {}) {
  const headers = { Accept: "application/json" };
  if (opts.body) headers["Content-Type"] = "application/json";
  if (session) headers.Authorization = "Bearer " + session.token;
  let r;
  try {
    r = await fetch(`${API}/${path}`, { method: opts.method || "GET", headers, body: opts.body ? JSON.stringify(opts.body) : undefined });
  } catch {
    throw new Error("The portal cannot reach Arcwell. Check the connection and try again.");
  }
  const data = await r.json().catch(() => ({}));
  if (r.status === 401 && session && path !== "session") { save(null); location.hash = "#/"; throw new Error("Your session ended. Sign in again."); }
  if (!r.ok) throw Object.assign(new Error(data.title || `Request failed (HTTP ${r.status})`), { data, status: r.status });
  return data;
}

/* ---------------------------------------------------------------- routing */

const MEMBER_TABS = [["home", "Home"], ["find-care", "Find care"], ["claims", "Claims"], ["fitness", "Fitness"]];
const PROVIDER_TABS = [["dashboard", "Dashboard"], ["eligibility", "Eligibility"], ["submit-claim", "Submit a claim"], ["claims", "Claims"], ["payments", "Payments"]];

function route() {
  const [, area, page, id] = (location.hash || "#/").split("/");
  if (!session) return signIn();
  if (area !== session.role) { location.hash = session.role === "member" ? "#/member/home" : "#/provider/dashboard"; return; }
  const tabs = area === "member" ? MEMBER_TABS : PROVIDER_TABS;
  const cur = page || tabs[0][0];
  $("#top").hidden = false;
  $("#top-sub").textContent = area === "member" ? "Member portal" : "Provider portal";
  $("#who-name").textContent = session.name;
  $("#tabs").innerHTML = tabs.map(([k, t]) => `<a href="#/${area}/${k}" ${k === cur ? 'aria-current="page"' : ""}>${t}</a>`).join("");
  const fn = (area === "member" ? MEMBER : PROVIDER)[cur];
  main.innerHTML = `<p class="muted">Loading…</p>`;
  (fn ? fn(id) : notFound()).catch((e) => { main.innerHTML = `<div class="notice bad" role="alert">${esc(e.message)}</div>`; });
  main.focus({ preventScroll: true });
  window.scrollTo(0, 0);
}
window.addEventListener("hashchange", route);
$("#sign-out").addEventListener("click", () => { save(null); location.hash = "#/"; route(); });
async function notFound() { main.innerHTML = `<h1>Page not found</h1>`; }

/* ---------------------------------------------------------------- sign in */

function signIn() {
  $("#top").hidden = true;
  let role = "member";
  main.innerHTML = `
  <div class="signin">
    <section class="pitch">
      <span class="mark" aria-hidden="true"><svg viewBox="0 0 32 32"><path d="M8 23 16 8l8 15M11.5 17h9"/></svg></span>
      <h1>Care for the way you move.</h1>
      <p>Chiropractic, physical therapy, acupuncture and fitness benefits, administered by Arcwell Health for your health plan.</p>
    </section>
    <section class="card">
      <form class="form" id="signin-form" novalidate>
        <div class="seg" role="group" aria-label="Account type">
          <button type="button" data-role="member" aria-pressed="true">Member</button>
          <button type="button" data-role="provider" aria-pressed="false">Provider</button>
        </div>
        <h2 id="signin-title">Member sign in</h2>
        <label>Email <input id="email" type="email" autocomplete="username" required></label>
        <label>Password <input id="password" type="password" autocomplete="current-password" required></label>
        <p class="err" id="signin-err" role="alert"></p>
        <div class="actions"><button class="btn primary" type="submit">Sign in</button></div>
        <div class="demo">
          <span>Demo accounts (synthetic data, password <span class="mono">demo-password</span>):</span>
          <button type="button" data-fill="maria.delgado@member.arcwell.test" data-r="member">Member: Maria Delgado (Medicare Advantage)</button>
          <button type="button" data-fill="daniel.kim@member.arcwell.test" data-r="member">Member: Daniel Kim (commercial PPO)</button>
          <button type="button" data-fill="frontdesk@harborview.provider.arcwell.test" data-r="provider">Provider: Harborview Chiropractic</button>
        </div>
      </form>
    </section>
  </div>`;
  const setRole = (r) => {
    role = r;
    main.querySelectorAll(".seg button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.role === r)));
    $("#signin-title").textContent = r === "member" ? "Member sign in" : "Provider sign in";
  };
  main.querySelectorAll(".seg button").forEach((b) => b.addEventListener("click", () => setRole(b.dataset.role)));
  main.querySelectorAll("[data-fill]").forEach((b) => b.addEventListener("click", () => {
    setRole(b.dataset.r); $("#email").value = b.dataset.fill; $("#password").value = "demo-password"; $("#password").focus();
  }));
  $("#signin-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    $("#signin-err").textContent = "";
    const btn = e.submitter; btn.disabled = true;
    try {
      const s = await api("session", { method: "POST", body: { email: $("#email").value.trim(), password: $("#password").value, role } });
      save(s);
      location.hash = s.role === "member" ? "#/member/home" : "#/provider/dashboard";
      route();
    } catch (err) {
      $("#signin-err").textContent = err.message;
    } finally { btn.disabled = false; }
  });
}

/* ---------------------------------------------------------------- member */

const MEMBER = {
  async home() {
    const d = await api("member/overview");
    const m = d.member, b = d.benefits;
    const ben = b.benefits.filter((x) => x.covered).map((x) => {
      const pct = x.visitsAllowed ? Math.min(100, (x.visitsUsed / x.visitsAllowed) * 100) : 0;
      return `<div class="ben-row"><div><b>${esc(x.label)}</b><div class="hint">${x.visitsRemaining} of ${x.visitsAllowed} visits left · ${usd(x.copay)} copay</div></div>
        <span class="num">${x.visitsUsed} used</span><div class="bar" role="img" aria-label="${x.visitsUsed} of ${x.visitsAllowed} visits used"><i class="${x.visitsRemaining <= 2 ? "warn" : ""}" style="width:${pct}%"></i></div></div>`;
    }).join("");
    const fit = b.fitness.eligible
      ? (d.fitnessCenter ? `<p><b>${esc(d.fitnessCenter.name)}</b></p><p class="hint">${b.fitness.enrollment.checkins} check-ins this year</p><div class="actions" style="margin-top:12px"><a class="btn sm" href="#/member/fitness">Open fitness</a></div>`
        : `<p>Your plan includes a fitness membership at no cost.</p><div class="actions" style="margin-top:12px"><a class="btn primary sm" href="#/member/fitness">Choose a fitness center</a></div>`)
      : `<p class="muted">Your plan does not include the fitness program.</p>`;
    main.innerHTML = `
    <div class="page-head"><div><h1>Hello, ${esc(m.first)}</h1><p>${esc(m.plan_name)} · ${esc(m.health_plan)}</p></div></div>
    <div class="stack">
      <section class="idcard" aria-label="Member ID card">
        <div class="grid">
          <div><div class="k">Member</div><div class="v">${esc(m.first)} ${esc(m.last)}</div></div>
          <div><div class="k">Member ID</div><div class="v mono" data-testid="member-id">${esc(m.id)}</div></div>
          <div><div class="k">Health plan</div><div class="v">${esc(m.health_plan)}</div></div>
          <div><div class="k">Coverage</div><div class="v">${b.active ? "Active" : "Not active"}${m.term_date ? " · ended " + day(m.term_date) : ""}</div></div>
        </div>
      </section>
      <div class="grid2">
        <section class="card"><h2>Your benefits in ${b.benefits[0].planYear}</h2><div class="ben">${ben || '<p class="muted">No musculoskeletal benefits.</p>'}</div>
          <p class="hint" style="margin-top:14px">After visit ${b.benefits[0].reviewAfter}, your provider asks Arcwell to confirm that more care is medically necessary.</p></section>
        <div class="stack">
          <section class="card"><h2>Fitness program</h2>${fit}</section>
          <section class="card"><div class="card-head"><h2>Recent claims</h2><a href="#/member/claims">All claims</a></div>${claimsTable(d.recentClaims, "member", true)}</section>
        </div>
      </div>
    </div>`;
    bindRows();
  },

  async "find-care"() {
    main.innerHTML = `
    <div class="page-head"><div><h1>Find care</h1><p>In-network practitioners near you. You pay only your copay at an in-network practitioner.</p></div></div>
    <form class="card form" id="find" role="search">
      <div class="row">
        <label>Type of care <select id="f-spec">${Object.entries(SPEC).map(([k, v]) => `<option value="${k}">${v}</option>`).join("")}</select></label>
        <label>ZIP code <input id="f-zip" inputmode="numeric" maxlength="5" value="92108"></label>
        <label>Name (optional) <input id="f-q" placeholder="Practice or clinician"></label>
        <div class="actions"><button class="btn primary" type="submit">Search</button></div>
      </div>
    </form>
    <div id="results" style="margin-top:20px" aria-live="polite"></div>`;
    const run = async (e) => {
      e && e.preventDefault();
      const q = new URLSearchParams({ specialty: $("#f-spec").value, zip: $("#f-zip").value, q: $("#f-q").value });
      const d = await api("providers?" + q);
      $("#results").innerHTML = d.providers.length ? `<p class="hint" style="margin-bottom:10px">${d.providers.length} practitioners</p><div class="cards">` + d.providers.map((p) => `
        <article class="pcard"><h3>${esc(p.practice)}</h3><p>${esc(p.clinician)}</p>
          <p class="meta">${esc(p.line1 || "")}, ${esc(p.city || "")} ${esc(p.zip || "")}<br>${esc(p.phone || "")}</p>
          <p><span class="chip ok">In network</span> ${p.accepting ? '<span class="chip">Accepting new patients</span>' : '<span class="chip warn">Not accepting new patients</span>'}</p></article>`).join("") + "</div>"
        : `<p class="empty">No in-network practitioners match. Try another ZIP code.</p>`;
    };
    $("#find").addEventListener("submit", run);
    await run();
  },

  async claims(id) {
    if (id) return memberEob(id);
    const d = await api("member/claims");
    main.innerHTML = `<div class="page-head"><div><h1>Claims</h1><p>Claims that your providers sent to Arcwell. Select a claim to see the explanation of benefits.</p></div></div>
      <section class="card">${claimsTable(d.claims, "member")}</section>`;
    bindRows();
  },

  async fitness() {
    const d = await api("member/overview");
    const b = d.benefits;
    if (!b.fitness.eligible) { main.innerHTML = `<h1>Fitness</h1><p class="muted" style="margin-top:12px">Your plan does not include the fitness program.</p>`; return; }
    const c = await api("fitness/centers?zip=" + encodeURIComponent(d.member.zip || ""));
    const enr = b.fitness.enrollment;
    main.innerHTML = `
    <div class="page-head"><div><h1>Fitness program</h1><p>A membership at one participating fitness center, included in your plan.</p></div></div>
    <div class="stack">
      ${enr ? `<section class="card"><div class="card-head"><div><h2>${esc(d.fitnessCenter?.name || enr.center_id)}</h2><p class="hint">Member since ${day(enr.enrolled_on)}</p></div>
        <button class="btn primary" id="checkin" type="button">Check in today</button></div>
        <p><span class="big num" id="checkins">${enr.checkins}</span> <span class="muted">check-ins this year</span></p></section>` : ""}
      <section class="card"><h2>${enr ? "Change your fitness center" : "Choose a fitness center"}</h2>
        <div class="tbl-wrap"><table><thead><tr><th>Center</th><th>Type</th><th>City</th><th></th></tr></thead><tbody>
        ${c.centers.map((x) => `<tr><td><b>${esc(x.name)}</b></td><td>${esc(x.kind)}</td><td>${esc(x.city)} ${esc(x.zip)}</td>
          <td class="r">${enr && enr.center_id === x.id ? '<span class="chip ok">Your center</span>' : `<button class="btn sm" data-center="${x.id}" type="button">Choose</button>`}</td></tr>`).join("")}
        </tbody></table></div></section>
    </div>`;
    main.querySelectorAll("[data-center]").forEach((btn) => btn.addEventListener("click", async () => {
      btn.disabled = true;
      try { await api("fitness/enrollment", { method: "POST", body: { centerId: btn.dataset.center } }); toast("Your fitness center is changed."); route(); }
      catch (e) { toast(e.message); btn.disabled = false; }
    }));
    $("#checkin")?.addEventListener("click", async (e) => {
      e.target.disabled = true;
      try { const r = await api("fitness/checkins", { method: "POST" }); $("#checkins").textContent = r.checkins; toast("Checked in. Enjoy your workout."); }
      catch (err) { toast(err.message); } finally { e.target.disabled = false; }
    });
  },
};

async function memberEob(id) {
  const e = await api("member/claims/" + encodeURIComponent(id));
  main.innerHTML = `
  <div class="page-head"><div><a href="#/member/claims">← Claims</a><h1 style="margin-top:8px">Explanation of benefits</h1><p>${esc(e.provider || "")} · ${day(e.serviceDate)} · claim <span class="mono">${esc(e.claimId)}</span></p></div>${chip(e.status)}</div>
  <div class="stack">
    <div class="stats">
      <div class="stat"><div class="k">Billed by provider</div><div class="big num">${usd(e.billed)}</div></div>
      <div class="stat"><div class="k">Arcwell allowed</div><div class="big num">${usd(e.allowed)}</div></div>
      <div class="stat"><div class="k">Plan paid</div><div class="big num">${usd(e.planPaid)}</div></div>
      <div class="stat"><div class="k">You may owe</div><div class="big num" data-testid="you-owe">${usd(e.youOwe)}</div></div>
    </div>
    ${e.reason ? `<div class="notice ${e.status === "DENIED" ? "bad" : "warn"}">${esc(e.reason)}</div>` : ""}
    <section class="card"><h2>Services</h2><div class="tbl-wrap"><table><thead><tr><th>Service</th><th class="r">Billed</th><th class="r">Allowed</th><th class="r">Plan paid</th></tr></thead><tbody>
      ${e.lines.map((l) => `<tr><td>${esc(l.description)}<div class="hint mono">CPT ${esc(l.cpt)} × ${l.units}</div></td><td class="r num">${usd(l.charge)}</td><td class="r num">${usd(l.allowed)}</td><td class="r num">${usd(l.paid)}</td></tr>`).join("")}
    </tbody></table></div></section>
    ${e.notes.length ? `<section class="card"><h2>Notes</h2><div class="tbl-wrap"><table><tbody>${e.notes.map((n) => `<tr><td class="mono">${esc(n.code)}</td><td>${esc(n.text)}<div class="hint">${esc(n.who)}</div></td><td class="r num">${usd(n.amount)}</td></tr>`).join("")}</tbody></table></div></section>` : ""}
    <p class="hint">${esc(e.disclaimer)} ${e.paidDate ? "Arcwell paid the provider on " + day(e.paidDate) + "." : ""}</p>
  </div>`;
}

function claimsTable(list, who, compact = false) {
  if (!list.length) return `<p class="empty">No claims yet.</p>`;
  const href = (c) => who === "member" ? `#/member/claims/${c.id}` : `#/provider/claims/${c.id}`;
  return `<div class="tbl-wrap"><table><thead><tr><th>Date of service</th><th>${who === "member" ? "Provider" : "Patient"}</th>${compact ? "" : "<th>Claim</th>"}<th>Status</th><th class="r">${who === "member" ? "You owe" : "Paid"}</th></tr></thead><tbody>
    ${list.map((c) => `<tr class="click" data-href="${href(c)}" tabindex="0"><td>${day(c.service_date)}</td>
      <td>${esc(who === "member" ? c.practice : `${c.member_first || ""} ${c.member_last || ""}`)}${who === "provider" ? `<div class="hint mono">${esc(c.member_id)}</div>` : ""}</td>
      ${compact ? "" : `<td class="mono">${esc(c.id)}</td>`}<td>${chip(c.status)}</td><td class="r num">${usd(who === "member" ? c.patient_resp : c.paid)}</td></tr>`).join("")}
  </tbody></table></div>`;
}
function bindRows() {
  main.querySelectorAll("tr[data-href]").forEach((tr) => {
    const go = () => (location.hash = tr.dataset.href);
    tr.addEventListener("click", go);
    tr.addEventListener("keydown", (e) => { if (e.key === "Enter") go(); });
  });
}

/* ---------------------------------------------------------------- provider */

async function reference() { return ref || (ref = await api("reference")); }

const PROVIDER = {
  async dashboard() {
    const d = await api("provider/overview");
    const p = d.provider, s = d.claimsByStatus;
    main.innerHTML = `
    <div class="page-head"><div><h1>${esc(p.practice)}</h1><p>${esc(p.clinician)} · NPI <span class="mono">${esc(p.npi)}</span> · ${esc(SPEC[p.specialty])} · <span class="chip ok">In network</span></p></div>
      <div class="actions"><a class="btn" href="#/provider/eligibility">Check eligibility</a><a class="btn primary" href="#/provider/submit-claim">Submit a claim</a></div></div>
    <div class="stack">
      <div class="stats">
        <div class="stat"><div class="k">Paid</div><div class="big num">${s.PAID || 0}</div></div>
        <div class="stat"><div class="k">Approved, not paid yet</div><div class="big num">${s.ADJUDICATED || 0}</div></div>
        <div class="stat"><div class="k">In clinical review</div><div class="big num">${s.PENDED_REVIEW || 0}</div></div>
        <div class="stat"><div class="k">Denied</div><div class="big num">${s.DENIED || 0}</div></div>
      </div>
      <div class="grid2">
        <section class="card"><div class="card-head"><h2>Recent claims</h2><a href="#/provider/claims">All claims</a></div>${claimsTable(d.recentClaims, "provider", true)}</section>
        <section class="card"><div class="card-head"><h2>Recent payments</h2><a href="#/provider/payments">All payments</a></div>${remitTable(d.remittances)}</section>
      </div>
    </div>`;
    bindRows();
  },

  async eligibility() {
    main.innerHTML = `
    <div class="page-head"><div><h1>Check eligibility</h1><p>Arcwell asks the member's health plan in real time, then shows the coverage and the visits left on the date of service.</p></div></div>
    <div class="grid2">
      <form class="card form" id="elig">
        <label>Member ID <input id="e-id" required placeholder="AW100000101" autocomplete="off"></label>
        <div class="row">
          <label>Last name <input id="e-last" required></label>
          <label>Date of birth <input id="e-dob" type="date" required></label>
        </div>
        <label>Date of service <input id="e-date" type="date" value="${today()}"></label>
        <div class="actions"><button class="btn primary" type="submit">Check eligibility</button></div>
      </form>
      <section id="elig-out" aria-live="polite"></section>
    </div>`;
    $("#elig").addEventListener("submit", async (e) => {
      e.preventDefault();
      const out = $("#elig-out"), btn = e.submitter;
      btn.disabled = true; out.innerHTML = `<p class="muted">Asking the health plan…</p>`;
      try {
        const r = await api("provider/eligibility", { method: "POST", body: { memberId: $("#e-id").value.trim(), lastName: $("#e-last").value.trim(), dateOfBirth: $("#e-dob").value, serviceDate: $("#e-date").value } });
        out.innerHTML = eligCard(r);
      } catch (err) { out.innerHTML = `<div class="notice bad" role="alert">${esc(err.message)}</div>`; }
      finally { btn.disabled = false; }
    });
  },

  "submit-claim": submitClaim,

  async claims(id) {
    if (id) return providerClaim(id);
    const d = await api("provider/claims");
    main.innerHTML = `<div class="page-head"><div><h1>Claims</h1><p>Claims from the portal and from your clearinghouse (837P). Select a claim to see how Arcwell decided it.</p></div>
      <a class="btn primary" href="#/provider/submit-claim">Submit a claim</a></div><section class="card">${claimsTable(d.claims, "provider")}</section>`;
    bindRows();
  },

  async payments(id) {
    if (id) return remitDetail(id);
    const d = await api("provider/remittances");
    main.innerHTML = `<div class="page-head"><div><h1>Payments</h1><p>Arcwell pays approved claims by ACH. Each payment has an electronic remittance advice (835), also sent to your clearinghouse.</p></div></div>
      <section class="card">${remitTable(d.remittances)}</section>`;
    bindRows();
  },
};

function eligCard(r) {
  if (!r.found) return `<div class="card"><h2>Not found</h2><p class="muted" style="margin-top:8px">${esc(r.reason)}</p></div>`;
  const ok = r.active && r.covered;
  const review = ok && r.visitsUsed + 1 > r.reviewAfter;
  return `<div class="card" data-testid="eligibility-result">
    <div class="card-head"><h2>${esc(r.firstName)} ${esc(r.lastName)}</h2><span class="chip ${ok ? "ok" : "bad"}">${ok ? "Eligible" : "Not eligible"}</span></div>
    <dl class="dl">
      <dt>Health plan</dt><dd>${esc(r.healthPlan)} (${esc(r.lineOfBusiness)})</dd>
      <dt>Plan</dt><dd>${esc(r.planName)}</dd>
      <dt>Coverage</dt><dd>${r.active ? "Active" : "Not active"} since ${day(r.effectiveDate)}${r.termDate ? ", ended " + day(r.termDate) : ""}</dd>
      <dt>${esc(SPEC[r.serviceType])}</dt><dd>${r.covered ? `${r.visitsRemaining} of ${r.visitsAllowed} visits left` : "Not covered"}</dd>
      <dt>Copay</dt><dd>${usd(r.copay)}</dd>
      <dt>Source</dt><dd>${esc(r.source)}</dd>
    </dl>
    ${!ok ? `<div class="notice bad" style="margin-top:14px">${esc(r.reason)}</div>` : ""}
    ${review ? `<div class="notice warn" style="margin-top:14px">The next visit is visit ${r.visitsUsed + 1}. Arcwell reviews medical necessity after visit ${r.reviewAfter}.</div>` : ""}
  </div>`;
}

async function submitClaim() {
  const [rf, ov] = await Promise.all([reference(), api("provider/overview")]);
  const spec = ov.provider.specialty;
  const cpts = rf.procedures.filter((p) => p.serviceTypes.includes(spec));
  const lineRow = (i) => `<div class="row line" data-i="${i}">
      <label>Procedure (CPT) <select class="l-cpt">${cpts.map((p) => `<option value="${p.cpt}">${p.cpt} · ${esc(p.description)}</option>`).join("")}</select></label>
      <label>Charge ($) <input class="l-charge" type="number" min="1" step="0.01" value="${((cpts[0].fee + 1500) / 100).toFixed(2)}"></label>
      <label>Units <input class="l-units" type="number" min="1" max="8" value="1"></label>
    </div>`;
  main.innerHTML = `
  <div class="page-head"><div><h1>Submit a claim</h1><p>A professional claim (CMS-1500 data). Arcwell decides it at once and shows each check.</p></div></div>
  <div class="grid2">
    <form class="card form" id="claim">
      <div class="row">
        <label>Member ID <input id="c-member" required placeholder="AW100000101" autocomplete="off"></label>
        <label>Date of service <input id="c-date" type="date" value="${today()}" required></label>
      </div>
      <div class="row">
        <label>Primary diagnosis (ICD-10) <select id="c-dx1">${rf.diagnoses.map((d) => `<option value="${d.code}">${d.code} · ${esc(d.description)}</option>`).join("")}</select></label>
        <label>Second diagnosis <select id="c-dx2"><option value="">None</option>${rf.diagnoses.map((d) => `<option value="${d.code}">${d.code} · ${esc(d.description)}</option>`).join("")}</select></label>
      </div>
      <div id="lines">${lineRow(0)}</div>
      <div class="actions"><button class="btn sm" type="button" id="add-line">Add a service line</button></div>
      <p class="err" id="claim-err" role="alert"></p>
      <div class="actions"><button class="btn primary" type="submit">Submit claim</button></div>
    </form>
    <section id="claim-out" aria-live="polite"><div class="card"><h2>How Arcwell decides</h2><ol class="hint" style="margin:10px 0 0;padding-left:18px;display:grid;gap:4px">
      <li>The provider is in the network</li><li>The codes are valid for the type of care</li><li>The member is eligible on the date of service (health plan)</li>
      <li>The member has visits left this year</li><li>After visit 6: clinical review of medical necessity</li><li>Price with the fee schedule, minus the copay</li></ol></div></section>
  </div>`;
  let n = 1;
  $("#add-line").addEventListener("click", () => { if (n < 6) $("#lines").insertAdjacentHTML("beforeend", lineRow(n++)); });
  $("#lines").addEventListener("change", (e) => {
    if (!e.target.classList.contains("l-cpt")) return;
    const p = cpts.find((x) => x.cpt === e.target.value);
    e.target.closest(".line").querySelector(".l-charge").value = ((p.fee + 1500) / 100).toFixed(2);
  });
  $("#claim").addEventListener("submit", async (e) => {
    e.preventDefault();
    $("#claim-err").textContent = "";
    const member = $("#c-member").value.trim();
    if (!member) { $("#claim-err").textContent = "Enter the member ID."; return; }
    const btn = e.submitter; btn.disabled = true;
    try {
      const c = await api("provider/claims", { method: "POST", body: {
        memberId: member, serviceDate: $("#c-date").value, diagnoses: [$("#c-dx1").value, $("#c-dx2").value].filter(Boolean),
        lines: [...main.querySelectorAll(".line")].map((l) => ({ cpt: $(".l-cpt", l).value, charge: Number($(".l-charge", l).value), units: Number($(".l-units", l).value) })) } });
      $("#claim-out").innerHTML = decision(c);
      toast(`Claim ${c.id}: ${(STATUS[c.status] || [, c.status])[1]}`);
    } catch (err) { $("#claim-err").textContent = err.message; }
    finally { btn.disabled = false; }
  });
}

function decision(c) {
  const mark = { pass: "✓", fail: "✕", wait: "…" };
  return `<div class="card" data-testid="claim-decision">
    <div class="card-head"><div><h2>Claim <span class="mono">${esc(c.id)}</span></h2><p class="hint">${esc(c.member_first || "")} ${esc(c.member_last || "")} · ${day(c.service_date)}</p></div>${chip(c.status)}</div>
    <ol class="trail">${c.steps.map((s) => `<li class="${s.result}"><span class="dot" aria-hidden="true">${mark[s.result] || ""}</span><b>${esc(s.check)}</b><span>${esc(s.detail)}${s.dependency ? `<small>${esc(s.dependency)}</small>` : ""}</span></li>`).join("")}</ol>
    <div class="stats" style="margin-top:14px">
      <div class="stat"><div class="k">Billed</div><div class="num"><b>${usd(c.charge)}</b></div></div>
      <div class="stat"><div class="k">Allowed</div><div class="num"><b>${usd(c.allowed)}</b></div></div>
      <div class="stat"><div class="k">Plan pays</div><div class="num"><b>${usd(c.paid)}</b></div></div>
      <div class="stat"><div class="k">Patient owes</div><div class="num"><b>${usd(c.patient_resp)}</b></div></div>
    </div>
    ${c.carc ? `<p class="hint" style="margin-top:12px">Reason code CARC ${esc(c.carc)}: ${esc(c.reason)}</p>` : ""}
  </div>`;
}

async function providerClaim(id) {
  const c = await api("provider/claims/" + encodeURIComponent(id));
  main.innerHTML = `<div class="page-head"><div><a href="#/provider/claims">← Claims</a><h1 style="margin-top:8px">Claim ${esc(c.id)}</h1>
    <p>Patient control number <span class="mono">${esc(c.pcn)}</span> · received from ${c.source === "edi" ? "the clearinghouse (837P)" : esc(c.source)}${c.payment_id ? ` · paid by <a href="#/provider/payments/${esc(c.payment_id)}">${esc(c.payment_id)}</a>` : ""}</p></div></div>
    ${decision(c)}`;
}

function remitTable(list) {
  if (!list.length) return `<p class="empty">No payments yet. Arcwell pays approved claims in the next payment cycle.</p>`;
  return `<div class="tbl-wrap"><table><thead><tr><th>Date</th><th>Payment</th><th class="r">Claims</th><th>Status</th><th class="r">Amount</th></tr></thead><tbody>
    ${list.map((r) => `<tr class="click" data-href="#/provider/payments/${r.id}" tabindex="0"><td>${day(r.created_at)}</td><td class="mono">${esc(r.id)}</td><td class="r num">${r.claims}</td><td>${chip(r.status)}</td><td class="r num">${usd(r.amount)}</td></tr>`).join("")}
  </tbody></table></div>`;
}

async function remitDetail(id) {
  const r = await api("provider/remittances/" + encodeURIComponent(id));
  const era = r.eraParsed || { claims: [] };
  main.innerHTML = `<div class="page-head"><div><a href="#/provider/payments">← Payments</a><h1 style="margin-top:8px">Payment ${esc(r.id)}</h1>
    <p>ACH trace <span class="mono">${esc(r.trace)}</span> · ${day(r.created_at)} · ERA ${r.era_delivered ? "delivered to your clearinghouse" : "not delivered"}</p></div>${chip(r.status)}</div>
    <div class="stack">
      <div class="stats"><div class="stat"><div class="k">Amount</div><div class="big num">${usd(r.amount)}</div></div><div class="stat"><div class="k">Claims</div><div class="big num">${r.claims}</div></div></div>
      <section class="card"><h2>Remittance advice (835)</h2><div class="tbl-wrap"><table><thead><tr><th>Patient control number</th><th>Claim</th><th class="r">Billed</th><th class="r">Paid</th><th class="r">Patient</th></tr></thead><tbody>
        ${era.claims.map((c) => `<tr><td class="mono">${esc(c.pcn)}</td><td class="mono"><a href="#/provider/claims/${esc(c.claimId)}">${esc(c.claimId)}</a></td><td class="r num">${usd(c.charge)}</td><td class="r num">${usd(c.paid)}</td><td class="r num">${usd(c.patientResp)}</td></tr>`).join("")}
      </tbody></table></div></section>
      <section class="card"><h2>X12 835 file</h2><pre class="x12">${esc(r.eraPretty)}</pre></section>
    </div>`;
}

/* ---------------------------------------------------------------- start */

fetch(`${API}/health`).then((r) => r.json()).then((h) => {
  $("#api-state").textContent = h.backend === "services" ? "" : "Portal API: virtual service";
}).catch(() => {});
route();
