(() => {
  const $ = s => document.querySelector(s);
  let state = { queue: [], draft: null, issues: [], model: "" };
  let saveTimer = null;
  let viewing = null;

  const post = (url, body) =>
    fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) })
      .then(async r => { const j = await r.json().catch(() => ({})); if (!r.ok) throw new Error(j.error || r.statusText); return j; });

  async function load() {
    state = await (await fetch("/api/newsletter")).json();
    render();
    const m = location.hash.match(/^#issue-(\d+)/);
    if (m) openIssue(+m[1]);
  }

  // ---------------------------------------------------------------- queue
  function render() {
    const q = $("#queue"); q.innerHTML = "";
    $("#qCount").textContent = state.queue.length ? `(${state.queue.length})` : "";
    $("#qEmpty").hidden = state.queue.length > 0;
    const inDraft = new Set(state.draft ? state.draft.feature_ids : []);
    state.queue.forEach(f => {
      const li = document.createElement("li");
      li.innerHTML = `<div><a target="_blank" rel="noopener" class="qn"></a>
        <div class="muted small qm"></div><div class="small qs"></div></div>
        <button class="x" title="Remove from newsletter" aria-label="Remove from newsletter">×</button>`;
      const a = li.querySelector(".qn"); a.textContent = f.name; a.href = f.link;
      li.querySelector(".qm").textContent =
        [f.area, f.audience, f.release_date && `production ${f.release_date}`].filter(Boolean).join(" · ")
        + (state.draft && !inDraft.has(f.id) ? "  ·  not in current draft" : "");
      li.querySelector(".qs").textContent = f.notes ? `Note: ${f.notes}` : (f.summary || "");
      li.querySelector(".x").onclick = async () => {
        await post("/api/features/newsletter", { ids: [f.id], queued: false }); load();
      };
      q.append(li);
    });
    const missing = state.queue.filter(f => !inDraft.has(f.id)).length;
    $("#qDiff").hidden = !(state.draft && missing);
    $("#qDiff").textContent = `${missing} queued feature${missing === 1 ? " isn't" : "s aren't"} in the current draft. Regenerate, or add ${missing === 1 ? "it" : "them"} by hand.`;
    $("#gen").textContent = state.draft ? "Regenerate draft" : "Generate draft";
    $("#gen").disabled = !state.queue.length;
    $("#genNote").textContent = state.queue.length ? `Uses ${state.model}. Takes about 10–30 seconds.` : "";

    // draft
    $("#noDraft").hidden = !!state.draft;
    $("#draftBox").hidden = !state.draft;
    if (state.draft && document.activeElement?.id !== "editor") {
      $("#subject").value = state.draft.subject || "";
      $("#preheader").value = state.draft.preheader || "";
      $("#editor").innerHTML = state.draft.html || "";   // sanitized server-side
    }
    if (state.draft) $("#saveState").textContent = `Last saved ${fmt(state.draft.updated_at)}`;

    // issues
    const ul = $("#issues"); ul.innerHTML = "";
    $("#iEmpty").hidden = state.issues.length > 0;
    state.issues.forEach(i => {
      const li = document.createElement("li");
      const b = document.createElement("button"); b.className = "linklike";
      b.textContent = i.subject || "(no subject)"; b.onclick = () => openIssue(i.id);
      const m = document.createElement("span"); m.className = "muted small";
      m.textContent = ` sent ${fmt(i.sent_at)} · ${i.feature_ids.length} feature${i.feature_ids.length === 1 ? "" : "s"}`;
      li.append(b, m); ul.append(li);
    });
  }

  const fmt = ts => ts ? new Date(ts).toLocaleString([], { dateStyle: "medium", timeStyle: "short" }) : "";

  // ---------------------------------------------------------------- generate
  $("#gen").onclick = async () => {
    if (state.draft && !confirm("Replace the current draft (including your edits) with a new AI draft?")) return;
    const btn = $("#gen"); btn.disabled = true; btn.textContent = "Drafting…";
    $("#genNote").textContent = "Asking OpenAI…";
    try {
      const r = await post("/api/newsletter/generate");
      state.draft = r.draft; document.activeElement?.blur(); render();
      $("#genNote").textContent = "Draft ready. Review and edit before copying.";
    } catch (e) {
      $("#genNote").textContent = `Could not draft: ${e.message}`;
    } finally {
      btn.disabled = !state.queue.length;
      btn.textContent = state.draft ? "Regenerate draft" : "Generate draft";
    }
  };

  // ---------------------------------------------------------------- autosave
  function scheduleSave() {
    $("#saveState").textContent = "Editing…";
    clearTimeout(saveTimer);
    saveTimer = setTimeout(saveNow, 1000);
  }
  async function saveNow() {
    clearTimeout(saveTimer);
    try {
      const r = await post("/api/newsletter/draft", {
        subject: $("#subject").value, preheader: $("#preheader").value, html: $("#editor").innerHTML,
      });
      if (state.draft) { state.draft.html = r.html; state.draft.updated_at = new Date().toISOString(); }
      $("#saveState").textContent = "Saved";
    } catch (e) { $("#saveState").textContent = `Save failed: ${e.message}`; }
  }
  ["#subject", "#preheader", "#editor"].forEach(s => $(s).addEventListener("input", scheduleSave));
  window.addEventListener("beforeunload", e => { if ($("#saveState").textContent === "Editing…") { saveNow(); e.preventDefault(); } });

  // ---------------------------------------------------------------- copy
  function htmlToText(el) {
    const clone = el.cloneNode(true);
    clone.querySelectorAll("a").forEach(a => a.replaceWith(`${a.textContent} (${a.href})`));
    clone.querySelectorAll("li").forEach(li => li.prepend("• "));
    const out = [];
    clone.querySelectorAll("h2,h3,h4,p,li").forEach(n => {
      const t = n.textContent.replace(/\s+/g, " ").trim();
      if (!t) return;
      if (/^H/.test(n.tagName)) out.push("", t); else { out.push(t); if (n.tagName === "P") out.push(""); }
    });
    return out.join("\n").replace(/\n{3,}/g, "\n\n").trim() + "\n";
  }

  async function copyRich(el, note) {
    const html = el.innerHTML, text = htmlToText(el);
    try {
      await navigator.clipboard.write([new ClipboardItem({
        "text/html": new Blob([html], { type: "text/html" }),
        "text/plain": new Blob([text], { type: "text/plain" }),
      })]);
    } catch {
      const r = document.createRange(); r.selectNodeContents(el);
      const sel = getSelection(); sel.removeAllRanges(); sel.addRange(r);
      document.execCommand("copy"); sel.removeAllRanges();
    }
    note.textContent = "Copied with formatting. Paste into your campaign editor.";
  }
  async function copyPlain(str, note, what = "Plain text") {
    await navigator.clipboard.writeText(str);
    note.textContent = `${what} copied.`;
  }

  $("#copyHtml").onclick = () => { saveNow(); copyRich($("#editor"), $("#copyState")); };
  $("#copyText").onclick = () => copyPlain(htmlToText($("#editor")), $("#copyState"));
  $("#copySubject").onclick = () => copyPlain($("#subject").value, $("#copyState"), "Subject");
  $("#copyPre").onclick = () => copyPlain($("#preheader").value, $("#copyState"), "Preheader");

  // ---------------------------------------------------------------- mark sent
  $("#markSent").onclick = async () => {
    if (!state.draft) return;
    const n = state.draft.feature_ids.length || state.queue.length;
    if (!confirm(`Mark this newsletter as sent?\n\nIt will be saved under Past issues and its ${n} feature${n === 1 ? "" : "s"} will leave the queue (labeled "📰 Sent" on the dashboard).`)) return;
    await saveNow();
    try {
      await post(`/api/newsletter/${state.draft.id}/sent`);
      $("#copyState").textContent = "";
      $("#genNote").textContent = "Filed under Past issues.";
      await load();
    } catch (e) { $("#copyState").textContent = `Could not mark as sent: ${e.message}`; }
  };

  // ---------------------------------------------------------------- past issues
  async function openIssue(id) {
    const r = await fetch(`/api/newsletter/${id}`);
    if (!r.ok) return;
    viewing = await r.json();
    $("#ivSubject").textContent = viewing.subject || "(no subject)";
    $("#ivMeta").textContent = `Sent ${fmt(viewing.sent_at)}${viewing.preheader ? " · Preheader: " + viewing.preheader : ""}`;
    $("#ivBody").innerHTML = viewing.html || "";   // sanitized server-side
    $("#issueView").hidden = false;
    $("#issueView").scrollIntoView({ behavior: "smooth", block: "start" });
  }
  $("#ivClose").onclick = () => { $("#issueView").hidden = true; viewing = null; history.replaceState(null, "", "/newsletter"); };
  $("#ivCopyHtml").onclick = () => copyRich($("#ivBody"), $("#ivMeta"));
  $("#ivCopyText").onclick = () => copyPlain(htmlToText($("#ivBody")), $("#ivMeta"));

  load();
})();
