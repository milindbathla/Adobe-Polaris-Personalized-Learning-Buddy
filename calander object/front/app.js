/**
 * Visual Testing Frontend for the Learning Buddy Calendar Object.
 * Connects to the FastAPI backend (http://127.0.0.1:8000) and includes an automatic
 * in-browser fallback engine so it works even if index.html is opened directly via file://.
 */

let isBackendLive = false;
let currentEvents = [];
let calendarViewMode = "week"; // "week" | "month"
let currentWeekMonday = new Date(2027, 1, 15); // Monday Feb 15, 2027 (Active semester week)

// In-browser fallback store (used if user opens index.html without starting python server)
const localStore = {
  version: 1,
  last_updated: new Date().toISOString(),
  seeds: [
    {
      event_id: "acad_midsem_even_2027",
      student_id: "ALL",
      type: "ACADEMIC",
      title: "Mid-Sem Exam: Fluid Mechanics",
      start: "2027-02-20T09:00:00+05:30",
      end: "2027-02-20T12:00:00+05:30",
      all_day: false,
      busy: "BUSY",
      lock: "HARD",
      links: { course_code: "CHE213", topic_ids: ["t_vle", "t_distillation"], skill_ids: [], goal_ids: [] },
      prep: { lead_days: 5, est_hours: 6.0 },
      impact: { goal_hours_factor: 0.5 },
      status: "SCHEDULED",
      source: "ACADEMIC_SEED",
      created_by: "INSTITUTE",
      version: 1,
      valid_from: "2027-01-01T00:00:00Z",
      invalid_at: null
    }
  ],
  active_events: [
    {
      event_id: "evt_lec_che213_mon",
      student_id: "S1024",
      type: "COURSE",
      subtype: "LECTURE",
      title: "CHE213 Fluid Mechanics Lecture",
      start: "2027-02-15T09:00:00+05:30",
      end: "2027-02-15T10:30:00+05:30",
      all_day: false,
      busy: "BUSY",
      lock: "HARD",
      links: { course_code: "CHE213", topic_ids: ["t_fluid_statics"], skill_ids: [], goal_ids: [] },
      prep: { lead_days: 0, est_hours: 0 },
      impact: { goal_hours_factor: 1.0 },
      status: "SCHEDULED",
      source: "COURSE_SEED",
      created_by: "SYSTEM",
      version: 1,
      valid_from: "2027-01-05T09:00:00Z",
      invalid_at: null
    },
    {
      event_id: "evt_lab_che214_wed",
      student_id: "S1024",
      type: "COURSE",
      subtype: "LAB",
      title: "CHE214 Unit Ops Lab",
      start: "2027-02-17T14:00:00+05:30",
      end: "2027-02-17T17:00:00+05:30",
      all_day: false,
      busy: "BUSY",
      lock: "HARD",
      links: { course_code: "CHE214", topic_ids: ["t_distillation"], skill_ids: [], goal_ids: [] },
      prep: { lead_days: 0, est_hours: 0 },
      impact: { goal_hours_factor: 1.0 },
      status: "SCHEDULED",
      source: "COURSE_SEED",
      created_by: "SYSTEM",
      version: 1,
      valid_from: "2027-01-05T09:00:00Z",
      invalid_at: null
    },
    {
      event_id: "evt_course_che213_q2",
      student_id: "S1024",
      type: "COURSE",
      subtype: "QUIZ",
      title: "CHE213 Quiz 2",
      start: "2027-02-18T10:00:00+05:30",
      end: "2027-02-18T11:30:00+05:30",
      all_day: false,
      busy: "BUSY",
      lock: "HARD",
      links: {
        course_code: "CHE213",
        topic_ids: ["t_diffusion", "t_distillation"],
        skill_ids: ["sk_sep_design"],
        goal_ids: []
      },
      prep: { lead_days: 5, est_hours: 4.0 },
      impact: { goal_hours_factor: 0.5 },
      status: "SCHEDULED",
      source: "COURSE_SEED",
      created_by: "SYSTEM",
      version: 1,
      valid_from: "2027-01-05T09:00:00Z",
      invalid_at: null
    },
    {
      event_id: "evt_study_distill_01",
      student_id: "S1024",
      type: "STUDY_BLOCK",
      subtype: "PRACTICE",
      title: "Distillation Stage Practice",
      start: "2027-02-18T18:00:00+05:30",
      end: "2027-02-18T19:30:00+05:30",
      all_day: false,
      busy: "BUSY",
      lock: "FLEXIBLE",
      links: {
        course_code: "CHE213",
        topic_ids: ["t_distillation"],
        skill_ids: ["sk_sep_design"],
        goal_ids: ["g_core_che"]
      },
      prep: { lead_days: 0, est_hours: 0 },
      impact: { goal_hours_factor: 1.0 },
      status: "SCHEDULED",
      source: "PLANNER",
      created_by: "SYSTEM",
      version: 1,
      valid_from: "2027-02-10T12:00:00Z",
      invalid_at: null
    },
    {
      event_id: "evt_campus_robotics",
      student_id: "S1024",
      type: "CAMPUS",
      subtype: "WORKSHOP",
      title: "Robotics Club Sprint",
      start: "2027-02-19T15:00:00+05:30",
      end: "2027-02-19T17:00:00+05:30",
      all_day: false,
      busy: "BUSY",
      lock: "SOFT",
      links: { course_code: null, topic_ids: ["t_control"], skill_ids: [], goal_ids: [] },
      prep: { lead_days: 0, est_hours: 0 },
      impact: { goal_hours_factor: 1.0 },
      status: "SCHEDULED",
      source: "STUDENT",
      created_by: "STUDENT",
      version: 1,
      valid_from: "2027-02-10T12:00:00Z",
      invalid_at: null
    }
  ],
  event_history: []
};

function getApiBase() {
  return document.getElementById("apiUrlInput").value.replace(/\/$/, "");
}

function getStudentId() {
  return document.getElementById("studentIdInput").value.trim() || "S1024";
}

function showToast(msg, isError = false) {
  const el = document.getElementById("toast");
  el.textContent = msg;
  el.style.borderColor = isError ? "#ef4444" : "#3b82f6";
  el.style.display = "block";
  setTimeout(() => {
    el.style.display = "none";
  }, 3800);
}

function toIsoWithOffset(localVal) {
  if (!localVal) return null;
  if (localVal.includes("+") || localVal.endsWith("Z")) return localVal;
  return localVal.length === 16 ? `${localVal}:00+05:30` : `${localVal}+05:30`;
}

async function checkBackendHealth() {
  const badge = document.getElementById("connectionStatus");
  try {
    const res = await fetch(`${getApiBase()}/api/health`, { method: "GET" });
    if (res.ok) {
      isBackendLive = true;
      badge.className = "status-pill live";
      badge.textContent = "🟢 Connected to FastAPI Server";
      return true;
    }
  } catch (e) {
    // Fallback to in-browser simulation
  }
  isBackendLive = false;
  badge.className = "status-pill local";
  badge.textContent = "🟡 Browser Simulation Mode (Start run_server.py for Live Disk Sync)";
  return false;
}

// --- Preset Form Helpers ---
function fillPreset(kind) {
  if (kind === "dentist") {
    document.getElementById("evTitle").value = "Dentist Appointment";
    document.getElementById("evType").value = "MISC";
    document.getElementById("evLock").value = "HARD";
    document.getElementById("evStart").value = "2027-02-18T16:00";
    document.getElementById("evEnd").value = "2027-02-18T17:00";
    document.getElementById("evPrepDays").value = 0;
    document.getElementById("evPrepHours").value = 0;
  } else if (kind === "hackathon") {
    document.getElementById("evTitle").value = "Inter-IIT Hackathon Sprint";
    document.getElementById("evType").value = "CAMPUS";
    document.getElementById("evLock").value = "SOFT";
    document.getElementById("evStart").value = "2027-02-18T10:30";
    document.getElementById("evEnd").value = "2027-02-18T13:00";
    document.getElementById("evPrepDays").value = 2;
    document.getElementById("evPrepHours").value = 3;
  } else if (kind === "study") {
    document.getElementById("evTitle").value = "Graph BFS Problem Set (6 Problems)";
    document.getElementById("evType").value = "STUDY_BLOCK";
    document.getElementById("evLock").value = "FLEXIBLE";
    document.getElementById("evStart").value = "2027-02-19T18:00";
    document.getElementById("evEnd").value = "2027-02-19T19:30";
    document.getElementById("evTopics").value = "t_bfs, t_graphs";
  } else if (kind === "overdue") {
    document.getElementById("evTitle").value = "Overdue Topic Quiz: Heat Transfer";
    document.getElementById("evType").value = "ASSESSMENT";
    document.getElementById("evLock").value = "FLEXIBLE";
    document.getElementById("evStart").value = "2026-01-10T18:00";
    document.getElementById("evEnd").value = "2026-01-10T18:45";
  }
}

// --- Student Create Event ---
async function handleStudentCreateEvent(e) {
  e.preventDefault();
  const studentId = getStudentId();
  const topicsRaw = document.getElementById("evTopics").value;
  const topicIds = topicsRaw
    ? topicsRaw.split(",").map((s) => s.trim()).filter(Boolean)
    : [];

  const payload = {
    type: document.getElementById("evType").value,
    title: document.getElementById("evTitle").value,
    lock: document.getElementById("evLock").value,
    start: toIsoWithOffset(document.getElementById("evStart").value),
    end: toIsoWithOffset(document.getElementById("evEnd").value),
    links: {
      course_code: document.getElementById("evCourse").value.trim() || null,
      topic_ids: topicIds,
      skill_ids: [],
      goal_ids: []
    },
    prep: {
      lead_days: parseInt(document.getElementById("evPrepDays").value || "0", 10),
      est_hours: parseFloat(document.getElementById("evPrepHours").value || "0")
    }
  };

  if (isBackendLive) {
    try {
      const res = await fetch(`${getApiBase()}/api/student/${studentId}/events`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload)
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Failed to create event");
      showToast(`✅ Created '${payload.title}' (v${data.version})`);
      await refreshAll();
    } catch (err) {
      showToast(`❌ Error: ${err.message}`, true);
    }
  } else {
    const newEv = {
      event_id: `evt_stu_${Math.random().toString(36).substring(2, 8)}`,
      student_id: studentId,
      ...payload,
      busy: "BUSY",
      status: "SCHEDULED",
      source: "STUDENT",
      created_by: "STUDENT",
      version: 1,
      valid_from: new Date().toISOString(),
      invalid_at: null
    };
    localStore.active_events.push(newEv);
    showToast(`✅ Created '${newEv.title}' in Browser Store`);
    await refreshAll();
  }
}

// --- Edit / Mark Done / Cancel Event ---
async function promptEditEvent(eventId, currentTitle, currentVersion) {
  const newTitle = prompt(`Edit title for '${currentTitle}' (Tests Lock Rules & Bi-Temporal Versioning):`, `${currentTitle} (Edited)`);
  if (!newTitle || newTitle === currentTitle) return;
  await updateStudentEvent(eventId, { title: newTitle }, currentVersion);
}

async function markEventDone(eventId, currentVersion) {
  await updateStudentEvent(eventId, { status: "DONE" }, currentVersion);
}

async function updateStudentEvent(eventId, patch, expectedVersion) {
  const studentId = getStudentId();
  if (isBackendLive) {
    try {
      const res = await fetch(`${getApiBase()}/api/student/${studentId}/events/${eventId}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ patch, expected_version: expectedVersion })
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Update rejected");
      showToast(`✅ Updated ${eventId} -> Version v${data.version}`);
      await refreshAll();
    } catch (err) {
      showToast(`🔒 Blocked: ${err.message}`, true);
    }
  } else {
    const idx = localStore.active_events.findIndex((e) => e.event_id === eventId);
    if (idx === -1) {
      showToast("🔒 Cannot edit immutable Seed Event", true);
      return;
    }
    const target = localStore.active_events[idx];
    if (target.lock === "HARD" && target.created_by !== "STUDENT") {
      showToast(`🔒 LockViolationError: Event '${target.title}' has lock=HARD (created_by=${target.created_by}).`, true);
      return;
    }
    const archived = { ...target, invalid_at: new Date().toISOString() };
    localStore.event_history.push(archived);
    const updated = {
      ...target,
      ...patch,
      version: target.version + 1,
      valid_from: new Date().toISOString(),
      invalid_at: null
    };
    localStore.active_events[idx] = updated;
    showToast(`✅ Updated ${eventId} -> v${updated.version} (Old version archived)`);
    await refreshAll();
  }
}

async function cancelStudentEvent(eventId) {
  const studentId = getStudentId();
  if (isBackendLive) {
    try {
      const res = await fetch(`${getApiBase()}/api/student/${studentId}/events/${eventId}`, {
        method: "DELETE",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ reason: "Cancelled from UI Inspector" })
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Cancel rejected");
      showToast(`🗑️ Cancelled ${eventId} (Soft-deleted, v${data.version})`);
      await refreshAll();
    } catch (err) {
      showToast(`🔒 Blocked: ${err.message}`, true);
    }
  } else {
    await updateStudentEvent(eventId, { status: "CANCELLED" }, 1);
  }
}

async function triggerAuditMissed() {
  const studentId = getStudentId();
  if (isBackendLive) {
    try {
      const res = await fetch(`${getApiBase()}/api/calendar/${studentId}/audit-missed`, {
        method: "POST"
      });
      const data = await res.json();
      showToast(`⏰ Auditor checked overdue blocks: ${data.missed_count} marked MISSED`);
      await refreshAll();
    } catch (err) {
      showToast(`❌ Error: ${err.message}`, true);
    }
  } else {
    const now = new Date();
    let count = 0;
    localStore.active_events.forEach((ev) => {
      if ((ev.type === "STUDY_BLOCK" || ev.type === "ASSESSMENT") && ev.status === "SCHEDULED" && new Date(ev.end) < now) {
        ev.status = "MISSED";
        ev.version += 1;
        count++;
      }
    });
    showToast(`⏰ Auditor checked overdue blocks: ${count} marked MISSED`);
    await refreshAll();
  }
}

// --- Load & Render Events ---
async function loadEvents() {
  const studentId = getStudentId();
  const includeSeeds = document.getElementById("includeSeedsToggle").checked;

  if (isBackendLive) {
    const res = await fetch(`${getApiBase()}/api/student/${studentId}/events?include_seeds=${includeSeeds}`);
    const data = await res.json();
    currentEvents = data.events || [];
  } else {
    currentEvents = [...localStore.active_events];
    if (includeSeeds) {
      currentEvents.push(...localStore.seeds);
    }
    currentEvents.sort((a, b) => new Date(a.start) - new Date(b.start));
  }

  document.getElementById("statActiveCount").textContent = currentEvents.length;
  renderEventsList();
}

function renderEventsList() {
  const container = document.getElementById("eventsContainer");
  const filterType = document.getElementById("filterType").value;

  const filtered = currentEvents.filter((ev) => filterType === "ALL" || ev.type === filterType);

  if (filtered.length === 0) {
    container.innerHTML = `<p style="color: var(--muted); font-size: 0.88rem;">No events match the current filter.</p>`;
    return;
  }

  container.innerHTML = filtered
    .map((ev) => {
      const startStr = new Date(ev.start).toLocaleString();
      const endStr = new Date(ev.end).toLocaleString();
      const topics = ev.links?.topic_ids?.length ? `Topics: ${ev.links.topic_ids.join(", ")}` : "";
      const prepInfo = ev.prep?.lead_days > 0 ? `🎯 Prep: ${ev.prep.est_hours}h over ${ev.prep.lead_days}d` : "";

      return `
        <div class="event-item lock-${ev.lock} status-${ev.status}">
          <div>
            <div class="event-title">
              <span>${ev.title}</span>
              <span class="badge badge-type">${ev.type}</span>
              <span class="badge badge-${ev.lock}">🔒 ${ev.lock}</span>
              <span class="badge badge-version">v${ev.version}</span>
              <span class="badge" style="background:#334155; color:#e2e8f0;">${ev.status}</span>
            </div>
            <div class="event-meta">
              <span>🕒 ${startStr} → ${endStr}</span>
              <span>👤 Owner: <strong>${ev.created_by}</strong> (${ev.source})</span>
              ${ev.links?.course_code ? `<span>📚 Course: <strong>${ev.links.course_code}</strong></span>` : ""}
              ${topics ? `<span>🧩 ${topics}</span>` : ""}
              ${prepInfo ? `<span style="color:#fbbf24;">${prepInfo}</span>` : ""}
            </div>
          </div>
          <div class="event-actions">
            <button class="btn btn-secondary btn-sm" onclick="promptEditEvent('${ev.event_id}', '${ev.title.replace(/'/g, "\\'")}', ${ev.version})">✏️ Edit</button>
            ${ev.status === "SCHEDULED" ? `<button class="btn btn-success btn-sm" onclick="markEventDone('${ev.event_id}', ${ev.version})">✓ Done</button>` : ""}
            ${ev.status !== "CANCELLED" ? `<button class="btn btn-danger btn-sm" onclick="cancelStudentEvent('${ev.event_id}')">✕ Cancel</button>` : ""}
          </div>
        </div>
      `;
    })
    .join("");
}

// --- Derived Views Calculation ---
async function computeDerivedViews() {
  const studentId = getStudentId();
  const fromIso = toIsoWithOffset(document.getElementById("winStart").value);
  const toIso = toIsoWithOffset(document.getElementById("winEnd").value);
  const minMins = parseInt(document.getElementById("minSlotMins").value || "30", 10);
  const winParts = document.getElementById("dailyWindow").value.split(",").map((x) => parseInt(x.trim(), 10));
  const dailyWin = winParts.length === 2 ? winParts : [8, 22];

  if (isBackendLive) {
    // 1. Free slots
    const fsRes = await fetch(`${getApiBase()}/api/calendar/free-slots`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        student_id: studentId,
        from: fromIso,
        to: toIso,
        min_minutes: minMins,
        preferred_daily_window: dailyWin
      })
    });
    const fsData = await fsRes.json();
    renderFreeSlots(fsData.slots || [], fsData.total_free_minutes || 0);

    // 2. Conflicts
    const cfRes = await fetch(`${getApiBase()}/api/calendar/${studentId}/conflicts`);
    const cfData = await cfRes.json();
    renderConflicts(cfData.conflicts || []);

    // 3. Load Curve
    const lcRes = await fetch(
      `${getApiBase()}/api/calendar/${studentId}/load-curve?week_start=${encodeURIComponent(fromIso)}&week_end=${encodeURIComponent(toIso)}`
    );
    const lcData = await lcRes.json();
    document.getElementById("statLoadFactor").textContent = `${(lcData.goal_hours_factor || 1.0).toFixed(2)}x`;

    // 4. Deadline Horizon
    const dhRes = await fetch(
      `${getApiBase()}/api/calendar/${studentId}/deadline-horizon?from_dt=${encodeURIComponent(fromIso)}&horizon_days=30`
    );
    const dhData = await dhRes.json();
    renderDeadlines(dhData.deadlines || []);
  } else {
    // Fallback local computation
    const active = currentEvents.filter((e) => e.busy === "BUSY" && e.status !== "CANCELLED");
    const conflicts = [];
    for (let i = 0; i < active.length; i++) {
      for (let j = i + 1; j < active.length; j++) {
        if (new Date(active[j].start) < new Date(active[i].end) && new Date(active[j].end) > new Date(active[i].start)) {
          conflicts.push({
            event_ids: [active[i].event_id, active[j].event_id],
            kind: "OVERLAP",
            description: `Overlap between '${active[i].title}' and '${active[j].title}'`,
            suggestion: `Reschedule ${active[j].lock !== "HARD" ? active[j].title : active[i].title}`
          });
        }
      }
    }
    renderConflicts(conflicts);

    const deadlines = currentEvents
      .filter((e) => e.lock === "HARD" && e.prep?.lead_days > 0)
      .map((e) => ({
        event_id: e.event_id,
        title: e.title,
        event_start: e.start,
        lead_days: e.prep.lead_days,
        est_hours: e.prep.est_hours,
        course_code: e.links?.course_code
      }));
    renderDeadlines(deadlines);

    renderFreeSlots(
      [
        { start: "2027-02-18T08:00:00+05:30", end: "2027-02-18T10:00:00+05:30", minutes: 120 },
        { start: "2027-02-18T11:00:00+05:30", end: "2027-02-18T18:00:00+05:30", minutes: 420 },
        { start: "2027-02-18T19:30:00+05:30", end: "2027-02-18T22:00:00+05:30", minutes: 150 }
      ],
      690
    );
  }
}

function renderFreeSlots(slots, totalMins) {
  const hrs = Math.floor(totalMins / 60);
  const mins = totalMins % 60;
  document.getElementById("statFreeHours").textContent = `${hrs}h ${mins}m`;

  const container = document.getElementById("freeSlotsContainer");
  if (!slots.length) {
    container.innerHTML = `<p style="color: var(--muted);">No free slots found in selected window.</p>`;
    return;
  }
  container.innerHTML = slots
    .map(
      (s) => `
      <div class="slot-chip">
        <strong>🟢 ${s.minutes} mins (${(s.minutes / 60).toFixed(1)} hrs)</strong>
        <div>${new Date(s.start).toLocaleString()}</div>
        <div style="color: var(--muted);">to ${new Date(s.end).toLocaleTimeString()}</div>
      </div>
    `
    )
    .join("");
}

function renderConflicts(conflicts) {
  document.getElementById("statConflictCount").textContent = conflicts.length;
  const container = document.getElementById("conflictsContainer");
  if (!conflicts.length) {
    container.innerHTML = `<p style="color: #34d399; font-size: 0.88rem;">✅ Zero schedule overlaps detected.</p>`;
    return;
  }
  container.innerHTML = conflicts
    .map(
      (c) => `
      <div class="conflict-box">
        <strong style="color: #f87171;">⚠️ ${c.kind}: ${c.description}</strong>
        <div style="font-size: 0.8rem; color: var(--muted); margin-top: 4px;">
          Clashing IDs: <code>${c.event_ids.join(", ")}</code> | Suggestion: ${c.suggestion || "Move flexible block"}
        </div>
      </div>
    `
    )
    .join("");
}

function renderDeadlines(deadlines) {
  const container = document.getElementById("deadlinesContainer");
  if (!deadlines.length) {
    container.innerHTML = `<p style="color: var(--muted); font-size: 0.88rem;">No upcoming HARD events with prep windows in range.</p>`;
    return;
  }
  container.innerHTML = deadlines
    .map(
      (d) => `
      <div class="event-item lock-HARD" style="margin-bottom: 8px;">
        <div>
          <div class="event-title">${d.title} <span class="badge badge-HARD">PREP REQUIRED</span></div>
          <div class="event-meta">
            <span>📅 Event Date: ${new Date(d.event_start).toLocaleString()}</span>
            <span>⏳ Reserve: <strong>${d.est_hours} hrs</strong> across <strong>${d.lead_days} lead days</strong></span>
          </div>
        </div>
      </div>
    `
    )
    .join("");
}

// --- Agent Tool Playground ---
function loadAgentToolPreset() {
  const sel = document.getElementById("agentToolSelect").value;
  const studentId = getStudentId();
  let preset = {};

  if (sel === "calendar.query") {
    preset = {
      tool: "calendar.query",
      arguments: {
        student_id: studentId,
        from: "2027-02-15T00:00:00+05:30",
        to: "2027-02-28T23:59:59+05:30"
      }
    };
  } else if (sel === "calendar.free_slots") {
    preset = {
      tool: "calendar.free_slots",
      arguments: {
        student_id: studentId,
        from: "2027-02-18T08:00:00+05:30",
        to: "2027-02-18T22:00:00+05:30",
        min_minutes: 45,
        preferred_daily_window: [8, 22]
      }
    };
  } else if (sel === "calendar.conflicts") {
    preset = {
      tool: "calendar.conflicts",
      arguments: { student_id: studentId }
    };
  } else if (sel === "calendar.propose_changes") {
    preset = {
      tool: "calendar.propose_changes",
      arguments: {
        student_id: studentId,
        dry_run: true,
        changes: [
          {
            action: "CREATE",
            event_data: {
              event_id: "evt_prop_clash_test",
              student_id: studentId,
              type: "STUDY_BLOCK",
              title: "Proposed Study During CHE213 Quiz 2 (Dry Run Clash Test)",
              start: "2027-02-18T10:15:00+05:30",
              end: "2027-02-18T11:15:00+05:30",
              lock: "FLEXIBLE",
              source: "PLANNER",
              created_by: "AGENT"
            }
          }
        ]
      }
    };
  } else if (sel === "calendar.create_event_blocked") {
    preset = {
      tool: "calendar.create_event",
      arguments: {
        student_id: studentId,
        type: "CAMPUS",
        title: "Agent Unrequested Campus Event (Should Fail Lock Check)",
        start: "2027-02-19T14:00:00+05:30",
        end: "2027-02-19T16:00:00+05:30",
        student_requested: false
      }
    };
  } else if (sel === "calendar.create_event_allowed") {
    preset = {
      tool: "calendar.create_event",
      arguments: {
        student_id: studentId,
        type: "CAMPUS",
        title: "Robotics Workshop (Requested by Student)",
        start: "2027-02-19T14:00:00+05:30",
        end: "2027-02-19T16:00:00+05:30",
        student_requested: true
      }
    };
  } else if (sel === "calendar.update_hard_blocked") {
    preset = {
      tool: "calendar.update_event",
      arguments: {
        student_id: studentId,
        event_id: "evt_course_che213_q2",
        patch: { title: "Agent Trying to Move HARD Quiz" },
        expected_version: 1,
        student_requested: true
      }
    };
  }

  document.getElementById("agentToolArgs").value = JSON.stringify(preset, null, 2);
}

async function executeAgentTool() {
  const raw = document.getElementById("agentToolArgs").value;
  const out = document.getElementById("agentToolOutput");
  try {
    const payload = JSON.parse(raw);
    if (isBackendLive) {
      const res = await fetch(`${getApiBase()}/api/agent/execute`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload)
      });
      const data = await res.json();
      out.textContent = JSON.stringify(data, null, 2);
      await refreshAll();
    } else {
      out.textContent = JSON.stringify(
        {
          note: "Executed in local fallback mode",
          request: payload
        },
        null,
        2
      );
    }
  } catch (err) {
    out.textContent = `JSON Parse / Request Error: ${err.message}`;
  }
}

// --- Bi-Temporal History View ---
async function loadHistoryView() {
  const studentId = getStudentId();
  const viewer = document.getElementById("historyJsonViewer");
  if (isBackendLive) {
    const res = await fetch(`${getApiBase()}/api/student/${studentId}/history`);
    const data = await res.json();
    viewer.textContent = JSON.stringify(data, null, 2);
  } else {
    viewer.textContent = JSON.stringify(
      {
        student_id: studentId,
        active_count: localStore.active_events.length,
        history_count: localStore.event_history.length,
        active_events: localStore.active_events,
        event_history: localStore.event_history
      },
      null,
      2
    );
  }
}

// --- Visual Calendar Grid (Week Time-Grid & Month Grid) ---

const DAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const MONTH_NAMES = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const GRID_START_HOUR = 8;
const GRID_END_HOUR = 22;
const PX_PER_HOUR = 55;

function setCalendarViewMode(mode) {
  calendarViewMode = mode;
  document.getElementById("weekCalendarView").style.display = mode === "week" ? "block" : "none";
  document.getElementById("monthCalendarView").style.display = mode === "month" ? "block" : "none";
  document.getElementById("btnViewWeek").className = mode === "week" ? "btn btn-primary btn-sm" : "btn btn-secondary btn-sm";
  document.getElementById("btnViewMonth").className = mode === "month" ? "btn btn-primary btn-sm" : "btn btn-secondary btn-sm";
  renderVisualCalendar();
}

function navigateCalendar(delta) {
  if (calendarViewMode === "week") {
    currentWeekMonday = new Date(currentWeekMonday.getTime() + delta * 7 * 86400000);
  } else {
    currentWeekMonday = new Date(currentWeekMonday.getFullYear(), currentWeekMonday.getMonth() + delta, 1);
  }
  renderVisualCalendar();
}

function jumpToActiveSemester() {
  currentWeekMonday = new Date(2027, 1, 15); // Monday Feb 15, 2027
  renderVisualCalendar();
}

function formatYMD(d) {
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${y}-${m}-${day}`;
}

function isSameYMD(d1, d2) {
  return d1.getFullYear() === d2.getFullYear() && d1.getMonth() === d2.getMonth() && d1.getDate() === d2.getDate();
}

function onCellClickToSchedule(dateStr, hourInt) {
  const startH = String(hourInt).padStart(2, "0");
  const endH = String(Math.min(23, hourInt + 1)).padStart(2, "0");
  document.getElementById("evStart").value = `${dateStr}T${startH}:00`;
  document.getElementById("evEnd").value = `${dateStr}T${endH}:00`;
  document.getElementById("evTitle").focus();
  showToast(`📅 Selected slot ${dateStr} ${startH}:00–${endH}:00 in Add Event form!`);
}

function onCalendarEventClick(evt, eventId) {
  evt.stopPropagation();
  const ev = currentEvents.find((e) => e.event_id === eventId);
  if (!ev) return;

  const action = prompt(
    `Event: ${ev.title}\nType: ${ev.type} | Lock: ${ev.lock} | Owner: ${ev.created_by} | Version: v${ev.version}\nTime: ${new Date(ev.start).toLocaleString()} -> ${new Date(ev.end).toLocaleTimeString()}\n\nChoose an action:\n1 = Edit Title\n2 = Mark DONE\n3 = Cancel Event\n(Leave blank to close)`,
    ""
  );
  if (action === "1") {
    promptEditEvent(ev.event_id, ev.title, ev.version);
  } else if (action === "2") {
    markEventDone(ev.event_id, ev.version);
  } else if (action === "3") {
    cancelStudentEvent(ev.event_id);
  }
}

function renderVisualCalendar() {
  if (calendarViewMode === "week") {
    renderWeekGrid();
  } else {
    renderMonthGrid();
  }
}

function renderWeekGrid() {
  // Ensure currentWeekMonday is aligned to Monday
  const d = new Date(currentWeekMonday);
  const dayOfWeek = d.getDay(); // 0=Sun, 1=Mon
  const diffToMon = dayOfWeek === 0 ? -6 : 1 - dayOfWeek;
  const mon = new Date(d.getFullYear(), d.getMonth(), d.getDate() + diffToMon);
  const sun = new Date(mon.getFullYear(), mon.getMonth(), mon.getDate() + 6);

  document.getElementById("calendarPeriodTitle").textContent =
    `${MONTH_NAMES[mon.getMonth()]} ${mon.getDate()} – ${MONTH_NAMES[sun.getMonth()]} ${sun.getDate()}, ${sun.getFullYear()}`;

  // 1. Render Week Header
  const headerEl = document.getElementById("weekHeader");
  let headerHtml = `<div class="week-header-cell" style="border-left:none;">IST<span class="day-num">🕒</span></div>`;
  const weekDays = [];
  for (let i = 0; i < 7; i++) {
    const cur = new Date(mon.getFullYear(), mon.getMonth(), mon.getDate() + i);
    weekDays.push(cur);
    headerHtml += `
      <div class="week-header-cell">
        ${DAY_NAMES[i]}
        <span class="day-num">${MONTH_NAMES[cur.getMonth()]} ${cur.getDate()}</span>
      </div>
    `;
  }
  headerEl.innerHTML = headerHtml;

  // 2. Render Time Gutter + 7 Day Columns
  const bodyEl = document.getElementById("weekBody");
  let gutterHtml = `<div class="time-gutter">`;
  for (let h = GRID_START_HOUR; h < GRID_END_HOUR; h++) {
    const label = `${String(h).padStart(2, "0")}:00`;
    gutterHtml += `<div class="time-slot-label">${label}</div>`;
  }
  gutterHtml += `</div>`;

  const showFreeOverlay = document.getElementById("showFreeSlotsOverlay")?.checked;
  let colsHtml = "";

  for (let i = 0; i < 7; i++) {
    const dayDate = weekDays[i];
    const dateStr = formatYMD(dayDate);

    // Filter non-cancelled events on this day
    const dayEvents = currentEvents.filter((ev) => {
      if (ev.status === "CANCELLED") return false;
      const evStart = new Date(ev.start);
      const evEnd = new Date(ev.end);
      const dayStart = new Date(dayDate.getFullYear(), dayDate.getMonth(), dayDate.getDate(), 0, 0, 0);
      const dayEnd = new Date(dayDate.getFullYear(), dayDate.getMonth(), dayDate.getDate(), 23, 59, 59);
      return evStart <= dayEnd && evEnd >= dayStart;
    });

    let blocksHtml = "";
    const busyHours = [];

    dayEvents.forEach((ev) => {
      const s = new Date(ev.start);
      const e = new Date(ev.end);
      let startHourFloat = s.getHours() + s.getMinutes() / 60.0;
      let endHourFloat = e.getHours() + e.getMinutes() / 60.0;
      if (ev.all_day || !isSameYMD(s, e)) {
        startHourFloat = GRID_START_HOUR;
        endHourFloat = GRID_START_HOUR + 1.5; // Show banner at top of day
      }
      const clampedStart = Math.max(GRID_START_HOUR, Math.min(GRID_END_HOUR - 0.5, startHourFloat));
      const clampedEnd = Math.max(clampedStart + 0.5, Math.min(GRID_END_HOUR, endHourFloat));
      busyHours.push([clampedStart, clampedEnd]);

      const topPx = (clampedStart - GRID_START_HOUR) * PX_PER_HOUR;
      const heightPx = Math.max(26, (clampedEnd - clampedStart) * PX_PER_HOUR - 2);
      const timeRange = `${String(s.getHours()).padStart(2, "0")}:${String(s.getMinutes()).padStart(2, "0")}`;

      blocksHtml += `
        <div class="cal-event-block lock-${ev.lock}"
             style="top:${topPx}px; height:${heightPx}px;"
             title="${ev.title} (${ev.type} | Lock: ${ev.lock} | v${ev.version})"
             onclick="onCalendarEventClick(event, '${ev.event_id}')">
          <div><strong>${timeRange}</strong> ${ev.title}</div>
          <div style="font-size:0.66rem; opacity:0.85;">${ev.type} · 🔒${ev.lock} · v${ev.version}</div>
        </div>
      `;
    });

    // Optional Free Slot Overlay
    if (showFreeOverlay) {
      busyHours.sort((a, b) => a[0] - b[0]);
      const merged = [];
      for (const iv of busyHours) {
        if (!merged.length || iv[0] > merged[merged.length - 1][1]) {
          merged.push([...iv]);
        } else {
          merged[merged.length - 1][1] = Math.max(merged[merged.length - 1][1], iv[1]);
        }
      }
      let cursor = GRID_START_HOUR;
      for (const [bStart, bEnd] of merged) {
        if (bStart - cursor >= 0.5) {
          const topPx = (cursor - GRID_START_HOUR) * PX_PER_HOUR + 2;
          const heightPx = (bStart - cursor) * PX_PER_HOUR - 4;
          const mins = Math.round((bStart - cursor) * 60);
          blocksHtml += `<div class="cal-free-slot-overlay" style="top:${topPx}px; height:${heightPx}px;">🟢 Free (${mins}m)</div>`;
        }
        cursor = Math.max(cursor, bEnd);
      }
      if (GRID_END_HOUR - cursor >= 0.5) {
        const topPx = (cursor - GRID_START_HOUR) * PX_PER_HOUR + 2;
        const heightPx = (GRID_END_HOUR - cursor) * PX_PER_HOUR - 4;
        const mins = Math.round((GRID_END_HOUR - cursor) * 60);
        blocksHtml += `<div class="cal-free-slot-overlay" style="top:${topPx}px; height:${heightPx}px;">🟢 Free (${mins}m)</div>`;
      }
    }

    colsHtml += `
      <div class="day-column" onclick="handleDayColumnClick(event, '${dateStr}')">
        ${blocksHtml}
      </div>
    `;
  }

  bodyEl.innerHTML = gutterHtml + colsHtml;
}

function handleDayColumnClick(evt, dateStr) {
  const rect = evt.currentTarget.getBoundingClientRect();
  const offsetY = evt.clientY - rect.top;
  const clickedHour = Math.floor(GRID_START_HOUR + offsetY / PX_PER_HOUR);
  onCellClickToSchedule(dateStr, Math.max(GRID_START_HOUR, Math.min(GRID_END_HOUR - 1, clickedHour)));
}

function renderMonthGrid() {
  const year = currentWeekMonday.getFullYear();
  const month = currentWeekMonday.getMonth();
  document.getElementById("calendarPeriodTitle").textContent = `${MONTH_NAMES[month]} ${year}`;

  const firstDay = new Date(year, month, 1);
  const startDow = firstDay.getDay() === 0 ? 6 : firstDay.getDay() - 1; // Mon=0..Sun=6
  const gridStart = new Date(year, month, 1 - startDow);

  let html = DAY_NAMES.map((d) => `<div class="month-day-header">${d}</div>`).join("");

  for (let i = 0; i < 35; i++) {
    const cellDate = new Date(gridStart.getFullYear(), gridStart.getMonth(), gridStart.getDate() + i);
    const isOutside = cellDate.getMonth() !== month;
    const dateStr = formatYMD(cellDate);

    const dayEvents = currentEvents.filter((ev) => {
      if (ev.status === "CANCELLED") return false;
      const s = new Date(ev.start);
      return isSameYMD(s, cellDate);
    });

    const pillsHtml = dayEvents
      .map(
        (ev) => `
        <span class="month-pill lock-${ev.lock}"
              onclick="onCalendarEventClick(event, '${ev.event_id}')"
              title="${ev.title} (${ev.lock})">
          ${ev.title}
        </span>
      `
      )
      .join("");

    html += `
      <div class="month-cell ${isOutside ? "outside" : ""}" onclick="onCellClickToSchedule('${dateStr}', 10)">
        <div class="month-date-num">${cellDate.getDate()} ${cellDate.getDate() === 1 ? MONTH_NAMES[cellDate.getMonth()] : ""}</div>
        ${pillsHtml}
      </div>
    `;
  }

  document.getElementById("monthGrid").innerHTML = html;
}

// --- Tabs Navigation ---
function switchTab(tabName, btnEl) {
  document.querySelectorAll(".tab-pane").forEach((el) => (el.style.display = "none"));
  document.querySelectorAll(".tab-btn").forEach((el) => el.classList.remove("active"));
  document.getElementById(`tab-${tabName}`).style.display = "block";
  if (btnEl) btnEl.classList.add("active");
  if (tabName === "history") loadHistoryView();
  if (tabName === "calendar-grid") renderVisualCalendar();
}

async function refreshAll() {
  await checkBackendHealth();
  await loadEvents();
  renderVisualCalendar();
  await computeDerivedViews();
  await loadHistoryView();
}

window.addEventListener("DOMContentLoaded", () => {
  loadAgentToolPreset();
  if (typeof loadDedicatedAgentPreset === "function") loadDedicatedAgentPreset();
  refreshAll();
});

// --- Dedicated Calendar Agent Broker Console ---
function loadDedicatedAgentPreset() {
  const el = document.getElementById("dedicatedAgentPresetSelect");
  if (!el) return;
  const sel = el.value;
  const studentId = getStudentId();
  let preset = {};

  if (sel === "planner_context") {
    preset = {
      caller: "PLANNER",
      student_id: studentId,
      intent: "GET_PLANNING_CONTEXT",
      payload: {
        from: "2027-02-15T08:00:00Z",
        to: "2027-03-01T22:00:00Z",
        min_minutes: 30,
        horizon_days: 14
      },
      use_llm: false
    };
  } else if (sel === "planner_sync") {
    preset = {
      caller: "PLANNER",
      student_id: studentId,
      intent: "SYNC_STUDY_PLAN",
      payload: {
        window_start: "2027-02-15T08:00:00Z",
        window_end: "2027-03-01T22:00:00Z",
        dry_run: false,
        study_blocks: [
          {
            event_id: "evt_plan_bt_video",
            title: "Video: Binary Trees (30 min)",
            start: "2027-02-16T19:55:00Z",
            end: "2027-02-16T20:25:00Z",
            lock: "FLEXIBLE",
            links: { goal_id: "g_sde_prep", topic_ids: ["t_binary_trees"] }
          },
          {
            event_id: "evt_plan_lot_prac",
            title: "Practice: Level Order Traversal (30 min)",
            start: "2027-02-16T20:25:00Z",
            end: "2027-02-16T20:55:00Z",
            lock: "FLEXIBLE",
            links: { goal_id: "g_sde_prep", topic_ids: ["t_binary_trees"] }
          }
        ]
      }
    };
  } else if (sel === "student_direct_edit") {
    preset = {
      caller: "STUDENT",
      student_id: studentId,
      intent: "USER_DIRECT_EDIT",
      student_confirmed: true,
      payload: {
        action: "CREATE",
        event_data: {
          event_id: "evt_stu_pinned_study",
          type: "STUDY_BLOCK",
          title: "User Pinned DSA Revision (Protected from Planner Overwrite)",
          start: "2027-02-17T19:00:00Z",
          end: "2027-02-17T20:30:00Z",
          lock: "HARD"
        }
      }
    };
  } else if (sel === "custom_role_llm") {
    preset = {
      caller: "GOAL_COACH_V2",
      student_id: studentId,
      intent: "ASK_NL",
      use_llm: true,
      prompt: "Find my free slots between 2027-02-18T08:00:00Z and 2027-02-18T22:00:00Z",
      payload: {}
    };
  } else if (sel === "assessment_audit") {
    preset = {
      caller: "ASSESSMENT_ENGINE",
      student_id: studentId,
      intent: "AUDIT_MISSED",
      payload: {
        current_time: "2027-02-28T23:59:00Z"
      }
    };
  }

  document.getElementById("dedicatedAgentArgs").value = JSON.stringify(preset, null, 2);
}

async function executeDedicatedCalendarAgent() {
  const raw = document.getElementById("dedicatedAgentArgs").value;
  const out = document.getElementById("dedicatedAgentOutput");
  try {
    const payload = JSON.parse(raw);
    if (isBackendLive) {
      const res = await fetch(`${getApiBase()}/api/calendar-agent/ask`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload)
      });
      const data = await res.json();
      out.textContent = JSON.stringify(data, null, 2);
      if (data.ok) {
        showToast(`✅ Calendar Agent [${data.caller} -> ${data.intent}] succeeded`);
        await refreshAll();
      } else {
        showToast(`🛡️ Calendar Agent [${data.error}]: ${data.message}`);
      }
    } else {
      out.textContent = JSON.stringify({ ok: false, message: "Start run_server.py to test live Calendar Agent." }, null, 2);
    }
  } catch (err) {
    out.textContent = `JSON Parse / Request Error: ${err.message}`;
  }
}

