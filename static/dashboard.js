(() => {
  const $ = (s, el = document) => el.querySelector(s);
  const $$ = (s, el = document) => [...el.querySelectorAll(s)];
  const TYPE = { release: "Release notes", deploy: "Deploy notes", portfolio: "Portfolio", other: "Other" };
  const IMPACT = { high: 0, medium: 1, low: 2 };

  let data = { features: [], posts: [], hidden_areas: [], tags: [], issues: {} };
  const selected = new Set();
  const expanded = new Set();
  const F = Object.assign(
    { status: "active", q: "", type: "", area: "", tag: "", impact: "", post: "", since: "" },
    JSON.parse(localStorage.getItem("rn-filters") || "{}")
  );

  const api = (url, body) =>
    fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) })
      .then(async r => { const j = await r.json().catch(() => ({})); if (!r.ok) throw new Error(j.error || r.statusText); return j; });

  async function load() {
    data = await (await fetch("/api/features")).json();
    fillSelect($("#fArea"), [...new Set(data.features.map(f => f.area))].sort(), "All areas");
    fillSelect($("#fTag"), data.tags, "All tags");
    fillSelect($("#fPost"), data.posts.map(p => [String(p.id), p.title]), "All posts");
    syncControls();
    render();
  }

  function fillSelect(sel, items, label) {
    const cur = sel.value;
    sel.innerHTML = "";
    sel.append(new Option(label, ""));
    items.forEach(i => Array.isArray(i) ? sel.append(new Option(i[1], i[0])) : sel.append(new Option(i, i)));
    sel.value = cur;
  }

  function syncControls() {
    $$("#statusSeg button").forEach(b => b.classList.toggle("on", b.dataset.v === F.status));
    $("#q").value = F.q; $("#fType").value = F.type; $("#fArea").value = F.area; $("#fTag").value = F.tag;
    $("#fImpact").value = F.impact; $("#fPost").value = F.post; $("#fSince").value = F.since;
  }

  function matches(f) {
    if (F.status === "queued") { if (f.newsletter !== "queued") return false; }
    else if (F.status === "active" && f.status === "hidden") return false;
    else if (!["active", "all"].includes(F.status) && f.status !== F.status) return false;
    if (F.type && f.post_type !== F.type) return false;
    if (F.area && f.area !== F.area) return false;
    if (F.tag && !f.tags.includes(F.tag)) return false;
    if (F.impact && f.impact !== F.impact) return false;
    if (F.post && String(f.post_id) !== F.post) return false;
    if (F.since && (f.release_date || "") < F.since) return false;
    if (F.q) {
      const hay = [f.name, f.area, f.audience, f.ai_summary, f.summary_raw, f.notes, f.feature_option,
                   f.affected_areas, f.post_title, f.tags.join(" ")].join(" ").toLowerCase();
      if (!F.q.toLowerCase().split(/\s+/).every(w => hay.includes(w))) return false;
    }
    return true;
  }

  function renderStats() {
    const c = { new: 0, interested: 0, hidden: 0, high: 0, queued: 0 };
    data.features.forEach(f => {
      c[f.status]++; if (f.impact === "high" && f.status !== "hidden") c.high++;
      if (f.newsletter === "queued") c.queued++;
    });
    $("#nlCount").textContent = c.queued || "";
    const tiles = [["new", c.new, "New, not reviewed"], ["interested", c.interested, "★ Interested"],
                   ["hidden", c.hidden, "Dismissed"], ["high", c.high, "High impact (not dismissed)"],
                   ["queued", c.queued, "📰 Newsletter queue"]];
    const box = $("#stats"); box.innerHTML = "";
    tiles.forEach(([k, n, label]) => {
      const b = document.createElement("button"); b.className = "stat";
      b.innerHTML = "<b></b><span></span>"; b.firstChild.textContent = n; b.lastChild.textContent = label;
      b.onclick = () => {
        if (k === "high") { F.impact = "high"; F.status = "active"; } else { F.status = k; }
        save(); syncControls(); render();
      };
      box.append(b);
    });
  }

  function render() {
    renderStats();
    renderRules();
    const shown = data.features.filter(matches);
    const byPost = new Map();
    shown.forEach(f => { if (!byPost.has(f.post_id)) byPost.set(f.post_id, []); byPost.get(f.post_id).push(f); });
    const list = $("#list"); list.innerHTML = "";
    $("#shownCount").textContent = `${shown.length} of ${data.features.length} features shown`;

    if (!shown.length) {
      list.innerHTML = `<div class="empty">${data.features.length ? "No features match these filters." :
        "No data yet. Run <code>python run_check.py</code> to load release notes."}</div>`;
    }
    data.posts.forEach(p => {
      const feats = byPost.get(p.id);
      if (!feats) return;
      feats.sort((a, b) => (a.status === "interested" ? 0 : 1) - (b.status === "interested" ? 0 : 1)
        || (IMPACT[a.impact] ?? 3) - (IMPACT[b.impact] ?? 3));
      const node = $("#tplPost").content.firstElementChild.cloneNode(true);
      $(".type", node).textContent = TYPE[p.post_type] || p.post_type;
      $(".date", node).textContent = p.release_date ? `Production ${p.release_date}` : "";
      const a = $("h2 a", node); a.textContent = p.title; a.href = p.url;
      $(".digest", node).textContent = p.digest || "";
      $(".post-hide", node).onclick = () =>
        bulk(feats.filter(f => f.status !== "interested" && f.newsletter !== "queued").map(f => f.id), "hidden");
      const wrap = $(".features", node);
      feats.forEach(f => wrap.append(featureNode(f)));
      list.append(node);
    });
    $("#selectAll").checked = shown.length > 0 && shown.every(f => selected.has(f.id));
    renderBulk();
  }

  function featureNode(f) {
    const n = $("#tplFeature").content.firstElementChild.cloneNode(true);
    n.classList.add(`st-${f.status}`);
    const imp = $(".impact", n); if (f.impact) { imp.classList.add(f.impact); imp.title = `${f.impact} impact`; }
    const name = $(".name", n); name.textContent = f.name;
    $(".area", n).textContent = f.area;
    const nt = $(".notice", n); nt.textContent = f.notice || "";
    if (/delay|remov|postpon|revert/i.test(f.notice || "")) nt.classList.add("warn");
    const nl = $(".nl", n);
    if (f.newsletter === "queued") { nl.textContent = "📰 Queued"; nl.href = "/newsletter"; n.classList.add("nl-queued"); }
    else if (f.newsletter === "sent") {
      const d = data.issues[f.newsletter_issue_id];
      nl.textContent = `📰 Sent${d ? " " + d : ""}`; nl.href = `/newsletter#issue-${f.newsletter_issue_id}`;
      nl.classList.add("sent");
    }
    const nb = $(".nlbtn", n);
    nb.classList.toggle("on", f.newsletter === "queued");
    nb.title = f.newsletter === "queued" ? "Remove from the newsletter queue" : "Add to the next newsletter";
    nb.onclick = () => queueNl([f.id], f.newsletter !== "queued");
    $(".aud", n).textContent = f.audience ? `👥 ${f.audience}` : "";
    $(".opt", n).textContent = f.feature_option ? `Feature option: ${f.feature_option}` : "";
    $(".sect", n).textContent = f.section || "";
    $(".summary", n).textContent = f.ai_summary || f.summary_raw || "";
    f.tags.forEach(t => { const s = document.createElement("span"); s.textContent = t; $(".tags", n).append(s); });

    const sel = $(".sel", n); sel.checked = selected.has(f.id);
    sel.onchange = () => { sel.checked ? selected.add(f.id) : selected.delete(f.id); renderBulk(); };

    const details = $(".details", n);
    const toggle = open => {
      details.hidden = !open; name.setAttribute("aria-expanded", open);
      open ? expanded.add(f.id) : expanded.delete(f.id);
      if (open && !details.dataset.filled) fillDetails(f, details);
    };
    name.onclick = () => toggle(details.hidden);
    if (expanded.has(f.id)) toggle(true);

    $(".star", n).onclick = () => setStatus(f, f.status === "interested" ? "new" : "interested");
    const hb = $(".hide", n);
    if (f.newsletter === "queued") {
      hb.disabled = true;
      hb.title = "Queued for the newsletter. Remove it from the newsletter (📰) to dismiss it.";
    }
    hb.onclick = () => setStatus(f, f.status === "hidden" ? "new" : "hidden");
    $(".undo", n).onclick = () => setStatus(f, "new");
    return n;
  }

  function fillDetails(f, el) {
    el.dataset.filled = 1;
    const t = $(".meta", el);
    Object.entries(f.metadata || {}).forEach(([k, v]) => {
      const tr = t.insertRow(); tr.insertCell().textContent = k; tr.insertCell().textContent = v;
    });
    if (!t.rows.length) t.remove();
    $(".raw", el).innerHTML = f.details_html || "";   // sanitized server-side (parser.clean_html)
    const notes = $(".notes", el); notes.value = f.notes || "";
    let timer;
    notes.oninput = () => {
      clearTimeout(timer);
      timer = setTimeout(() => { f.notes = notes.value; api(`/api/features/${f.id}/notes`, { notes: notes.value }); }, 600);
    };
    $(".src", el).href = f.post_url;
    const ruled = data.hidden_areas.includes(f.area);
    const ha = $(".hide-area", el);
    ha.textContent = ruled ? `Stop auto-dismissing “${f.area}”` : `Always dismiss area “${f.area}”`;
    ha.onclick = async () => { await api("/api/rules/hide-area", { area: f.area, remove: ruled }); await load(); };
  }

  function toast(msg) {
    const t = $("#toast"); t.textContent = msg; t.hidden = false;
    clearTimeout(toast.timer); toast.timer = setTimeout(() => { t.hidden = true; }, 5000);
  }

  async function setStatus(f, status) {
    try { await api(`/api/features/${f.id}/status`, { status }); }
    catch (e) { toast(e.message); return; }
    f.status = status; render();
  }

  async function bulk(ids, status) {
    if (!ids.length) return;
    const r = await api("/api/features/bulk", { ids, status });
    const skipped = new Set(r.skipped || []);
    data.features.forEach(f => { if (ids.includes(f.id) && !skipped.has(f.id)) f.status = status; });
    selected.clear(); render();
    if (skipped.size) toast(`${skipped.size} feature${skipped.size === 1 ? " is" : "s are"} queued for the newsletter and ${skipped.size === 1 ? "wasn't" : "weren't"} dismissed. Remove ${skipped.size === 1 ? "it" : "them"} from the newsletter first.`);
  }

  async function queueNl(ids, queued) {
    if (!ids.length) return;
    await api("/api/features/newsletter", { ids, queued });
    data.features.forEach(f => {
      if (!ids.includes(f.id)) return;
      if (queued) { f.newsletter = "queued"; f.newsletter_issue_id = null; if (f.status === "hidden") f.status = "new"; }
      else if (f.newsletter === "queued") f.newsletter = "";
    });
    render();
  }

  function renderBulk() {
    $("#bulk").hidden = selected.size === 0;
    $("#bulkCount").textContent = `${selected.size} selected`;
  }

  function renderRules() {
    const ul = $("#rulesList"); ul.innerHTML = "";
    $("#rulesCount").textContent = data.hidden_areas.length ? `(${data.hidden_areas.length})` : "";
    if (!data.hidden_areas.length) ul.innerHTML = '<li class="muted" style="border:0">None yet</li>';
    data.hidden_areas.forEach(a => {
      const li = document.createElement("li"); li.textContent = a;
      const b = document.createElement("button"); b.textContent = "×"; b.title = `Stop auto-dismissing ${a}`;
      b.onclick = async () => { await api("/api/rules/hide-area", { area: a, remove: true }); await load(); };
      li.append(b); ul.append(li);
    });
  }

  function save() { localStorage.setItem("rn-filters", JSON.stringify(F)); }

  // ---- wire controls
  $$("#statusSeg button").forEach(b => b.onclick = () => { F.status = b.dataset.v; save(); syncControls(); render(); });
  const bind = (id, key, ev = "change") => $(id).addEventListener(ev, e => { F[key] = e.target.value; save(); render(); });
  bind("#q", "q", "input"); bind("#fType", "type"); bind("#fArea", "area"); bind("#fTag", "tag");
  bind("#fImpact", "impact"); bind("#fPost", "post"); bind("#fSince", "since");
  $("#reset").onclick = () => {
    Object.assign(F, { status: "active", q: "", type: "", area: "", tag: "", impact: "", post: "", since: "" });
    save(); syncControls(); render();
  };
  $("#selectAll").onchange = e => {
    data.features.filter(matches).forEach(f => e.target.checked ? selected.add(f.id) : selected.delete(f.id));
    render();
  };
  $$("[data-bulk]").forEach(b => b.onclick = () => bulk([...selected], b.dataset.bulk));
  $$("[data-nl]").forEach(b => b.onclick = () => { const ids = [...selected]; selected.clear(); queueNl(ids, b.dataset.nl === "1"); });
  $("#selectNone").onclick = () => { selected.clear(); render(); };

  load();
})();
