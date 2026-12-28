(function () {
  "use strict";

  var ALL_SKILLS = [
    { id: "sql", label: "SQL" },
    { id: "db_migrations", label: "DB Migrations" },
    { id: "async_concurrency", label: "Async & Concurrency" },
    { id: "rest_api", label: "REST API" },
    { id: "auth_security", label: "Auth & Security" },
    { id: "testing", label: "Testing" },
    { id: "debugging", label: "Debugging" },
    { id: "regex_parsing", label: "Regex & Parsing" },
    { id: "frontend_state", label: "Frontend State" },
    { id: "css_layout", label: "CSS & Layout" },
    { id: "caching", label: "Caching" },
    { id: "queues", label: "Queues" },
    { id: "deployment_ci", label: "Deployment & CI" },
    { id: "data_processing", label: "Data Processing" },
    { id: "system_design", label: "System Design" },
    { id: "error_handling", label: "Error Handling" }
  ];

  var CHECKLIST_LABELS = [
    { key: "main_parts", label: "Main parts" },
    { key: "data_flow", label: "Data flow" },
    { key: "edge_case", label: "Edge case" },
    { key: "done_criteria", label: "Done criteria" }
  ];

  var MODE_LABELS = {
    direct: "Direct",
    assist: "Assist",
    lead: "You lead",
    ask_skill: "Pick a skill",
    ask_level: "Quick check"
  };

  var MAX_RECORD_SECONDS = 25;
  var MAX_UPLOAD_BYTES = 10 * 1024 * 1024;
  var POLL_INTERVAL_MS = 1500;
  var TOAST_MS = 6000;
  var MAX_ANSWER_CHARS = 4000;
  var MAX_DESIGN_CHARS = 8000;
  var STATE_LABELS = {
    new: "New",
    needs_skill: "Pick a skill",
    needs_level: "Quick check",
    decided: "Ready to start",
    collecting: "Needs your input",
    ready: "Ready to run",
    running: "Running",
    awaiting_approval: "Needs approval",
    explain: "Result ready",
    done: "Done",
    failed: "Failed"
  };
  var STORAGE_TASK_KEY = "kalo_active_task_id";

  var appState = {
    health: null,
    profile: "default",
    profileLabel: "default",
    language: "en-IN",
    skills: [],
    skillGraph: null,
    graphDomain: "all",
    selectedConceptId: null,
    task: null,
    preview: null,
    previewSeq: 0,
    previewTimer: null,
    deadlineHours: 144,
    activeTab: "new",
    pollTimer: null,
    pollTaskId: null,
    busy: false,
    mockShown: false,
    draftAnswer: "",
    draftTaskId: null,
    draftTaskState: null,
    assistOptionId: "",
    assistOptionValue: "",
    assistReason: "",
    lessonRetryKey: "",
    lessonRetryEventId: "",
    lessonDraftQuestionId: "",
    toastTimer: null,
    recentKey: "",
    voiceError: "",
    docError: "",
    docThinTip: false,
    taskError: "",
    recorder: null,
    recorderStream: null,
    recorderTarget: null,
    audioPlayer: null,
    audioUrl: null,
    audioPlayingBtn: null
  };

  function byId(id) {
    return document.getElementById(id);
  }

  function el(tag, attrs, children) {
    var node = document.createElement(tag);
    if (attrs) {
      Object.keys(attrs).forEach(function (key) {
        var val = attrs[key];
        if (val === null || val === undefined || val === false) {
          return;
        }
        if (key === "className") {
          node.className = String(val);
        } else if (key === "text") {
          node.textContent = String(val);
        } else if (key === "checked") {
          node.checked = Boolean(val);
        } else if (key === "disabled") {
          node.disabled = Boolean(val);
        } else if (key === "hidden") {
          node.hidden = Boolean(val);
        } else if (key === "value") {
          node.value = String(val);
        } else if (key.indexOf("on") === 0 && typeof val === "function") {
          node.addEventListener(key.slice(2).toLowerCase(), val);
        } else {
          node.setAttribute(key, val === true ? "" : String(val));
        }
      });
    }
    if (Array.isArray(children)) {
      children.forEach(function (child) {
        if (child === null || child === undefined || child === false) {
          return;
        }
        if (typeof child === "string" || typeof child === "number") {
          node.appendChild(document.createTextNode(String(child)));
        } else {
          node.appendChild(child);
        }
      });
    } else if (children !== null && children !== undefined && children !== false) {
      if (typeof children === "string" || typeof children === "number") {
        node.appendChild(document.createTextNode(String(children)));
      } else {
        node.appendChild(children);
      }
    }
    return node;
  }

  function clearNode(node) {
    if (!node) {
      return;
    }
    while (node.firstChild) {
      node.removeChild(node.firstChild);
    }
  }

  function showToast(message, isError) {
    var region = byId("toast-region");
    if (!region) {
      return;
    }
    clearTimeout(appState.toastTimer);
    clearNode(region);
    if (!message) {
      return;
    }
    function dismiss() {
      clearTimeout(appState.toastTimer);
      clearNode(region);
    }
    region.appendChild(el("div", { className: isError ? "toast toast-error" : "toast" }, [
      el("span", { text: message }),
      el("button", { type: "button", className: "toast-close", "aria-label": "Dismiss message", text: "\u00d7", onClick: dismiss })
    ]));
    appState.toastTimer = setTimeout(dismiss, isError ? TOAST_MS * 2 : TOAST_MS);
  }

  function setInlineError(id, message) {
    var node = byId(id);
    if (!node) {
      return;
    }
    if (!message) {
      node.hidden = true;
      node.textContent = "";
    } else {
      node.hidden = false;
      node.textContent = message;
    }
  }

  function updateMockBanner(isMock) {
    if (isMock) {
      appState.mockShown = true;
    }
    var banner = byId("mock-banner");
    if (banner) {
      banner.hidden = !appState.mockShown;
    }
  }

  function modeLabel(mode) {
    return MODE_LABELS[mode] || String(mode || "Direct");
  }

  function modePillClass(mode) {
    if (mode === "direct") {
      return "pill pill-direct";
    }
    if (mode === "assist") {
      return "pill pill-assist";
    }
    if (mode === "lead") {
      return "pill pill-lead";
    }
    return "pill pill-sand";
  }

  function formatHours(hours) {
    if (hours === null || hours === undefined || hours === "") {
      return "No deadline";
    }
    var h = Number(hours);
    if (Number.isNaN(h)) {
      return "No deadline";
    }
    if (h <= 0) {
      return "Due now";
    }
    if (h < 1) {
      return "Less than 1 hour";
    }
    if (h === 1) {
      return "1 hour";
    }
    if (h < 48) {
      var rounded = Math.round(h);
      return rounded + (rounded === 1 ? " hour" : " hours");
    }
    var days = Math.round(h / 24);
    if (h % 24 !== 0 && days < 7) {
      return (h / 24).toFixed(1).replace(/\.0$/, "") + " days";
    }
    return days + (days === 1 ? " day" : " days");
  }

  function formatDaysSince(days) {
    if (days === null || days === undefined) {
      return "Never";
    }
    var d = Math.round(Number(days));
    if (Number.isNaN(d)) {
      return "Never";
    }
    if (d <= 0) {
      return "today";
    }
    return d + (d === 1 ? " day ago" : " days ago");
  }

  function confidenceBand(conf) {
    var c = Number(conf || 0);
    if (c < 0.4) {
      return "Low";
    }
    if (c < 0.7) {
      return "Medium";
    }
    return "High";
  }

  function skillHasEvidence(sk) {
    if (!sk) {
      return false;
    }
    if (typeof sk.has_evidence === "boolean") {
      return sk.has_evidence;
    }
    return Number(sk.times_done || 0) > 0 || Number(sk.confidence || 0) > 0;
  }

  function safeStorageGet(key) {
    try {
      return window.sessionStorage.getItem(key);
    } catch (_err) {
      return null;
    }
  }

  function safeStorageSet(key, val) {
    try {
      if (val) {
        window.sessionStorage.setItem(key, val);
      } else {
        window.sessionStorage.removeItem(key);
      }
    } catch (_err) {
      return;
    }
  }

  async function apiJson(path, options) {
    var opts = options || {};
    var headers = Object.assign({}, opts.headers || {});
    if (opts.json !== undefined) {
      headers["Content-Type"] = "application/json";
    }
    var fetchOpts = {
      method: opts.method || "GET",
      credentials: "same-origin",
      headers: headers
    };
    if (opts.json !== undefined) {
      fetchOpts.body = JSON.stringify(opts.json);
    } else if (opts.body !== undefined) {
      fetchOpts.body = opts.body;
    }
    var resp;
    try {
      resp = await fetch(path, fetchOpts);
    } catch (_err) {
      throw new Error("Could not reach the Kalo server. Please try again.");
    }
    var text = await resp.text();
    var data = null;
    if (text) {
      try {
        data = JSON.parse(text);
      } catch (_err) {
        data = null;
      }
    }
    if (!resp.ok) {
      var msg = (data && data.error) ? data.error : ("Request failed (HTTP " + resp.status + ").");
      var err = new Error(msg);
      err.status = resp.status;
      err.code = data && data.code ? data.code : null;
      throw err;
    }
    return data;
  }

  function stopAudioPlayback() {
    if (appState.audioPlayer) {
      try {
        appState.audioPlayer.pause();
        appState.audioPlayer.currentTime = 0;
      } catch (_err) {
        /* ignore */
      }
      appState.audioPlayer = null;
    }
    if (appState.audioUrl) {
      try {
        URL.revokeObjectURL(appState.audioUrl);
      } catch (_err) {
        /* ignore */
      }
      appState.audioUrl = null;
    }
    if (appState.audioPlayingBtn) {
      appState.audioPlayingBtn.textContent = "Play AI voice";
      appState.audioPlayingBtn.setAttribute("aria-pressed", "false");
      appState.audioPlayingBtn = null;
    }
  }

  // Each recorder owns its timer and stream so an older async stop cannot kill a newer one.
  function startRecordTimer(rec, onTick) {
    var secondsLeft = MAX_RECORD_SECONDS;
    onTick(secondsLeft);
    rec._kaloTimer = setInterval(function () {
      secondsLeft -= 1;
      if (secondsLeft > 0) {
        onTick(secondsLeft);
        return;
      }
      clearInterval(rec._kaloTimer);
      if (rec.state !== "inactive") {
        rec.stop();
      }
    }, 1000);
  }

  function releaseRecorder(rec, stream) {
    clearInterval(rec._kaloTimer);
    if (stream) {
      stream.getTracks().forEach(function (t) { t.stop(); });
    }
    if (appState.recorder === rec) {
      appState.recorder = null;
      appState.recorderStream = null;
      appState.recorderTarget = null;
    }
  }

  function stopRecording(cancelOnly) {
    var rec = appState.recorder;
    if (!rec) {
      return;
    }
    if (cancelOnly) {
      rec._kaloCancelled = true;
    }
    if (rec.state !== "inactive") {
      try {
        rec.stop();
      } catch (_err) {
        /* ignore */
      }
    }
    releaseRecorder(rec, appState.recorderStream);
  }

  function clearPolling() {
    clearTimeout(appState.pollTimer);
    appState.pollTimer = null;
    appState.pollTaskId = null;
  }

  function isRunning(taskId) {
    return Boolean(appState.task && appState.task.id === taskId && appState.task.state === "running");
  }

  function syncPolling() {
    if (!appState.task || appState.task.state !== "running") {
      clearPolling();
      return;
    }
    var taskId = appState.task.id;
    if (appState.pollTaskId === taskId) {
      return;
    }
    clearPolling();
    appState.pollTaskId = taskId;
    var failures = 0;

    async function poll() {
      if (!isRunning(taskId)) {
        return;
      }
      try {
        var updated = await apiJson("/tasks/" + encodeURIComponent(taskId));
        if (!isRunning(taskId)) {
          return;
        }
        if (failures >= 3) {
          appState.taskError = "";
          renderCurrentTask();
        }
        failures = 0;
        setTask(updated, { preservePreview: false, silentDraftReset: true });
        if (updated.state === "explain" || updated.state === "done") {
          loadSkills({ silent: true });
        }
      } catch (err) {
        if (!isRunning(taskId)) {
          return;
        }
        if (err.status === 404 || err.status === 401 || err.status === 403) {
          setTask(null);
          showToast("This task can't be found any more. It may belong to another browser session.", true);
          return;
        }
        failures += 1;
        if (failures === 3) {
          appState.taskError = "Kalo can't check this task right now. It will keep trying.";
          renderCurrentTask();
        }
      }
      if (isRunning(taskId)) {
        appState.pollTimer = setTimeout(poll, POLL_INTERVAL_MS * Math.pow(2, Math.min(failures, 3)));
      }
    }
    appState.pollTimer = setTimeout(poll, POLL_INTERVAL_MS);
  }

  function looksTheSame(before, after) {
    return Boolean(before && after) && before.id === after.id &&
      before.state === "running" && after.state === "running" &&
      ["runner_status", "runner_url", "notice", "error", "language"].every(function (key) {
        return before[key] === after[key];
      });
  }

  function switchTab(tabId, focusTab) {
    appState.activeTab = tabId;
    var tabs = ["new", "current", "skills"];
    tabs.forEach(function (id) {
      var btn = byId("tab-" + id);
      var panel = byId("panel-" + id);
      var active = id === tabId;
      if (btn) {
        btn.setAttribute("aria-selected", active ? "true" : "false");
        btn.setAttribute("tabindex", active ? "0" : "-1");
        if (active && focusTab) {
          btn.focus();
        }
      }
      if (panel) {
        panel.hidden = !active;
      }
    });
    if (tabId === "skills") {
      loadSkills({ silent: true });
    }
  }

  function setupTabs() {
    var tabs = ["new", "current", "skills"];
    tabs.forEach(function (id, index) {
      var btn = byId("tab-" + id);
      if (!btn) {
        return;
      }
      btn.addEventListener("click", function () {
        switchTab(id, false);
      });
      btn.addEventListener("keydown", function (ev) {
        var nextIdx = -1;
        if (ev.key === "ArrowRight") {
          nextIdx = (index + 1) % tabs.length;
        } else if (ev.key === "ArrowLeft") {
          nextIdx = (index - 1 + tabs.length) % tabs.length;
        } else if (ev.key === "Home") {
          nextIdx = 0;
        } else if (ev.key === "End") {
          nextIdx = tabs.length - 1;
        }
        if (nextIdx >= 0) {
          ev.preventDefault();
          switchTab(tabs[nextIdx], true);
        }
      });
    });
  }

  function setDeadlinePreset(hoursVal) {
    appState.deadlineHours = hoursVal === "" || hoursVal === null || hoursVal === undefined ? null : Number(hoursVal);
    var btns = document.querySelectorAll(".deadline-pills .pill-btn");
    btns.forEach(function (btn) {
      var raw = btn.getAttribute("data-hours");
      var matches = (raw === "" && appState.deadlineHours === null) ||
        (raw !== "" && appState.deadlineHours !== null && Number(raw) === appState.deadlineHours);
      btn.setAttribute("aria-pressed", matches ? "true" : "false");
    });
  }

  function updateProfileButtons() {
    var btns = document.querySelectorAll("[data-profile]");
    btns.forEach(function (btn) {
      var id = btn.getAttribute("data-profile");
      btn.setAttribute("aria-pressed", id === appState.profile ? "true" : "false");
    });
    var label = byId("active-profile-label");
    if (label) {
      label.textContent = appState.profileLabel || appState.profile || "default";
    }
  }

  async function loadHealth() {
    var pill = byId("runner-status-pill");
    var pubPill = byId("public-mode-pill");
    var charHint = byId("task-char-hint");
    try {
      var data = await apiJson("/health");
      appState.health = data;
      updateMockBanner(Boolean(data.mock));
      if (pill) {
        if (data.runner === "mcp" && data.runner_status === "not_connected") {
          pill.textContent = "MCP runner not connected";
          pill.className = "pill pill-rose";
        } else if (data.runner === "mcp") {
          pill.textContent = "MCP runner ready";
          pill.className = "pill pill-ok";
        } else if (data.runner_status === "needs_api_key") {
          pill.textContent = "Sarvam API key missing";
          pill.className = "pill pill-rose";
        } else {
          pill.textContent = "Demo runner ready";
          pill.className = "pill pill-ok";
        }
      }
      if (pubPill) {
        pubPill.hidden = !data.public_mode;
      }
      if (charHint) {
        charHint.textContent = data.public_mode
          ? "Public demo limit: 500 characters max"
          : "Up to 500 chars in public mode";
      }
    } catch (_err) {
      if (pill) {
        pill.textContent = "Server unreachable";
        pill.className = "pill pill-rose";
      }
    }
  }

  async function loadSkills(opts) {
    var silent = opts && opts.silent;
    setInlineError("skills-error", "");
    try {
      var data = await apiJson("/skills");
      updateMockBanner(Boolean(data.mock));
      appState.skills = Array.isArray(data.skills) ? data.skills : [];
      if (data.profile) {
        var profileChanged = appState.profile !== data.profile;
        appState.profile = data.profile;
        if (!appState.profileLabel || profileChanged) {
          appState.profileLabel = data.profile === "beginner"
            ? "Beginner (sample)"
            : data.profile === "rusty_expert"
              ? "Rusty expert (sample)"
              : "default";
        }
      }
      updateProfileButtons();
      renderSkills();
      loadSkillGraph({ silent: silent });
    } catch (err) {
      if (!silent) {
        setInlineError("skills-error", err.message || "Could not load skills.");
      }
    }
  }

  function showProfileConfirm(profileId) {
    var box = byId("profile-confirm");
    if (!box) {
      return;
    }
    clearNode(box);
    box.appendChild(el("p", {
      text: "This replaces the skill history you built with your own answers. It cannot be undone."
    }));
    box.appendChild(el("div", { className: "action-group" }, [
      el("button", {
        type: "button",
        className: "btn btn-danger btn-sm",
        text: profileId === "reset" ? "Erase my skill history" : "Replace my skill history",
        onClick: function () {
          switchProfile(profileId, true);
        }
      }),
      el("button", {
        type: "button",
        className: "btn btn-secondary btn-sm",
        text: "Keep my history",
        onClick: hideProfileConfirm
      })
    ]));
    box.hidden = false;
  }

  function hideProfileConfirm() {
    var box = byId("profile-confirm");
    if (box) {
      clearNode(box);
      box.hidden = true;
    }
  }

  async function refreshTaskAfterProfileChange() {
    var task = appState.task;
    if (!task) {
      return;
    }
    var path = "/tasks/" + encodeURIComponent(task.id);
    var canDecideAgain = (task.state === "decided" || task.state === "needs_level") && task.rule !== "override";
    var updated = canDecideAgain
      ? await apiJson(path + "/deadline", { method: "POST", json: { hours_left: task.hours_left } })
      : await apiJson(path);
    if (appState.task && appState.task.id === task.id) {
      setTask(updated);
    }
  }

  async function switchProfile(profileId, confirmed) {
    if (appState.busy) {
      return;
    }
    appState.busy = true;
    hideProfileConfirm();
    try {
      var data = await apiJson("/profile", {
        method: "POST",
        json: { id: profileId, confirm: Boolean(confirmed) }
      });
      updateMockBanner(Boolean(data.mock));
      appState.profile = data.profile || profileId;
      appState.profileLabel = data.label || (
        profileId === "beginner"
          ? "Sample profile: Beginner"
          : profileId === "rusty_expert"
            ? "Sample profile: Rusty expert"
            : "default"
      );
      if (Array.isArray(data.skills)) {
        appState.skills = data.skills;
      } else {
        await loadSkills({ silent: true });
      }
      updateProfileButtons();
      renderSkills();
      await loadSkillGraph({ silent: true });
      await refreshTaskAfterProfileChange();
      var toastText = profileId === "reset"
        ? "Skills reset to a clean slate."
        : ("Loaded " + appState.profileLabel + ".");
      showToast(toastText, false);
    } catch (err) {
      if (err.code === "confirmation_required") {
        showProfileConfirm(profileId);
        return;
      }
      showToast(err.message || "Could not switch profile.", true);
    } finally {
      appState.busy = false;
    }
  }

  async function toggleSkillKeep(skillId, keepVal, checkbox) {
    try {
      var updated = await apiJson("/skills/" + encodeURIComponent(skillId), {
        method: "PATCH",
        json: { keep: keepVal }
      });
      appState.skills = appState.skills.map(function (item) {
        return item.skill === skillId ? updated : item;
      });
      renderSkills();
      showToast(
        updated.label + ": keep sharp turned " + (updated.keep ? "on" : "off") + ".",
        false
      );
    } catch (err) {
      if (checkbox) {
        checkbox.checked = !keepVal;
      }
      showToast(err.message || "Could not update skill setting.", true);
    }
  }

  function createSkillBar(skillObj, labelText) {
    var score = Math.max(0, Math.min(100, Number(skillObj.score || 0)));
    var conf = Number(skillObj.confidence || 0);
    var lowConf = Boolean(skillObj.low_confidence || conf < 0.4);
    var fillClass = "skill-bar-fill " + (
      score < 40 ? "skill-bar-fill-low" : (score < 70 ? "skill-bar-fill-mid" : "skill-bar-fill-strong")
    );
    var track = el("div", {
      className: lowConf ? "skill-bar-track low-confidence" : "skill-bar-track",
      role: "progressbar",
      "aria-label": labelText || (skillObj.label + " score"),
      "aria-valuemin": "0",
      "aria-valuemax": "100",
      "aria-valuenow": String(Math.round(score))
    }, [
      el("div", {
        className: fillClass,
        style: "width: " + score.toFixed(1) + "%;"
      })
    ]);
    return track;
  }

  function renderSkillCard(sk) {
    var hasEv = skillHasEvidence(sk);
    var lowConf = Boolean(sk.low_confidence || Number(sk.confidence || 0) < 0.4);
    var switchId = "keep-" + sk.skill;
    var switchInput = el("input", {
      type: "checkbox",
      id: switchId,
      className: "switch-input",
      role: "switch",
      checked: Boolean(sk.keep),
      "aria-label": "Keep " + sk.label + " sharp",
      onChange: function () {
        toggleSkillKeep(sk.skill, switchInput.checked, switchInput);
      }
    });

    var badges = el("div", { className: "meta-row" });
    if (sk.rusty) {
      badges.appendChild(el("span", { className: "pill pill-warn", text: "Rusty" }));
    }
    if (!sk.keep) {
      badges.appendChild(el("span", { className: "pill pill-sand", text: "Keep off" }));
    }

    return el("article", { className: "skill-card" }, [
      el("div", { className: "skill-card-top" }, [
        el("div", { className: "stack-sm" }, [
          el("h3", { className: "skill-name", text: sk.label }),
          badges
        ]),
        el("label", { className: "switch-label", for: switchId }, [
          switchInput,
          el("span", { text: "Keep sharp" })
        ])
      ]),
      createSkillBar(sk, sk.label + " skill score"),
      el("div", { className: "skill-stats" }, [
        el("span", { text: hasEv ? ("Score: " + Math.round(Number(sk.score || 0)) + "/100") : "Not rated yet" }),
        el("span", { text: "Confidence: " + confidenceBand(sk.confidence) }),
        el("span", { text: "Done: " + Number(sk.times_done || 0) }),
        el("span", { text: "Last: " + formatDaysSince(sk.days_since) })
      ]),
      lowConf ? el("p", { className: "low-conf-note", text: "still learning about you" }) : null
    ]);
  }

  function renderSkills() {
    var root = byId("skills-root");
    if (!root) {
      return;
    }
    clearNode(root);
    if (!appState.skills.length) {
      root.appendChild(el("div", { className: "card-subtle empty-state" }, [
        el("p", { className: "hint-text", text: "No skills loaded yet. Try Refresh or pick a sample profile above." })
      ]));
      return;
    }

    var used = appState.skills.filter(function (sk) { return skillHasEvidence(sk); });
    var unused = appState.skills.filter(function (sk) { return !skillHasEvidence(sk); });

    used.forEach(function (sk) {
      root.appendChild(renderSkillCard(sk));
    });

    if (unused.length) {
      var grid = el("div", { className: "skills-grid-inner" });
      unused.forEach(function (sk) {
        grid.appendChild(renderSkillCard(sk));
      });
      var details = el("details", { className: "unused-skills-group" }, [
        el("summary", {
          className: "unused-skills-summary",
          text: "Other skills not rated yet (" + unused.length + ")"
        }),
        grid
      ]);
      if (!used.length) {
        details.open = true;
      }
      root.appendChild(details);
    }
  }

  var SVG_NS = "http://www.w3.org/2000/svg";

  function svgEl(tag, attrs, children) {
    var node = document.createElementNS(SVG_NS, tag);
    if (attrs) {
      Object.keys(attrs).forEach(function (key) {
        var val = attrs[key];
        if (val === null || val === undefined || val === false) {
          return;
        }
        if (key === "text") {
          node.textContent = String(val);
        } else if (key.indexOf("on") === 0 && typeof val === "function") {
          node.addEventListener(key.slice(2).toLowerCase(), val);
        } else {
          node.setAttribute(key, String(val));
        }
      });
    }
    if (Array.isArray(children)) {
      children.forEach(function (child) {
        if (child) {
          node.appendChild(child);
        }
      });
    }
    return node;
  }

  function attributionColor(attr) {
    if (attr === "solo") {
      return "#0fa3a3";
    }
    if (attr === "assisted") {
      return "#d99a26";
    }
    if (attr === "exposure") {
      return "#5c7cfa";
    }
    if (attr === "ai") {
      return "#c44d42";
    }
    return "#c9b896";
  }

  function attributionLabel(attr) {
    if (attr === "solo") {
      return "Solo";
    }
    if (attr === "assisted") {
      return "Assisted";
    }
    if (attr === "exposure") {
      return "Exposure";
    }
    if (attr === "ai") {
      return "AI";
    }
    return "Untested";
  }

  function attributionPillClass(attr) {
    if (attr === "solo") {
      return "pill attr-pill-solo";
    }
    if (attr === "assisted") {
      return "pill attr-pill-assisted";
    }
    if (attr === "exposure") {
      return "pill attr-pill-exposure";
    }
    if (attr === "ai") {
      return "pill attr-pill-ai";
    }
    return "pill attr-pill-untested";
  }

  function nodeRadiusForElo(level, elo) {
    var base = level === 0 ? 22 : (level === 1 ? 16 : 12);
    var delta = ((Number(elo || 1000) - 1000) / 350) * (level === 0 ? 9 : 7);
    var r = base + delta;
    var minR = level === 0 ? 17 : (level === 1 ? 12 : 9);
    var maxR = level === 0 ? 32 : (level === 1 ? 24 : 20);
    return Math.max(minR, Math.min(maxR, Math.round(r * 10) / 10));
  }

  function nodeOpacityForConfidence(conf) {
    var c = Math.max(0, Math.min(1, Number(conf || 0)));
    return (0.24 + 0.76 * c).toFixed(2);
  }

  function truncateLabel(text, maxLen) {
    var s = String(text || "");
    if (s.length <= maxLen) {
      return s;
    }
    return s.slice(0, maxLen - 1).trim() + "\u2026";
  }

  async function loadSkillGraph(opts) {
    var silent = opts && opts.silent;
    setInlineError("graph-error", "");
    try {
      var data = await apiJson("/skills/graph");
      appState.skillGraph = data;
      var nodes = Array.isArray(data && data.nodes) ? data.nodes : [];
      var byIdMap = {};
      nodes.forEach(function (n) {
        byIdMap[n.id] = n;
      });
      if (!appState.selectedConceptId || !byIdMap[appState.selectedConceptId]) {
        var firstActive = nodes.find(function (n) {
          return n.level === 2 && Number(n.total_interactions || 0) > 0;
        });
        appState.selectedConceptId = firstActive
          ? firstActive.id
          : (nodes.length ? nodes[0].id : null);
      }
      renderSkillGraph();
    } catch (err) {
      if (!silent) {
        setInlineError("graph-error", err.message || "Could not load skill knowledge graph.");
      }
    }
  }

  function renderGraphInspector(nodeById) {
    var box = byId("skill-graph-inspector");
    if (!box) {
      return;
    }
    clearNode(box);
    var node = appState.selectedConceptId ? nodeById[appState.selectedConceptId] : null;
    if (!node) {
      box.appendChild(el("p", {
        className: "hint-text",
        text: "Click any domain, subtopic, or concept node above to inspect its Elo, confidence, strengths, mistakes, and interaction log."
      }));
      return;
    }

    var breadcrumb = (Array.isArray(node.path) ? node.path : [])
      .map(function (p) { return p.name; })
      .join(" \u2192 ");
    var levelText = node.level === 0 ? "Level 0 \u00b7 Domain" : (node.level === 1 ? "Level 1 \u00b7 Subtopic" : "Level 2 \u00b7 Concept");
    var confPct = Math.round(Number(node.confidence || 0) * 100);

    var navBtns = [];
    if (appState.graphDomain === "all" && node.domain_id) {
      navBtns.push(el("button", {
        type: "button",
        className: "btn btn-secondary btn-sm",
        text: "Zoom into " + ((nodeById[node.domain_id] && nodeById[node.domain_id].name) || node.domain_id),
        onClick: function () {
          appState.graphDomain = node.domain_id;
          renderSkillGraph();
        }
      }));
    } else if (appState.graphDomain !== "all") {
      navBtns.push(el("button", {
        type: "button",
        className: "btn btn-ghost btn-sm",
        text: "Back to all domains",
        onClick: function () {
          appState.graphDomain = "all";
          renderSkillGraph();
        }
      }));
    }

    box.appendChild(el("div", { className: "graph-inspector-head" }, [
      el("div", {}, [
        el("p", { className: "graph-breadcrumb", text: breadcrumb || levelText }),
        el("h3", { className: "graph-concept-title", text: node.name }),
        node.description ? el("p", { className: "hint-text", text: node.description }) : null
      ]),
      el("div", { className: "action-group" }, navBtns)
    ]));

    box.appendChild(el("div", { className: "graph-metrics-row" }, [
      el("span", { className: "pill pill-sand", text: levelText }),
      el("span", { className: "pill pill-aqua", text: "Elo " + Math.round(Number(node.elo || 1000)) }),
      el("span", { className: "pill pill-sand", text: "Confidence " + confPct + "%" + (typeof node.distinct_tasks === "number" ? (" (" + node.distinct_tasks + " task" + (node.distinct_tasks === 1 ? "" : "s") + ")") : "") }),
      el("span", { className: "pill attr-pill-solo", text: "Solo: " + Number(node.solo_count || 0) }),
      el("span", { className: "pill attr-pill-assisted", text: "Assisted: " + Number(node.assisted_count || 0) }),
      el("span", { className: "pill attr-pill-exposure", text: "Exposure: " + Number(node.exposure_count || 0) }),
      el("span", { className: "pill attr-pill-ai", text: "AI: " + Number(node.ai_count || 0) }),
      node.needs_fresh_question ? el("span", { className: "pill pill-warn", text: "Fresh unaided question needed for mastery" }) : null
    ]));

    box.appendChild(el("div", { className: "graph-est-grid" }, [
      el("div", { className: "graph-text-box" }, [
        el("h4", { text: "What Kalo estimates you know" }),
        el("p", { text: node.what_user_knows || "Not enough evidence yet." })
      ]),
      el("div", { className: "graph-text-box" }, [
        el("h4", { text: "Where you tend to make mistakes" }),
        el("p", { text: node.what_user_mistakes || "No recorded mistakes yet." })
      ])
    ]));

    var logs = Array.isArray(node.recent_logs) ? node.recent_logs : [];
    var logHeader = el("h4", {
      className: "field-label",
      text: "Concept interaction log (" + logs.length + ")"
    });
    box.appendChild(logHeader);

    if (!logs.length) {
      box.appendChild(el("p", {
        className: "hint-text",
        text: "No interactions logged for this concept yet. Complete a task in You Lead or Assist mode to record concept history."
      }));
      return;
    }

    var logList = el("div", { className: "graph-log-list" });
    logs.slice(0, 8).forEach(function (entry) {
      var attr = entry.attribution || "ai";
      var modeTxt = entry.mode === "assist" || entry.mode === "partial_assist" ? "Assist" : "You Lead";
      var attemptTxt = "Try " + Number(entry.attempt || 1);
      var statusTxt = entry.pending_retry ? "Retry pending" : (entry.accepted ? "Correct" : "AI resolved");
      logList.appendChild(el("div", { className: "graph-log-item" }, [
        el("div", { className: "graph-log-top" }, [
          el("div", { className: "meta-row" }, [
            el("span", { className: attributionPillClass(attr), text: attributionLabel(attr) }),
            el("span", { className: "pill pill-sand", text: modeTxt + " \u00b7 " + attemptTxt }),
            el("span", { className: "hint-text", text: statusTxt })
          ]),
          entry.task_title ? el("span", { className: "hint-text", text: truncateLabel(entry.task_title, 48) }) : null
        ]),
        entry.objective ? el("div", { text: "Focus: " + entry.objective }) : null,
        entry.user_answer ? el("div", { className: "hint-text", text: "Answer: " + truncateLabel(entry.user_answer, 160) }) : null,
        entry.feedback ? el("div", { className: "hint-text", text: "Note: " + truncateLabel(entry.feedback, 180) }) : null
      ]));
    });
    box.appendChild(logList);
  }

  function renderSkillGraph() {
    var canvas = byId("skill-graph-canvas");
    var filters = byId("graph-domain-filters");
    var summaryRow = byId("graph-summary-pills");
    if (!canvas || !filters) {
      return;
    }
    var graph = appState.skillGraph;
    if (!graph || !Array.isArray(graph.nodes) || !graph.nodes.length) {
      clearNode(canvas);
      canvas.appendChild(el("p", {
        className: "hint-text",
        text: "Loading skill knowledge graph..."
      }));
      return;
    }

    var nodeById = {};
    graph.nodes.forEach(function (n) {
      nodeById[n.id] = n;
    });

    var domainIds = Array.isArray(graph.domains) ? graph.domains : [];

    if (summaryRow) {
      clearNode(summaryRow);
      var s = graph.summary || {};
      summaryRow.appendChild(el("span", { className: "pill pill-sand", text: (s.domain_count || domainIds.length) + " Domains \u00b7 " + (s.total_nodes || 0) + " Nodes \u00b7 Max depth " + (graph.max_depth || 3) }));
      summaryRow.appendChild(el("span", { className: "pill pill-aqua", text: "Active concepts: " + Number(s.active_concepts || 0) }));
      summaryRow.appendChild(el("span", { className: "pill pill-sand", text: "Avg Elo: " + Number(s.average_elo || 1000) }));
      summaryRow.appendChild(el("span", { className: "pill attr-pill-solo", text: "Solo: " + Number(s.solo_count || 0) }));
      summaryRow.appendChild(el("span", { className: "pill attr-pill-assisted", text: "Assisted: " + Number(s.assisted_count || 0) }));
      summaryRow.appendChild(el("span", { className: "pill attr-pill-exposure", text: "Exposure: " + Number(s.exposure_count || 0) }));
      summaryRow.appendChild(el("span", { className: "pill attr-pill-ai", text: "AI: " + Number(s.ai_count || 0) }));
    }

    clearNode(filters);
    filters.appendChild(el("button", {
      type: "button",
      className: "graph-filter-btn",
      "aria-pressed": appState.graphDomain === "all" ? "true" : "false",
      text: "All " + domainIds.length + " domains",
      onClick: function () {
        appState.graphDomain = "all";
        renderSkillGraph();
      }
    }));
    domainIds.forEach(function (domId) {
      var dom = nodeById[domId];
      if (!dom) {
        return;
      }
      var countSuffix = dom.total_interactions > 0 ? (" (" + dom.elo + ")") : "";
      filters.appendChild(el("button", {
        type: "button",
        className: "graph-filter-btn",
        "aria-pressed": appState.graphDomain === domId ? "true" : "false",
        text: dom.name + countSuffix,
        onClick: function () {
          appState.graphDomain = domId;
          appState.selectedConceptId = domId;
          renderSkillGraph();
        }
      }));
    });

    clearNode(canvas);

    function drawNodeGroup(svg, node, x, y, labelAnchor, labelDx, labelDy) {
      var r = nodeRadiusForElo(node.level, node.elo);
      var opacity = nodeOpacityForConfidence(node.confidence);
      var fill = attributionColor(node.dominant_attribution);
      var selected = appState.selectedConceptId === node.id;

      var group = svgEl("g", {
        class: selected ? "graph-node is-selected" : "graph-node",
        tabindex: "0",
        role: "button",
        "aria-label": node.name + ", Elo " + node.elo + ", confidence " + Math.round(Number(node.confidence || 0) * 100) + "%",
        onClick: function () {
          appState.selectedConceptId = node.id;
          renderSkillGraph();
        },
        onKeydown: function (ev) {
          if (ev.key === "Enter" || ev.key === " ") {
            ev.preventDefault();
            appState.selectedConceptId = node.id;
            renderSkillGraph();
          }
        }
      });

      if (selected) {
        group.appendChild(svgEl("circle", {
          cx: x,
          cy: y,
          r: r + 5,
          class: "graph-node-ring"
        }));
      }

      group.appendChild(svgEl("circle", {
        cx: x,
        cy: y,
        r: r,
        fill: fill,
        "fill-opacity": opacity,
        class: "graph-node-circle"
      }));

      group.appendChild(svgEl("text", {
        x: x + labelDx,
        y: y + labelDy,
        "text-anchor": labelAnchor,
        class: "graph-node-label",
        text: truncateLabel(node.name, node.level === 2 ? 26 : 20)
      }));

      var subLabel = node.total_interactions > 0
        ? ("Elo " + node.elo + " \u00b7 " + Math.round(Number(node.confidence || 0) * 100) + "%")
        : "Untested";
      group.appendChild(svgEl("text", {
        x: x + labelDx,
        y: y + labelDy + 12,
        "text-anchor": labelAnchor,
        class: "graph-node-sub",
        text: subLabel
      }));

      svg.appendChild(group);
    }

    if (appState.graphDomain === "all") {
      var w = 900;
      var h = 580;
      var cx = 450;
      var cy = 290;
      var svg = svgEl("svg", {
        class: "graph-svg",
        viewBox: "0 0 " + w + " " + h,
        role: "img",
        "aria-label": "Overview of all " + domainIds.length + " knowledge domains branching to subtopics and active concepts"
      });

      var edgeLayer = svgEl("g");
      svg.appendChild(edgeLayer);

      // Subtle center hub
      svg.appendChild(svgEl("circle", {
        cx: cx,
        cy: cy,
        r: 30,
        fill: "rgb(var(--w-card))",
        stroke: "rgb(var(--w-ink))",
        "stroke-width": 2
      }));
      svg.appendChild(svgEl("text", {
        x: cx,
        y: cy + 4,
        "text-anchor": "middle",
        class: "graph-node-label",
        text: "KALO"
      }));

      var domRx = 250;
      var domRy = 172;
      var subRx = 355;
      var subRy = 238;
      var leafRx = 415;
      var leafRy = 266;

      domainIds.forEach(function (domId, idx) {
        var dom = nodeById[domId];
        if (!dom) {
          return;
        }
        var angle = -Math.PI / 2 + (idx * 2 * Math.PI) / Math.max(1, domainIds.length);
        var dx = Math.round(cx + domRx * Math.cos(angle));
        var dy = Math.round(cy + domRy * Math.sin(angle));

        edgeLayer.appendChild(svgEl("line", {
          x1: cx,
          y1: cy,
          x2: dx,
          y2: dy,
          class: dom.total_interactions > 0 ? "graph-edge is-active" : "graph-edge"
        }));

        var subs = Array.isArray(dom.children) ? dom.children : [];
        subs.forEach(function (subId, sIdx) {
          var sub = nodeById[subId];
          if (!sub) {
            return;
          }
          var spread = (sIdx - (subs.length - 1) / 2) * 0.24;
          var sAngle = angle + spread;
          var sx = Math.round(cx + subRx * Math.cos(sAngle));
          var sy = Math.round(cy + subRy * Math.sin(sAngle));

          edgeLayer.appendChild(svgEl("line", {
            x1: dx,
            y1: dy,
            x2: sx,
            y2: sy,
            class: sub.total_interactions > 0 ? "graph-edge is-active" : "graph-edge"
          }));

          var subR = Math.max(7, Math.round(nodeRadiusForElo(1, sub.elo) * 0.62));
          var subGroup = svgEl("g", {
            class: appState.selectedConceptId === sub.id ? "graph-node is-selected" : "graph-node",
            tabindex: "0",
            role: "button",
            "aria-label": sub.name + ", Elo " + sub.elo,
            onClick: function () {
              appState.selectedConceptId = sub.id;
              renderSkillGraph();
            }
          });
          subGroup.appendChild(svgEl("circle", {
            cx: sx,
            cy: sy,
            r: subR,
            fill: attributionColor(sub.dominant_attribution),
            "fill-opacity": nodeOpacityForConfidence(sub.confidence),
            class: "graph-node-circle"
          }));
          subGroup.appendChild(svgEl("title", {
            text: dom.name + " -> " + sub.name + " (Elo " + sub.elo + ", conf " + Math.round(sub.confidence * 100) + "%)"
          }));
          svg.appendChild(subGroup);

          var activeLeaves = (sub.children || [])
            .map(function (cid) { return nodeById[cid]; })
            .filter(function (c) { return c && c.total_interactions > 0; });

          activeLeaves.forEach(function (leaf, lIdx) {
            var lAngle = sAngle + (lIdx - (activeLeaves.length - 1) / 2) * 0.08;
            var lx = Math.max(24, Math.min(w - 24, Math.round(cx + leafRx * Math.cos(lAngle))));
            var ly = Math.max(20, Math.min(h - 20, Math.round(cy + leafRy * Math.sin(lAngle))));
            edgeLayer.appendChild(svgEl("line", {
              x1: sx,
              y1: sy,
              x2: lx,
              y2: ly,
              class: "graph-edge is-active"
            }));
            var leafGroup = svgEl("g", {
              class: appState.selectedConceptId === leaf.id ? "graph-node is-selected" : "graph-node",
              tabindex: "0",
              role: "button",
              "aria-label": leaf.name + ", Elo " + leaf.elo,
              onClick: function () {
                appState.selectedConceptId = leaf.id;
                renderSkillGraph();
              }
            });
            leafGroup.appendChild(svgEl("circle", {
              cx: lx,
              cy: ly,
              r: Math.max(6, Math.round(nodeRadiusForElo(2, leaf.elo) * 0.65)),
              fill: attributionColor(leaf.dominant_attribution),
              "fill-opacity": nodeOpacityForConfidence(leaf.confidence),
              class: "graph-node-circle"
            }));
            leafGroup.appendChild(svgEl("title", {
              text: dom.name + " -> " + sub.name + " -> " + leaf.name + " (Elo " + leaf.elo + ")"
            }));
            svg.appendChild(leafGroup);
          });
        });

        var anchor = Math.cos(angle) > 0.2 ? "start" : (Math.cos(angle) < -0.2 ? "end" : "middle");
        var lDx = anchor === "start" ? 26 : (anchor === "end" ? -26 : 0);
        var lDy = anchor === "middle" ? (Math.sin(angle) < 0 ? -30 : 38) : -2;
        drawNodeGroup(svg, dom, dx, dy, anchor, lDx, lDy);
      });

      canvas.appendChild(svg);
    } else {
      var domNode = nodeById[appState.graphDomain];
      if (!domNode) {
        appState.graphDomain = "all";
        renderSkillGraph();
        return;
      }
      var subIds = Array.isArray(domNode.children) ? domNode.children : [];
      var leafGroups = subIds.map(function (sid) {
        var sn = nodeById[sid];
        return (sn && Array.isArray(sn.children) ? sn.children : [])
          .map(function (cid) { return nodeById[cid]; })
          .filter(Boolean);
      });
      var totalLeaves = leafGroups.reduce(function (acc, list) { return acc + Math.max(1, list.length); }, 0);
      var rowStep = 46;
      var svgH = Math.max(420, totalLeaves * rowStep + 54);
      var svgW = 820;

      var treeSvg = svgEl("svg", {
        class: "graph-svg",
        viewBox: "0 0 " + svgW + " " + svgH,
        role: "img",
        "aria-label": domNode.name + " 3-level skill hierarchy"
      });
      var treeEdges = svgEl("g");
      treeSvg.appendChild(treeEdges);

      var domX = 105;
      var domY = Math.round(svgH / 2);
      var subX = 335;
      var leafX = 585;

      var cursorY = 36;
      subIds.forEach(function (sid, sIndex) {
        var sub = nodeById[sid];
        if (!sub) {
          return;
        }
        var leaves = leafGroups[sIndex];
        var leafYs = [];
        if (leaves.length) {
          leaves.forEach(function () {
            leafYs.push(cursorY);
            cursorY += rowStep;
          });
        } else {
          leafYs.push(cursorY);
          cursorY += rowStep;
        }
        var subY = Math.round((leafYs[0] + leafYs[leafYs.length - 1]) / 2);

        treeEdges.appendChild(svgEl("path", {
          d: "M " + domX + " " + domY + " C " + (domX + 115) + " " + domY + ", " + (subX - 115) + " " + subY + ", " + subX + " " + subY,
          class: sub.total_interactions > 0 ? "graph-edge is-active" : "graph-edge"
        }));

        leaves.forEach(function (leaf, lIdx) {
          var ly = leafYs[lIdx];
          treeEdges.appendChild(svgEl("path", {
            d: "M " + subX + " " + subY + " C " + (subX + 110) + " " + subY + ", " + (leafX - 110) + " " + ly + ", " + leafX + " " + ly,
            class: leaf.total_interactions > 0 ? "graph-edge is-active" : "graph-edge"
          }));
          drawNodeGroup(treeSvg, leaf, leafX, ly, "start", 22, -2);
        });

        drawNodeGroup(treeSvg, sub, subX, subY, "middle", 0, -26);
      });

      drawNodeGroup(treeSvg, domNode, domX, domY, "middle", 0, 42);
      canvas.appendChild(treeSvg);
    }

    renderGraphInspector(nodeById);
  }

  function pickAudioMimeType() {
    if (typeof MediaRecorder === "undefined" || typeof MediaRecorder.isTypeSupported !== "function") {
      return "";
    }
    var candidates = [
      "audio/webm;codecs=opus",
      "audio/webm",
      "audio/mp4",
      "audio/ogg;codecs=opus"
    ];
    for (var i = 0; i < candidates.length; i++) {
      if (MediaRecorder.isTypeSupported(candidates[i])) {
        return candidates[i];
      }
    }
    return "";
  }

  function audioExtension(mime) {
    return mime.indexOf("mp4") >= 0 ? "mp4" : (mime.indexOf("ogg") >= 0 ? "ogg" : "webm");
  }

  async function toggleMicRecording(options) {
    var btn = options.button;
    var statusNode = options.statusNode;
    var onTranscript = options.onTranscript;
    var targetKey = options.targetKey;
    var idleText = options.idleText || "Record voice (max 25s)";

    if (appState.recorder && appState.recorder.state === "recording") {
      var wasSame = appState.recorderTarget === targetKey;
      stopRecording(false);
      if (wasSame) {
        return;
      }
    }

    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia || typeof MediaRecorder === "undefined") {
      if (statusNode) {
        statusNode.textContent = "Microphone recording is not supported in this browser. Type your text instead.";
      }
      showToast("Microphone recording is not supported in this browser.", true);
      return;
    }

    var stream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    } catch (err) {
      var msg = err && err.name === "NotAllowedError"
        ? "Microphone permission denied. Type your answer instead."
        : "Could not access microphone. Type your answer instead.";
      if (statusNode) {
        statusNode.textContent = msg;
      }
      showToast(msg, true);
      return;
    }

    var mimeType = pickAudioMimeType();
    var chunks = [];
    var recorder;
    try {
      recorder = mimeType ? new MediaRecorder(stream, { mimeType: mimeType }) : new MediaRecorder(stream);
    } catch (_err) {
      stream.getTracks().forEach(function (t) { t.stop(); });
      if (statusNode) {
        statusNode.textContent = "Audio recording failed to start. Type your text instead.";
      }
      return;
    }

    appState.recorder = recorder;
    appState.recorderStream = stream;
    appState.recorderTarget = targetKey;

    function updateRecBtn(secondsLeft) {
      if (btn) {
        btn.textContent = "Stop (" + secondsLeft + "s)";
        btn.classList.add("btn-recording");
      }
      if (statusNode) {
        statusNode.textContent = "Listening... auto-stops in " + secondsLeft + "s.";
      }
    }

    recorder.ondataavailable = function (ev) {
      if (ev.data && ev.data.size > 0) {
        chunks.push(ev.data);
      }
    };

    recorder.onstop = async function () {
      releaseRecorder(recorder, stream);
      var cancelled = Boolean(recorder._kaloCancelled);

      if (btn) {
        btn.textContent = idleText;
        btn.classList.remove("btn-recording");
      }
      if (cancelled) {
        if (statusNode) {
          statusNode.textContent = "";
        }
        return;
      }
      if (!chunks.length) {
        if (statusNode) {
          statusNode.textContent = "No audio captured. Please try again or type.";
        }
        return;
      }

      var actualMime = mimeType || (chunks[0] && chunks[0].type) || "audio/webm";
      var blob = new Blob(chunks, { type: actualMime });
      var fd = new FormData();
      fd.append("file", blob, "recording." + audioExtension(actualMime));
      fd.append("mode", "codemix");

      if (statusNode) {
        statusNode.textContent = "Transcribing audio...";
      }
      try {
        var res = await apiJson("/speech/transcribe", {
          method: "POST",
          body: fd
        });
        updateMockBanner(Boolean(res.mock));
        if (!res.ok || !res.text) {
          var sttErr = res.error || "Could not transcribe audio. Please type your text.";
          if (statusNode) {
            statusNode.textContent = sttErr;
          }
          showToast(sttErr, true);
          return;
        }
        onTranscript(res.text);
        if (statusNode) {
          statusNode.textContent = "Transcript ready to edit before submitting." + (res.mock ? " (mock)" : "");
        }
      } catch (err) {
        var errMsg = err.message || "Speech transcription failed. Please type your text.";
        if (statusNode) {
          statusNode.textContent = errMsg;
        }
        showToast(errMsg, true);
      }
    };

    recorder.start();
    startRecordTimer(recorder, updateRecBtn);
  }

  async function uploadDocForText(file, options) {
    var statusNode = options.statusNode;
    var onText = options.onText;
    var onThin = options.onThin;
    if (!file) {
      return;
    }
    if (file.size > MAX_UPLOAD_BYTES) {
      var sizeMsg = "File is too large (max 10 MB).";
      if (statusNode) {
        statusNode.textContent = sizeMsg;
      }
      showToast(sizeMsg, true);
      return;
    }
    var fd = new FormData();
    fd.append("file", file, file.name || "design.png");
    fd.append("language", appState.language || "en-IN");
    if (statusNode) {
      statusNode.textContent = "Reading upload...";
    }
    try {
      var res = await apiJson("/docs/parse", {
        method: "POST",
        body: fd
      });
      updateMockBanner(Boolean(res.mock));
      if (!res.ok) {
        var failMsg = res.error || "Document AI could not read this file. Please type the details.";
        if (statusNode) {
          statusNode.textContent = failMsg;
        }
        if (onThin) {
          onThin(false);
        }
        showToast(failMsg, true);
        return;
      }
      if (res.text) {
        onText(res.text);
      }
      if (onThin) {
        onThin(Boolean(res.thin));
      }
      if (statusNode) {
        statusNode.textContent = res.thin
          ? "Parsed with thin text. Please review and add details."
          : ("Text added to editor." + (res.mock ? " (mock)" : ""));
      }
    } catch (err) {
      var errMsg = err.message || "Document upload failed. Please type the details.";
      if (statusNode) {
        statusNode.textContent = errMsg;
      }
      if (onThin) {
        onThin(false);
      }
      showToast(errMsg, true);
    }
  }

  async function playAiVoice(text, btn, statusNode) {
    if (!text) {
      return;
    }
    if (appState.audioPlayingBtn === btn) {
      stopAudioPlayback();
      if (statusNode) {
        statusNode.textContent = "";
      }
      return;
    }
    stopAudioPlayback();
    btn.disabled = true;
    btn.textContent = "Loading AI voice...";
    if (statusNode) {
      statusNode.textContent = "";
    }
    try {
      var resp = await fetch("/speech/speak", {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text: text, language_code: appState.language || "en-IN" })
      });
      if (!resp.ok) {
        var msg = "AI voice is unavailable right now.";
        try {
          var errJson = await resp.json();
          if (errJson && errJson.error) {
            msg = errJson.error;
          }
        } catch (_err) {
          /* ignore */
        }
        throw new Error(msg);
      }
      var blob = await resp.blob();
      var url = URL.createObjectURL(blob);
      var audio = new Audio(url);
      appState.audioUrl = url;
      appState.audioPlayer = audio;
      appState.audioPlayingBtn = btn;
      btn.textContent = "Stop AI voice";
      btn.setAttribute("aria-pressed", "true");
      audio.addEventListener("ended", function () {
        stopAudioPlayback();
      });
      audio.addEventListener("error", function () {
        stopAudioPlayback();
        if (statusNode) {
          statusNode.textContent = "Could not play audio clip.";
        }
      });
      await audio.play();
    } catch (err) {
      stopAudioPlayback();
      btn.textContent = "Play AI voice";
      btn.setAttribute("aria-pressed", "false");
      if (statusNode) {
        statusNode.textContent = err.message || "AI voice is unavailable.";
      }
      showToast(err.message || "AI voice is unavailable.", true);
    } finally {
      btn.disabled = false;
    }
  }

  function appendTranscriptToTextarea(ta, text) {
    if (!ta) {
      return text;
    }
    var current = ta.value.trim();
    var next = current ? (current + "\n" + text.trim()) : text.trim();
    ta.value = next;
    ta.dispatchEvent(new Event("input", { bubbles: true }));
    return next;
  }

  function setTask(task, opts) {
    var options = opts || {};
    var prevId = appState.task ? appState.task.id : null;
    var prevState = appState.task ? appState.task.state : null;
    var unchanged = looksTheSame(appState.task, task);
    var prevLessonQ = appState.task && appState.task.lesson ? appState.task.lesson.question_id : "";
    var nextLessonQ = task && task.lesson ? task.lesson.question_id : "";
    appState.task = task;
    if (task && task.id) {
      safeStorageSet(STORAGE_TASK_KEY, task.id);
      updateMockBanner(Boolean(task.mock));
    } else {
      safeStorageSet(STORAGE_TASK_KEY, "");
    }
    if (!options.preservePreview) {
      appState.preview = null;
    }
    if (!options.silentDraftReset && (!task || task.id !== prevId || task.state !== prevState || prevLessonQ !== nextLessonQ)) {
      appState.draftAnswer = "";
      appState.assistOptionId = "";
      appState.assistOptionValue = "";
      appState.assistReason = "";
      appState.lessonRetryKey = "";
      appState.lessonRetryEventId = "";
      appState.lessonDraftQuestionId = nextLessonQ;
      appState.draftTaskId = task ? task.id : null;
      appState.draftTaskState = task ? task.state : null;
      appState.docThinTip = false;
      appState.docError = "";
      appState.voiceError = "";
      appState.taskError = "";
      stopAudioPlayback();
      stopRecording(true);
    }
    syncPolling();
    if (!unchanged) {
      renderCurrentTask();
    }
    var recentKey = task ? task.id + ":" + task.state : "";
    if (recentKey !== appState.recentKey) {
      appState.recentKey = recentKey;
      loadRecentTasks();
    }
  }

  async function loadRecentTasks() {
    var root = byId("recent-tasks-root");
    if (!root) {
      return;
    }
    var tasks;
    try {
      var data = await apiJson("/tasks");
      tasks = data && Array.isArray(data.tasks) ? data.tasks : [];
    } catch (_err) {
      return;
    }
    var activeId = appState.task ? appState.task.id : null;
    var others = tasks.filter(function (item) { return item.id !== activeId; });
    var wasOpen = Boolean(root.querySelector("details[open]"));
    clearNode(root);
    if (!others.length) {
      return;
    }
    var list = el("div", { className: "stack-sm" });
    others.forEach(function (item) {
      list.appendChild(el("button", {
        type: "button",
        className: "btn btn-secondary btn-sm recent-task-btn",
        onClick: function () {
          runTaskAction(async function () {
            setTask(await apiJson("/tasks/" + encodeURIComponent(item.id)));
            byId("current-task-root").scrollIntoView({ block: "start" });
          }, "Opening task...");
        }
      }, [
        el("span", { className: "recent-task-text", text: item.text }),
        el("span", { className: "pill pill-sand", text: STATE_LABELS[item.state] || item.state })
      ]));
    });
    var box = el("details", { className: "details-box" }, [
      el("summary", { text: "Recent tasks (" + others.length + ")" }),
      list
    ]);
    box.open = wasOpen || !appState.task;
    root.appendChild(box);
  }

  async function requestTaskPreview(taskId, hoursLeft) {
    var seq = ++appState.previewSeq;
    try {
      var data = await apiJson("/tasks/" + encodeURIComponent(taskId) + "/preview", {
        method: "POST",
        json: { hours_left: hoursLeft }
      });
      if (seq !== appState.previewSeq || !appState.task || appState.task.id !== taskId) {
        return;
      }
      appState.preview = data;
      updateDecisionPreviewUI();
    } catch (_err) {
      /* fail soft for live preview */
    }
  }

  function schedulePreview(taskId, hoursLeft) {
    if (appState.previewTimer) {
      clearTimeout(appState.previewTimer);
    }
    appState.previewTimer = setTimeout(function () {
      requestTaskPreview(taskId, hoursLeft);
    }, 100);
  }

  function updateDecisionPreviewUI() {
    var task = appState.task;
    if (!task || task.state !== "decided") {
      return;
    }
    var active = appState.preview || {
      mode: task.mode,
      outcome: task.mode,
      rule: task.rule,
      reason: task.reason,
      hours_left: task.hours_left
    };
    var displayMode = active.outcome || active.mode || task.mode;
    var hero = byId("decision-hero-box");
    if (hero) {
      hero.className = "decision-hero decision-hero-" + (
        displayMode === "direct" || displayMode === "assist" || displayMode === "lead" ? displayMode : "direct"
      );
    }
    var headline = byId("decision-mode-headline");
    if (headline) {
      headline.textContent = modeLabel(displayMode);
    }
    var reasonNode = byId("decision-reason-text");
    if (reasonNode) {
      reasonNode.textContent = active.reason || task.reason || "";
    }
    var previewBadge = byId("decision-preview-badge");
    var deadlineTile = byId("input-deadline-value");
    var sliderVal = byId("slider-hours-label");
    var hoursDiff = active.hours_left !== undefined && Number(active.hours_left) !== Number(task.hours_left);
    if (previewBadge) {
      previewBadge.hidden = !hoursDiff;
    }
    if (deadlineTile && active.hours_left !== undefined) {
      deadlineTile.textContent = formatHours(active.hours_left) + (hoursDiff ? " (unsaved)" : "");
    }
    if (sliderVal && active.hours_left !== undefined) {
      sliderVal.textContent = formatHours(active.hours_left);
    }
    var modeBtns = document.querySelectorAll("[data-change-mode-btn]");
    for (var i = 0; i < modeBtns.length; i++) {
      var btn = modeBtns[i];
      btn.setAttribute("aria-pressed", btn.getAttribute("data-change-mode-btn") === displayMode ? "true" : "false");
    }
  }

  function showProgressBanner(message) {
    var existing = byId("task-progress-banner");
    var root = byId("current-task-root");
    if (!message) {
      if (existing && existing.parentNode) {
        existing.parentNode.removeChild(existing);
      }
      return;
    }
    if (!existing) {
      existing = el("div", {
        id: "task-progress-banner",
        className: "progress-banner",
        role: "status",
        "aria-live": "polite"
      }, [
        el("span", { className: "progress-spinner", "aria-hidden": "true" }),
        el("span", { id: "task-progress-text", text: message })
      ]);
      if (root) {
        root.insertBefore(existing, root.firstChild);
      }
    } else {
      var label = byId("task-progress-text");
      if (label) {
        label.textContent = message;
      }
    }
  }

  async function runTaskAction(fn, progressMessage) {
    if (appState.busy) {
      return;
    }
    appState.busy = true;
    appState.taskError = "";
    showProgressBanner(progressMessage || "Working on it...");
    try {
      await fn();
    } catch (err) {
      appState.taskError = err.message || "Action failed. Please try again.";
      showToast(appState.taskError, true);
      renderCurrentTask();
    } finally {
      appState.busy = false;
      showProgressBanner("");
    }
  }

  function prefillNewTaskWithDeadline(taskText, hoursLeft, highRisk) {
    var ta = byId("task-text");
    if (ta) {
      ta.value = taskText || "";
    }
    var riskCb = byId("task-high-risk");
    if (riskCb) {
      riskCb.checked = Boolean(highRisk);
    }
    setDeadlinePreset(hoursLeft === null || hoursLeft === undefined ? "" : String(hoursLeft));
    switchTab("new", false);
    var submitBtn = byId("submit-task-btn");
    if (submitBtn) {
      submitBtn.focus();
    }
  }

  function renderDialogueHistory(dialogue, title) {
    if (!Array.isArray(dialogue) || !dialogue.length) {
      return null;
    }
    var list = el("div", { className: "dialogue-list" });
    dialogue.forEach(function (entry) {
      var role = entry.role || "system";
      var cls = role === "coach"
        ? "dialogue-item dialogue-coach"
        : role === "user"
          ? "dialogue-item dialogue-user"
          : "dialogue-item";
      var metaChildren = [
        el("span", { text: role + (entry.kind ? " (" + entry.kind + ")" : "") })
      ];
      if (entry.score !== null && entry.score !== undefined) {
        metaChildren.push(el("span", {
          className: "pill pill-sand",
          text: "score: " + Number(entry.score).toFixed(2)
        }));
      }
      list.appendChild(el("div", { className: cls }, [
        el("div", { className: "dialogue-meta" }, metaChildren),
        el("p", { className: "dialogue-text", text: entry.text || "" })
      ]));
    });
    if (title) {
      return el("details", { className: "details-box" }, [
        el("summary", { text: title + " (" + dialogue.length + ")" }),
        el("div", { className: "stack-sm" }, [list])
      ]);
    }
    return list;
  }

  function buildAiVoiceRow(textToSpeak) {
    var statusNode = el("span", { className: "hint-text", role: "status", "aria-live": "polite" });
    var btn = el("button", {
      type: "button",
      className: "btn btn-secondary btn-sm",
      "aria-pressed": "false",
      text: "Play AI voice",
      onClick: function () {
        playAiVoice(textToSpeak, btn, statusNode);
      }
    });
    return el("div", { className: "audio-controls" }, [
      btn,
      el("span", { className: "pill pill-sand", text: "AI voice" }),
      statusNode
    ]);
  }

  function buildAnswerControls(options) {
    var task = options.task;
    var textarea = el("textarea", {
      id: options.textareaId,
      className: "textarea",
      rows: options.rows || "4",
      maxlength: String(options.maxLength || MAX_ANSWER_CHARS),
      placeholder: options.placeholder || "Type your answer or use the microphone...",
      value: appState.draftAnswer
    });
    textarea.addEventListener("input", function () {
      appState.draftAnswer = textarea.value;
    });

    var micStatus = el("span", { className: "hint-text", role: "status", "aria-live": "polite" });
    var micBtn = el("button", {
      type: "button",
      className: "btn btn-secondary btn-sm",
      text: "Record voice (max 25s)",
      onClick: function () {
        toggleMicRecording({
          button: micBtn,
          statusNode: micStatus,
          targetKey: options.targetKey,
          idleText: "Record voice (max 25s)",
          onTranscript: function (txt) {
            appState.draftAnswer = appendTranscriptToTextarea(textarea, txt);
          }
        });
      }
    });

    var toolsRow = el("div", { className: "input-tools-row" }, [
      el("div", { className: "tool-control" }, [micBtn, micStatus])
    ]);

    var thinTip = null;
    if (options.allowPhoto) {
      var docStatus = el("span", { className: "hint-text", role: "status", "aria-live": "polite" });
      var docInputId = options.textareaId + "-doc";
      thinTip = el("div", {
        className: "notice notice-warn",
        role: "note",
        hidden: !appState.docThinTip,
        text: "Thin text detected from this upload. Please review and add missing details."
      });
      var docInput = el("input", {
        id: docInputId,
        type: "file",
        accept: "image/*,.pdf",
        className: "visually-hidden",
        onChange: function () {
          var file = docInput.files && docInput.files[0];
          if (file) {
            uploadDocForText(file, {
              statusNode: docStatus,
              onText: function (txt) {
                appState.draftAnswer = appendTranscriptToTextarea(textarea, txt);
              },
              onThin: function (isThin) {
                appState.docThinTip = isThin;
                thinTip.hidden = !isThin;
              }
            });
          }
          docInput.value = "";
        }
      });
      toolsRow.appendChild(el("div", { className: "tool-control" }, [
        el("label", {
          for: docInputId,
          className: "btn btn-secondary btn-sm file-label-btn",
          text: "Upload design photo"
        }),
        docInput,
        docStatus
      ]));
    }

    var box = el("div", { className: "stack-sm" }, [
      el("label", { for: options.textareaId, className: "field-label", text: options.label }),
      textarea,
      toolsRow,
      thinTip
    ]);

    return {
      container: box,
      textarea: textarea,
      getText: function () {
        return textarea.value;
      },
      setText: function (val) {
        textarea.value = val;
        appState.draftAnswer = val;
      }
    };
  }

  function buildJustDoItButton(task) {
    return el("button", {
      type: "button",
      className: "btn btn-just-do-it",
      text: "Just do it",
      onClick: function () {
        runTaskAction(async function () {
          var updated = await apiJson("/tasks/" + encodeURIComponent(task.id) + "/mode", {
            method: "POST",
            json: { mode: "direct", just_do_it: true }
          });
          setTask(updated);
          showToast("Switched to Direct mode.", false);
        });
      }
    });
  }

  function renderTaskHeader(task, allowJustDoIt) {
    var badges = [
      el("span", { className: modePillClass(task.mode), text: modeLabel(task.mode) })
    ];
    if (task.skill_label) {
      badges.push(el("span", { className: "pill pill-sand", text: task.skill_label }));
    }
    if (task.high_risk) {
      badges.push(el("span", { className: "pill pill-rose", text: "High risk" }));
    } else if (task.risk_unknown) {
      badges.push(el("span", { className: "pill pill-lemon", text: "Risk not checked" }));
    }
    var agentUrl = String(task.runner_url || "");
    if (/^https?:\/\//i.test(agentUrl)) {
      badges.push(el("a", {
        href: agentUrl,
        target: "_blank",
        rel: "noopener noreferrer",
        text: "Open in your agent"
      }));
    }
    return el("div", { className: "card card-compact stack-sm" }, [
      el("div", { className: "task-summary-bar" }, [
        el("div", { className: "stack-sm" }, [
          el("p", { className: "task-summary-text", text: task.text }),
          el("div", { className: "meta-row" }, badges)
        ]),
        allowJustDoIt ? buildJustDoItButton(task) : null
      ]),
      task.notice ? el("div", { className: "notice notice-warn", role: "note", text: task.notice }) : null,
      appState.taskError ? el("div", { className: "notice notice-danger", role: "alert", text: appState.taskError }) : null
    ]);
  }

  function renderNeedsSkill(task) {
    var prompt = task.prompt || {};
    var topOptions = Array.isArray(prompt.options) && prompt.options.length
      ? prompt.options
      : (Array.isArray(task.top_skills) ? task.top_skills.slice(0, 3) : []);

    var optGrid = el("div", { className: "option-grid" });
    topOptions.forEach(function (opt) {
      var skillId = typeof opt === "string" ? opt : opt.skill;
      var label = typeof opt === "string" ? opt : (opt.label || opt.skill);
      var probText = (opt && typeof opt === "object" && opt.probability !== undefined)
        ? Math.round(Number(opt.probability) * 100) + "% match"
        : "";
      optGrid.appendChild(el("button", {
        type: "button",
        className: "option-btn",
        onClick: function () {
          runTaskAction(async function () {
            var updated = await apiJson("/tasks/" + encodeURIComponent(task.id) + "/skill", {
              method: "POST",
              json: { skill: skillId }
            });
            setTask(updated);
          });
        }
      }, [
        el("span", { text: label }),
        probText ? el("span", { className: "option-btn-meta", text: probText }) : null
      ]));
    });

    var selectId = "other-skill-select";
    var selectEl = el("select", { id: selectId, className: "select" }, [
      el("option", { value: "", text: "Choose from all 16 skills..." })
    ]);
    ALL_SKILLS.forEach(function (s) {
      selectEl.appendChild(el("option", { value: s.id, text: s.label }));
    });

    var submitOther = el("button", {
      type: "button",
      className: "btn btn-primary",
      text: "Use selected skill",
      onClick: function () {
        if (!selectEl.value) {
          showToast("Please pick a skill from the list first.", true);
          selectEl.focus();
          return;
        }
        runTaskAction(async function () {
          var updated = await apiJson("/tasks/" + encodeURIComponent(task.id) + "/skill", {
            method: "POST",
            json: { skill: selectEl.value }
          });
          setTask(updated);
        });
      }
    });

    return el("div", { className: "card stack-md" }, [
      el("div", { className: "card-header" }, [
        el("h2", { className: "card-title", text: prompt.question || "Which skill matters most for this task?" }),
        el("p", {
          className: "card-subtitle",
          text: task.reason || "Picking the skill lets Kalo check the right history before choosing a mode."
        })
      ]),
      topOptions.length ? optGrid : null,
      el("div", { className: "card-subtle stack-sm" }, [
        el("label", { for: selectId, className: "field-label", text: "Something else" }),
        el("div", { className: "inline-select-row" }, [selectEl, submitOther])
      ]),
      el("div", { className: "action-bar" }, [
        el("span", { className: "hint-text", text: "Want to skip learning checks?" }),
        buildJustDoItButton(task)
      ])
    ]);
  }

  function renderNeedsLevel(task) {
    var prompt = task.prompt || {};
    if (task.needs_self_rating || prompt.kind === "self_rating") {
      var levels = [
        { level: 1, label: "New", desc: "Never or rarely used it" },
        { level: 2, label: "Some", desc: "Used it before, need reminders" },
        { level: 3, label: "Confident", desc: "Comfortable doing it solo" }
      ];
      var grid = el("div", { className: "option-grid" });
      levels.forEach(function (item) {
        grid.appendChild(el("button", {
          type: "button",
          className: "option-btn",
          onClick: function () {
            runTaskAction(async function () {
              var updated = await apiJson("/tasks/" + encodeURIComponent(task.id) + "/rating", {
                method: "POST",
                json: { level: item.level }
              });
              setTask(updated);
              loadSkills({ silent: true });
            });
          }
        }, [
          el("span", { text: item.label }),
          el("span", { className: "option-btn-meta", text: item.desc })
        ]));
      });

      return el("div", { className: "card stack-md" }, [
        el("div", { className: "card-header" }, [
          el("h2", { className: "card-title", text: prompt.question || ("How familiar are you with " + task.skill_label + " right now?") }),
          el("p", { className: "card-subtitle", text: "One click sets a low-confidence starting point. You can update it anytime." })
        ]),
        grid,
        el("div", { className: "action-bar" }, [
          el("button", {
            type: "button",
            className: "btn btn-ghost",
            text: "Skip",
            onClick: function () {
              runTaskAction(async function () {
                var updated = await apiJson("/tasks/" + encodeURIComponent(task.id) + "/answer", {
                  method: "POST",
                  json: { text: "", skip: true }
                });
                setTask(updated);
              });
            }
          }),
          buildJustDoItButton(task)
        ])
      ]);
    }

    var questionText = prompt.question || "Explain one core concept for this skill.";
    var ans = buildAnswerControls({
      task: task,
      textareaId: "level-answer-text",
      targetKey: "level",
      label: "Your answer (editable before submitting)",
      placeholder: "Write or record a brief answer..."
    });

    return el("div", { className: "card stack-md" }, [
      el("div", { className: "card-header" }, [
        el("span", { className: "pill pill-aqua", text: "Quick level check" }),
        el("h2", { className: "card-title", text: questionText }),
        el("p", { className: "card-subtitle", text: "One short question helps Kalo calibrate your current confidence." })
      ]),
      buildAiVoiceRow(questionText),
      ans.container,
      el("div", { className: "action-bar" }, [
        el("div", { className: "action-group" }, [
          el("button", {
            type: "button",
            className: "btn btn-primary",
            text: "Submit answer",
            onClick: function () {
              runTaskAction(async function () {
                var updated = await apiJson("/tasks/" + encodeURIComponent(task.id) + "/answer", {
                  method: "POST",
                  json: { text: ans.getText(), skip: false }
                });
                appState.draftAnswer = "";
                setTask(updated);
                loadSkills({ silent: true });
              }, "Checking your design...");
            }
          }),
          el("button", {
            type: "button",
            className: "btn btn-ghost",
            text: "Skip check",
            onClick: function () {
              runTaskAction(async function () {
                var updated = await apiJson("/tasks/" + encodeURIComponent(task.id) + "/answer", {
                  method: "POST",
                  json: { text: "", skip: true }
                });
                setTask(updated);
              });
            }
          })
        ]),
        buildJustDoItButton(task)
      ])
    ]);
  }

  function renderDecisionCard(task) {
    var active = appState.preview || {
      mode: task.mode,
      outcome: task.mode,
      rule: task.rule,
      reason: task.reason,
      hours_left: task.hours_left
    };
    var displayMode = active.outcome || active.mode || task.mode;
    var inputs = task.inputs || {};
    var scoreVal = inputs.score !== undefined ? Number(inputs.score) : 0;
    var confVal = inputs.confidence !== undefined ? Number(inputs.confidence) : 0;
    var daysVal = inputs.days_since;
    var isRusty = daysVal !== null && daysVal !== undefined && Number(daysVal) > 28;
    var timesDone = inputs.times_done !== undefined ? Number(inputs.times_done) : 0;
    var initialHours = active.hours_left !== null && active.hours_left !== undefined
      ? Math.max(1, Math.min(168, Math.round(Number(active.hours_left))))
      : 1;
    var hoursDiff = active.hours_left !== undefined && Number(active.hours_left) !== Number(task.hours_left);

    var sliderMoved = Boolean(appState.preview);

    var sliderInput = el("input", {
      id: "live-deadline-slider",
      type: "range",
      className: "deadline-range",
      min: "1",
      max: "168",
      step: "1",
      value: String(initialHours),
      "aria-label": "Preview deadline in hours"
    });
    var sliderLabel = el("span", {
      id: "slider-hours-label",
      className: "slider-value",
      text: formatHours(active.hours_left !== undefined ? active.hours_left : task.hours_left)
    });

    function onSliderChange(val) {
      var h = Math.max(1, Math.min(168, Number(val)));
      sliderMoved = true;
      sliderInput.value = String(h);
      sliderLabel.textContent = formatHours(h);
      schedulePreview(task.id, h);
    }

    sliderInput.addEventListener("input", function () {
      onSliderChange(sliderInput.value);
    });

    var pendingConfirmBox = el("div", {
      id: "high-risk-mode-confirm",
      className: "notice notice-warn stack-sm",
      hidden: true
    });

    async function syncSliderDeadlineIfNeeded() {
      if (appState.previewTimer) {
        clearTimeout(appState.previewTimer);
        appState.previewTimer = null;
      }
      var sliderHours = Number(sliderInput.value);
      var hasDiff = sliderMoved && Number.isFinite(sliderHours) && (task.hours_left === null || sliderHours !== Number(task.hours_left));
      if (!hasDiff) {
        return task;
      }
      return await apiJson("/tasks/" + encodeURIComponent(task.id) + "/deadline", {
        method: "POST",
        json: { hours_left: sliderHours }
      });
    }

    function showHighRiskModeConfirm(targetMode) {
      clearNode(pendingConfirmBox);
      pendingConfirmBox.hidden = false;
      pendingConfirmBox.appendChild(el("p", {
        text: (task.high_risk ? "This task is marked high risk." : "The risk of this task was not checked.") + " Confirm switching from Direct to " + modeLabel(targetMode) + "?"
      }));
      pendingConfirmBox.appendChild(el("div", { className: "action-group" }, [
        el("button", {
          type: "button",
          className: "btn btn-primary btn-sm",
          text: "Confirm switch to " + modeLabel(targetMode),
          onClick: function () {
            runTaskAction(async function () {
              var baseTask = await syncSliderDeadlineIfNeeded();
              var updated = await apiJson("/tasks/" + encodeURIComponent(baseTask.id) + "/mode", {
                method: "POST",
                json: { mode: targetMode, just_do_it: false, confirm_high_risk: true }
              });
              setTask(updated);
              showToast("Mode changed to " + modeLabel(targetMode) + ".", false);
            });
          }
        }),
        el("button", {
          type: "button",
          className: "btn btn-secondary btn-sm",
          text: "Cancel",
          onClick: function () {
            pendingConfirmBox.hidden = true;
          }
        })
      ]));
    }

    var skillMatchText = task.tag_probability >= 0.999
      ? "Confirmed by you"
      : (Math.round(Number(task.tag_probability || 0) * 100) + "% tag match");

    var riskToggleBtn = el("button", {
      type: "button",
      className: "btn btn-secondary btn-sm",
      text: task.high_risk ? "Lower risk" : "Mark high risk",
      onClick: function () {
        runTaskAction(async function () {
          var updated = await apiJson("/tasks/" + encodeURIComponent(task.id) + "/risk", {
            method: "POST",
            json: { high_risk: !task.high_risk }
          });
          setTask(updated);
          showToast(updated.high_risk ? "Marked as high risk." : "Risk lowered (logged).", false);
        });
      }
    });

    var modeButtons = ["direct", "assist", "lead"].map(function (m) {
      return el("button", {
        type: "button",
        className: "btn btn-sm",
        "data-change-mode-btn": m,
        "aria-pressed": displayMode === m ? "true" : "false",
        text: modeLabel(m),
        onClick: function () {
          if ((task.high_risk || task.risk_unknown) && (m === "assist" || m === "lead")) {
            showHighRiskModeConfirm(m);
            return;
          }
          runTaskAction(async function () {
            var baseTask = await syncSliderDeadlineIfNeeded();
            var updated = await apiJson("/tasks/" + encodeURIComponent(baseTask.id) + "/mode", {
              method: "POST",
              json: { mode: m, just_do_it: false }
            });
            setTask(updated);
            showToast("Mode changed to " + modeLabel(m) + ".", false);
          });
        }
      });
    });

    return el("div", { className: "card stack-lg" }, [
      el("div", {
        id: "decision-hero-box",
        className: "decision-hero decision-hero-" + (
          displayMode === "direct" || displayMode === "assist" || displayMode === "lead" ? displayMode : "direct"
        )
      }, [
        el("div", { className: "decision-hero-top" }, [
          el("h2", { id: "decision-mode-headline", className: "mode-headline", text: modeLabel(displayMode) }),
          el("span", {
            id: "decision-preview-badge",
            className: "pill pill-sand",
            hidden: !hoursDiff,
            text: "Live preview"
          })
        ]),
        el("p", { id: "decision-reason-text", className: "decision-reason", text: active.reason || task.reason || "" })
      ]),

      el("div", { className: "slider-box" }, [
        el("div", { className: "slider-header" }, [
          el("label", { for: "live-deadline-slider", className: "field-label", text: "Live deadline slider" }),
          sliderLabel
        ]),
        el("div", { className: "slider-row" }, [
          sliderInput,
          el("div", { className: "slider-presets" }, [
            el("button", {
              type: "button",
              className: "btn btn-sm btn-secondary",
              text: "1 hour",
              onClick: function () { onSliderChange(1); }
            }),
            el("button", {
              type: "button",
              className: "btn btn-sm btn-secondary",
              text: "6 days",
              onClick: function () { onSliderChange(144); }
            })
          ])
        ]),
        el("div", { className: "action-bar" }, [
          el("p", { className: "hint-text", text: "Moving the slider previews the rules immediately. Clicking Start saves this deadline and runs the shown mode." })
        ])
      ]),

      el("div", { className: "stack-sm" }, [
        el("h3", { className: "card-title", text: "The 5 inputs" }),
        el("div", { className: "inputs-grid" }, [
          el("div", { className: "input-tile" }, [
            el("span", { className: "input-tile-label", text: "1. Skill" }),
            el("span", { className: "input-tile-value", text: task.skill_label || task.skill || "Unknown" }),
            el("span", { className: "input-tile-sub", text: skillMatchText })
          ]),
          el("div", { className: "input-tile" }, [
            el("span", { className: "input-tile-label", text: "2. Skill score" }),
            el("span", {
              className: "input-tile-value",
              text: (timesDone > 0 || confVal > 0) ? (Math.round(scoreVal) + " / 100") : "Not rated yet"
            }),
            el("span", {
              className: "input-tile-sub",
              text: "Confidence: " + confidenceBand(confVal) + (confVal < 0.4 ? " (still learning)" : "")
            })
          ]),
          el("div", { className: "input-tile" }, [
            el("span", { className: "input-tile-label", text: "3. Familiarity" }),
            el("span", { className: "input-tile-value", text: timesDone + (timesDone === 1 ? " time done" : " times done") }),
            el("span", {
              className: "input-tile-sub",
              text: "Last: " + formatDaysSince(daysVal) + (isRusty ? " (Rusty)" : "")
            })
          ]),
          el("div", { className: "input-tile" }, [
            el("span", { className: "input-tile-label", text: "4. Risk" }),
            el("span", {
              className: "input-tile-value",
              text: task.high_risk ? "High risk" : "Low risk"
            }),
            task.risk_reason ? el("span", { className: "input-tile-sub", text: task.risk_reason }) : null,
            riskToggleBtn
          ]),
          el("div", { className: "input-tile" }, [
            el("span", { className: "input-tile-label", text: "5. Deadline" }),
            el("span", {
              id: "input-deadline-value",
              className: "input-tile-value",
              text: formatHours(active.hours_left !== undefined ? active.hours_left : task.hours_left)
            }),
            el("span", {
              className: "input-tile-sub",
              text: task.hours_left === null ? "Unknown treated as urgent" : "Saved: " + formatHours(task.hours_left)
            })
          ])
        ])
      ]),

      pendingConfirmBox,

      el("div", { className: "action-bar" }, [
        el("div", { className: "action-group" }, [
          el("button", {
            type: "button",
            className: "btn btn-primary btn-lg",
            text: "Start",
            onClick: function (ev) {
              ev.currentTarget.disabled = true;
              runTaskAction(async function () {
                var currentTask = await syncSliderDeadlineIfNeeded();
                if (currentTask.state !== "decided") {
                  setTask(currentTask);
                  return;
                }
                var updated = await apiJson("/tasks/" + encodeURIComponent(currentTask.id) + "/start", {
                  method: "POST"
                });
                setTask(updated);
                if (updated.state === "explain" || updated.state === "done" || updated.state === "awaiting_approval") {
                  loadSkills({ silent: true });
                }
              }, "Starting task and generating preview...");
            }
          }),
          buildJustDoItButton(task)
        ]),
        el("div", { className: "action-group", role: "group", "aria-label": "Change mode" }, [
          el("span", { className: "muted-label", text: "Change mode:" })
        ].concat(modeButtons))
      ])
    ]);
  }

  function makeEventId(key) {
    if (appState.lessonRetryKey !== key || !appState.lessonRetryEventId) {
      appState.lessonRetryKey = key;
      if (window.crypto && typeof window.crypto.randomUUID === "function") {
        appState.lessonRetryEventId = window.crypto.randomUUID();
      } else {
        appState.lessonRetryEventId = "ev_" + Date.now() + "_" + Math.random().toString(36).slice(2, 10);
      }
    }
    return appState.lessonRetryEventId;
  }

  function renderStructuredLesson(task) {
    var lesson = task.lesson;
    var mode = lesson.mode === "assist" ? "assist" : "lead";
    var total = Number(lesson.total || 0);
    var completed = Number(lesson.completed || 0);
    var pct = total > 0 ? Math.min(100, Math.round((completed / total) * 100)) : 0;
    var q = lesson.question || null;

    var ans = buildAnswerControls({
      task: task,
      textareaId: "lesson-custom-answer",
      targetKey: mode,
      rows: "3",
      maxLength: mode === "lead" ? MAX_DESIGN_CHARS : MAX_ANSWER_CHARS,
      allowPhoto: mode === "lead",
      label: "E. Write your own answer",
      placeholder: "Explain your choice or ask for clarification..."
    });

    async function sendLesson(action, optionId, textOverride, loadingMsg) {
      var answerText = (textOverride !== undefined ? textOverride : ans.getText()).trim();
      var retryKey = JSON.stringify([task.id, lesson.question_id, lesson.revision, action, optionId || "", answerText]);
      var eventId = makeEventId(retryKey);
      await runTaskAction(async function () {
        var updated = await apiJson("/tasks/" + encodeURIComponent(task.id) + "/answer", {
          method: "POST",
          json: {
            text: answerText,
            skip: action === "skip",
            action: action,
            option_id: optionId || null,
            question_id: lesson.question_id,
            revision: lesson.revision,
            event_id: eventId
          }
        });
        setTask(updated);
        loadSkills({ silent: true });
      }, loadingMsg || (action === "skip" ? "Ending learning and handing off to the runner..." : "Checking your answer..."));
    }

    var decisionList = null;
    if (Array.isArray(lesson.decisions) && lesson.decisions.length) {
      var listNode = el("div", { className: "lesson-decisions", "aria-label": "Teaching plan progress" });
      lesson.decisions.forEach(function (item) {
        var isCurrent = Boolean(q && q.decision_id === item.id);
        var sourceLabel = item.source === "learner"
          ? "Your decision"
          : (item.source === "ai" ? "AI default" : (isCurrent ? "Current" : "Pending"));
        var badgeClass = item.source === "learner"
          ? "pill pill-ok"
          : (item.source === "ai" ? "pill pill-sand" : (isCurrent ? "pill pill-aqua" : "pill pill-sand"));
        listNode.appendChild(el("div", {
          className: "lesson-decision-item" + (isCurrent ? " is-current" : "")
        }, [
          el("div", { className: "lesson-decision-body" }, [
            el("strong", { text: item.component }),
            el("span", { className: "hint-text", text: item.resolution || item.skill_name })
          ]),
          el("span", { className: badgeClass, text: sourceLabel })
        ]));
      });
      decisionList = listNode;
    }

    var constraintsBox = null;
    var hasConstraints = Array.isArray(lesson.constraints) && lesson.constraints.length;
    var hasAssumptions = Array.isArray(lesson.assumptions) && lesson.assumptions.length;
    if (hasConstraints || hasAssumptions) {
      var metaChildren = [el("summary", { text: "Task constraints & assumptions" })];
      if (hasConstraints) {
        metaChildren.push(el("ul", { className: "lesson-meta-list" }, lesson.constraints.map(function (c) {
          return el("li", { text: String(c) });
        })));
      }
      if (hasAssumptions) {
        metaChildren.push(el("p", { className: "hint-text", text: "Assumptions:" }));
        metaChildren.push(el("ul", { className: "lesson-meta-list" }, lesson.assumptions.map(function (a) {
          return el("li", { text: String(a) });
        })));
      }
      constraintsBox = el("details", { className: "details-box" }, metaChildren);
    }

    var errorBox = lesson.error ? el("div", { className: "notice notice-warn stack-sm", role: "alert" }, [
      el("p", { text: lesson.error }),
      el("div", { className: "action-group" }, [
        el("button", {
          type: "button",
          className: "btn btn-secondary btn-sm",
          text: "Retry teaching",
          onClick: function () {
            sendLesson("retry", null, "", "Preparing a new teaching plan...");
          }
        }),
        el("button", {
          type: "button",
          className: "btn btn-ghost btn-sm",
          text: "End learning and let AI continue",
          onClick: function () {
            sendLesson("skip", null, "", "Ending learning and handing off to the runner...");
          }
        })
      ])
    ]) : null;

    var feedbackBox = lesson.feedback ? el("div", { className: "lesson-feedback", role: "status" }, [
      el("p", { text: lesson.feedback })
    ]) : null;

    var questionCard = null;
    if (q) {
      var optionButtons = (Array.isArray(q.options) ? q.options : []).map(function (opt) {
        return el("button", {
          type: "button",
          className: "btn btn-secondary lesson-option-btn",
          onClick: function () {
            sendLesson("answer", opt.id, opt.id + ". " + opt.text);
          }
        }, [
          el("span", { className: "lesson-option-key", text: opt.id + "." }),
          el("span", { text: opt.text })
        ]);
      });
      optionButtons.push(el("button", {
        type: "button",
        className: "btn btn-secondary lesson-option-btn",
        onClick: function () {
          ans.textarea.focus();
        }
      }, [
        el("span", { className: "lesson-option-key", text: "E." }),
        el("span", { text: "Write my own answer" })
      ]));

      questionCard = el("div", { className: "stack-md" }, [
        el("div", { className: "lesson-context-box" }, [
          el("span", { className: "pill pill-aqua", text: q.skill_name || "Design decision" }),
          q.explanation ? el("p", { text: q.explanation }) : null,
          q.example ? el("p", { className: "hint-text lesson-example-text", text: q.example }) : null,
          el("p", { text: q.context })
        ]),
        el("h3", { className: "card-title", text: q.question }),
        el("div", { className: "stack-sm" }, optionButtons),
        el("div", { className: "action-group" }, [
          el("button", {
            type: "button",
            className: "btn btn-ghost btn-sm",
            text: "I'm not sure",
            onClick: function () {
              sendLesson("uncertainty", null, "I don't know yet. Please explain with a smaller example.", "Preparing a simpler explanation...");
            }
          }),
          el("button", {
            type: "button",
            className: "btn btn-ghost btn-sm",
            text: "Explain the question",
            onClick: function () {
              sendLesson("clarification", null, "Please clarify this question and its context.", "Clarifying the question...");
            }
          })
        ]),
        ans.container
      ]);
    }

    var proposedBlock = null;
    if (mode === "assist" && Array.isArray(lesson.proposed_plan) && lesson.proposed_plan.length) {
      proposedBlock = el("details", { className: "details-box" }, [
        el("summary", { text: "Proposed AI plan (" + lesson.proposed_plan.length + " parts)" }),
        el("ul", { className: "lesson-meta-list" }, lesson.proposed_plan.map(function (item) {
          return el("li", { text: item.component + ": " + item.proposal });
        }))
      ]);
    }

    return el("div", { className: "card stack-md" }, [
      el("div", { className: "card-header" }, [
        el("div", { className: "lesson-progress-row" }, [
          el("span", {
            className: mode === "assist" ? "pill pill-assist" : "pill pill-lead",
            text: mode === "assist" ? "Assist: guided decisions" : "You lead: design plan"
          }),
          el("span", {
            className: "pill pill-sand",
            text: total > 0 ? ("Progress: " + completed + " / " + total) : "Preparing plan"
          })
        ]),
        el("h2", { className: "card-title", text: lesson.title || "Learning plan" }),
        total > 0 ? el("div", { className: "lesson-progress-track", "aria-label": completed + " of " + total + " decisions completed" }, [
          el("div", { className: "lesson-progress-fill", style: "width: " + pct + "%" })
        ]) : null
      ]),
      constraintsBox,
      proposedBlock,
      decisionList,
      errorBox,
      feedbackBox,
      questionCard,
      el("div", { className: "action-bar" }, [
        el("div", { className: "action-group" }, [
          q ? el("button", {
            type: "button",
            className: "btn btn-primary",
            text: "Submit answer",
            onClick: function () {
              if (!ans.getText().trim()) {
                showToast("Pick an option A-D or write your own answer first.", true);
                ans.textarea.focus();
                return;
              }
              sendLesson("answer", null);
            }
          }) : null,
          el("button", {
            type: "button",
            className: "btn btn-ghost",
            text: "End learning and let AI continue",
            onClick: function () {
              sendLesson("skip", null, "", "Ending learning and handing off to the runner...");
            }
          })
        ]),
        buildJustDoItButton(task)
      ]),
      renderDialogueHistory(task.dialogue, "Conversation so far")
    ]);
  }

  function renderCollectingAssist(task) {
    if (task.lesson && typeof task.lesson === "object") {
      return renderStructuredLesson(task);
    }
    var prompt = task.prompt || {};
    var questionText = prompt.question || "Which approach fits this task best?";
    var selectedOption = appState.assistOptionValue;
    var optionBtns = [];

    var reasonArea = el("textarea", {
      id: "assist-reason-text",
      className: "textarea",
      rows: "2",
      maxlength: String(MAX_ANSWER_CHARS),
      placeholder: "Optional: explain briefly in your own words why you picked this option...",
      value: appState.assistReason,
      onInput: function () {
        appState.assistReason = reasonArea.value;
      }
    });
    var reasonBox = el("div", { id: "assist-why-box", className: "stack-sm", hidden: !selectedOption }, [
      el("label", { for: "assist-reason-text", className: "field-label", text: "Why this one? (optional)" }),
      reasonArea,
      el("p", {
        className: "hint-text",
        text: "Picking a suggested option records your choice without changing your skill bar. Only your own reason is scored."
      })
    ]);

    var ans = buildAnswerControls({
      task: task,
      textareaId: "assist-answer-text",
      targetKey: "assist",
      label: "Or write your own decision",
      placeholder: "Write your own approach instead of picking an option above..."
    });

    var optBlock = null;
    var selectedOptionId = appState.assistOptionId;
    var rawOptionItems = Array.isArray(prompt.option_items) && prompt.option_items.length
      ? prompt.option_items
      : (Array.isArray(prompt.options) ? prompt.options.map(function (optText, idx) {
          var s = String(optText);
          return { id: "opt_" + idx, value: s, label: s };
        }) : []);
    if (rawOptionItems.length) {
      var grid = el("div", { className: "option-grid" });
      rawOptionItems.forEach(function (item) {
        var optId = String(item.id || "");
        var optValue = String(item.value || item.label || "");
        var optLabel = String(item.label || item.value || "");
        var btn = el("button", {
          type: "button",
          className: "option-btn",
          "data-option-id": optId,
          "aria-pressed": selectedOptionId === optId ? "true" : "false",
          text: optLabel,
          onClick: function () {
            var deselect = selectedOptionId === optId;
            selectedOptionId = deselect ? "" : optId;
            selectedOption = deselect ? "" : optValue;
            appState.assistOptionId = selectedOptionId;
            appState.assistOptionValue = selectedOption;
            for (var i = 0; i < optionBtns.length; i++) {
              optionBtns[i].setAttribute(
                "aria-pressed",
                optionBtns[i].getAttribute("data-option-id") === selectedOptionId ? "true" : "false"
              );
            }
            reasonBox.hidden = !selectedOption;
            if (selectedOption) {
              reasonArea.focus();
            }
          }
        });
        optionBtns.push(btn);
        grid.appendChild(btn);
      });
      optBlock = el("div", { className: "stack-sm" }, [
        el("span", { className: "field-label", text: "Suggested options (optional)" }),
        grid
      ]);
    }

    return el("div", { className: "card stack-md" }, [
      el("div", { className: "card-header" }, [
        el("span", { className: "pill pill-assist", text: "Assist: key decisions" }),
        el("h2", { className: "card-title", text: questionText }),
        el("p", { className: "card-subtitle", text: "Make the key decisions and Kalo handles the rest." })
      ]),
      buildAiVoiceRow(questionText),
      optBlock,
      reasonBox,
      ans.container,
      el("div", { className: "action-bar" }, [
        el("div", { className: "action-group" }, [
          el("button", {
            type: "button",
            className: "btn btn-primary",
            text: "Submit decision",
            onClick: function () {
              var customText = ans.getText().trim();
              if (!selectedOption && !customText) {
                showToast("Pick an option or enter your decision first.", true);
                ans.textarea.focus();
                return;
              }
              runTaskAction(async function () {
                var payload = selectedOption
                  ? {
                      text: selectedOption,
                      selected_option: selectedOption,
                      option_id: selectedOptionId || null,
                      reason: reasonArea.value.trim(),
                      skip: false
                    }
                  : { text: customText, skip: false };
                var updated = await apiJson("/tasks/" + encodeURIComponent(task.id) + "/answer", {
                  method: "POST",
                  json: payload
                });
                setTask(updated);
                loadSkills({ silent: true });
              }, "Recording decision and generating code preview...");
            }
          }),
          el("button", {
            type: "button",
            className: "btn btn-ghost",
            text: "Skip",
            onClick: function () {
              runTaskAction(async function () {
                var updated = await apiJson("/tasks/" + encodeURIComponent(task.id) + "/answer", {
                  method: "POST",
                  json: { text: "", skip: true }
                });
                setTask(updated);
              });
            }
          })
        ]),
        buildJustDoItButton(task)
      ]),
      renderDialogueHistory(task.dialogue, "Conversation so far")
    ]);
  }

  function renderCollectingLead(task) {
    if (task.lesson && typeof task.lesson === "object") {
      return renderStructuredLesson(task);
    }
    var prompt = task.prompt || {};
    var questionText = prompt.question || "Describe your design: main parts, data flow, one edge case, and how you will know it is done.";
    var checklist = prompt.checklist || {};
    var checklistGrid = el("div", { className: "checklist-grid", "aria-label": "Design checklist" });
    CHECKLIST_LABELS.forEach(function (item) {
      var covered = Boolean(checklist[item.key]);
      checklistGrid.appendChild(el("div", {
        className: covered ? "checklist-item checklist-covered" : "checklist-item checklist-missing"
      }, [
        el("span", { text: item.label }),
        el("span", {
          className: covered ? "pill pill-ok" : "pill pill-rose",
          text: covered ? "Covered" : "Missing"
        })
      ]));
    });

    var ans = buildAnswerControls({
      task: task,
      textareaId: "lead-design-text",
      targetKey: "lead",
      rows: "5",
      maxLength: MAX_DESIGN_CHARS,
      allowPhoto: true,
      label: prompt.checklist
        ? "Add what is missing (your earlier text is already saved)"
        : "Your design (type, record voice, or upload a photo)",
      placeholder: prompt.checklist
        ? "Write only the parts marked Missing..."
        : "Describe the main parts, data flow, one edge case, and done criteria..."
    });

    var fillGapsBtn = prompt.can_fill_gaps ? el("button", {
      type: "button",
      className: "btn btn-secondary",
      text: "Fill the gaps for me",
      onClick: function () {
        runTaskAction(async function () {
          var updated = await apiJson("/tasks/" + encodeURIComponent(task.id) + "/answer", {
            method: "POST",
            json: { text: ans.getText(), skip: false, fill_gaps: true }
          });
          setTask(updated);
          loadSkills({ silent: true });
        });
      }
    }) : null;

    var hintsHistory = Array.isArray(task.dialogue) && task.dialogue.length
      ? el("div", { className: "stack-sm" }, [
          el("h3", { className: "card-title", text: "Hints and attempts" }),
          renderDialogueHistory(task.dialogue, null)
        ])
      : null;

    return el("div", { className: "card stack-md" }, [
      el("div", { className: "card-header" }, [
        el("div", { className: "meta-row" }, [
          el("span", { className: "pill pill-lead", text: "You lead: design" }),
          el("span", { className: "pill pill-sand", text: "Hints used: " + Number(task.hints_used || 0) })
        ]),
        el("h2", { className: "card-title", text: questionText }),
        el("p", { className: "card-subtitle", text: "Cover all four parts below. Kalo builds only what you describe." })
      ]),
      buildAiVoiceRow(questionText),
      checklistGrid,
      hintsHistory,
      ans.container,
      el("div", { className: "action-bar" }, [
        el("div", { className: "action-group" }, [
          el("button", {
            type: "button",
            className: "btn btn-primary",
            text: "Check design",
            onClick: function () {
              if (!ans.getText().trim()) {
                showToast("Write, record, or upload your design first.", true);
                ans.textarea.focus();
                return;
              }
              runTaskAction(async function () {
                var updated = await apiJson("/tasks/" + encodeURIComponent(task.id) + "/answer", {
                  method: "POST",
                  json: { text: ans.getText(), skip: false }
                });
                appState.draftAnswer = "";
                setTask(updated);
                loadSkills({ silent: true });
              }, "Checking your design...");
            }
          }),
          fillGapsBtn
        ]),
        buildJustDoItButton(task)
      ])
    ]);
  }

  function renderReady(task) {
    return el("div", { className: "card stack-md" }, [
      el("div", { className: "card-header" }, [
        el("h2", { className: "card-title", text: "Ready to run" }),
        el("p", { className: "card-subtitle", text: "Your brief is prepared. Start the runner to generate the result." })
      ]),
      task.runner_status ? el("p", { className: "hint-text", text: "Runner status: " + task.runner_status }) : null,
      el("div", { className: "action-bar" }, [
        el("button", {
          type: "button",
          className: "btn btn-primary",
          text: "Retry start",
          onClick: function () {
            runTaskAction(async function () {
              var updated = await apiJson("/tasks/" + encodeURIComponent(task.id) + "/start", {
                method: "POST"
              });
              setTask(updated);
              if (updated.state === "explain" || updated.state === "done") {
                loadSkills({ silent: true });
              }
            });
          }
        }),
        buildJustDoItButton(task)
      ])
    ]);
  }

  function renderRunning(task) {
    return el("div", { className: "card stack-md" }, [
      el("div", { className: "running-box", role: "status", "aria-live": "polite" }, [
        el("div", { className: "spinner", "aria-hidden": "true" }),
        el("div", { className: "stack-sm" }, [
          el("strong", { text: task.runner === "demo" ? "Generating code preview..." : "Generating result..." }),
          el("span", { className: "hint-text", text: "Checking status every 1.5 seconds." })
        ])
      ]),
      el("div", { className: "action-bar" }, [
        el("button", {
          type: "button",
          className: "btn btn-secondary btn-sm",
          text: "Check status now",
          onClick: function () {
            runTaskAction(async function () {
              var updated = await apiJson("/tasks/" + encodeURIComponent(task.id));
              setTask(updated, { silentDraftReset: true });
              if (updated.state === "explain" || updated.state === "done") {
                loadSkills({ silent: true });
              }
            });
          }
        })
      ])
    ]);
  }

  function renderResultCard(task) {
    var result = task.result;
    if (!result) {
      return null;
    }
    var codeText = typeof result.code === "string" ? result.code : "";
    var copyBtn = el("button", {
      type: "button",
      className: "btn btn-secondary btn-sm",
      text: "Copy code",
      onClick: async function () {
        if (!navigator.clipboard || !navigator.clipboard.writeText) {
          showToast("Copy is not available in this browser.", true);
          return;
        }
        try {
          await navigator.clipboard.writeText(codeText);
          copyBtn.textContent = "Copied";
          setTimeout(function () {
            copyBtn.textContent = "Copy code";
          }, 1500);
        } catch (_err) {
          showToast("Could not copy to clipboard.", true);
        }
      }
    });

    var badges = [];
    if (result.label) {
      badges.push(el("span", { className: "pill pill-lemon", text: result.label }));
    }
    if (result.model) {
      badges.push(el("span", { className: "pill pill-sand", text: result.model }));
    }
    if (result.mock) {
      badges.push(el("span", { className: "pill pill-sand", text: "mock" }));
    }
    if (task.approval_status === "approved") {
      badges.push(el("span", { className: "pill pill-ok", text: "Approved" }));
    } else if (task.approval_status === "rejected") {
      badges.push(el("span", { className: "pill pill-rose", text: "Rejected" }));
    } else if (task.approval_status === "pending") {
      badges.push(el("span", { className: "pill pill-lemon", text: "Waiting for your approval" }));
    }

    var codeEl = el("code");
    codeEl.textContent = codeText;
    var preEl = el("pre", { className: "code-preview" }, [codeEl]);

    return el("div", { className: "card stack-md" }, [
      el("div", { className: "code-card-head" }, [
        el("div", { className: "stack-sm" }, [
          el("h2", { className: "card-title", text: result.filename || "Result" }),
          badges.length ? el("div", { className: "meta-row" }, badges) : null
        ]),
        codeText ? copyBtn : null
      ]),
      codeText ? preEl : null,
      result.explanation ? el("div", { className: "card-subtle stack-sm" }, [
        el("strong", { text: "Explanation" }),
        el("p", { className: "dialogue-text", text: result.explanation })
      ]) : null
    ]);
  }

  function renderExplainCard(task) {
    if (task.state !== "explain" || !task.prompt) {
      return null;
    }
    var questionText = task.prompt.question || "In your own words, why did this design work this way?";
    var ans = buildAnswerControls({
      task: task,
      textareaId: "explain-answer-text",
      targetKey: "explain",
      label: "Your explanation (optional, never blocks viewing the result)",
      placeholder: "Explain briefly by typing or speaking..."
    });

    return el("div", { className: "card stack-md" }, [
      el("div", { className: "card-header" }, [
        el("span", { className: "pill pill-aqua", text: "Optional explain-back" }),
        el("h2", { className: "card-title", text: questionText }),
        el("p", { className: "card-subtitle", text: "A short explanation updates your skill bar. You can skip anytime." })
      ]),
      buildAiVoiceRow(questionText),
      ans.container,
      el("div", { className: "action-bar" }, [
        el("div", { className: "action-group" }, [
          el("button", {
            type: "button",
            className: "btn btn-primary",
            text: "Submit explanation",
            onClick: function () {
              if (!ans.getText().trim()) {
                showToast("Write or record a short explanation, or click Skip.", true);
                ans.textarea.focus();
                return;
              }
              runTaskAction(async function () {
                var updated = await apiJson("/tasks/" + encodeURIComponent(task.id) + "/answer", {
                  method: "POST",
                  json: { text: ans.getText(), skip: false }
                });
                setTask(updated);
                loadSkills({ silent: true });
                showToast("Explanation saved.", false);
              });
            }
          }),
          el("button", {
            type: "button",
            className: "btn btn-ghost",
            text: "Skip",
            onClick: function () {
              runTaskAction(async function () {
                var updated = await apiJson("/tasks/" + encodeURIComponent(task.id) + "/answer", {
                  method: "POST",
                  json: { text: "", skip: true }
                });
                setTask(updated);
              });
            }
          })
        ])
      ])
    ]);
  }

  function renderSkillComparison(task) {
    var before = task.skill_before;
    var after = task.skill_after;
    if (!before && !after) {
      return null;
    }

    function buildCol(title, sk) {
      if (!sk) {
        return null;
      }
      var lowConf = Boolean(sk.low_confidence || Number(sk.confidence || 0) < 0.4);
      var hasEv = skillHasEvidence(sk);
      return el("div", { className: "card-subtle stack-sm" }, [
        el("div", { className: "label-row" }, [
          el("strong", { text: title }),
          el("span", { className: "pill pill-sand", text: hasEv ? (Math.round(Number(sk.score || 0)) + " / 100") : "Not rated yet" })
        ]),
        createSkillBar(sk, title + " " + (sk.label || "skill") + " score"),
        el("div", { className: "skill-stats" }, [
          el("span", { text: "Confidence: " + confidenceBand(sk.confidence) }),
          el("span", { text: "Done: " + Number(sk.times_done || 0) })
        ]),
        lowConf ? el("p", { className: "low-conf-note", text: "still learning about you" }) : null
      ]);
    }

    var deltaPill = null;
    if (before && after) {
      var delta = Number(after.score || 0) - Number(before.score || 0);
      var sign = delta > 0 ? "+" : "";
      deltaPill = el("span", {
        className: delta > 0 ? "pill pill-ok" : "pill pill-sand",
        text: "Change: " + sign + delta.toFixed(1) + " pts"
      });
    }

    return el("div", { className: "card stack-md" }, [
      el("div", { className: "label-row" }, [
        el("h3", { className: "card-title", text: "Skill update: " + ((after && after.label) || (before && before.label) || task.skill_label || "Skill") }),
        deltaPill
      ]),
      el("div", { className: "compare-grid" }, [
        buildCol("Before", before),
        buildCol("After", after)
      ])
    ]);
  }

  function renderFailed(task) {
    return el("div", { className: "card stack-md" }, [
      el("div", { className: "card-header" }, [
        el("h2", { className: "card-title", text: "Task failed" }),
        el("p", { className: "card-subtitle", text: "You can retry this step or switch to Direct mode." })
      ]),
      el("div", {
        className: "notice notice-danger",
        role: "alert",
        text: task.error || "Something went wrong while running this task."
      }),
      el("div", { className: "action-bar" }, [
        el("div", { className: "action-group" }, [
          el("button", {
            type: "button",
            className: "btn btn-primary",
            text: "Retry",
            onClick: function () {
              runTaskAction(async function () {
                var updated = await apiJson("/tasks/" + encodeURIComponent(task.id) + "/start", {
                  method: "POST"
                });
                setTask(updated);
              });
            }
          }),
          el("button", {
            type: "button",
            className: "btn btn-just-do-it",
            text: "Switch to Direct (Just do it)",
            onClick: function () {
              runTaskAction(async function () {
                var updated = await apiJson("/tasks/" + encodeURIComponent(task.id) + "/mode", {
                  method: "POST",
                  json: { mode: "direct", just_do_it: true }
                });
                setTask(updated);
              });
            }
          })
        ])
      ])
    ]);
  }

  function renderCurrentTask() {
    var root = byId("current-task-root");
    if (!root) {
      return;
    }
    clearNode(root);
    var task = appState.task;
    if (!task) {
      root.appendChild(el("div", { className: "card empty-state stack-md" }, [
        el("h2", { className: "card-title", text: "No active task yet" }),
        el("p", { className: "card-subtitle", text: "Create a task in the New task tab to see Kalo's decision and workflow." }),
        el("div", {}, [
          el("button", {
            type: "button",
            className: "btn btn-primary",
            text: "Go to New task",
            onClick: function () {
              switchTab("new", false);
            }
          })
        ])
      ]));
      return;
    }

    var canJustDoIt = task.state !== "running" && task.state !== "awaiting_approval" && task.state !== "explain" && task.state !== "done";
    root.appendChild(renderTaskHeader(task, canJustDoIt && task.state !== "decided"));

    if (task.state === "needs_skill") {
      root.appendChild(renderNeedsSkill(task));
    } else if (task.state === "needs_level") {
      root.appendChild(renderNeedsLevel(task));
    } else if (task.state === "decided") {
      root.appendChild(renderDecisionCard(task));
    } else if (task.state === "collecting" && task.mode === "assist") {
      root.appendChild(renderCollectingAssist(task));
    } else if (task.state === "collecting" && task.mode === "lead") {
      root.appendChild(renderCollectingLead(task));
    } else if (task.state === "ready") {
      root.appendChild(renderReady(task));
    } else if (task.state === "running") {
      root.appendChild(renderRunning(task));
    } else if (task.state === "awaiting_approval") {
      root.appendChild(el("div", { className: "card stack-md" }, [
        el("h2", { className: "card-title", text: "Waiting for your approval" }),
        el("p", { className: "card-subtitle", text: (task.high_risk ? "This task is high risk. " : "The risk of this task was not checked. ") +
          "Review the result below before approving or rejecting it." }),
        el("div", { className: "action-group" }, [
          el("button", {
            type: "button",
            className: "btn btn-primary",
            text: "Approve",
            onClick: function () {
              runTaskAction(async function () {
                var updated = await apiJson("/tasks/" + encodeURIComponent(task.id) + "/approve", {
                  method: "POST",
                  json: { approved: true }
                });
                setTask(updated);
                loadSkills({ silent: true });
                showToast("Result approved.", false);
              });
            }
          }),
          el("button", {
            type: "button",
            className: "btn btn-secondary",
            text: "Reject",
            onClick: function () {
              runTaskAction(async function () {
                var updated = await apiJson("/tasks/" + encodeURIComponent(task.id) + "/approve", {
                  method: "POST",
                  json: { approved: false }
                });
                setTask(updated);
                loadSkills({ silent: true });
                showToast("Result rejected and kept for reference.", false);
              });
            }
          })
        ])
      ]));
      var pendingResCard = renderResultCard(task);
      if (pendingResCard) {
        root.appendChild(pendingResCard);
      }
    } else if (task.state === "explain" || task.state === "done") {
      var resCard = renderResultCard(task);
      var expCard = renderExplainCard(task);
      var cmpCard = renderSkillComparison(task);
      var dlgBox = renderDialogueHistory(task.dialogue, "Full dialogue log");
      if (resCard) {
        root.appendChild(resCard);
      }
      if (expCard) {
        root.appendChild(expCard);
      }
      if (cmpCard) {
        root.appendChild(cmpCard);
      }
      if (dlgBox) {
        root.appendChild(dlgBox);
      }
      root.appendChild(el("div", { className: "action-bar" }, [
        el("button", {
          type: "button",
          className: "btn btn-primary",
          text: "Start another task",
          onClick: function () {
            switchTab("new", false);
          }
        })
      ]));
    } else if (task.state === "failed") {
      root.appendChild(renderFailed(task));
    } else {
      root.appendChild(el("div", { className: "card" }, [
        el("p", { text: "Task state: " + String(task.state) })
      ]));
    }
  }

  function startDictateTaskRecording(button, statusNode, ta) {
    if (appState.recorder && appState.recorderTarget === "dictate_task") {
      stopRecording(false);
      return;
    }
    stopRecording(true);
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia || typeof MediaRecorder === "undefined") {
      if (statusNode) {
        statusNode.textContent = "Microphone is unavailable in this browser. Type your task instead.";
      }
      return;
    }
    navigator.mediaDevices.getUserMedia({ audio: true }).then(function (stream) {
      var chunks = [];
      var mimeType = pickAudioMimeType();
      var rec = mimeType ? new MediaRecorder(stream, { mimeType: mimeType }) : new MediaRecorder(stream);
      appState.recorder = rec;
      appState.recorderStream = stream;
      appState.recorderTarget = "dictate_task";
      if (button) {
        button.setAttribute("aria-pressed", "true");
      }
      if (statusNode) {
        statusNode.textContent = "Listening... speak your task and deadline.";
      }
      rec.addEventListener("dataavailable", function (ev) {
        if (ev.data && ev.data.size > 0) {
          chunks.push(ev.data);
        }
      });
      rec.addEventListener("stop", async function () {
        releaseRecorder(rec, stream);
        if (button) {
          button.textContent = "Speak a task (max 25s)";
          button.setAttribute("aria-pressed", "false");
        }
        if (rec._kaloCancelled || !chunks.length) {
          if (statusNode) {
            statusNode.textContent = "";
          }
          return;
        }
        var actualMime = mimeType || rec.mimeType || chunks[0].type || "audio/webm";
        var blob = new Blob(chunks, { type: actualMime });
        var fd = new FormData();
        fd.append("file", blob, "task." + audioExtension(actualMime));
        var tzName = "";
        try {
          tzName = Intl.DateTimeFormat().resolvedOptions().timeZone || "";
        } catch (_e) {
          tzName = "";
        }
        fd.append("tz", tzName);
        fd.append("tz_offset_minutes", String(-new Date().getTimezoneOffset()));
        if (statusNode) {
          statusNode.textContent = "Extracting task and deadline...";
        }
        try {
          var res = await apiJson("/tasks/dictate", { method: "POST", body: fd });
          updateMockBanner(Boolean(res && res.mock));
          if (!res.ok) {
            if (statusNode) {
              statusNode.textContent = res.error || "Could not transcribe task.";
            }
            return;
          }
          if (res.no_speech) {
            if (statusNode) {
              statusNode.textContent = res.notice || "No speech detected.";
            }
            return;
          }
          if (ta) {
            ta.value = String(res.task_text || res.transcript || "");
            ta.focus();
          }
          if (res.hours_left !== null && res.hours_left !== undefined && !Number.isNaN(Number(res.hours_left))) {
            appState.deadlineHours = Number(res.hours_left);
            document.querySelectorAll(".deadline-pills .pill-btn").forEach(function (pBtn) {
              pBtn.setAttribute("aria-pressed", "false");
            });
            if (statusNode) {
              statusNode.textContent =
                "Filled task and deadline (" + formatHours(res.hours_left) +
                (res.deadline_phrase ? " from \"" + res.deadline_phrase + "\"" : "") +
                "). Edit if needed and press Decide mode.";
            }
          } else {
            appState.deadlineHours = null;
            document.querySelectorAll(".deadline-pills .pill-btn").forEach(function (pBtn) {
              pBtn.setAttribute("aria-pressed", "false");
            });
            if (statusNode) {
              statusNode.textContent = res.notice || "Task filled. Please pick a deadline before pressing Decide mode.";
            }
          }
        } catch (err) {
          if (statusNode) {
            statusNode.textContent = err.message || "Dictation failed. Type your task instead.";
          }
        }
      });
      rec.start();
      startRecordTimer(rec, function (secondsLeft) {
        if (button) {
          button.textContent = "Stop speaking (" + secondsLeft + "s)";
        }
      });
    }).catch(function () {
      if (statusNode) {
        statusNode.textContent = "Microphone permission denied. Type your task instead.";
      }
    });
  }

  function setupNewTaskForm() {
    var form = byId("new-task-form");
    var ta = byId("task-text");
    var dictateBtn = byId("dictate-task-btn");
    var dictateStatus = byId("dictate-task-status");
    var micBtn = byId("new-mic-btn");
    var micStatus = byId("new-mic-status");
    var docInput = byId("new-doc-input");
    var docStatus = byId("new-doc-status");
    var docTip = byId("new-doc-tip");
    var submitBtn = byId("submit-task-btn");

    document.querySelectorAll("[data-task-chip]").forEach(function (chip) {
      chip.addEventListener("click", function () {
        if (ta) {
          ta.value = chip.getAttribute("data-task-chip") || "";
          ta.focus();
          setInlineError("new-task-error", "");
        }
      });
    });

    document.querySelectorAll(".deadline-pills .pill-btn").forEach(function (btn) {
      btn.addEventListener("click", function () {
        setDeadlinePreset(btn.getAttribute("data-hours"));
        setInlineError("new-task-error", "");
      });
    });

    if (dictateBtn) {
      dictateBtn.addEventListener("click", function () {
        startDictateTaskRecording(dictateBtn, dictateStatus, ta);
      });
    }

    if (micBtn) {
      micBtn.addEventListener("click", function () {
        toggleMicRecording({
          button: micBtn,
          statusNode: micStatus,
          targetKey: "new_task",
          idleText: "Record voice (max 25s)",
          onTranscript: function (txt) {
            appendTranscriptToTextarea(ta, txt);
          }
        });
      });
    }

    if (docInput) {
      docInput.addEventListener("change", function () {
        var file = docInput.files && docInput.files[0];
        if (file) {
          uploadDocForText(file, {
            statusNode: docStatus,
            onText: function (txt) {
              appendTranscriptToTextarea(ta, txt);
            },
            onThin: function (isThin) {
              if (docTip) {
                docTip.hidden = !isThin;
              }
            }
          });
        }
        docInput.value = "";
      });
    }

    if (form) {
      form.addEventListener("submit", async function (ev) {
        ev.preventDefault();
        setInlineError("new-task-error", "");
        var text = ta ? ta.value.trim() : "";
        if (!text) {
          setInlineError("new-task-error", "Please enter, record, or upload a coding task first.");
          if (ta) {
            ta.focus();
          }
          return;
        }
        if (appState.health && appState.health.public_mode && text.length > 500) {
          setInlineError("new-task-error", "In public demo mode, task text must be 500 characters or fewer.");
          if (ta) {
            ta.focus();
          }
          return;
        }
        var deadlinePicked = appState.deadlineHours !== null ||
          Boolean(document.querySelector(".deadline-pills .pill-btn[aria-pressed='true']"));
        if (!deadlinePicked) {
          setInlineError("new-task-error", "Please pick a deadline first. Choose No deadline if there isn't one.");
          document.querySelector(".deadline-pills .pill-btn").focus();
          return;
        }
        var highRiskCb = byId("task-high-risk");
        var payload = {
          text: text,
          hours_left: appState.deadlineHours,
          high_risk: Boolean(highRiskCb && highRiskCb.checked)
        };
        if (submitBtn) {
          submitBtn.disabled = true;
          submitBtn.textContent = "Deciding...";
        }
        try {
          var task = await apiJson("/tasks", {
            method: "POST",
            json: payload
          });
          setTask(task);
          switchTab("current", false);
          showToast("Task analyzed.", false);
        } catch (err) {
          setInlineError("new-task-error", err.message || "Could not create task.");
        } finally {
          if (submitBtn) {
            submitBtn.disabled = false;
            submitBtn.textContent = "Decide mode";
          }
        }
      });
    }
  }

  async function loadLanguage() {
    var picker = byId("language-picker");
    try {
      var data = await apiJson("/language");
      if (data && data.language) {
        appState.language = data.language;
        if (picker) {
          picker.value = data.language;
        }
      }
    } catch (_err) {
      /* default en-IN */
    }
  }

  function setupLanguagePicker() {
    var picker = byId("language-picker");
    if (!picker) {
      return;
    }
    picker.addEventListener("change", async function () {
      var chosen = picker.value || "en-IN";
      try {
        var data = await apiJson("/language", {
          method: "POST",
          json: { language: chosen }
        });
        appState.language = data.language || chosen;
        if (appState.task && appState.task.id) {
          var refreshed = await apiJson("/tasks/" + encodeURIComponent(appState.task.id));
          setTask(refreshed, { preservePreview: false, silentDraftReset: true });
        }
        showToast("Coach language set to " + (data.label || chosen) + ".", false);
      } catch (err) {
        picker.value = appState.language || "en-IN";
        showToast(err.message || "Could not change language.", true);
      }
    });
  }

  function setupPastWork() {
    var input = byId("past-work-input");
    var estBtn = byId("past-work-estimate-btn");
    var statusNode = byId("past-work-status");
    var reviewNode = byId("past-work-review");
    if (!input || !estBtn || !reviewNode) {
      return;
    }
    var currentEstimates = [];

    function renderReview() {
      clearNode(reviewNode);
      if (!currentEstimates.length) {
        reviewNode.hidden = true;
        return;
      }
      reviewNode.hidden = false;
      currentEstimates.forEach(function (item, idx) {
        var sel = el("select", {
          className: "select-sm",
          "aria-label": "Level for " + (item.label || item.skill),
          onChange: function () {
            currentEstimates[idx].level = sel.value;
          }
        }, [
          el("option", { value: "basic", text: "Basic (25)" }),
          el("option", { value: "working", text: "Working (45)" }),
          el("option", { value: "experienced", text: "Experienced (62)" })
        ]);
        sel.value = item.level || "basic";
        reviewNode.appendChild(el("div", { className: "action-bar" }, [
          el("strong", { text: item.label || item.skill }),
          el("div", { className: "action-group" }, [
            sel,
            el("button", {
              type: "button",
              className: "btn btn-ghost btn-sm",
              text: "Remove",
              onClick: function () {
                currentEstimates.splice(idx, 1);
                renderReview();
              }
            })
          ])
        ]));
      });
      reviewNode.appendChild(el("div", { className: "action-group" }, [
        el("button", {
          type: "button",
          className: "btn btn-primary btn-sm",
          text: "Save estimates",
          onClick: async function () {
            setInlineError("past-work-error", "");
            try {
              var saved = await apiJson("/profile/past-work/save", {
                method: "POST",
                json: {
                  estimates: currentEstimates.map(function (it) {
                    return { skill: it.skill, level: it.level };
                  })
                }
              });
              appState.skills = saved.skills || appState.skills;
              renderSkills();
              currentEstimates = [];
              renderReview();
              if (statusNode) {
                statusNode.textContent = "Saved " + (saved.saved ? saved.saved.length : 0) + " starting skill estimate(s).";
              }
              showToast("Past-work estimates saved (confidence stays below 0.40).", false);
            } catch (err) {
              setInlineError("past-work-error", err.message || "Could not save estimates.");
            }
          }
        })
      ]));
    }

    estBtn.addEventListener("click", async function () {
      var summary = input.value.trim();
      setInlineError("past-work-error", "");
      if (!summary) {
        setInlineError("past-work-error", "Describe your past work first.");
        input.focus();
        return;
      }
      if (summary.length > 2000) {
        setInlineError("past-work-error", "Please keep your summary to 2,000 characters or fewer.");
        input.focus();
        return;
      }
      estBtn.disabled = true;
      if (statusNode) {
        statusNode.textContent = "Estimating skills with Prism...";
      }
      try {
        var res = await apiJson("/profile/past-work/estimate", {
          method: "POST",
          json: { summary: summary }
        });
        updateMockBanner(Boolean(res && res.mock));
        currentEstimates = Array.isArray(res.estimates) ? res.estimates.slice() : [];
        if (!currentEstimates.length) {
          renderReview();
          if (statusNode) {
            statusNode.textContent = "No specific skills were clearly mentioned. Nothing was saved.";
          }
        } else {
          renderReview();
          if (statusNode) {
            statusNode.textContent = "Review, edit, or remove estimates below before saving.";
          }
        }
      } catch (err) {
        currentEstimates = [];
        renderReview();
        if (statusNode) {
          statusNode.textContent = "";
        }
        setInlineError("past-work-error", err.message || "Prism is unavailable. Nothing was saved.");
      } finally {
        estBtn.disabled = false;
      }
    });
  }

  function setupProfileBar() {
    document.querySelectorAll("[data-profile]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        switchProfile(btn.getAttribute("data-profile"));
      });
    });
    setupLanguagePicker();
    setupPastWork();
    var refreshBtn = byId("refresh-skills-btn");
    if (refreshBtn) {
      refreshBtn.addEventListener("click", function () {
        loadSkills({ silent: false });
      });
    }
    var refreshGraphBtn = byId("refresh-graph-btn");
    if (refreshGraphBtn) {
      refreshGraphBtn.addEventListener("click", function () {
        loadSkillGraph({ silent: false });
      });
    }
  }

  async function restoreSavedTask() {
    var savedId = safeStorageGet(STORAGE_TASK_KEY);
    if (!savedId) {
      renderCurrentTask();
      return;
    }
    try {
      var task = await apiJson("/tasks/" + encodeURIComponent(savedId));
      setTask(task);
    } catch (_err) {
      safeStorageSet(STORAGE_TASK_KEY, "");
      renderCurrentTask();
    }
  }

  function consumeTaskFragment() {
    var rawHash = window.location.hash || "";
    if (!rawHash || rawHash.indexOf("#task=") !== 0) {
      return false;
    }
    var encoded = rawHash.slice("#task=".length);
    var decoded = "";
    try {
      decoded = decodeURIComponent(encoded);
    } catch (_err) {
      decoded = encoded;
    }
    try {
      window.history.replaceState(null, "", window.location.pathname + window.location.search);
    } catch (_err) {
      /* ignore history errors */
    }
    var ta = byId("task-text");
    if (ta) {
      ta.value = decoded;
    }
    appState.deadlineHours = null;
    document.querySelectorAll(".deadline-pills .pill-btn").forEach(function (btn) {
      btn.setAttribute("aria-pressed", "false");
    });
    switchTab("new", false);
    return true;
  }

  async function init() {
    setupTabs();
    setupProfileBar();
    setupNewTaskForm();
    setDeadlinePreset("144");
    var hasFragment = consumeTaskFragment();
    renderCurrentTask();
    var bootTasks = [
      loadHealth(),
      loadLanguage(),
      loadSkills({ silent: true })
    ];
    if (!hasFragment) {
      bootTasks.push(restoreSavedTask());
    }
    await Promise.all(bootTasks);
    if (!appState.task) {
      loadRecentTasks();
    }
  }

  window.addEventListener("beforeunload", function () {
    clearPolling();
    stopAudioPlayback();
    stopRecording(true);
  });

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
