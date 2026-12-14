/* Shared, deterministic console rules. No network calls or credentials. */
(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  else root.Recruitment = api;
})(typeof globalThis === "object" ? globalThis : this, function () {
  "use strict";
  const label = (value) =>
    ({
      unknown: "Not established",
      not_asked: "Not asked",
      unspecified: "Not specified",
      yes: "Yes",
      no: "No",
      confirmed: "Confirmed",
      wrong_person: "Wrong person",
      interested: "Interested",
      not_interested: "Not interested",
      callback_requested: "Callback requested",
      stop_requested: "Stopped",
      incomplete: "Incomplete",
      full_time: "Full time",
      part_time: "Part time",
      undecided: "Undecided",
      offered: "Invitation offered",
      not_offered: "Not offered",
      needs_review: "Needs review",
      ready: "Analysis ready",
      pending: "Analysis pending",
      not_available: "Analysis unavailable",
      queued: "Queued",
      completed: "Completed",
      failed: "Failed",
      cancelled: "Cancelled",
      rejected: "Rejected",
      dialing: "Dialing",
      dispatching: "Connecting",
      not_answered: "Not answered",
      retry_wait: "Retry scheduled",
      rate_wait: "Waiting for capacity",
      in_progress: "Connected",
      processing: "Processing",
      submitting: "Submitting",
      submission_unknown: "Submission uncertain",
    })[value] || String(value || "Not established").replaceAll("_", " ");
  function phone(value) {
    let v = value.replace(/[\s()-]/g, "");
    if (/^0[79]\d{8}$/.test(v)) v = "+251" + v.slice(1);
    if (!/^\+[1-9]\d{6,14}$/.test(v))
      throw Error(
        "Use 09… / 07… for Ethiopia, or a number with +country code.",
      );
    return v;
  }
  function today() {
    return new Intl.DateTimeFormat("en-CA", {
      timeZone: "Africa/Addis_Ababa",
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
    }).format(new Date());
  }
  const ethiopianMonths = [
    "መስከረም",
    "ጥቅምት",
    "ኅዳር",
    "ታኅሣሥ",
    "ጥር",
    "የካቲት",
    "መጋቢት",
    "ሚያዝያ",
    "ግንቦት",
    "ሰኔ",
    "ሐምሌ",
    "ነሐሴ",
    "ጳጉሜን",
  ];
  function ethiopianParts(value) {
    const instant = new Date(value + "T00:00:00Z");
    if (
      !/^\d{4}-\d{2}-\d{2}$/.test(value) ||
      !Number.isFinite(instant.getTime()) ||
      instant.toISOString().slice(0, 10) !== value
    )
      throw Error("Use a valid training date.");
    const days = Math.round(instant.getTime() / 86400000) + 2440588 - 1723856;
    const cycles = Math.floor(days / 1461),
      remainder = days - cycles * 1461;
    const year =
      cycles * 4 + Math.floor(remainder / 365) - Math.floor(remainder / 1460);
    const dayOfYear = remainder === 1460 ? 365 : remainder % 365;
    return [year, Math.floor(dayOfYear / 30) + 1, (dayOfYear % 30) + 1];
  }
  function ethiopianDateInput(value) {
    if (!value) return "";
    return ethiopianParts(value)
      .map((part, index) => String(part).padStart(index ? 2 : 4, "0"))
      .join("-");
  }
  function ethiopianDateLabel(value, calendar = "gregorian") {
    if (!value) return "Not supplied";
    if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) return value;
    const [year, month, day] =
      calendar === "ethiopian" ? localDateParts(value) : ethiopianParts(value);
    return `${ethiopianMonths[month - 1]} ${day}፣ ${year} ዓ.ም.`;
  }
  function localDateParts(value) {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(value))
      throw Error("Use Ethiopian YYYY-MM-DD, for example 2019-04-06.");
    const [year, month, day] = value.split("-").map(Number);
    const maximum = month === 13 ? (year % 4 === 3 ? 6 : 5) : 30;
    if (year < 1 || month < 1 || month > 13 || day < 1 || day > maximum)
      throw Error("Use a valid Ethiopian date; Pagume has five or six days.");
    return [year, month, day];
  }
  function gregorianFromEthiopian(value) {
    const [year, month, day] = localDateParts(value);
    const jd =
      1723856 + 365 * year + Math.floor(year / 4) + 30 * (month - 1) + day - 1;
    const output = new Date((jd - 2440588) * 86400000).toISOString();
    if (output[0] === "+" || output[0] === "-")
      throw Error("The training date is outside the supported range.");
    return output.slice(0, 10);
  }
  function pastOrientation(config) {
    if (!config.training_date) return false;
    if (config.training_calendar !== "ethiopian")
      return config.training_date < today();
    localDateParts(config.training_date);
    // Read today's Ethiopian date directly; entered schedules never change calendar.
    const parts = new Intl.DateTimeFormat("en-u-ca-ethiopic", {
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
      timeZone: "Africa/Addis_Ababa",
    }).formatToParts(new Date());
    const get = (key) => parts.find((p) => p.type === key).value;
    return (
      config.training_date <
      `${get("year").padStart(4, "0")}-${get("month").padStart(2, "0")}-${get("day").padStart(2, "0")}`
    );
  }
  function warnings(config) {
    if (!config) return [];
    const out = [];
    if (config.purpose === "post_orientation_sales_training") {
      if (!config.training_start_date_iso) out.push("Set the actual training start date.");
      if (!config.training_day_period_confirmed) out.push("Confirm 3:00 Ethiopian daytime = 09:00 EAT.");
      return out;
    }
    try {
      if (pastOrientation(config))
        out.push(
          "The training date is in the past. Choose the actual upcoming date.",
        );
    } catch (error) {
      out.push(error.message);
    }
    if (
      /sample|replace truthfully|___/i.test(
        config.training_location + " " + config.contact_source,
      )
    )
      out.push(
        "Replace sample location and contact-source wording with actual details.",
      );
    return out;
  }
  function latest(calls, leadId) {
    return calls.find((c) => c.lead_id === leadId);
  }
  function block({ busy, connection, campaign, dirty, lead, calls = [], gatewayId = "" }) {
    if (busy) return "Finishing the current action…";
    if (!campaign)
      return "Set up and prepare your campaign in Campaign settings.";
    if (!["recruitment", "post_orientation_sales_training"].includes(campaign.config.purpose))
      return "Select a recruitment campaign in Campaign settings.";
    if (campaign.archived) return "Select an active campaign.";
    if (dirty)
      return "You have unsaved settings. Save and prepare the campaign first.";
    if (!campaign.assistant_id)
      return "Save and prepare your campaign in Campaign settings.";
    if (gatewayId) {
      const device = connection?.devices?.find((d) => d.id === gatewayId);
      if (!device || device.status !== "idle")
        return "Selected caller device is busy, offline, or unavailable. Choose an available phone.";
    }
    if (connection?.status !== "ready")
      return connection?.status === "busy"
        ? "All phones in this pool are busy. Choose another pool or wait for a call to finish."
        : "No available phone in this pool. Connect and arm TeleExpert, then refresh.";
    if (!lead) return "Select a contact to review the call.";
    if (lead.do_not_contact || !lead.contact_permission)
      return "This contact is not eligible to call.";
    if (calls.some((c) => c.lead_id === lead.lead_id && c.outstanding))
      return "This contact has an outstanding call. Check its history first.";
    if (pastOrientation(campaign.config))
      return "Update the training date before calling.";
    if (!lead.name?.trim())
      return "Add a recipient name so the agent can confirm who answered.";
    if (
      /sample|replace truthfully|___/i.test(
        lead.contact_source + " " + campaign.config.training_location,
      )
    )
      return "Replace sample contact-source or location wording before calling.";
    return "";
  }
  function stats(leads, calls) {
    const last = leads.map((l) => latest(calls, l.lead_id)).filter(Boolean);
    return [
      ["Contacts", leads.length],
      [
        "Interested contacts",
        last.filter(
          (c) =>
            c.result_state === "ready" && c.result?.outcome === "interested",
        ).length,
      ],
      [
        "Need review / follow-up",
        last.filter(
          (c) =>
            c.result_state === "needs_review" ||
            c.result?.callback_request,
        ).length,
      ],
      ["Calls placed", calls.length],
    ];
  }
  function paginate(items, requestedPage = 0, requestedSize = 10) {
    const size = Number.isFinite(requestedSize) && requestedSize > 0 ? Math.max(1, Math.min(50, Math.floor(requestedSize))) : 10;
    const pages = Math.max(1, Math.ceil(items.length / size));
    const page = Math.min(pages - 1, Math.max(0, Math.floor(Number(requestedPage)) || 0));
    const start = page * size;
    return {items: items.slice(start, start + size), page, pages, total: items.length,
      first: items.length ? start + 1 : 0, last: Math.min(start + size, items.length)};
  }
  return {
    paginate,
    label,
    phone,
    today,
    warnings,
    latest,
    block,
    stats,
    localDateParts,
    pastOrientation,
    ethiopianDateInput,
    ethiopianDateLabel,
    gregorianFromEthiopian,
  };
});
