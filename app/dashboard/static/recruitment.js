/* Company-scoped recruitment console. Secrets stay in page memory. */
(() => {
  "use strict";
  const $ = (id) => document.getElementById(id),
    C = window.Recruitment;
  const companyId = $("company-workspace").dataset.companyId;
  const base = companyId
    ? "/api/workspaces/" + encodeURIComponent(companyId) + "/recruitment"
    : "/api/recruitment";
  const form = $("demo-config"),
    leadForm = $("demo-lead");
  const fields = [
    "name",
    "agent_name",
    "training_location",
    "training_date",
    "training_calendar",
    "session_one",
    "session_two",
    "clock_convention",
    "contact_source",
    "callback_number",
    "voice",
    "language",
  ];
  let token = "",
    csrf = "",
    defaults = null,
    current = null,
    workspace = null,
    connection = null,
    busy = false,
    polling = false;
  let selectedLead = "",
    selectedCall = "",
    reviewTab = "analysis",
    reviewData = null,
    reviewSequence = 0,
    importPreview = null;
  let view = "desk",
    workspaceSignature = "",
    reviewSignature = "",
    audioCall = "",
    audioObjectUrl = "";
  let historyPage = 0, historyMeta = {page:0, pages:1};
  const UI = window.RecruitmentUI;
  const intentions = new Map();
  let selectedPool = "", selectedDevice = "", confirmedSelection = null, activeCalls = [];
  let scheduleConsole = null, intelligenceConsole = null, trainingConsole = null;
  let connectionSequence = 0;
  let workspaceEpoch = 0;
  let editingLead = "";
  function text(parent, tag, value, cls) {
    const n = document.createElement(tag);
    n.textContent = String(value ?? "");
    if (cls) n.className = cls;
    parent.append(n);
    return n;
  }
  function notice(message, error = false) {
    const dialog = document.querySelector("dialog[open]");
    if (dialog && error) {
      let inline = dialog.querySelector(".dialog-notice");
      if (!inline) {
        inline = text(dialog, "p", "", "callout dialog-notice");
        inline.setAttribute("role", "alert");
        const heading = dialog.querySelector(".dialog-heading");
        if (heading) heading.after(inline); else dialog.prepend(inline);
      }
      inline.textContent = message;
      inline.hidden = false;
      return;
    }
    UI.notify(message, {error});
  }

  function headers() {
    return companyId
      ? { "X-CSRF-Token": csrf }
      : { Authorization: "Bearer " + token };
  }
  async function request(path, method = "GET", body, raw = false) {
    const response = await fetch(base + path, {
      method,
      cache: "no-store",
      credentials: "same-origin",
      headers: {
        ...headers(),
        "Content-Type": raw ? "application/octet-stream" : "application/json",
      },
      body: body === undefined ? undefined : raw ? body : JSON.stringify(body),
    });
    if (!response.ok) {
      const data = await response.json().catch(() => ({}));
      throw Error(
        Array.isArray(data.detail)
          ? data.detail.map((d) => d.msg).join("; ")
          : data.detail ||
              "Request failed. Refresh before attempting another call.",
      );
    }
    return response;
  }
  async function api(...args) {
    return (await request(...args)).json();
  }
  async function download(path, name) {
    try {
      const response = await request(path);
      const url = URL.createObjectURL(await response.blob());
      const a = document.createElement("a");
      a.href = url;
      a.download = name;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 60000);
    } catch (e) {
      notice(e.message, true);
    }
  }
  function value() {
    const result = {
      ...(current?.config || defaults?.config || {}),
      ...Object.fromEntries(fields.map((k) => [k, form.elements[k].value])),
    };
    result.purpose = form.elements.purpose.value;
    result.training_start_date_iso = form.elements.training_start_date_iso.value;
    result.training_day_period_confirmed = form.elements.training_day_period_confirmed.checked;
    result.company_name = "BeSingularity";
    result.questions = [];
    result.prompt = defaults.config.prompt;
    result.greeting = defaults.config.greeting;
    result.timezone = "Africa/Addis_Ababa";
    return result;
  }
  function dirty() {
    if (!current || !$("ethiopian-date").validity.valid) return true;
    if (current.config.purpose === "post_orientation_sales_training")
      return form.elements.training_start_date_iso.value !== (current.config.training_start_date_iso || "") || form.elements.training_day_period_confirmed.checked !== !!current.config.training_day_period_confirmed || ["name","callback_number","voice"].some(k=>form.elements[k].value !== String(current.config[k] || ""));
    if (current.config.purpose !== "recruitment") return false;
    return fields.some(
      (k) =>
        String(form.elements[k].value) !==
        String(current.config[k] ?? defaults.config[k] ?? ""),
    );
  }
  function selected() {
    return workspace?.leads.find((l) => l.lead_id === selectedLead);
  }
  function callBlock() {
    return C.block({
      busy,
      connection,
      campaign: current,
      dirty: dirty(),
      lead: selected(),
      calls: workspace?.calls || [],
      gatewayId: selectedDevice,
    });
  }
  function button(parent, label, handler, cls = "secondary-button") {
    const n = text(parent, "button", label, cls);
    n.type = "button";
    n.onclick = handler;
    return n;
  }
  function pill(parent, value, kind = "") {
    const n = text(parent, "span", C.label(value), "badge " + kind);
    return n;
  }
  function date(value) {
    return value
      ? new Date(value).toLocaleString(undefined, {
          month: "short",
          day: "numeric",
          year: "numeric",
          hour: "2-digit",
          minute: "2-digit",
          second: "2-digit",
        })
      : "—";
  }
  function setView(next) {
    view = next;
    window.scrollTo(0, 0);
    if (next === "schedules") $("scheduled-panel").open = true;
    $("current-view-label").textContent = {desk:"Call desk", schedules:"Schedules", history:"Call history", settings:"Campaign settings",overview:"Overview",candidates:"Candidates & review",followups:"Follow-ups","training-intelligence":"Training intelligence"}[next] || next;
    for (const name of ["desk", "schedules", "history", "settings", "overview", "candidates", "followups", "training-intelligence"])
      $("view-" + name).hidden = name !== next;
    document.querySelectorAll("[data-view]").forEach((n) => {
      n.classList.toggle("active", n.dataset.view === next);
      if (n.dataset.view === next) n.setAttribute("aria-current", "page");
      else n.removeAttribute("aria-current");
    });
    if (next === "history" && selectedCall) loadReview();
    intelligenceConsole?.refresh();
    trainingConsole?.refresh();
  }
  function trainingSettings() {
    const training = form.elements.purpose.value === "post_orientation_sales_training";
    $("post-orientation-settings").hidden = !training;
    const old = form.querySelector(".orientation-section"); if (old) old.hidden = training;
    form.elements.training_start_date_iso.required = training;
    for (const key of ["training_location","training_date","session_one"])
      form.elements[key].required = !training;
  }
  function edit(config) {
    form.elements.purpose.value = config.purpose === "post_orientation_sales_training" ? config.purpose : "recruitment";
    form.elements.training_start_date_iso.value = config.training_start_date_iso || "";
    form.elements.training_day_period_confirmed.checked = !!config.training_day_period_confirmed;
    trainingSettings();
    for (const key of fields)
      form.elements[key].value = config[key] ?? defaults.config[key] ?? "";
    form.elements.training_date.value =
      config.training_calendar === "ethiopian"
        ? config.training_date || ""
        : C.ethiopianDateInput(config.training_date || "");
    form.elements.training_calendar.value = "ethiopian";
    $("ethiopian-date").setCustomValidity("");
    $("ethiopian-date-hint").textContent = C.ethiopianDateLabel(
      form.elements.training_date.value,
      "ethiopian",
    );
    voiceOptions(config.voice || "");
    leadForm.elements.contact_source.value = config.contact_source || "";
    $("demo-import-source").value = config.contact_source || "";
    controls();
  }
  // Curated conversational voices; the backend still controls availability.
  const voiceStyles = {
    Kore: "Female · Firm",
    Aoede: "Female · Breezy",
    Puck: "Male · Upbeat",
    Charon: "Male · Informative",
  };
  function voiceLabel(voice) {
    return voiceStyles[voice] ? `${voice} · ${voiceStyles[voice]}` : voice;
  }
  function voiceOptions(selectedValue = form.elements.voice.value) {
    const select = form.elements.voice;
    select.replaceChildren();
    const defaultVoice = connection?.default_voice || "Kore";
    const available = Object.keys(voiceStyles).filter((name) =>
      (connection?.voices || []).includes(name),
    );
    for (const voice of available) {
      const label =
        voiceLabel(voice) + (voice === defaultVoice ? " (default)" : "");
      text(select, "option", label).value =
        voice === defaultVoice && !selectedValue ? "" : voice;
    }
    if (!available.length)
      text(select, "option", "Checking available voices…").value = "";
    if (
      selectedValue &&
      ![...select.options].some((o) => o.value === selectedValue)
    )
      text(select, "option", voiceLabel(selectedValue)).value = selectedValue;
    select.value = selectedValue;
  }
  function controls() {
    trainingSettings();
    const trainingCampaign = current?.config.purpose === "post_orientation_sales_training";
    for (const item of document.querySelectorAll('[data-view="overview"],[data-view="candidates"],[data-view="followups"]')) item.hidden = trainingCampaign;
    if (trainingCampaign && ["overview","candidates","followups"].includes(view)) setView("desk");
    document.querySelector('[data-view="training-intelligence"]').hidden = !trainingCampaign;
    if (!trainingCampaign && view === "training-intelligence") setView("desk");
    const reason = callBlock();
    $("demo-call").disabled = !!reason;
    $("demo-call-reason").textContent =
      reason || "Ready. Review the details before placing one real call.";
    $("confirm-call").disabled = !!reason;
    $("save-prepare").disabled =
      busy || current?.config.purpose === "questionnaire";
    for (const el of form.querySelectorAll("input,select")) el.disabled = busy;
    form.elements.purpose.disabled = busy || !!current;
    for (const el of document.querySelectorAll("dialog input,dialog button"))
      el.disabled = busy;
    $("caller-pool").disabled = busy || $("call-dialog").open;
    $("caller-device").disabled = busy || $("call-dialog").open || !connection;
    $("confirm-call").disabled = !!reason;
    for (const el of document.querySelectorAll("#active-calls button")) el.disabled = busy;
    $("demo-new").disabled = busy;
    $("demo-campaign").disabled = busy;
    for (const id of ["open-add", "open-import", "export-results"])
      $(id).disabled =
        busy || !current || !["recruitment","post_orientation_sales_training"].includes(current.config.purpose);
    $("legacy-notice").hidden = current?.config.purpose !== "questionnaire";
    $("settings-state").textContent = current
      ? dirty()
        ? "Unsaved changes. Saving will prepare a new script version."
        : current.assistant_id
          ? "Saved and prepared. You can return to the call desk."
          : "Settings saved. Preparation is still needed."
      : "Create your campaign, then add contacts.";
    $("demo-assistant").textContent = dirty()
      ? "Unsaved settings"
      : current?.assistant_id
        ? "Campaign prepared"
        : "Preparation needed";
    $("demo-assistant").dataset.status =
      !dirty() && current?.assistant_id ? "ready" : "pending";
    const context = $("desk-campaign");
    context.replaceChildren();
    const summary = text(context, "div", "");
    text(summary, "span", "Active campaign", "context-label");
    text(summary, "strong", current?.config.name || "No campaign selected");
    text(
      summary,
      "p",
      current
        ? [
            current.config.training_location,
            C.ethiopianDateLabel(
              current.config.training_date,
              current.config.training_calendar,
            ),
          ]
            .filter(Boolean)
            .join(" · ")
        : "Open campaign settings to prepare your first call.",
      "muted",
    );
    const readiness = text(
      context,
      "span",
      $("demo-assistant").textContent,
      "status-pill",
    );
    readiness.dataset.status = $("demo-assistant").dataset.status;
    const warn = defaults ? C.warnings(value()) : [];
    $("settings-warning").hidden = !warn.length;
    $("settings-warning").textContent = warn.join(" ");
    $("demo-import-confirm").disabled =
      busy ||
      !importPreview?.valid ||
      importPreview.campaignId !== current?.campaign_id ||
      !$("demo-import-permission").checked ||
      !$("demo-import-source").value.trim();
    $("history-prev").disabled = busy || historyMeta.page === 0;
    $("history-next").disabled = busy || historyMeta.page + 1 >= historyMeta.pages;
    $("history-page-size").disabled = busy;
    scheduleConsole?.controls(busy);
  }
  async function action(work) {
    if (busy) return;
    workspaceEpoch++;
    busy = true;
    controls();
    try {
      await work();
    } catch (e) {
      notice(e.message, true);
    } finally {
      busy = false;
      controls();
    }
  }
  async function refreshConnection() {
    const sequence = ++connectionSequence;
    try {
      const next = await api("/connection" + (selectedPool ? "?gateway_group_id=" + encodeURIComponent(selectedPool) : ""));
      if (sequence !== connectionSequence) return;
      connection = next;
      selectedPool = connection.gateway_group_id || "";
      renderDevices();
      const labels = {
        ready: "Phone ready",
        busy: "Phone busy",
        offline: "Phone disconnected",
      };
      $("demo-connection").textContent =
        labels[connection.status] || "Phone status unavailable";
      $("demo-connection").dataset.status = connection.status;
      if (document.activeElement !== form.elements.voice) voiceOptions();
    } catch (e) {
      if (sequence !== connectionSequence) return;
      connection = null;
      $("demo-connection").textContent = "Phone unavailable";
      $("demo-connection").dataset.status = "offline";
      $("caller-status").textContent = "Device status unavailable. " + e.message;
    }
    controls();
  }

  function renderDevices() {
    const pools = $("caller-pool"), devices = $("caller-device");
    pools.replaceChildren();
    for (const g of connection.groups || []) text(pools, "option", g.name).value = g.id;
    pools.value = selectedPool;
    devices.replaceChildren();
    text(devices, "option", "Automatic — any available phone").value = "";
    for (const device of connection.devices || []) {
      const option = text(devices, "option", device.label + " · " + (device.status === "idle" ? "Available" : device.status));
      option.value = device.id;
      option.disabled = device.status !== "idle";
    }
    if (selectedDevice && !(connection.devices || []).some(d => d.id === selectedDevice)) {
      const missing = text(devices, "option", "Selected device unavailable · " + selectedDevice.slice(-8));
      missing.value = selectedDevice; missing.disabled = true;
    }
    devices.value = selectedDevice;
    $("caller-status").textContent = `${connection.idle_gateway_count} available · ${connection.busy_gateway_count} busy · ${connection.offline_gateway_count} offline. Caller number comes from the selected phone’s SIM.`;
  }

  function callerLabel(call) {
    const assigned = call.assigned_gateway_id;
    const known = connection?.devices?.find(d => d.id === assigned);
    if (known) return known.label;
    if (call.assigned_gateway_label) return call.assigned_gateway_label;
    if (assigned) return assigned === call.requested_gateway_id && call.requested_gateway_label
      ? call.requested_gateway_label : "Phone · " + assigned.slice(-8);
    return call.requested_gateway_label || (call.requested_gateway_id
      ? "Phone · " + call.requested_gateway_id.slice(-8) : "Automatic selection");
  }

  function renderActiveCalls() {
    const target = $("active-calls");
    target.replaceChildren();
    $("active-calls-status").textContent = activeCalls.length
      ? `${activeCalls.length} call(s) tracked. Available phones can start another call.` : "No active calls.";
    for (const call of activeCalls) {
      const card = text(target, "article", "", "active-call-card");
      card.dataset.callId = call.request_id;
      text(card, "strong", callerLabel(call));
      text(card, "p", (call.contact_name || "Contact") + " · " + call.phone_number);
      text(card, "p", call.status === "queued" && call.requested_gateway_id
        ? "Queued — waiting for selected device" : C.label(call.status), "status-pill");
      text(card, "small", "Call " + call.request_id.slice(0, 8), "muted");
      if (call.error) text(card, "p", call.error, "small callout");
      button(card, "View call", () => action(async () => {
        if (current?.campaign_id !== call.campaign_id) await chooseCampaign(call.campaign_id);
        if (current?.campaign_id !== call.campaign_id) return;
        selectedCall = call.request_id; reviewSignature = "";
        $("history-search").value=""; renderCalls(true); setView("history"); await loadReview();
      }));
      if (call.provider_call_id && call.status !== "processing") button(card,
        call.status === "in_progress" ? "End this call" : "Cancel this call", async () => {
          if (!(await UI.confirm({title:"End this call?",message:"The call to " + call.phone_number + " will end. Other active calls will continue.",confirmLabel:"End call",danger:true}))) return;
          action(async () => {
            await api("/calls/" + call.request_id + "/cancel", "POST");
            await refreshActiveCalls(); await loadWorkspace(); await refreshConnection();
          });
        });
      if (!call.provider_call_id && call.outstanding) button(card, "Check original submission", async () => {
        if (!(await UI.confirm({title:"Check this submission?", message:"Check the original call using its saved caller device. This does not create a new call request.",confirmLabel:"Check submission"}))) return;
        action(async () => {
          await api("/calls/" + call.request_id + "/resume", "POST", {request_id: call.request_id, confirmed: true});
          await refreshActiveCalls(); await loadWorkspace();
        });
      });
    }
    controls();
  }

  async function refreshActiveCalls() {
    try {
      activeCalls = (await api("/active-calls")).calls;
      renderActiveCalls();
    } catch (e) {
      $("active-calls-status").textContent = "Active-call status unavailable. Previous results may be stale. " + e.message;
      throw e;
    }
  }
  function details(parent, pairs) {
    const dl = text(parent, "dl", "", "detail-list");
    for (const [key, v] of pairs) {
      text(dl, "dt", key);
      text(dl, "dd", v || "Not supplied");
    }
    return dl;
  }
  function training(c) {
    return [
      ["Training", c.training_location],
      [
        "Date · Ethiopian",
        C.ethiopianDateLabel(c.training_date, c.training_calendar),
      ],
      ["Session", [c.session_one, c.session_two].filter(Boolean).join(" / ")],
      [
        "Clock",
        c.clock_convention === "ethiopian"
          ? "Ethiopian · Addis Ababa"
          : "24-hour · Addis Ababa",
      ],
    ];
  }
  function renderSelected() {
    const target = $("selected-contact");
    target.replaceChildren();
    const lead = selected();
    text(target, "h2", lead?.name || "Select a contact");
    text(
      target,
      "p",
      lead?.phone_number || "Choose someone from your list to review the call.",
      "muted",
    );
    $("call-details").replaceChildren();
    if (lead && current) {
      button(target, "Edit contact details", () => openContact(lead));
      const count = workspace.calls.filter(
        (c) => c.lead_id === lead.lead_id,
      ).length;
      if (count)
        button(
          target,
          "View all calls (" + count + ")",
          () => {
            $("history-search").value = lead.phone_number;
            historyPage = 0;
            selectedCall = C.latest(workspace.calls, lead.lead_id).request_id;
            reviewSignature = "";
            renderCalls();
            setView("history");
          },
          "secondary-button",
        );
      details($("call-details"), [
        ["Contact source", lead.contact_source],
        ...training(current.config),
      ]);
    }
    controls();
  }
  function renderContacts() {
    const target = $("demo-leads");
    target.replaceChildren();
    const leads = workspace?.leads || [],
      calls = workspace?.calls || [];
    const search = $("contact-search").value.toLowerCase(),
      filter = $("contact-filter").value;
    const filtered = leads.filter((l) => {
      const last = C.latest(calls, l.lead_id);
      return (
        (l.name + " " + l.phone_number).toLowerCase().includes(search) &&
        (filter === "all" ||
          (filter === "uncalled" && !last) ||
          (filter === "blocked" && l.do_not_contact) ||
          (last?.result_state === "ready" && last.result?.outcome === filter))
      );
    });
    $("contact-count").textContent =
      leads.length + " contacts · " + filtered.length + " shown";
    for (const lead of filtered) {
      const last = C.latest(calls, lead.lead_id),
        tr = text(
          target,
          "tr",
          "",
          lead.lead_id === selectedLead ? "selected" : "",
        );
      const td = text(tr, "td", "");
      button(
        td,
        lead.name || "Unnamed contact",
        () => {
          selectedLead = lead.lead_id;
          renderContacts();
          renderSelected();
        },
        "contact-name",
      );
      text(td, "small", lead.phone_number);
      pill(
        text(tr, "td", ""),
        lead.do_not_contact
          ? "Do not contact"
          : last?.result_state === "ready"
            ? last.result.outcome
            : last?.result_state === "needs_review"
              ? "needs_review"
              : last
                ? "Awaiting result"
                : "Not called",
        lead.do_not_contact
          ? "bad"
          : last?.result?.outcome === "interested"
            ? "good"
            : "",
      );
      const history = text(tr, "td", "");
      text(history, "small", date(last?.created_at));
      const count = calls.filter((c) => c.lead_id === lead.lead_id).length;
      if (count)
        button(
          history,
          count + (count === 1 ? " saved call" : " saved calls"),
          () => {
            $("history-search").value = lead.phone_number;
            historyPage = 0;
            selectedCall = last.request_id;
            reviewSignature = "";
            renderCalls();
            setView("history");
          },
          "contact-name",
        );
    }
    if (!filtered.length) {
      const td = text(
        text(target, "tr", ""),
        "td",
        leads.length
          ? "No contacts match this filter."
          : "Your next conversation starts here. Add a contact or import a list.",
        "muted",
      );
      td.colSpan = 3;
    }
    const totals = $("desk-totals");
    totals.replaceChildren();
    for (const [label, count] of (workspace?.intelligence_stats || C.stats(leads, calls))) {
      const n = text(totals, "div", "", "stat-card");
      text(n, "span", label);
      text(n, "strong", count);
    }
  }
  function renderCalls(revealSelected = false) {
    const target = $("demo-calls");
    target.replaceChildren();
    const search = $("history-search").value.trim().toLowerCase();
    const matching = (workspace?.calls || []).filter(call => {
      const lead = workspace.leads.find((l) => l.lead_id === call.lead_id);
      return [call.contact_name || lead?.name, call.phone_number || lead?.phone_number,
        call.request_id, call.status, C.label(call.result?.outcome)].join(" ").toLowerCase().includes(search);
    });
    const pageSize = Number($("history-page-size").value);
    if (revealSelected === true) {
      const index = matching.findIndex(call => call.request_id === selectedCall);
      if (index >= 0) historyPage = Math.floor(index / pageSize);
    }
    historyMeta = C.paginate(matching, historyPage, pageSize);
    historyPage = historyMeta.page;
    for (const call of historyMeta.items) {
      const lead = workspace.leads.find(l => l.lead_id === call.lead_id);
      const item = button(
        target,
        "",
        () => {
          selectedCall = call.request_id;
          reviewSignature = "";
          renderCalls();
          loadReview();
        },
        "history-item" + (call.request_id === selectedCall ? " active" : ""),
      );
      item.dataset.callId = call.request_id;
      text(item, "strong", call.contact_name || lead?.name || "Contact");
      text(item, "small", call.phone_number || lead?.phone_number);
      text(item, "small", date(call.created_at));
      text(item, "small", "Call " + call.request_id.slice(0, 8));
      text(item, "small", "Caller: " + callerLabel(call));
      pill(item, call.status, call.status === "completed" ? "good" : "");
      pill(
        item,
        call.result_state,
        call.result_state === "needs_review" ? "warn" : "",
      );
      if (call.result_state === "ready") pill(item, call.result.outcome);
    }
    if (!target.childElementCount)
      text(target, "p", search ? "No calls match your search." : "No calls to show yet.", "muted");
    $("history-count").textContent = `${historyMeta.first}–${historyMeta.last} of ${historyMeta.total} calls` + (search ? ` · filtered from ${workspace?.calls.length || 0}` : "");
    $("history-page").textContent = `Page ${historyPage + 1} of ${historyMeta.pages}`;
    $("history-prev").disabled = busy || historyPage === 0;
    $("history-next").disabled = busy || historyPage + 1 >= historyMeta.pages;
  }

  function resetAudio() {
    const audio = $("review-audio");
    audio.pause();
    audio.removeAttribute("src");
    audio.load();
    if (audioObjectUrl) URL.revokeObjectURL(audioObjectUrl);
    audioObjectUrl = "";
    audioCall = "";
  }
  function resetReview() {
    reviewSequence++;
    reviewSignature = "";
    reviewData = null;
    selectedCall = "";
    resetAudio();
    $("review-content").hidden = true;
    const empty = $("review-empty");
    empty.replaceChildren();
    text(empty, "h2", "Select a call");
    text(empty, "p", "Select a call to see its analysis, transcript and recording.");
    empty.hidden = false;
  }
  async function loadCampaigns(preferred = current?.campaign_id) {
    const data = await api("/campaigns");
    const select = $("demo-campaign");
    select.replaceChildren();
    text(select, "option", "New recruitment campaign").value = "";
    for (const c of data.campaigns)
      text(
        select,
        "option",
        c.config.name +
          (c.config.purpose === "questionnaire" ? " · questionnaire" : ""),
      ).value = c.campaign_id;
    return data.campaigns;
  }
  async function chooseCampaign(id) {
    if (
      dirty() &&
      current &&
      !(await UI.confirm({title:"Discard unsaved changes?", message:"Your campaign settings have not been saved. Switching campaigns will discard these changes.", confirmLabel:"Discard changes", danger:true}))
    ) {
      $("demo-campaign").value = current.campaign_id;
      return;
    }
    current = id ? { campaign_id: id, config: defaults.config } : null;
    workspace = null;
    workspaceSignature = "";
    selectedLead = "";
    $("history-search").value = "";
    historyPage = 0;
    resetReview();
    clearImport();
    if (current) await loadWorkspace(true);
    else {
      edit({
        ...defaults.config,
        training_location: "",
        training_date: "",
        contact_source: "",
      });
      renderContacts();
      renderCalls();
      renderSelected();
    }
    $("demo-campaign").value = id || "";
  }
  async function loadWorkspace(editForm = false) {
    if (!current) return;
    const id = current.campaign_id;
    const epoch = workspaceEpoch;
    const next = await api("/campaigns/" + id);
    if (current?.campaign_id !== id || epoch !== workspaceEpoch) return;
    const signature = JSON.stringify(next);
    workspace = next;
    current = next.campaign;
    if (editForm) edit(current.config);
    if (signature !== workspaceSignature || editForm) {
      workspaceSignature = signature;
      if (!workspace.leads.some((l) => l.lead_id === selectedLead))
        selectedLead = "";
      renderContacts();
      renderCalls();
      renderSelected();
      if (view === "history" && selectedCall) loadReview();
    }
    controls();
    await refreshActiveCalls();
    await intelligenceConsole?.refresh();
    trainingConsole?.refresh();
    try { await scheduleConsole?.refresh(); }
    catch { $("schedule-worker-status").textContent = "Schedule status could not refresh. Check the connection and reload."; }
  }
  function setReviewTab(tab) {
    reviewTab = tab;
    $("review-analysis").hidden = tab !== "analysis";
    $("review-conversation").hidden = tab !== "conversation";
    document
      .querySelectorAll("[data-review-tab]")
      .forEach((n) =>
        n.classList.toggle("active", n.dataset.reviewTab === tab),
      );
    if (tab === "conversation") loadAudio();
  }
  async function loadAudio() {
    if (!selectedCall || audioCall === selectedCall) return;
    const id = selectedCall;
    resetAudio();
    audioCall = id;
    $("audio-state").textContent =
      "Load the recording with the player. Audio availability depends on the saved call.";
    const endpoint = "/calls/" + encodeURIComponent(id) + "/audio";
    try {
      const response = await request(endpoint);
      const blob = await response.blob();
      if (id !== selectedCall) return;
      audioObjectUrl = URL.createObjectURL(blob);
      $("review-audio").src = audioObjectUrl;
    } catch (e) {
      if (id === selectedCall) $("audio-state").textContent = e.message;
    }
  }
  function seekTurn(index) {
    setReviewTab("conversation");
    const turn = reviewData?.transcript.turns[index];
    if (!turn) return;
    document
      .querySelectorAll(".transcript-turn")
      .forEach((n) =>
        n.classList.toggle("highlight", n.dataset.index === String(index)),
      );
    const node = document.querySelector(
      '.transcript-turn[data-index="' + index + '"]',
    );
    node?.scrollIntoView({ block: "nearest", behavior: "smooth" });
    if (turn.offset_seconds != null) {
      const audio = $("review-audio");
      const seek = () => {
        try {
          audio.currentTime = turn.offset_seconds;
        } catch (_) {}
      };
      if (audio.readyState) seek();
      else {
        audio.addEventListener("loadedmetadata", seek, { once: true });
        audio.load();
      }
    }
  }
  function renderReview(data) {
    const call = data.call,
      lead = workspace?.leads.find((l) => l.lead_id === call.lead_id);
    const heading = $("review-heading");
    heading.replaceChildren();
    text(heading, "h2", call.contact_name || lead?.name || "Call review");
    text(
      heading,
      "p",
      date(call.created_at) + " · " + C.label(call.status),
      "muted",
    );
    text(heading, "p", "Call ID: " + call.request_id, "small muted");
    if (data.timing)
      details(heading, [
        ["Caller device", callerLabel(call)],
        [
          "Connected duration",
          data.timing.connected_seconds == null
            ? "Unavailable"
            : data.timing.connected_seconds.toFixed(1) + " s",
        ],
        [
          "Request lifecycle",
          data.timing.request_lifecycle_seconds == null
            ? "Unavailable"
            : data.timing.request_lifecycle_seconds.toFixed(1) + " s",
        ],
        [
          "Post-call processing",
          data.timing.processing_seconds == null
            ? "Unavailable"
            : data.timing.processing_seconds.toFixed(1) + " s",
        ],
      ]);
    pill(
      heading,
      call.result_state,
      call.result_state === "needs_review" ? "warn" : "",
    );
    $("review-empty").hidden = true;
    $("review-content").hidden = false;
    const target = $("review-analysis");
    target.replaceChildren();
    if (call.purpose === "post_orientation_sales_training") {
      text(target, "h3", "Individual call analysis");
      text(target, "p", "Review the conversation outcome, relevant questions and recommended follow-up.", "muted");
      button(target, "Open call analysis", () => action(() => trainingConsole.openCall(call.request_id)));
    } else {
    if (call.error) text(target, "p", call.error, "callout");
    if (call.result?.recognition_uncertainties?.length)
      text(
        target,
        "p",
        "Recognition needs review: " +
          call.result.recognition_uncertainties.join("; "),
        "callout",
      );
    if (data.analysis_notice)
      text(target, "p", data.analysis_notice, "callout");
    if (call.purpose === "recruitment") button(target,"Verify recruitment findings",async()=>{ await intelligenceConsole.review(call.request_id); });
    text(target,'p','Provider analysis · evidence verification: '+C.label(data.intelligence_state||'pending'),'small muted');
    const result = data.verified_findings ? {...call.result,...data.verified_findings,outcome:data.verified_outcome} : call.result;
    if (
      ["ready", "needs_review"].includes(call.result_state) &&
      result &&
      data.transcript.state === "available"
    ) {
      if (call.result_state === "needs_review")
        text(target, "p", "Provisional findings — verify against the recording before acting on them.", "callout");
      const box = text(target, "div", "", "summary-box");
      text(box, "h3", C.label(result.outcome));
      text(box, "p", result.summary || "No verified summary is available yet.");
      if (call.purpose === "post_orientation_sales_training")
        for (const [key,title] of [["questions_asked","Caller questions"],["unresolved_questions","Unverified or unavailable facts"]])
          if (result[key]?.length) { text(box,"h4",title); const list=text(box,"ul",""); result[key].forEach(q=>text(list,"li",q)); }
      const grid = text(target, "div", "", "finding-grid");
      const labels = call.purpose === "post_orientation_sales_training" ? [
        ["identity_status","Identity"],["permission_status","Permission"],["orientation_attendance","Previous BeSingularity orientation"],
        ["training_invitation_status","Training invitation delivery"],["attendance_availability","Volunteered availability"],
        ["training_declined","Training declined"],["callback_request","Callback request"],["do_not_contact","Permanent opt-out"]
      ] : [
        ["identity_status", "Identity"],
        ["interest", "Interest in sales"],
        ["invitation_status", "Invitation mentioned"],
        ["conversation_status", "Conversation ending"],
        ["callback_request", "Callback request"],
        ["do_not_contact", "Permanent opt-out"],
      ];
      for (const [key, name] of labels) {
        const finding = text(grid, "div", "", "finding");
        text(finding, "small", name);
        let v = result[key];
        text(
          finding,
          "strong",
          typeof v === "boolean" ? (v ? "Yes" : "No") : C.label(v),
        );
        const evidence = data.evidence.filter(
          (e) => e.field === key && e.verified,
        );
        if (evidence.length)
          for (const e of evidence) {
            button(
              finding,
              "“" + e.quote + "”",
              () => seekTurn(e.turn_index),
              "evidence-link",
            );
            if (e.anchor_repaired)
              text(
                finding,
                "small",
                "Transcript reference repaired using a unique exact quote match.",
              );
          }
        else text(finding, "small", "No verified caller quote available");
      }
      if (result.do_not_contact)
        text(
          target,
          "p",
          "Do not contact again. This contact is blocked from further calls.",
          "callout",
        );
      text(target,"p","Invitation delivery: "+C.label(data.invitation_delivery||"unknown"),"small muted");
      const follow = text(target, "div", "", "summary-box");
      text(follow, "h3", "Follow-up");
      text(
        follow,
        "p",
        result.callback_request
          ? "Callback requested: " + result.callback_request
          : result.do_not_contact
            ? "No further calls."
            : (result.invitation_status === "offered" || ["complete","partial"].includes(data.invitation_delivery))
              ? (data.invitation_delivery === "complete" ? "Complete invitation: transport delivery verified." : data.invitation_delivery === "partial" ? "Invitation partially delivered; details remain to be shared." : "Invitation mentioned; complete delivery is not verified.")
              : "No verified training invitation or callback request.",
      );
      text(
        target,
        "p",
        "AI-extracted findings. Verify important details against the conversation.",
        "small muted",
      );
    } else {
      text(
        target,
        "h3",
        call.result_state === "needs_review"
          ? "Analysis needs attention"
          : "Analysis is not ready",
      );
      text(
        target,
        "p",
        call.status === "completed"
          ? "A completed phone call does not establish interest or attendance. Review the saved conversation."
          : "Results will appear after the call has ended and analysis is complete.",
        "muted",
      );
    }
    }
    if (data.conversation_checks && call.purpose !== "post_orientation_sales_training") {
      const checks = text(target, "details", "", "summary-box");
      text(checks, "summary", "Transcript coverage & conversation checks");
      const c = data.conversation_checks;
      text(
        checks,
        "p",
        `${c.caller_turns} caller turns · ${c.assistant_turns} assistant turns`,
      );
      text(
        checks,
        "p",
        c.repeated_greeting
          ? "The opening greeting appears more than once. Review for repetition."
          : "No repeated opening greeting was detected in the available transcript.",
      );
      text(checks, "p", c.interruption_timing, "small muted");
    }
    const actions = text(target, "div", "", "review-actions");
    if (data.lifecycle?.dial_outcome_unknown) {
      text(target, "p", "Dial confirmation is missing. The original call may have rung. This phone is held unavailable until its state is resolved.", "callout");
      button(actions, "Reconcile phone availability", () => action(async () => {
        if (!(await UI.confirm({title:"Have you checked this phone?", message:"Confirm you checked the gateway phone and no carrier call is active. The phone must also report idle. This releases its availability; the original call outcome remains unknown. No call will be placed.",confirmLabel:"Phone checked idle"}))) return;
        await api("/calls/" + call.request_id + "/reconcile-dial", "POST", {observed_gateway_idle:true,acknowledge_unknown_outcome:true});
        reviewSignature = "";
        await loadWorkspace();
        await loadReview();
        notice("Phone availability reconciled. The original outcome remains unknown. No call was placed.");
      }));
    }
    if (call.provider_call_id) {
      button(actions, "Refresh result", () =>
        action(async () => {
          await api("/calls/" + call.request_id + "/sync", "POST");
          reviewSignature = "";
          await loadWorkspace();
          await loadReview();
        }),
      );
      if (
        call.status === "completed" &&
        call.result_state === "needs_review" &&
        data.transcript.state !== "insufficient"
      )
        button(actions, "Retry analysis · no call", () =>
          action(async () => {
            await api("/calls/" + call.request_id + "/analysis/retry", "POST");
            reviewSignature = "";
            await loadWorkspace();
            await loadReview();
            notice(
              "Analysis retried using this saved call. No new call was placed.",
            );
          }),
        );
      if (
        !["completed", "failed", "cancelled", "rejected"].includes(call.status)
      )
        button(actions, "Cancel call", async () => {
          if (await UI.confirm({title:"Cancel this call?", message:"This ends or cancels only the selected call. Other calls continue.",confirmLabel:"Cancel call",danger:true}))
            action(async () => {
              await api("/calls/" + call.request_id + "/cancel", "POST");
              await loadWorkspace();
            });
        });
    } else if (call.outstanding)
      button(actions, "Check uncertain submission", async () => {
        if (
          await UI.confirm({title:"Check this submission?", message:"Reconcile the original request without starting another call.",confirmLabel:"Check submission"})
        )
          action(async () => {
            await api("/calls/" + call.request_id + "/resume", "POST", {
              request_id: call.request_id,
              confirmed: true,
            });
            await loadWorkspace();
          });
      });
    const turns = $("transcript-turns");
    turns.replaceChildren();
    if (data.transcript.review_note)
      text(turns, "p", data.transcript.review_note, "callout");
    if (data.transcript.warning)
      text(turns, "p", data.transcript.warning, "callout");
    if (data.transcript.message)
      text(turns, "p", data.transcript.message, "callout");
    if (data.transcript.processing_state === "provisional")
      text(turns, "p", "Provisional live captions — post-call processing is still running.", "callout");
    if (data.transcript.review_required)
      text(turns, "p", "Some transcript passages need review. Compare them with the recording before relying on affected findings.", "callout");
    if (data.transcript.caller_recognition?.status === "degraded")
      text(turns, "p", "Dedicated live recognition became unavailable during this call. Some captions may use fallback recognition.", "callout");
    if (data.transcript.original_live_turns?.length) {
      const originals = text(turns, "details", "");
      text(originals, "summary", "Original live captions");
      for (const turn of data.transcript.original_live_turns)
        text(originals, "p", `${turn.role}: ${turn.text}`);
    }
    for (const conflict of data.transcript.recognition_conflicts || []) {
      const item = text(turns, "details", "");
      if (conflict.kind === "numeric_fact_disagreement" && conflict.resolution !== "reviewed") {
        item.open = true;
        text(item, "p", "A number differs between transcripts. Neither version has been verified against the recording.", "callout");
        if (Number.isInteger(conflict.turn_index) && data.transcript.turns[conflict.turn_index])
          button(item, "Find this passage in the recording", () => seekTurn(conflict.turn_index));
      }
      text(item, "summary", "Recognition disagreement — " + C.label(conflict.kind));
      text(item, "p", "Original live caption: " + conflict.original_live_text);
      text(item, "p", "Post-call recognition: " + conflict.postcall_text);
    }
    const lookups = data.transcript.recruitment_runtime?.company_lookups;
    if (Array.isArray(lookups) && lookups.length) {
      const evidence = text(turns, "details", "");
      text(evidence, "summary", "Company knowledge sources and lookups");
      text(evidence, "p", "These records show retrieved information. Check the spoken transcript to verify what the agent actually answered.", "small muted");
      for (const lookup of lookups.slice(-15)) {
        text(evidence, "p", String(lookup.topic || "Company lookup").replaceAll("_", " ") + " · " + String(lookup.lookup_status || lookup.decision || lookup.name).replaceAll("_", " ") + (Number.isFinite(lookup.elapsed_ms) ? " · " + lookup.elapsed_ms + " ms" : "") + (lookup.cached ? " · cached" : ""));
        for (const source of (Array.isArray(lookup.sources) ? lookup.sources : []).slice(0, 3)) {
          text(evidence, "blockquote", String(source.evidence || ""));
          try {
            const url = new URL(source.url);
            if (url.protocol !== "https:" || url.username || url.password) continue;
            const link = text(evidence, "a", source.title || url.hostname);
            link.href = url.href; link.target = "_blank"; link.rel = "noopener noreferrer";
          } catch (_) { /* Invalid source URLs are never links. */ }
          if (source.retrieved_at) text(evidence, "p", "Retrieved: " + String(source.retrieved_at), "small muted");
        }
      }
    }
    for (const turn of data.transcript.turns) {
      const n = text(turns, "div", "", "transcript-turn " + turn.role);
      n.dataset.index = turn.index;
      text(n, "small", turn.role === "caller" ? "CALLER" : "AI ASSISTANT");
      if (turn.offset_seconds != null)
        button(
          n,
          Math.floor(turn.offset_seconds / 60) +
            ":" +
            String(Math.floor(turn.offset_seconds % 60)).padStart(2, "0"),
          () => seekTurn(turn.index),
          "",
        );
      text(n, "p", turn.text);
      if (turn.original_live_text && turn.original_live_text !== turn.text)
        text(n, "p", "Original live caption: " + turn.original_live_text, "small muted");
      if (turn.text_source)
        text(n, "small", "Recognition: " + C.label(turn.text_source), "muted");
      if (turn.status === "fallback")
        text(n, "p", "Dedicated recognition was unavailable for this caption. Verify important details against the recording.", "small muted");
      if (turn.evidence_eligible === false)
        text(n, "p", "This caption arrived late or could not be aligned. It was not used as a new caller decision.", "small muted");
    }
    if (!data.transcript.turns.length)
      text(turns, "p", "No transcript turns available.", "muted");
    setReviewTab(reviewTab);
  }
  async function loadReview() {
    if (!selectedCall) return;
    const id = selectedCall,
      call = workspace?.calls.find((c) => c.request_id === id);
    if (!call) return;
    const signature = JSON.stringify(call);
    if (signature === reviewSignature) return;
    const sequence = ++reviewSequence;
    if (reviewData?.call.request_id !== id) {
      resetAudio();
      $("review-content").hidden = true;
      $("review-empty").hidden = false;
      $("review-empty").textContent = "Loading the saved conversation…";
    }
    try {
      const data = await api("/calls/" + id + "/review");
      if (id !== selectedCall || sequence !== reviewSequence) return;
      reviewSignature = signature;
      reviewData = data;
      renderReview(data);
    } catch (e) {
      if (id === selectedCall) {
        $("review-empty").hidden = false;
        $("review-empty").textContent = e.message;
        reviewSignature = "";
      }
    }
  }
  function clearImport() {
    importPreview = null;
    $("demo-import-results").replaceChildren();
    $("demo-import-permission").checked = false;
    controls();
  }
  function showDialog(id) {
    if (!current) {
      setView("settings");
      notice("Save and prepare a campaign before adding contacts.");
      return;
    }
    const previous = $(id).querySelector(".dialog-notice");
    if (previous) previous.hidden = true;
    $(id).showModal();
  }
  $("demo-config").onsubmit = (e) => {
    e.preventDefault();
    action(async () => {
      const config = value();
      $("settings-state").textContent = "Saving settings…";
      current = current
        ? JSON.stringify(config) === JSON.stringify(current.config)
          ? current
          : await api("/campaigns/" + current.campaign_id, "PUT", {
              ...config,
              expected_revision: current.revision,
            })
        : await api("/campaigns", "POST", config);
      await loadCampaigns();
      $("demo-campaign").value = current.campaign_id;
      await loadWorkspace(true);
      $("settings-state").textContent = "Saved. Preparing the assistant…";
      try {
        current = await api(
          "/campaigns/" + current.campaign_id + "/prepare",
          "POST",
        );
        await loadWorkspace(true);
        notice(
          "Campaign saved and prepared. You can place a call from the call desk.",
        );
      } catch (error) {
        notice(
          "Settings saved, but preparation failed: " + error.message,
          true,
        );
      }
    });
  };
  form.oninput = (event) => {
    if (event.target.id === "ethiopian-date") {
      try {
        C.localDateParts(event.target.value);
        event.target.setCustomValidity("");
        $("ethiopian-date-hint").textContent = C.ethiopianDateLabel(
          form.elements.training_date.value,
          "ethiopian",
        );
      } catch (error) {
        event.target.setCustomValidity(error.message);
        $("ethiopian-date-hint").textContent = error.message;
      }
    }
    controls();
  };
  $("demo-campaign").onchange = () =>
    action(() => chooseCampaign($("demo-campaign").value));
  $("demo-new").onclick = () =>
    action(async () => {
      await chooseCampaign("");
      setView("settings");
    });
  $("desk-settings").onclick = () => setView("settings");
  document
    .querySelectorAll("[data-view]")
    .forEach((n) => (n.onclick = () => setView(n.dataset.view)));
  document
    .querySelectorAll("[data-review-tab]")
    .forEach((n) => (n.onclick = () => setReviewTab(n.dataset.reviewTab)));
  document
    .querySelectorAll("[data-close]")
    .forEach((n) => (n.onclick = () => $(n.dataset.close).close()));
  $("contact-search").oninput = renderContacts;
  $("contact-filter").onchange = renderContacts;
  $("history-search").oninput = () => {historyPage=0; renderCalls();};
  $("history-page-size").onchange = () => {historyPage=0; renderCalls();};
  for (const [id,delta] of [["history-prev",-1],["history-next",1]]) $(id).onclick = () => {
    historyPage += delta; resetReview(); renderCalls(); $("demo-calls").scrollTop=0;
  };
  scheduleConsole = window.createRecruitmentSchedules({api, action, notice, confirm:UI.confirm, showSchedules:()=>setView("schedules"),
    context: () => ({campaign: current, dirty: dirty(), lead: selected(), pool: selectedPool,
      device: selectedDevice, deviceLabel: $("caller-device").selectedOptions[0]?.textContent}),
    openCall: async (campaignId, requestId) => {
      if (current?.campaign_id !== campaignId) await chooseCampaign(campaignId);
      selectedCall = requestId; $("history-search").value=""; renderCalls(true); setView("history"); await loadReview();
    }});
  intelligenceConsole = window.createRecruitmentIntelligence({api,action,notice,download,
    context:()=>({campaign:current,view,navigate:setView,devices:connection?.devices||[]}),
    openCallback:task=>scheduleConsole.openCallback(task),
    openCall:async requestId=>{selectedCall=requestId;$("history-search").value="";renderCalls(true);setView("history");await loadReview();}});
  trainingConsole = window.createTrainingIntelligence({api,action,notice,download,request,confirm:UI.confirm,
    context:()=>({campaign:current,view,navigate:setView}),
    openCall:async requestId=>{selectedCall=requestId;$("history-search").value="";renderCalls(true);setView("history");await loadReview();}});
  $("demo-refresh-connection").onclick = refreshConnection;
  $("caller-pool").onchange = () => {
    selectedPool = $("caller-pool").value; selectedDevice = "";
    connection = null; controls(); refreshConnection();
  };
  $("caller-device").onchange = () => {selectedDevice = $("caller-device").value; controls();};
  $("call-dialog").addEventListener("close", () => {confirmedSelection = null; controls();});
  function openContact(lead = null) {
    editingLead = lead?.lead_id || "";
    leadForm.reset();
    leadForm.elements.name.value = lead?.name || "";
    leadForm.elements.phone_number.value = lead?.phone_number || "";
    leadForm.elements.phone_number.readOnly = !!lead;
    leadForm.elements.contact_source.value =
      lead?.contact_source || current?.config.contact_source || "";
    leadForm.elements.contact_permission.checked = !!lead?.contact_permission;
    $("contact-dialog-title").textContent = lead
      ? "Edit contact details"
      : "Add a contact";
    leadForm.querySelector('button[type="submit"]').textContent = lead
      ? "Save contact"
      : "Add contact";
    showDialog("add-dialog");
  }
  $("open-add").onclick = () => openContact();
  $("open-import").onclick = () => showDialog("import-dialog");
  leadForm.onsubmit = (e) => {
    e.preventDefault();
    action(async () => {
      const result = await api(
        "/campaigns/" +
          current.campaign_id +
          "/leads" +
          (editingLead ? "/" + editingLead : ""),
        editingLead ? "PUT" : "POST",
        {
          name: leadForm.elements.name.value,
          phone_number: C.phone(leadForm.elements.phone_number.value),
          contact_source: leadForm.elements.contact_source.value,
          contact_permission: leadForm.elements.contact_permission.checked,
        },
      );
      selectedLead = result.lead_id;
      leadForm.reset();
      leadForm.elements.contact_source.value = current.config.contact_source;
      $("add-dialog").close();
      await loadWorkspace();
      notice(
        editingLead
          ? "Contact updated. Previous call details are preserved."
          : "Contact added. Review the details before calling.",
      );
      editingLead = "";
    });
  };
  $("demo-import-file").onchange = clearImport;
  $("demo-import-permission").onchange = controls;
  $("demo-import-source").oninput = controls;
  $("demo-import").onsubmit = (e) => {
    e.preventDefault();
    action(async () => {
      clearImport();
      const file = $("demo-import-file").files[0];
      if (
        !file ||
        !file.name.toLowerCase().endsWith(".xlsx") ||
        file.size > 2 * 1024 * 1024
      )
        throw Error("Choose an .xlsx spreadsheet no larger than 2 MB.");
      const result = await api(
        "/campaigns/" + current.campaign_id + "/leads/import/preview",
        "POST",
        file,
        true,
      );
      importPreview = { ...result, campaignId: current.campaign_id };
      const target = $("demo-import-results");
      text(
        target,
        "p",
        result.valid +
          " contacts ready; " +
          (result.total - result.valid) +
          " skipped or invalid.",
      );
      const table = text(target, "table", "");
      for (const row of result.rows) {
        const tr = text(table, "tr", "");
        for (const v of [row.row, row.name, row.phone_number, row.message])
          text(tr, "td", v);
      }
    });
  };
  $("demo-import-confirm").onclick = () =>
    action(async () => {
      if (
        !importPreview?.valid ||
        importPreview.campaignId !== current.campaign_id ||
        !$("demo-import-permission").checked
      )
        throw Error("Preview the list and confirm permission first.");
      const result = await api(
        "/campaigns/" + current.campaign_id + "/leads/import",
        "POST",
        {
          contacts: importPreview.rows
            .filter((r) => r.status === "valid")
            .map(({ name, phone_number }) => ({ name, phone_number })),
          contact_source: $("demo-import-source").value.trim(),
          contact_permission: true,
        },
      );
      clearImport();
      $("import-dialog").close();
      await loadWorkspace();
      notice(result.imported + " contacts imported. No calls placed.");
    });
  $("demo-call").onclick = () =>
    action(async () => {
      await refreshConnection();
      const reason = C.block({
        connection,
        gatewayId: selectedDevice,
        campaign: current,
        dirty: dirty(),
        lead: selected(),
        calls: workspace.calls,
      });
      if (reason) throw Error(reason);
      const target = $("confirmation-details");
      target.replaceChildren();
      text(target, "h3", selected().name);
      text(target, "p", selected().phone_number);
      details(target, [
        ["Call from", selectedDevice ? connection.devices.find(d => d.id === selectedDevice).label : "Automatic — any available phone"],
        ["Gateway pool", connection.groups.find(g => g.id === selectedPool)?.name],
        ["Contact source", selected().contact_source],
        ...training(current.config),
      ]);
      if (
        workspace.calls.some(
          (c) =>
            c.lead_id === selectedLead && c.result_state === "needs_review",
        )
      )
        text(
          target,
          "p",
          "A previous call needs review. Check that no stop request was missed before placing another call.",
          "callout",
        );
      confirmedSelection = {campaignId: current.campaign_id, leadId: selectedLead,
        gateway_group_id: selectedPool, gateway_id: selectedDevice};
      $("call-dialog").showModal(); controls();
    });
  $("confirm-call").onclick = () =>
    action(async () => {
      const selection = confirmedSelection;
      if (!selection || selection.campaignId !== current?.campaign_id || selection.leadId !== selectedLead ||
          selection.gateway_group_id !== selectedPool || selection.gateway_id !== selectedDevice)
        throw Error("Call details changed. Close this confirmation and review again.");
      await refreshConnection();
      const reason = C.block({
        connection,
        gatewayId: selection.gateway_id,
        campaign: current,
        dirty: dirty(),
        lead: selected(),
        calls: workspace.calls,
      });
      if (reason) throw Error(reason);
      const lead = selected();
      let intention = intentions.get(lead.lead_id);
      const route = {gateway_id: selection.gateway_id, gateway_group_id: selection.gateway_group_id};
      if (intention && JSON.stringify(intention.route) !== JSON.stringify(route))
        throw Error("An earlier submission used another device. Check its status before changing the caller.");
      if (!intention) {
        intention = {id: crypto.randomUUID(), route};
        intentions.set(lead.lead_id, intention);
      }
      const call = await api(
        "/campaigns/" +
          current.campaign_id +
          "/leads/" +
          lead.lead_id +
          "/call",
        "POST",
        { request_id: intention.id, confirmed: true, ...route },
      );
      intentions.delete(lead.lead_id);
      $("call-dialog").close();
      selectedCall = call.request_id;
      await loadWorkspace();
      await refreshConnection();
      notice(call.status === "submission_unknown" ? "Submission uncertain. Check the original submission in Active calls; do not redial."
        : call.status === "rejected" ? call.error
        : "Call submitted. Follow it in Active calls or choose another available phone.",
        ["submission_unknown", "rejected"].includes(call.status));
    });
  $("export-results").onclick = () =>
    download(
      "/campaigns/" + current.campaign_id + "/export",
      "recruitment-results.csv",
    );
  $("download-audio").onclick = () =>
    download(
      "/calls/" + selectedCall + "/audio?download=true",
      "conversation-" + selectedCall + ".wav",
    );
  $("download-transcript").onclick = () =>
    download(
      "/calls/" + selectedCall + "/transcript?format=txt",
      "transcript-" + selectedCall + ".txt",
    );
  $("download-json").onclick = () =>
    download(
      "/calls/" + selectedCall + "/transcript",
      "transcript-" + selectedCall + ".json",
    );
  $("review-audio").onerror = () => {
    audioCall = "";
    $("audio-state").textContent =
      "Saved audio is unavailable, still processing, or has expired. Refresh this review to try again.";
  };
  async function open() {
    defaults = await api("/defaults");
    $("demo-access").hidden = true;
    $("demo-workspace").hidden = false;
    await refreshConnection();
    const campaigns = await loadCampaigns();
    const saved =
      campaigns.find(c => c.config.purpose === "post_orientation_sales_training" &&
        c.config.name === "BeSingularity — Post-orientation training test") ||
      campaigns.find(
        (c) => c.config.purpose === "recruitment" && c.assistant_id,
      ) || campaigns.find((c) => c.config.purpose === "recruitment") ||
      campaigns.find(c=>c.config.purpose==="post_orientation_sales_training") || campaigns[0];
    if (saved) {
      current = { campaign_id: saved.campaign_id, config: saved.config };
      $("demo-campaign").value = saved.campaign_id;
      await loadWorkspace(true);
    } else {
      edit({
        ...defaults.config,
        training_location: "",
        training_date: "",
        contact_source: "",
      });
      renderContacts();
      renderCalls();
      renderSelected();
      setView("settings");
    }
  }
  $("demo-access").onsubmit = async (e) => {
    e.preventDefault();
    token = $("demo-token").value;
    try {
      await open();
      $("demo-token").value = "";
    } catch (error) {
      token = "";
      notice(error.message, true);
    }
  };
  if ($("demo-lock")) $("demo-lock").onclick = () => location.reload();
  if (companyId)
    (async () => {
      try {
        const response = await fetch("/api/company-auth/session", {
          credentials: "same-origin",
          cache: "no-store",
        });
        if (!response.ok) {
          location.replace("/login");
          return;
        }
        const session = await response.json();
        if (session.must_change_password) {
          location.replace("/login");
          return;
        }
        if (session.company_id !== companyId) {
          location.replace("/login?switch=1");
          return;
        }
        csrf = session.csrf_token;
        $("workspace-title").textContent =
          session.company_name + " / Recruitment";
        await open();
      } catch (e) {
        notice(e.message, true);
      }
    })();
  if ($("company-logout"))
    $("company-logout").onclick = async () => {
      const response = await fetch("/api/company-auth/logout", {
        method: "POST",
        credentials: "same-origin",
        headers: { "X-CSRF-Token": csrf },
      });
      if (response.ok) location.replace("/login");
      else notice("Sign out failed. Please try again.", true);
    };
  setInterval(async () => {
    if (!defaults || busy || polling) return;
    polling = true;
    try {
      await refreshConnection();
      await refreshActiveCalls();
      const id = current?.campaign_id;
      const updates = await Promise.allSettled(activeCalls.filter(call => call.provider_call_id)
        .map(call => api("/calls/" + call.request_id + "/sync", "POST")));
      await refreshActiveCalls();
      if (updates.some(r => r.status === "rejected"))
        $("active-calls-status").textContent += " Some calls could not refresh; other calls continue updating.";
      if (!id) { $("live-update-status").hidden = true; return; }
      if (!busy && current?.campaign_id === id) await loadWorkspace();
      $("live-update-status").hidden = true;
    } catch (e) {
      $("live-update-status").textContent = "Live updates interrupted. Reconnecting…";
      $("live-update-status").hidden = false;
    } finally {
      polling = false;
    }
  }, 5000);
})();
