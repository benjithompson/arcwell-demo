/* Arcwell Health: the diagram of the second demo, drawn with the builders of map.js.
   Architecture view: a staging environment. The portals and the BlazeMeter test on the left (no real clearinghouse
   sends claim files to staging: the BlazeMeter test sends synthetic ones), the Arcwell platform in the middle (on the
   gateway, Postgres and Kafka that it shares with DriveLink), the upstream dependencies on the right.
   Layers view: one lane for each owner, with one Perforce product card in line with its lane. Delphix (data lane)
   is drawn as "not in this demo". */
(function () {
  "use strict";
  const SERVICES = [
    ["pbff", "portal-bff", "Digital"],
    ["mem", "member-service", "Eligibility"],
    ["prv", "provider-service", "Network"],
    ["clm", "claims-service", "Claims"],
    // Not built yet: claims-service calls it, and arcwell-clinical-review (BlazeMeter SV) can stand in for it.
    ["rev", "clinical-review-service", "Not built yet"],
    ["pay", "payments-service", "Payments"],
  ];
  const ROW0 = 104, ROWSTEP = 44, ROWH = 32;
  const rowY = (i) => ROW0 + i * ROWSTEP;
  const LANES = {
    front: { y: 16, h: 92, title: "FRONT ENDS", sub: "Digital team" },
    entry: { y: 116, h: 76, title: "THE WAY IN", sub: "Shared with DriveLink" },
    svc: { y: 200, h: 108, title: "SERVICES", sub: "One team for each service" },
    data: { y: 316, h: 68, title: "DATA AND EVENTS", sub: "Shared with DriveLink" },
    deps: { y: 392, h: 112, title: "DEPENDENCIES", sub: "Not under your control" },
  };
  // Upstream dependencies: id, y, tag, title
  const PARTNERS = [["payer", 70, "70+ CLIENTS", "Health plans"], ["npi", 130, "CMS", "NPI registry"], ["ch", 190, "EDI NETWORK", "Clearinghouse"], ["bank", 250, "TREASURY", "Bank (ACH)"]];
  const PH = 58;

  // High-level view: the detailed part (or group) -> the high-level card (or group) that holds it.
  const running = (ms) => ms.filter((m) => m.st === "ok" || m.st === "sv").length;
  const SUMMARY = {
    bypass: { "s-svc-psv": "s-svc-ext" },
    of: { perfecto: "s-perf", mp: "s-cli", pp: "s-cli", clients: "s-cli", load: "s-bzm", tdsrc: "s-bzm", loadg: "s-bzm",
      platform: "s-plat", gw: "s-gw", pvs: "s-asv", "seam-api": "s-asv", ...Object.fromEntries(SERVICES.map(([id]) => [id, "s-svc"])), services: "s-svc",
      bus: "s-bus", store: "s-db", dlpx: "s-dlpx", dbg: "s-dbg", "v-payer": "s-psv", "v-npi": "s-psv", "v-ch": "s-psv", "v-bank": "s-psv", "seam-deps": "s-psv",
      payer: "s-ext", npi: "s-ext", ch: "s-ext", bank: "s-ext", partners: "s-ext" },
    live: {
      "s-cli": (ms, act) => ({ live: `${running(ms)} of ${ms.length} running` }),
      "s-perf": (ms) => ({ live: ms[0]?.live || "" }),
      "s-bzm": (ms) => ({ live: ms.map((m) => m.live).filter(Boolean).join(" · ") }),
      "s-gw": (ms) => ({ live: ms[0]?.live || "" }),
      "s-asv": (ms, act) => ({ live: `${running(act)} of ${act.length} running` }),
      "s-svc": (ms, act) => ({ live: `${running(ms)} of ${ms.length} running` + (act.length < ms.length ? ` · ${act.length} get requests` : "") }),
      "s-bus": (ms) => ({ live: ms[0]?.live || "" }),
      "s-db": (ms) => ({ live: ms[0]?.live || "" }),
      // The upstream dependencies seam shows only when BlazeMeter SV answers. A local simulator only mocks the real dependency, so the
      // high-level view draws the services calling the upstream dependencies, as in a real environment.
      "s-psv": (ms, act) => {
        const pool = act.length ? act : ms;
        return pool.every((m) => m.sim) ? { hidden: true } : { live: `${running(pool)} of ${pool.length} running` };
      },
      // With no virtual service on the seam, the services call the upstream dependencies (the "deps" cut
      // moves the card next to the services). The state comes from what answers today.
      "s-ext": (ms, act, N) => {
        const sv = N["s-psv"].g.classList, direct = sv.contains("seam-off");
        const st = ["ok", "warn", "err", "off"].find((x) => sv.contains("st-" + x)) || "idle";
        return direct ? { used: true, st, live: "The services call them" } : { live: "BlazeMeter SV answers in their place" };
      },
    },
  };

  function draw({ group, lane, node, edge, chips, legend }) {
    /* ======================= architecture view ======================= */
    // Left to right: the portals (Perfecto tests them), the BlazeMeter test, the gateway, the API seam, the services,
    // the upstream dependencies seam, the real upstream dependencies. A virtual service sits on the seam that it cuts.
    // Perfecto is outside the clients: it runs AI tests against the portals from the column left of x = 0.
    group("clients", "a", 16, 44, 180, 156, "CLIENTS", { cls: "g-cli" });
    node("perfecto", "a", "card", -152, 64, 136, 134, { tag: "PERFECTO", title: "AI tests", sub: "Real browsers", cls: "prod perf", center: true });
    edge("perf-mp", "a", "perfecto", "mp", "M-16,99 H26", "tool perf");
    edge("perf-pp", "a", "perfecto", "pp", "M-16,163 H26", "tool perf");
    // One BlazeMeter test: Test Data makes the packs before the run and hands the rows to the load engines. In staging
    // no clearinghouse sends claims: the load engines send the synthetic 837P files of the packs, as a clearinghouse does.
    group("loadg", "a", 16, 210, 180, 186, "BLAZEMETER", { cls: "g-bzm" });
    group("platform", "a", 210, 44, 694, 460, "ARCWELL PLATFORM", { cls: "g-platform" });
    group("seam-api", "a", 388, 72, 164, 304, "API SEAM", { cls: "g-sv g-seam", tab: "BLAZEMETER SV", tab_cls: "sv" });
    group("services", "a", 566, 72, 324, 304, "SERVICES", { cls: "g-inner" });
    group("seam-deps", "a", 918, 44, 196, 274, "UPSTREAM DEPENDENCIES", { cls: "g-sv g-seam", tab: "BLAZEMETER SV", tab_cls: "sv" });
    group("partners", "a", 1128, 44, 186, 274, "UPSTREAM DEPENDENCIES", { cls: "g-ext" });

    node("mp", "a", "card", 28, 70, 156, 58, { tag: "DIGITAL TEAM", title: "Member portal", sub: "Web · members" });
    node("pp", "a", "card", 28, 134, 156, 58, { tag: "DIGITAL TEAM", title: "Provider portal", sub: "Web · clinic staff" });
    node("load", "a", "card", 28, 236, 156, 58, { tag: "PERFORMANCE", title: "Load engines", sub: "Claim files · portal journeys", cls: "prod bzm" });
    node("tdsrc", "a", "card", 28, 326, 156, 58, { tag: "TEST DATA", title: "Data packs", sub: "Members and claim files", cls: "prod td" });
    node("gw", "a", "card", 226, 72, 150, 304, { tag: "API PLATFORM TEAM", title: "API gateway", sub: "Shared with DriveLink", cls: "gw",
      lines: ["/arcwell → portal", "/arcwell/edi → EDI", "/arcwell/qe → data"], linesAt: 108 });
    node("pvs", "a", "chip", 396, 124, 148, 32, { tag: "BLAZEMETER SV · /arcwell/api", title: "arcwell-portal-api", cls: "vsn seamvs", compact: true });
    SERVICES.forEach(([id, name, team], i) => node(id, "a", "row", 580, rowY(i), 296, ROWH, { tag: team, title: name, cls: id === "rev" ? "svc notbuilt-row" : "svc" }));
    // The database: Postgres is the masked copy that Delphix makes from production (Delphix is not in this demo).
    // The services use Postgres directly; Delphix is not in the request path. The group stays left of the API cut (x 560),
    // and the bus right of it, so both layouts (with and without the API seam) keep the lines short.
    group("dbg", "a", 226, 394, 326, 104, "DATABASE", { cls: "g-db" });
    node("dlpx", "a", "card", 240, 422, 140, 64, { tag: "PERFORCE DELPHIX", title: "Masked copy", sub: "Of production", cls: "prod dlpx planned" });
    node("store", "a", "card", 396, 422, 142, 64, { tag: "SHARED", title: "Postgres", sub: "4 Arcwell databases", cls: "plat" });
    node("bus", "a", "card", 742, 422, 148, 64, { tag: "SHARED", title: "Kafka", sub: "Topics arcwell.*", cls: "busg" });
    const VSN = { payer: "arcwell-payer-eligibility", npi: "arcwell-npi-registry", ch: "arcwell-clearinghouse", bank: "arcwell-bank-ach", rev: "arcwell-clinical-review" };
    const ALL = PARTNERS;
    for (const [id, y, tag, title] of ALL) {
      node("v-" + id, "a", "chip", 926, y + PH / 2 - 22, 180, 44, { tag: "BLAZEMETER SV", title: VSN[id], cls: "vsn seamvs" });
      node(id, "a", "card", 1140, y, 162, PH, { tag, title, sub: "", cls: "up" });
    }

    edge("mp-gw", "a", "mp", "gw", "M184,99 H224");
    edge("pp-gw", "a", "pp", "gw", "M184,163 H224");
    edge("load-gw", "a", "load", "gw", "M184,265 H224", "bzm");
    const yc = (id) => rowY(SERVICES.findIndex((s) => s[0] === id)) + ROWH / 2;
    edge("gw-pbff", "a", "gw", "pbff", "M376,112 H578");
    for (const id of ["mem", "clm"]) edge("gw-" + id, "a", "gw", id, `M376,${yc(id)} H578`);
    // A service that calls another service: claims-service -> clinical-review-service (right side of the rows).
    edge("svc-rev", "a", "clm", "rev", `M876,${yc("clm")} H884 V${yc("rev")} H878`, "dep");
    edge("gw-pvs", "a", "gw", "pvs", "M376,140 H394", "vs");
    // Test data: before the run, a pack goes through the gateway (/arcwell/qe) to member-service, which makes the linked
    // member, plan and visit counts (and an 837P file for the EDI batch template). The rows then go to the load engines.
    edge("td-gw", "a", "tdsrc", "gw", "M184,355 H224", "td"); // before the run: make the packs; after: delete them
    edge("td-load", "a", "tdsrc", "load", "M106,326 V296", "td"); // the pack rows go to the virtual users
    edge("svc-bus", "a", "services", "bus", "M816,376 V420");
    edge("svc-store", "a", "services", "store", "M600,376 V386 H467 V420");
    edge("dlpx-store", "a", "dlpx", "store", "M380,454 H394", "planned"); // Delphix makes the masked copy
    for (const [id, y] of ALL) {
      const c = y + PH / 2;
      edge("svc-" + id, "a", "services", "v-" + id, `M890,${c} H924`, "seam");
      edge("vs-" + id, "a", "v-" + id, id, `M1106,${c} H1138`, "seam real");
    }

    /* ============ architecture view, high level (only the class "sum-only" shows) ============ */
    // One card for each component. Grid: one main row (y 150-290, center line y 220) from the clients to the partners;
    // the data row below the services. Every line meets a card at the middle of a side. The fill color says what
    // the card is (the key below); a tag names the Perforce product. Text is centered in each card.
    const C = (tone, more = "") => `sum-only tone ${tone} ${more}`.trim();
    group("s-plat", "a", 210, 112, 694, 310, "ARCWELL PLATFORM", { cls: "sum-only g-plat-sum" });
    node("s-perf", "a", "card", -152, 150, 136, 42, { tag: "PERFECTO", title: "AI tests", cls: C("tone-perf"), center: true });
    node("s-cli", "a", "card", 28, 150, 156, 42, { title: "Portals", cls: C("tone-cli"), center: true });
    edge("s-perf-cli", "a", "s-perf", "s-cli", "M-16,171 H26", "sum-only tool perf");
    node("s-bzm", "a", "card", 28, 248, 156, 42, { tag: "BLAZEMETER", title: "Load tests", cls: C("tone-bzm"), center: true });
    node("s-gw", "a", "card", 226, 150, 150, 140, { title: "API gateway", cls: C("tone-gw"), center: true });
    node("s-asv", "a", "card", 396, 150, 148, 44, { tag: "BLAZEMETER SV", title: "Virtual service", cls: C("tone-sv", "seamvs"), center: true });
    node("s-svc", "a", "card", 566, 150, 324, 140, { title: "Services", cls: C("tone-svc"), center: true, big: true });
    group("s-dbg", "a", 226, 306, 326, 104, "DATABASE", { cls: "sum-only g-db" });
    node("s-dlpx", "a", "card", 240, 334, 140, 62, { tag: "PERFORCE DELPHIX", title: "Masked copy", cls: C("tone-dlpx", "planned"), center: true });
    node("s-db", "a", "card", 396, 334, 142, 62, { title: "Postgres", cls: C("tone-data"), center: true });
    node("s-bus", "a", "card", 742, 334, 148, 62, { title: "Kafka", cls: C("tone-data"), center: true });
    node("s-psv", "a", "card", 926, 150, 180, 140, { tag: "BLAZEMETER SV", title: "Virtual services", cls: C("tone-sv", "seamvs"), center: true });
    node("s-ext", "a", "card", 1140, 150, 180, 140, { title: "Upstream dependencies", cls: C("tone-ext"), center: true });
    edge("s-cli-gw", "a", "s-cli", "s-gw", "M184,171 H224", "sum-only");
    edge("s-bzm-gw", "a", "s-bzm", "s-gw", "M184,269 H224", "sum-only");
    edge("s-gw-asv", "a", "s-gw", "s-asv", "M376,172 H394", "sum-only vs");
    edge("s-gw-svc", "a", "s-gw", "s-svc", "M376,220 H564", "sum-only");
    edge("s-svc-bus", "a", "s-svc", "s-bus", "M816,290 V332", "sum-only");
    edge("s-svc-db", "a", "s-svc", "s-db", "M600,290 V298 H467 V332", "sum-only");
    edge("s-dlpx-db", "a", "s-dlpx", "s-db", "M380,365 H394", "sum-only planned");
    edge("s-svc-psv", "a", "s-svc", "s-psv", "M890,220 H924", "sum-only seam");
    edge("s-psv-ext", "a", "s-psv", "s-ext", "M1106,220 H1138", "sum-only seam real");
    edge("s-svc-ext", "a", "s-svc", "s-ext", "M890,220 H924", "sum-only seam"); // when no virtual service stands in
    legend("s-key", "a", -152, 446, [["Perfecto", "tone-perf"], ["BlazeMeter", "tone-bzm"], ["BlazeMeter SV", "tone-sv"], ["Delphix (not in this demo)", "tone-dlpx"],
      ["Clients", "tone-cli"],
      ["Gateway", "tone-gw"], ["Services", "tone-svc"], ["Data", "tone-data"], ["Upstream dependencies", "tone-ext"]], "sum-only");

    /* ======================= layers view ======================= */
    for (const [k, l] of Object.entries(LANES)) lane(k, l);
    node("l-mp", "l", "card", 212, 32, 260, 60, { tag: "DIGITAL TEAM", title: "Member portal", sub: "Members, many 65+" });
    node("l-pp", "l", "card", 484, 32, 260, 60, { tag: "DIGITAL TEAM", title: "Provider portal", sub: "Clinic front desks" });
    node("o-gw", "l", "card", 212, 130, 532, 48, { tag: "SHARED WITH DRIVELINK", title: "API gateway", cls: "gw", liveRight: true });
    node("o-svc", "l", "card", 212, 214, 532, 80, { tag: "5 SERVICES", title: "Arcwell services", cls: "svc", liveRight: true });
    chips("o-svc", ["Digital", "Eligibility", "Network", "Claims", "Payments"], 226, 264);
    node("o-data", "l", "card", 212, 330, 256, 40, { title: "Postgres and Kafka (shared)", cls: "plat", oneLine: true });
    node("o-ext", "l", "card", 212, 406, 328, 84, { tag: "UPSTREAM DEPENDENCIES", title: "Health plans · Clearinghouse · Bank", sub: "", cls: "up", big: true });
    node("o-dev", "l", "card", 560, 406, 184, 84, { tag: "UTILIZATION MGMT TEAM", title: "clinical-review", sub: "", cls: "up" });
    node("perf", "l", "prod", 790, 16, 214, 92, { tag: "PERFECTO", title: "Portals break on devices", sub: "→ AI tests, real devices", cls: "prod perf" });
    node("bzm", "l", "prod", 790, 116, 214, 76, { tag: "BLAZEMETER PERFORMANCE", title: "Monday claim batches", sub: "→ EDI and portal load tests", cls: "prod bzm" });
    node("td", "l", "prod", 790, 200, 214, 108, { tag: "BLAZEMETER TEST DATA", title: "PHI cannot be test data", sub: "→ Synthetic, linked packs", cls: "prod td" });
    node("dx", "l", "prod", 790, 316, 214, 68, { tag: "PERFORCE DELPHIX", title: "Production-like volume", sub: "→ Masked copies · not in demo", cls: "prod dlpx planned" });
    node("sv", "l", "prod", 790, 392, 214, 112, { tag: "BLAZEMETER SV", title: "Dependencies out of sync", sub: "→ A virtual service answers", cls: "prod svp" });

    edge("lmp-ogw", "l", "l-mp", "o-gw", "M342,92 V128");
    edge("lpp-ogw", "l", "l-pp", "o-gw", "M614,92 V128");
    edge("ogw-osvc", "l", "o-gw", "o-svc", "M478,178 V212");
    edge("osvc-odata", "l", "o-svc", "o-data", "M340,294 V328");
    edge("osvc-oext", "l", "o-svc", "o-ext", "M500,294 V404", "seam");
    edge("osvc-odev", "l", "o-svc", "o-dev", "M652,294 V404", "seam");
    edge("perf-l", "l", "perf", "lane-front", "M790,62 H762", "tool perf");
    edge("bzm-l", "l", "bzm", "lane-entry", "M790,154 H762", "tool bzm");
    edge("td-l", "l", "td", "lane-svc", "M790,254 H762", "tool td");
    edge("dx-l", "l", "dx", "lane-data", "M790,350 H762", "tool dlpx planned");
    edge("sv-l", "l", "sv", "lane-deps", "M790,448 H762", "tool svp");
    return { SERVICES, archW: 1330, archX0: -168, cuts: { api: { at: 560, dx: 176 }, deps: { at: 1120, dx: 214 } }, summary: SUMMARY };
  }
  window.DEMO_MAPS = window.DEMO_MAPS || {};
  window.DEMO_MAPS.arcwell = draw;
})();
