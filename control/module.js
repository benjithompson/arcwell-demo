/* Arcwell Health in Demo Control: the live diagram and the Show texts of the Arcwell Health demo.
   Owner: the Arcwell teams. Demo Control loads this file from ../demo.json (control.scripts). The admin panels
   (the environment, the seams, the virtual services, the tests, the data packs) come from the manifest through window.DemoKit.
   An environment belongs to one demo: the generic kit does not turn Arcwell on or off in it. Arcwell runs when its
   environment runs.
   window.DEMO_PLUGINS.arcwell(ctx) -> { paint, SHOWS, SHOW, ANIM, INFO, ticker, status, hint, virtualInUse,
                                        buildAdmin, updateAdmin, buildEnvPanel, updateEnvPanel } */
(function () {
  "use strict";

  window.DEMO_PLUGINS = window.DEMO_PLUGINS || {};
  window.DEMO_PLUGINS.arcwell = function (ctx) {
    const { map, sleep } = ctx;
    const kit = window.DemoKit(ctx, ctx.manifest);
    const M = ctx.manifest;
    /** The Arcwell state of an environment: on, health and the seams (the server fills in their defaults).
        "on" is true when the environment runs (the server can still send it). */
    const awOf = (e) => { const d = kit.st(e); return { ...d, ...d.seams, on: d.on ?? (!!e && e.running > 0) }; };
    const SVC = { pbff: "arcwell-portal", mem: "arcwell-member", prv: "arcwell-provider", clm: "arcwell-claims", pay: "arcwell-payments" };
    const VSK = { payer: "payer", npi: "npi", ch: "clearinghouse", bank: "bank", rev: "clinical-review" }; // diagram node -> virtual service key
    const SUITE = M.perfecto?.suites?.[0]?.name || "", LOAD = M.blazemeter?.tests?.[0]?.name || "";
    const PACKS = (M.resets || []).find((r) => r.type === "pack")?.params?.[0]?.options.length || 0;
    const OV = () => map.view() === "layers";
    const word = { ok: "running", warn: "starting", err: "unhealthy", off: "stopped" };

    /* ---------- the diagram ---------- */
    const UP_CALLERS = { payer: "member-service", npi: "provider-service", ch: "claims-service and payments-service", bank: "payments-service", rev: "claims-service" };
    const UP_SUB = { ch: "Gets 277CA and 835 files" }; // what the clearinghouse gets from Arcwell (staging sends no claims in)
    function paint() {
      const e = ctx.env(), aw = awOf(e), on = aw.on;
      const virt = aw.partners === "virtual", pv = aw.portalApi === "virtual";
      const g = ctx.cs(e, "gateway");
      const t = ctx.tools();
      const off = (id, why) => map.setNode(id, "off", why, { gone: !on });
      ["services", "partners", "seam-deps", "seam-api"].forEach((k) => map.G[k].g.classList.toggle("gone", !on));
      // clients
      const portal = ctx.cs(e, "arcwell-portal");
      const portalLive = on && portal === "ok";
      map.setNode("mp", portalLive ? "ok" : "idle", on ? `localhost:${e.port}/arcwell/ · ${word[portal]}` : "The environment is not running");
      map.setNode("pp", portalLive ? "ok" : "idle", on ? `Same portal, provider sign-in · ${word[portal]}` : "The environment is not running");
      map.setNode("l-mp", portalLive ? "ok" : "idle", on ? `${word[portal]}` : "not running");
      map.setNode("l-pp", portalLive ? "ok" : "idle", on ? `${word[portal]}` : "not running");
      map.setNode("load", t.blazemeter ? "idle" : "err", t.blazemeter ? `${LOAD} · private location, no tunnel` : "Not set up · needs api-key.json");
      // the way in
      map.setNode("gw", g, e ? `localhost:${e.port} · ${word[g]} · nginx` : "No environment",
        { lines: [`/arcwell → ${pv ? "arcwell-portal-api" : "portal"}`, "/arcwell/edi → EDI", "/arcwell/qe → data"] });
      map.setNode("o-gw", g, e ? `localhost:${e.port} · ${word[g]}` : "no environment");
      map.setNode("pvs", pv ? ctx.vsState("portal-api") : "idle", pv ? `${ctx.vs("portal-api")} · /arcwell/api goes here` : `${ctx.vs("portal-api")} · not in use`, { virtual: pv });
      for (const id of ["gw-pvs", "pvs"]) map.setShown(id, on && pv); // drawn only when the gateway routes to it
      map.setShown("seam-api", false); // the chip shows alone: no seam box over the routes that do not use it
      map.collapse(!(on && pv)); // no gap where the API seam is not drawn
      for (const id of ["gw-pvs", "pvs", "seam-api"]) map.setUse(id, pv, "The gateway sends /arcwell/api to portal-bff. The EDI routes never use this virtual service.");
      map.E["gw-pvs"].g.classList.toggle("virtual", pv);
      // services
      let up = 0;
      for (const [id, svc] of Object.entries(SVC)) {
        if (!on) { off(id, "The environment is not running"); continue; }
        const s = ctx.cs(e, svc); if (s === "ok") up++; map.setNode(id, s, word[s]);
      }
      if (on && pv && ctx.cs(e, SVC.pbff) === "ok") map.setNode("pbff", "ok", "serves the portal files only · /arcwell/api goes to arcwell-portal-api");
      map.setNode("o-svc", !on ? "off" : up === 5 ? "ok" : up ? "warn" : "off", on ? `${up} of ${Object.keys(SVC).length} running` : "not running");
      // data and events
      const pg = ctx.cs(e, "postgres"), k = ctx.cs(e, "kafka");
      map.setNode("store", pg, on ? `4 Arcwell databases · ${word[pg]}` : word[pg]);
      map.setNode("bus", k, on ? `Topics arcwell.* · ${word[k]}` : word[k]);
      map.setNode("o-data", pg === "ok" && k === "ok" ? "ok" : "warn", pg === "ok" && k === "ok" ? "running" : "not all running");
      map.setNode("dlpx", "idle", "Not in this demo: masked, virtual copies of production databases");
      map.setNode("dx", "idle", "Not in this demo");
      // dependencies
      const sim = ctx.cs(e, "arcwell-partner-sim");
      // With BlazeMeter SV, the virtual service on the upstream dependencies seam answers in place of the upstream dependency.
      // Without it, the diagram shows the services calling the upstream dependency, as in a real environment: the local
      // simulator that answers on this machine only mocks it, so it is not drawn.
      for (const id of ["payer", "npi", "ch", "bank"]) {
        map.setShown("v-" + id, on && virt); map.setShown("vs-" + id, on && virt);
        map.E["svc-" + id].to = virt ? "v-" + id : id;
        if (!on) { off(id, "The environment is not running"); off("v-" + id, "The environment is not running"); continue; }
        if (virt) map.setNode("v-" + id, ctx.vsState(VSK[id]), `BlazeMeter SV · ${ctx.vs(VSK[id])}`, { virtual: true });
        else map.setNode("v-" + id, sim, "");
        map.N["v-" + id].g.classList.toggle("sim", !virt);
        map.setNode(id, virt ? "idle" : sim, virt ? "BlazeMeter SV answers in its place" : `Called by ${UP_CALLERS[id]}`, { sub: virt ? "Not called by tests" : (UP_SUB[id] || "") });
        if (virt) map.setUse(id, false, "This company has no test environment for Arcwell, so tests never call it. A BlazeMeter virtual service answers in its place.");
        else map.setUse(id, true);
        map.setUse("vs-" + id, false);
        map.E["svc-" + id].g.classList.toggle("virtual", virt);
      }
      map.setUse("partners", on && !virt);
      // clinical-review-service is an Arcwell service that is not built yet (a row in the services). With BlazeMeter SV
      // on the seam, arcwell-clinical-review answers in its place; otherwise the row shows the service as planned.
      if (!on) off("rev", "The environment is not running");
      const rv = aw.clinicalReview === "virtual";
      if (on) map.setNode("rev", rv ? ctx.vsState("clinical-review") : "idle", rv ? `BlazeMeter SV answers in its place · ${ctx.vs("clinical-review")}` : "Not built yet · claims-service calls it",
        { virtual: rv, title: rv ? "arcwell-clinical-review" : "clinical-review-service", tag: rv ? "BlazeMeter SV" : "Not built yet" });
      map.E["svc-rev"].g.classList.toggle("virtual", rv);
      map.setShown("seam-deps", on && virt);
      map.collapse(!(on && virt), "deps"); // no gap where the upstream dependencies seam is not drawn
      // The seam has the name "Upstream dependencies" when it is drawn; the real systems behind it then get their own name.
      map.G.partners.g.querySelector(".t-grp").textContent = on && virt ? "REAL SYSTEMS" : "UPSTREAM DEPENDENCIES";
      map.G["seam-deps"].g.classList.toggle("g-sv", virt); // pink only when BlazeMeter SV answers on the seam
      map.G["seam-deps"].g.classList.toggle("no-tab", !virt);
      map.setNode("o-ext", !on ? "off" : sim, on ? "Called by the services" : "not running", { sub: "Upstream dependencies" });
      map.setNode("o-dev", !on ? "off" : sim, on ? "Called by claims-service" : "not running", { sub: "Not built yet" });
      for (const id of ["perf", "perfecto"]) map.setNode(id, "idle", `Suite “${SUITE}” · 3 AI scenarios, Chrome`);
      map.setNode("bzm", "idle", on ? `${LOAD} in BlazeMeter · EDI batch on this machine` : "The environment is not running");
      map.setNode("td", on ? "ok" : "off", on ? `Ready · ${PACKS} pack templates in ${e.name}` : "The environment is not running");
      map.setNode("tdsrc", on ? "ok" : "off", on ? "Publishes packs through /arcwell/qe" : "The environment is not running");
      const vsRun = (M.virtualServices || []).filter((v) => ctx.vs(v.key) === "RUNNING").length;
      map.setNode("sv", vsRun ? "sv" : "idle", `${vsRun} of ${(M.virtualServices || []).length} virtual services running`, { virtual: !!vsRun });
    }

    /* ---------- where each Perforce product fits ---------- */
    const SHOWS = {
      perf: { label: "Perfecto", text: "Perfecto · Many members are 65 or older and use the portal on a tablet or a phone; clinic staff use the provider portal in any browser. Plain-language AI tests check eligibility, claims and the fitness enrollment on real devices and browsers, and keep passing when the UI changes. With arcwell-portal-api, the UI tests start before the back end is ready.",
        arch: ["perfecto", "mp", "pp", "clients", "pvs"], layers: ["perf", "l-mp", "l-pp", "lane-front"] },
      bzm: { label: "Performance", text: "BlazeMeter performance · Claims arrive in bursts: clearinghouses send large 837P batches on Monday mornings and after holidays, January resets every benefit, and eligibility checks peak when clinics open. In production, clearinghouses send these files. In staging, no clearinghouse sends anything: the load tests send synthetic 837P batches and portal journeys through the gateway; API Monitoring checks eligibility around the clock.",
        arch: ["loadg", "load", "gw", "clm"], layers: ["bzm", "o-gw", "lane-entry"] },
      td: { label: "Test Data", text: "BlazeMeter Test Data · Production data is PHI: HIPAA does not allow it in test. A claim test needs linked records: an eligible member, a plan with visits left, an in-network provider and a valid 837P file. Before each test run, BlazeMeter Test Data publishes a fresh, synthetic pack through the gateway (/arcwell/qe) to member-service, which makes the linked records. Each test uses the IDs of its own pack.",
        arch: ["loadg", "tdsrc", "load", "gw", "mem", "store"], layers: ["td", "o-svc", "lane-svc"] },
      dlpx: { label: "Delphix", cls: "dlpx", text: "Perforce Delphix (not in this demo) · Some tests need production volume and production edge cases. Delphix delivers masked, virtual copies of the production databases in minutes. The Postgres of a test environment is such a copy: the services use it directly, and Delphix is not in the request path. No PHI, little storage, and a reset to a bookmark after each test run. Synthetic data and masked copies work together.",
        arch: ["dlpx", "store", "dbg"], layers: ["dx", "o-data", "lane-data"] },
      sv: { label: "Service Virtualization", text: "BlazeMeter Service Virtualization · More than 70 health plans each run an eligibility system, the clearinghouse test mode takes hours per file, the bank has no test environment, and clinical-review-service is not built yet. A virtual service answers by rule for any synthetic member, so no upstream dependency must load the same test data at the same time.",
        arch: ["v-payer", "v-npi", "v-ch", "v-bank", "rev", "seam-deps", "seam-api", "pvs"], layers: ["sv", "o-ext", "o-dev", "lane-deps"] },
    };

    /* ---------- animations ---------- */
    const back = (ids, x = {}) => ids.slice().reverse().map((e) => ({ e, rev: true, ...x }));
    const ANIM = {
      env: async (tk) => {
        const ids = OV() ? ["o-data", "o-svc", "o-gw", "l-pp", "l-mp"] : ["store", "bus", "pay", "clm", "prv", "mem", "pbff", "gw", "mp"];
        for (const id of ids) { if (!map.running(tk)) return; map.pulse(id); await sleep(OV() ? 420 : 220); }
        await sleep(700);
      },
      pack: async (tk) => {
        if (OV()) await map.chain(tk, [{ e: "td-l", c: "td" }, { e: "osvc-odata", c: "td" }, { e: "osvc-odata", rev: true, c: "ok" }]);
        else await map.chain(tk, [{ e: "gw-mem", c: "td" }, [{ e: "svc-store", c: "td" }, { e: "svc-bus", c: "bus" }], [{ e: "svc-store", rev: true, c: "ok" }]]);
        await sleep(500);
      },
      /** A BlazeMeter test with Test Data, in its real order. say: show each step under the diagram (the Show button). */
      tdo: async (tk, say) => {
        const step = (t) => { if (say) ctx.info(t); };
        step("Test Data 1/4 · Before the run, BlazeMeter Test Data calls /arcwell/qe through the gateway once for each virtual user. member-service makes that user's pack: a member, a plan with visits left and an 837P claim file.");
        if (OV()) await map.chain(tk, [{ e: "td-l", c: "td" }, { e: "osvc-odata", c: "td" }]);
        else await map.chain(tk, [{ e: "td-gw", c: "td" }, { e: "gw-mem", c: "td" }, { e: "svc-store", c: "td" }]);
        if (!map.running(tk)) return;
        step("Test Data 2/4 · The pack comes back: the member ID, the date of birth and the claim file. BlazeMeter writes one row for each virtual user and gives the rows to the load engines.");
        if (!OV()) await map.chain(tk, [{ e: "gw-mem", rev: true, c: "td" }, { e: "td-gw", rev: true, c: "td" }, { e: "td-load", c: "td" }]);
        else await sleep(1400);
        if (!map.running(tk)) return;
        step("Test Data 3/4 · Each virtual user sends the claims of its own member through the EDI route. No two users share a member, so no claim hits a visit limit by accident.");
        for (let i = 0; i < 3 && map.running(tk); i++) {
          if (OV()) await map.chain(tk, [{ e: "bzm-l", c: "bzm" }, { e: "ogw-osvc", c: "bzm" }]);
          else await map.chain(tk, [{ e: "load-gw", c: "bzm" }, { e: "gw-clm", c: "bzm" }, { e: "gw-clm", rev: true, c: "ok" }, { e: "load-gw", rev: true, c: "ok" }], { speed: 1.4 });
        }
        if (!map.running(tk)) return;
        step("Test Data 4/4 · After the run, BlazeMeter Test Data deletes each pack through /arcwell/qe.");
        if (OV()) await map.chain(tk, [{ e: "td-l", c: "td" }]);
        else await map.chain(tk, [{ e: "td-gw", c: "td" }, { e: "gw-mem", c: "td" }, { e: "td-gw", rev: true, c: "ok" }]);
        await sleep(800);
      },
      edi: async (tk) => {
        if (OV()) { await map.chain(tk, [{ e: "bzm-l", c: "bzm" }, "ogw-osvc", [{ e: "osvc-oext", c: "sv" }, { e: "osvc-odev", c: "sv" }], { e: "osvc-odata", c: "bus" }]); return; }
        await map.chain(tk, [{ e: "load-gw", c: "bzm" }, "gw-clm", [{ e: "svc-rev", c: "sv" }, { e: "svc-payer", c: "sv" }], [{ e: "svc-rev", rev: true, c: "ok" }, { e: "svc-bus", c: "bus" }], { e: "svc-ch", c: "sv" }]);
      },
      api: async (tk) => {
        if (OV()) { await map.chain(tk, ["lpp-ogw", "ogw-osvc", { e: "ogw-osvc", rev: true, c: "ok" }], { speed: 1.5 }); return; }
        const t = ["pbff", "mem", "clm"][Math.floor(Math.random() * 3)];
        await map.chain(tk, [{ e: t === "pbff" ? "pp-gw" : "load-gw" }, "gw-" + t, { e: "gw-" + t, rev: true, c: "ok" }], { speed: 1.5 });
      },
    };
    const SHOW = {
      perf: async (tk) => {
        for (let i = 0; i < 2 && map.running(tk); i++) {
          if (OV()) await map.chain(tk, [{ e: "perf-l", c: "perf" }, [{ e: "lmp-ogw", c: "perf" }, { e: "lpp-ogw", c: "perf" }], "ogw-osvc", ...back(["ogw-osvc"], { c: "ok" })]);
          else await Promise.all([map.chain(tk, [{ e: "perf-mp", c: "perf" }, { e: "mp-gw", c: "perf" }, "gw-pbff", { e: "gw-pbff", rev: true, c: "ok" }, { e: "mp-gw", rev: true, c: "ok" }]),
            map.chain(tk, [{ e: "perf-pp", c: "perf" }, { e: "pp-gw", c: "perf" }, { e: "gw-pvs", c: "sv" }, { e: "gw-pvs", rev: true, c: "ok" }, { e: "pp-gw", rev: true, c: "ok" }])]);
        }
      },
      bzm: async (tk) => {
        for (let i = 0; i < 14 && map.running(tk); i++) {
          const r = OV() ? [{ e: "bzm-l", c: "bzm", r: 4 }, { e: "ogw-osvc", c: "bzm", r: 4 }] : [{ e: "load-gw", c: "bzm", r: 4 }, { e: i % 3 ? "gw-clm" : "gw-mem", c: "bzm", r: 4 }];
          map.chain(tk, r, { speed: 1.4 });
          await sleep(map.reduced ? 500 : 300);
        }
        await sleep(2600);
      },
      td: async (tk) => { await ANIM.tdo(tk, true); },
      dlpx: async (tk) => {
        for (let i = 0; i < 3 && map.running(tk); i++) {
          if (OV()) await map.chain(tk, [{ e: "dx-l", c: "td" }]);
          else await map.chain(tk, [{ e: "dlpx-store", c: "td" }]);
          await sleep(400);
        }
      },
      sv: async (tk) => {
        if (OV()) { await map.chain(tk, ["lpp-ogw", "ogw-osvc", [{ e: "osvc-oext" }, { e: "osvc-odev" }], [{ e: "osvc-oext", rev: true, c: "sv" }, { e: "osvc-odev", rev: true, c: "sv" }], ...back(["lpp-ogw", "ogw-osvc"], { c: "ok" })]); return; }
        const deps = ["svc-payer", "svc-npi", "svc-ch", "svc-bank", "svc-rev"];
        await map.chain(tk, ["load-gw", "gw-clm", deps.map((e) => ({ e })), deps.map((e) => ({ e, rev: true, c: "sv" })), ...back(["load-gw", "gw-clm"], { c: "ok" })]);
        await map.chain(tk, [{ e: "gw-pvs", c: "sv" }]);
      },
    };

    /* ---------- node selection ---------- */
    const INFO = {
      mp: "Member portal · Digital team. Members see their benefits and visits left, find in-network care, read their explanation of benefits and use the fitness program.",
      pp: "Provider portal · Digital team. Clinic staff check eligibility, submit claims, follow clinical review and read their payments (835).",
      load: "BlazeMeter load engines · virtual users that send claim files (837P) and portal journeys through the gateway (BlazeMeter test arcwell-claims-surge). In production, clearinghouses send the claim files. In staging, the load engines send synthetic ones, made by Test Data. With Test Data, each virtual user uses the member of its own data pack.",
      pvs: "arcwell-portal-api · on the API seam between the gateway and portal-bff. The BlazeMeter virtual service of the portal API: recorded answers for the demo accounts. Contract: contracts/portal-api.openapi.json.",
      gw: "API gateway (nginx) · Arcwell Platform team. The only way in: /arcwell for the portal, /arcwell/api for the portal API, /arcwell/edi for claim files, /arcwell/qe for test data (with the test data key).",
      pbff: "portal-bff · Digital team. Serves the portal and joins the service calls for it.",
      tdsrc: "BlazeMeter Test Data (planned) · the BlazeMeter test arcwell-claims-surge makes one pack per iteration through the same /arcwell/qe route today. With BlazeMeter Test Data, the orchestration calls /arcwell/qe once for each virtual user before the run; member-service makes a pack with no PHI: a member, a plan with visits left and an 837P file. Each virtual user sends the claims of its own member, and the packs are deleted after the run. Select Show → Test Data to see the steps.",
      mem: "member-service · Eligibility team. Members, plans, visits used, real-time eligibility with the health plan (270/271), enrollment files (834), test data packs.",
      prv: "provider-service · Network team. The practitioner network, credentialing with the NPI registry, fitness centers.",
      clm: "claims-service · Claims team. 837P intake, adjudication (network, eligibility, visit limit, clinical review, fee schedule), 999 and 277CA acknowledgments.",
      pay: "payments-service · Payments team. Reads the claim events, pays providers by ACH every cycle and sends the 835 remittance advice.",
      store: "Postgres · the database of the Arcwell environment, with 4 databases: arcwell_member, arcwell_network, arcwell_claims, arcwell_payments. With Perforce Delphix (not in this demo), this database is a masked, virtual copy of production. The services use it directly.",
      bus: "Kafka (Redpanda) · the event bus of the Arcwell environment. claims-service publishes arcwell.claims.adjudicated; payments-service reads it.",
      dlpx: "Perforce Delphix (not in this demo) · makes the database of a test environment: a masked, virtual copy of the production databases, for tests that need production-like volume. Delphix is not in the request path: the services use the copy as their Postgres.",
      payer: "Health plan eligibility systems · more than 70 client health plans, each with its own system. Their test environments are rare and their test data does not match Arcwell's.",
      npi: "NPI registry (CMS NPPES) · provider-service checks each new practitioner. The public registry has no test records.",
      ch: "Clearinghouse · gets the 277CA claim acknowledgments of claims-service and the 835 payment files of payments-service. In production it also sends the claim files (837P); in staging the BlazeMeter test sends them. Its test mode takes hours per file.",
      bank: "Bank (ACH) · originates the provider payments. It has no test environment for Arcwell.",
      rev: "clinical-review-service · Utilization Management team. An Arcwell service that is not built yet: claims-service will call it for the medical necessity review after visit 6. arcwell-clinical-review (BlazeMeter SV) can answer in its place.",
      "v-payer": "Upstream dependencies seam · arcwell-payer-eligibility (BlazeMeter SV) answers the real-time eligibility checks of member-service.",
      "v-npi": "Upstream dependencies seam · arcwell-npi-registry (BlazeMeter SV) answers the credentialing checks of provider-service.",
      "v-ch": "Upstream dependencies seam · arcwell-clearinghouse (BlazeMeter SV) takes the 277CA and the 835 files.",
      "v-bank": "Upstream dependencies seam · arcwell-bank-ach (BlazeMeter SV) takes the ACH credits of payments-service.",
      "l-mp": "Member portal · Digital team.", "l-pp": "Provider portal · Digital team.",
      "o-gw": "API gateway · Arcwell Platform team. /arcwell for the portal, /arcwell/edi for claim files, /arcwell/qe for test data.",
      "o-svc": "5 services, one team each: portal-bff, member-service, provider-service, claims-service, payments-service.",
      "o-data": "Postgres and Kafka · the data and the events of the Arcwell environment: 4 databases and the arcwell.* topics.",
      "o-ext": "Upstream dependencies · the health plans, the NPI registry, the clearinghouse and the bank belong to other companies.",
      "o-dev": "clinical-review-service · not built yet. Only its contract exists.",
      "s-asv": "Virtual service on the API seam · arcwell-portal-api answers the portal's /arcwell/api calls when the gateway routes to it. Select Detailed to see it.",
      "s-svc": "Arcwell services · 5 services, one team each: portal-bff, member-service, provider-service, claims-service, payments-service. Select Detailed to see each service.",
      "s-psv": "BlazeMeter virtual services · they answer in place of the health plans, the NPI registry, the clearinghouse, the bank and clinical-review-service when the routing selects them. Otherwise the services call the upstream dependencies directly.",
      "s-ext": "Upstream dependencies · the health plans, the NPI registry, the clearinghouse and the bank belong to other companies; clinical-review-service is not built yet. Arcwell does not control them.",
      perfecto: "Perfecto · outside the portals. Plain-language AI tests run the member portal and the provider portal in real browsers.",
      "s-perf": "Perfecto · outside the portals. Plain-language AI tests run the member portal and the provider portal in real browsers.",
      "s-cli": "Portals · the member portal and the provider portal (Digital team). Perfecto tests them from outside.",
      "s-bzm": "BlazeMeter · load tests send synthetic claim files (837P) and portal journeys through the gateway. In production, clearinghouses send the claim files. Test data packs give each virtual user its own member.",
      "s-gw": "API gateway (nginx) · the only way in, with the /arcwell routes.",
      "s-bus": "Kafka (Redpanda) · the event bus of the Arcwell environment, with the arcwell.* topics.",
      "s-db": "Postgres · the database of the Arcwell environment, with 4 databases. With Perforce Delphix (not in this demo), it is a masked, virtual copy of production.",
      "s-dlpx": "Perforce Delphix (not in this demo) · makes the database of a test environment: a masked, virtual copy of production. The services use the copy directly.",
    };
    for (const [k, s] of Object.entries(SHOWS)) INFO[k === "dlpx" ? "dx" : k] = s.text;

    function ticker() {
      const e = ctx.env();
      if (!e) return "No environment yet.";
      if (!awOf(e).on) return `The environment ${e.name} is not running. Start the environment in the admin console: Arcwell Health → Overview.`;
      const up = Object.values(SVC).filter((s) => ctx.cs(e, s) === "ok").length, v = kit.virtualInUse(e) || [];
      return `${up} of ${Object.keys(SVC).length} Arcwell services running in ${e.name} · ${v.length ? "virtual services: " + v.join(", ") : "no virtual services"}. Select a part to learn what it is.`;
    }

    /* ---------- admin: every panel comes from the manifest (DemoKit) ---------- */
    function buildAdmin() {
      kit.buildPages({ parts: `<section class="panel"><div><h2>Not available for Arcwell yet</h2>
        <p class="sub">claims-service is the first candidate to test alone. It needs virtual services for member-service and provider-service first.</p></div></section>` });
    }
    function updateAdmin() { kit.update(); }

    return { paint, SHOWS, SHOW, ANIM, INFO, ticker, status: kit.status, hint: kit.hint, virtualInUse: kit.virtualInUse, buildAdmin, updateAdmin,
      buildEnvPanel: kit.envPanel, updateEnvPanel: kit.updateEnvPanel };
  };
})();
