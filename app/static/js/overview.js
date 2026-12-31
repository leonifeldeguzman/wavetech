(function () {
  const root = document.getElementById("overview");
  if (!root) return;
  const $ = (id) => document.getElementById("ov-" + id);
  const el = (tag, text, cls) => {
    const node = document.createElement(tag);
    if (text !== undefined && text !== null) node.textContent = text;
    if (cls) node.className = cls;
    return node;
  };
  const charts = {};
  const latest = {};

  async function load(part, render, query = "") {
    const state = root.querySelector(`[data-part="${part}"] .ov-state`);
    const say = (text, error) => {
      if (state) { state.textContent = text; state.classList.toggle("is-error", !!error); }
    };
    const ticket = (latest[part] = (latest[part] || 0) + 1);
    say("Loading…");
    try {
      const response = await fetch(root.dataset.base + part + query, { headers: { Accept: "application/json" } });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error);
      if (ticket !== latest[part]) return;
      say("");
      render(data, say);
    } catch (error) {
      if (ticket !== latest[part]) return;
      say(rangeError(error) || "This section could not be loaded. Select Refresh Data to try again.", true);
      if (part === "summary") root.querySelectorAll(".ov-cards p").forEach((p) => (p.textContent = "Could not load"));
    }
  }
  const rangeError = (e) => (e.message && e.message.startsWith("Choose") ? e.message : "");

  function draw(id, type, labels, datasets) {
    if (charts[id]) charts[id].destroy();
    charts[id] = new Chart($(id), {
      type, data: { labels, datasets },
      options: { maintainAspectRatio: false, interaction: { mode: "index", intersect: false },
        scales: { y: { beginAtZero: id === "activity-chart", ticks: { precision: id === "activity-chart" ? 0 : 2 } },
                  x: { ticks: { maxTicksLimit: 10 } } } },
    });
  }
  const line = (label, data, color) => ({ label, data, borderColor: color, backgroundColor: color, tension: 0.2, pointRadius: 2, spanGaps: true });

  /* Summary cards */
  function summary(d) {
    const set = (key, value, note) => { $(key).textContent = value; $(key + "-note").textContent = note; };
    set("passengers", d.passengers.toLocaleString(), `${d.confirmed} confirmed, ${d.pending} awaiting approval`);
    set("trips", d.trips.toLocaleString(), `${d.departed} departed, ${d.cancelled} cancelled, including scheduled slots`);
    set("label", d.label, d.last_reading ? "Last reading " + d.last_reading : "No readings recorded yet");
    $("label").className = d.status;
    set("notices", d.notices, "Currently visible to passengers");
  }

  /* Analytics */
  function analytics(d, say) {
    const total = [...d.passengers, ...d.registrations, ...d.trips].reduce((a, b) => a + b, 0);
    if (!total) say("No passenger or trip activity in this period.");
    draw("activity-chart", "line", d.labels, [line("Confirmed passengers", d.passengers, "#0f1b3c"),
      line("Online registrations", d.registrations, "#2563eb"), line("Trips", d.trips, "#0d9488")]);
  }
  function loadAnalytics() {
    const mode = $("range").value;
    $("custom").hidden = mode !== "custom";
    if (mode === "custom" && !($("from").value && $("to").value)) return;
    load("analytics", analytics, "?" + new URLSearchParams({ range: mode, from: $("from").value, to: $("to").value }));
  }

  /* Lake */
  let history;
  function lakeChart() {
    if (!history) return;
    const metric = $("metric").value;
    draw("lake-chart", "line", history.labels,
      [line("Daily average " + $("metric").selectedOptions[0].text.toLowerCase(), history[metric], "#0f1b3c")]);
  }
  function list(id, items, title, note, empty) {
    $(id).replaceChildren(...(items.length ? items.map((item) => {
      const li = el("li", title(item)); li.append(el("small", note(item))); return li;
    }) : [el("li", empty)]));
  }
  function lake(d, say) {
    if (!d.current.length) say("No lake readings recorded yet.");
    $("current").replaceChildren(...d.current.map((c) => {
      const box = el("div"), dd = el("dd", c.value);
      dd.append(el("small", c.note)); box.append(el("dt", c.label), dd); return box;
    }));
    history = d.history;
    lakeChart();
    list("updates", d.updates, (u) => u.title, (u) => u.note, "No monitoring records yet.");
  }
  const loadLake = () => load("lake", lake, "?days=" + $("days").value);

  /* Records table */
  const PER_PAGE = 8;
  const COLUMNS = { passengers: ["Name", "Type", "Status", "Recorded"], trips: ["Departure", "Boat", "Route", "Status"] };
  let data = null, page = 0, sort = null, asc = false;

  function table() {
    if (!data) return;
    const kind = $("kind").value, rows = data[kind], columns = COLUMNS[kind];
    const term = $("search").value.trim().toLowerCase(), status = $("status").value;
    const found = (rows || []).filter((r) => (!status || r.Status === status) &&
      (!term || columns.some((c) => String(r[c]).toLowerCase().includes(term))));
    if (sort) {
      const key = sort === "Recorded" || sort === "Departure" ? "sort" : sort;
      found.sort((a, b) => String(a[key]).localeCompare(String(b[key])) * (asc ? 1 : -1));
    }
    const pages = Math.max(1, Math.ceil(found.length / PER_PAGE));
    page = Math.min(page, pages - 1);
    const head = el("tr");
    columns.forEach((c) => {
      const th = el("th"), button = el("button", c + (sort === c ? (asc ? " ▲" : " ▼") : ""));
      button.onclick = () => { asc = sort === c ? !asc : true; sort = c; table(); };
      th.append(button); head.append(th);
    });
    head.append(el("th", ""));
    $("thead").replaceChildren(head);
    $("tbody").replaceChildren(...found.slice(page * PER_PAGE, (page + 1) * PER_PAGE).map((r) => {
      const tr = el("tr");
      columns.forEach((c) => tr.append(el("td", r[c])));
      const button = el("button", "View details", "btn ov-btn btn-sm"), td = el("td");
      button.onclick = () => details(r);
      td.append(button); tr.append(td); return tr;
    }));
    if (!found.length) {
      const tr = el("tr"), td = el("td", rows === null ? "Your account does not have access to these records."
        : term || status ? "No records match your search or filter." : "No records yet.", "text-center text-muted py-4");
      td.colSpan = columns.length + 1; tr.append(td); $("tbody").replaceChildren(tr);
    }
    $("page-info").textContent = `${found.length} of the latest records, page ${page + 1} of ${pages}`;
    $("prev").disabled = page === 0;
    $("next").disabled = page >= pages - 1;
  }
  function statuses() {
    const rows = (data && data[$("kind").value]) || [];
    $("status").replaceChildren(new Option("All statuses", ""),
      ...[...new Set(rows.map((r) => r.Status))].map((s) => new Option(s, s)));
    page = 0; sort = null; table();
  }
  function details(r) {
    $("modal-title").textContent = r.Name || "Trip on " + r.Departure;
    const fields = [...COLUMNS[$("kind").value].map((c) => [c, r[c]]), ...Object.entries(r.details)];
    $("modal-body").replaceChildren(...fields.flatMap(([k, v]) => [el("dt", k), el("dd", v === null || v === "" ? "Not provided" : v)]));
    $("modal-link").hidden = !r.url;
    if (r.url) $("modal-link").href = r.url;
    bootstrap.Modal.getOrCreateInstance($("modal")).show();
  }

  function feed(d) {
    list("notice-list", d.notices, (n) => n.title, (n) => `${n.date}, ${n.type}, ${n.status}`, "No notices published yet.");
    list("activity", d.activity, (a) => a.title, (a) => `${a.who}, ${a.at}`, "No activity to show for your account.");
  }

  $("range").onchange = loadAnalytics;
  $("apply").onclick = loadAnalytics;
  $("days").onchange = loadLake;
  $("metric").onchange = lakeChart;
  $("kind").onchange = statuses;
  $("status").onchange = () => { page = 0; table(); };
  $("search").oninput = () => { page = 0; table(); };
  $("search").onkeydown = (e) => { if (e.key === "Enter") $("tbody").scrollIntoView({ block: "center" }); };
  $("prev").onclick = () => { page--; table(); };
  $("next").onclick = () => { page++; table(); };
  $("refresh").onclick = () => window.location.reload();

  load("summary", summary);
  loadAnalytics();
  loadLake();
  load("records", (d) => { data = d; statuses(); });
  load("feed", feed);
})();