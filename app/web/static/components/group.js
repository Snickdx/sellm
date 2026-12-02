/**
 * Group settings: scenario, repository, and roster members.
 */
(function (global) {
  const MIN = 3;
  const MAX = 4;

  const CLAIM_CREDS_KEY = "sellm_claim_creds";

  let state = {
    group: null,
    selected: [],
    scenarios: [],
    githubUrl: "",
    groupName: "",
    scenarioSlug: "",
    busy: false,
    hint: "",
    error: null,
    passwordOnce: null,
    claimCreds: null,
    fallbackUsername: "",
    draftTasks: [],
    tasksDirty: false,
  };
  let bound = false;
  let searchTimer = null;
  let taskIdSeq = 0;

  function $(id) {
    return document.getElementById(id);
  }

  function escapeHtml(s) {
    return String(s ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function setBusy(v) {
    state.busy = v;
  }

  function repoReady() {
    const repo = state.group?.repository;
    return Boolean(repo && repo.index_status === "ready");
  }

  function sprintReady() {
    return Boolean(state.group?.sprint_reports_ready || state.group?.sprint_reports?.ready);
  }

  function sprintParsed() {
    const sprint = state.group?.sprint_reports;
    return Boolean(sprint?.parsed || sprintReady());
  }

  function sprintTasksVerified() {
    const sprint = state.group?.sprint_reports;
    return Boolean(sprint?.tasks_verified || sprintReady());
  }

  function memberNames() {
    const sprint = state.group?.sprint_reports;
    const fromSprint = (sprint?.member_names || []).filter(Boolean);
    if (fromSprint.length) return fromSprint;
    const fromMembers = (state.group?.members || [])
      .map((m) => m.display_name)
      .filter(Boolean);
    if (fromMembers.length) return fromMembers;
    return (state.group?.participant_names || []).filter(Boolean);
  }

  function newDraftTaskId() {
    taskIdSeq += 1;
    return `draft-${Date.now()}-${taskIdSeq}`;
  }

  function tasksFromSprint(sprint) {
    const tasks = Array.isArray(sprint?.tasks) ? sprint.tasks : [];
    if (tasks.length) {
      return tasks.map((t) => ({
        id: t.id || newDraftTaskId(),
        sprint_number: Number(t.sprint_number) || 1,
        section: t.section === "planning" ? "planning" : "review",
        owner: t.owner || "",
        task_number: t.task_number == null || t.task_number === "" ? "" : t.task_number,
        title: t.title || "",
        link: t.link || "",
        status: t.status || "",
        comments: t.comments || "",
        pr_urls: Array.isArray(t.pr_urls) ? t.pr_urls.filter(Boolean) : [],
        is_implementation: Boolean(t.is_implementation),
      }));
    }
    const out = [];
    (sprint?.reports || []).forEach((report) => {
      (report?.tasks || []).forEach((t) => {
        out.push({
          id: t.id || newDraftTaskId(),
          sprint_number: Number(report.sprint_number) || 1,
          section: t.section === "planning" ? "planning" : "review",
          owner: t.owner || "",
          task_number: t.task_number == null || t.task_number === "" ? "" : t.task_number,
          title: t.title || "",
          link: t.link || "",
          status: t.status || "",
          comments: t.comments || "",
          pr_urls: Array.isArray(t.pr_urls) ? t.pr_urls.filter(Boolean) : [],
          is_implementation: Boolean(t.is_implementation),
        });
      });
    });
    return out;
  }

  function syncDraftTasksFromGroup({ force = false } = {}) {
    if (!force && state.tasksDirty) return;
    state.draftTasks = tasksFromSprint(state.group?.sprint_reports);
    state.tasksDirty = false;
  }

  function syncFromGroup(group) {
    state.group = group;
    state.groupName = group?.group_name || "";
    state.scenarioSlug = group?.scenario_slug || state.scenarioSlug || "";
    state.selected = (group?.members || []).map((m) => ({
      id: m.id,
      display_name: m.display_name,
      email: m.email || "",
    }));
    const repo = group?.repository;
    if (repo?.github_url) state.githubUrl = repo.github_url;
    syncDraftTasksFromGroup({ force: !state.tasksDirty });
  }

  function renderSprintReports() {
    const readyEl = $("groupSprintReady");
    const sprint = state.group?.sprint_reports;
    const ready = sprintReady();
    const parsed = sprintParsed();
    const verified = sprintTasksVerified();
    if (readyEl) {
      readyEl.dataset.ready = ready ? "1" : "0";
      if (ready) readyEl.textContent = "Ready — tasks verified";
      else if (parsed) readyEl.textContent = "Parsed — verify tasks";
      else readyEl.textContent = "Incomplete — need 3 PDFs";
    }
    const byN = {};
    (sprint?.reports || []).forEach((r) => {
      if (r && r.sprint_number != null) byN[r.sprint_number] = r;
    });
    for (let n = 1; n <= 3; n += 1) {
      const status = $(`groupSprintStatus${n}`);
      const badge = $(`groupSprintBadge${n}`);
      const card = $(`groupSprintCard${n}`);
      const btn = $(`groupSprintUpload${n}`);
      const choose = $(`groupSprintChoose${n}`);
      const file = $(`groupSprintFile${n}`);
      const fileName = $(`groupSprintFileName${n}`);
      const row = byN[n];
      let stateKey = "missing";
      if (row?.parse_status === "ok") stateKey = "ok";
      else if (row?.parse_status === "error") stateKey = "error";
      if (card) card.dataset.state = stateKey;
      if (badge) {
        badge.dataset.state = stateKey;
        badge.textContent =
          stateKey === "ok" ? "Parsed" : stateKey === "error" ? "Error" : "Missing";
      }
      if (status) {
        status.textContent = row
          ? `${row.filename || "uploaded"} · ${row.parse_status || ""}${
              row.task_count != null ? ` · ${row.task_count} tasks` : ""
            }`
          : "No file yet";
      }
      const picked = file?.files?.[0];
      if (fileName) {
        fileName.textContent = picked
          ? picked.name
          : row?.filename
            ? `On file: ${row.filename}`
            : "No file chosen";
      }
      const disabled = state.busy || !state.group?.team_id;
      if (btn) btn.disabled = disabled || !picked;
      if (choose) choose.disabled = disabled;
      if (file) file.disabled = disabled;
    }
    const warn = $("groupSprintWarnings");
    if (warn) {
      const warnings = sprint?.pr_warnings || [];
      warn.hidden = warnings.length === 0;
      warn.innerHTML = warnings.map((w) => `<li>${escapeHtml(w)}</li>`).join("");
    }
    renderSprintTasks();
  }

  function ownerOptionsHtml(selected) {
    const names = memberNames();
    const opts = ['<option value="">Select owner</option>'];
    const seen = new Set();
    names.forEach((name) => {
      seen.add(name.toLowerCase());
      const sel = name === selected ? " selected" : "";
      opts.push(`<option value="${escapeHtml(name)}"${sel}>${escapeHtml(name)}</option>`);
    });
    if (selected && !seen.has(String(selected).toLowerCase())) {
      opts.push(
        `<option value="${escapeHtml(selected)}" selected>${escapeHtml(selected)} (fix)</option>`,
      );
    }
    return opts.join("");
  }

  function renderSprintTasks() {
    const panel = $("groupSprintTasksPanel");
    const list = $("groupSprintTasks");
    const verifiedBadge = $("groupSprintVerified");
    const hint = $("groupSprintTasksHint");
    const saveBtn = $("groupSprintTasksSave");
    const verifyBtn = $("groupSprintTasksVerify");
    const addBtn = $("groupSprintTaskAdd");
    if (!panel || !list) return;

    const show = sprintParsed() || state.draftTasks.length > 0;
    panel.hidden = !show;
    if (!show) return;

    const verified = sprintTasksVerified() && !state.tasksDirty;
    if (verifiedBadge) {
      verifiedBadge.dataset.state = verified ? "ok" : "missing";
      verifiedBadge.textContent = verified ? "Verified" : state.tasksDirty ? "Unsaved" : "Unverified";
    }
    if (hint) {
      hint.textContent = verified
        ? "Tasks confirmed. Exit questions will cite each interviewee’s owned tasks only."
        : "Assign every task to the correct group member. Confirm when the list looks right.";
    }

    list.innerHTML = "";
    if (!state.draftTasks.length) {
      list.innerHTML = '<p class="hint">No tasks parsed yet. Re-upload a sprint PDF or add a task.</p>';
    } else {
      state.draftTasks.forEach((task, index) => {
        const card = document.createElement("div");
        card.className = "sprint-task-card";
        card.dataset.index = String(index);
        card.innerHTML = `
          <div class="sprint-task-card-top">
            <span class="sprint-task-meta">Sprint ${escapeHtml(task.sprint_number)} · ${escapeHtml(
              task.section,
            )}</span>
            <button type="button" class="ghost danger sprint-task-remove" data-index="${index}">Remove</button>
          </div>
          <div class="sprint-task-grid">
            <label>Owner
              <select data-field="owner" data-index="${index}">${ownerOptionsHtml(task.owner)}</select>
            </label>
            <label>Title
              <input data-field="title" data-index="${index}" value="${escapeHtml(task.title)}" placeholder="Task title" />
            </label>
            <label>Section
              <select data-field="section" data-index="${index}">
                <option value="planning"${task.section === "planning" ? " selected" : ""}>Planning</option>
                <option value="review"${task.section !== "planning" ? " selected" : ""}>Review</option>
              </select>
            </label>
          </div>
          <div class="sprint-task-grid">
            <label>Sprint
              <select data-field="sprint_number" data-index="${index}">
                <option value="1"${Number(task.sprint_number) === 1 ? " selected" : ""}>1</option>
                <option value="2"${Number(task.sprint_number) === 2 ? " selected" : ""}>2</option>
                <option value="3"${Number(task.sprint_number) === 3 ? " selected" : ""}>3</option>
              </select>
            </label>
            <label>Task #
              <input data-field="task_number" data-index="${index}" value="${escapeHtml(
                task.task_number,
              )}" inputmode="numeric" placeholder="optional" />
            </label>
            <label class="sprint-task-impl"><input type="checkbox" data-field="is_implementation" data-index="${index}"${
              task.is_implementation ? " checked" : ""
            } /> Implementation</label>
          </div>
          <div class="sprint-task-extra">
            <label>PR URL(s)
              <input data-field="pr_urls" data-index="${index}" value="${escapeHtml(
                (task.pr_urls || []).join(", "),
              )}" placeholder="https://github.com/org/repo/pull/12" />
            </label>
          </div>`;
        list.appendChild(card);
      });
    }

    const disabled = state.busy || !state.group?.team_id || !sprintParsed();
    if (saveBtn) {
      saveBtn.disabled = disabled || !state.tasksDirty || !state.draftTasks.length;
      saveBtn.textContent = state.busy ? "Saving…" : "Save edits";
    }
    if (verifyBtn) {
      verifyBtn.disabled = disabled || !state.draftTasks.length;
      verifyBtn.textContent = state.busy ? "Working…" : "Confirm for interviews";
    }
    if (addBtn) addBtn.disabled = disabled;
  }

  function normalizePrUrls(value) {
    if (Array.isArray(value)) {
      return value.map((u) => String(u || "").trim()).filter(Boolean);
    }
    return String(value || "")
      .split(/[\s,]+/)
      .map((u) => u.trim())
      .filter(Boolean);
  }

  function payloadTasksFromDraft() {
    return state.draftTasks.map((t) => ({
      id: String(t.id || "").startsWith("draft-") ? null : t.id || null,
      sprint_number: Number(t.sprint_number) || 1,
      section: t.section === "planning" ? "planning" : "review",
      owner: String(t.owner || "").trim(),
      task_number:
        t.task_number === "" || t.task_number == null ? null : Number(t.task_number),
      title: String(t.title || "").trim(),
      link: String(t.link || "").trim() || null,
      status: String(t.status || "").trim() || null,
      comments: String(t.comments || "").trim() || null,
      pr_urls: normalizePrUrls(t.pr_urls),
      is_implementation: Boolean(t.is_implementation),
    }));
  }

  async function saveSprintTasks({ verify }) {
    const teamId = state.group?.team_id;
    if (!teamId) {
      state.error = "No group yet.";
      render();
      return;
    }
    const tasks = payloadTasksFromDraft();
    if (!tasks.length) {
      state.error = "Add at least one task before saving.";
      render();
      return;
    }
    setBusy(true);
    state.error = null;
    state.hint = "";
    render();
    try {
      const summary = await global.SellmApi.updateSprintTasks(teamId, tasks, verify);
      if (state.group) {
        state.group.sprint_reports = summary;
        state.group.sprint_reports_ready = Boolean(summary?.ready);
      }
      state.tasksDirty = false;
      syncDraftTasksFromGroup({ force: true });
      state.hint = verify
        ? "Sprint tasks confirmed for exit interviews."
        : "Sprint task edits saved.";
    } catch (err) {
      state.error = err instanceof Error ? err.message : "Could not save sprint tasks";
    } finally {
      setBusy(false);
      render();
    }
  }

  async function onUploadSprint(sprintNumber) {
    const teamId = state.group?.team_id;
    const input = $(`groupSprintFile${sprintNumber}`);
    const file = input?.files?.[0];
    if (!teamId) {
      state.error = "No group yet.";
      render();
      return;
    }
    if (!file) {
      state.error = `Choose a PDF for sprint ${sprintNumber} first.`;
      render();
      return;
    }
    setBusy(true);
    state.error = null;
    state.hint = "";
    render();
    try {
      const summary = await global.SellmApi.uploadSprintReport(teamId, sprintNumber, file);
      if (state.group) {
        state.group.sprint_reports = summary;
        state.group.sprint_reports_ready = Boolean(summary?.ready);
      }
      state.tasksDirty = false;
      syncDraftTasksFromGroup({ force: true });
      state.hint = summary?.ready
        ? "Sprint tasks verified earlier are cleared — confirm the updated task list."
        : summary?.parsed
          ? "All 3 PDFs parsed. Verify task owners below before exit interviews."
          : `Sprint ${sprintNumber} uploaded.`;
      if (input) input.value = "";
    } catch (err) {
      state.error = err instanceof Error ? err.message : "Could not upload sprint report";
    } finally {
      setBusy(false);
      render();
    }
  }

  function fillScenarioSelect() {
    const select = $("groupScenario");
    if (!select) return;
    const preferred = state.scenarioSlug;
    select.innerHTML = "";
    if (!state.scenarios.length) {
      const empty = document.createElement("option");
      empty.value = "";
      empty.textContent = "No scenarios available";
      select.appendChild(empty);
      select.disabled = true;
      return;
    }
    select.disabled = state.busy;
    const placeholder = document.createElement("option");
    placeholder.value = "";
    placeholder.textContent = "Select a scenario";
    select.appendChild(placeholder);
    state.scenarios.forEach((s) => {
      const opt = document.createElement("option");
      opt.value = s.slug;
      opt.textContent = s.title || s.slug;
      select.appendChild(opt);
    });
    if (preferred && [...select.options].some((o) => o.value === preferred)) {
      select.value = preferred;
      state.scenarioSlug = preferred;
    } else {
      select.value = "";
    }
  }

  function renderSelected() {
    const box = $("groupSelected");
    const count = $("groupSelectedCount");
    if (count) {
      count.textContent = state.group?.can_edit_members
        ? `Selected ${state.selected.length}/${MAX} (need ${MIN}–${MAX})`
        : "Members";
    }
    if (!box) return;
    if (!state.selected.length) {
      box.innerHTML = state.group?.can_edit_members
        ? '<p class="hint">No members selected yet. Search ungrouped classmates below.</p>'
        : '<p class="hint">No roster members linked to this group.</p>';
      return;
    }
    box.innerHTML = "";
    const ul = document.createElement("ul");
    ul.className = "consent-checklist";
    state.selected.forEach((row) => {
      const li = document.createElement("li");
      li.className = "claim-chip";
      li.innerHTML = `<span>${escapeHtml(row.display_name)}${
        row.email ? `<span class="hint"> · ${escapeHtml(row.email)}</span>` : ""
      }</span>`;
      if (state.group?.can_edit_members) {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "ghost danger";
        btn.textContent = "Remove";
        btn.disabled = state.busy;
        btn.addEventListener("click", () => {
          state.selected = state.selected.filter((s) => s.id !== row.id);
          renderSelected();
          syncMemberSaveEnabled();
        });
        li.appendChild(btn);
      }
      ul.appendChild(li);
    });
    box.appendChild(ul);
  }

  function syncMemberSaveEnabled() {
    const btn = $("groupMembersSave");
    const search = $("groupSearch");
    if (search) search.disabled = state.busy || state.selected.length >= MAX || !state.group?.can_edit_members;
    if (!btn) return;
    const ok =
      state.group?.can_edit_members &&
      state.selected.length >= MIN &&
      state.selected.length <= MAX &&
      !state.busy;
    btn.disabled = !ok;
  }

  function syncRepoSaveEnabled() {
    const btn = $("groupRepoSave");
    if (!btn) return;
    btn.disabled =
      state.busy ||
      !state.githubUrl.trim() ||
      !state.groupName.trim() ||
      !state.scenarioSlug.trim();
  }

  function readClaimCreds() {
    try {
      const raw = sessionStorage.getItem(CLAIM_CREDS_KEY);
      if (!raw) return null;
      const creds = JSON.parse(raw);
      if (!creds?.username || !creds?.password) return null;
      return creds;
    } catch (_) {
      return null;
    }
  }

  function clearClaimCreds() {
    try {
      sessionStorage.removeItem(CLAIM_CREDS_KEY);
    } catch (_) {
      /* ignore */
    }
    state.claimCreds = null;
  }

  function loginUsername() {
    return String(
      state.group?.account_username || state.fallbackUsername || "",
    ).trim();
  }

  function renderAccount() {
    const username = loginUsername();
    const userEl = $("groupLoginUsername");
    if (userEl) userEl.textContent = username || "—";
    const resetBtn = $("groupResetPassword");
    if (resetBtn) {
      resetBtn.disabled = Boolean(state.busy) || !username;
      resetBtn.textContent = state.busy ? "Working…" : "Reset password";
    }

    const once = $("groupPasswordOnce");
    if (once) {
      if (state.passwordOnce) {
        once.hidden = false;
        once.innerHTML = `<div class="claim-cred-box" style="margin-top:8px">
          <p class="lede" style="margin:0 0 8px">${escapeHtml(state.passwordOnce.message || "Save this password now. It is shown only once.")}</p>
          <p style="margin:0 0 6px"><strong>Username</strong><br><code>${escapeHtml(state.passwordOnce.username || username)}</code></p>
          <p style="margin:0"><strong>Password</strong><br><code>${escapeHtml(state.passwordOnce.password || "")}</code></p>
        </div>`;
      } else {
        once.hidden = true;
        once.innerHTML = "";
      }
    }

    const banner = $("groupCredBanner");
    if (!banner) return;
    const creds = state.claimCreds;
    const matches = Boolean(creds?.username && username && creds.username === username);
    if (!matches) {
      banner.hidden = true;
      banner.innerHTML = "";
      return;
    }
    banner.hidden = false;
    banner.innerHTML = `
      <h2 style="margin:0 0 8px;font-size:1rem">Record your credentials</h2>
      <p class="lede" style="margin:0 0 10px">Your group was just claimed. Save this username and password now — the password will not be shown again.</p>
      <div class="claim-cred-box">
        <p class="hint" style="margin:0 0 8px">Group · ${escapeHtml(creds.group_name || state.groupName || "")}</p>
        <p style="margin:0 0 6px"><strong>Username</strong><br><code>${escapeHtml(creds.username)}</code></p>
        <p style="margin:0 0 10px"><strong>Password</strong><br><code>${escapeHtml(creds.password)}</code></p>
        <button type="button" class="ghost" id="groupCredDismiss">I saved these</button>
      </div>`;
    $("groupCredDismiss")?.addEventListener("click", () => {
      clearClaimCreds();
      renderAccount();
    });
  }

  function render() {
    const err = $("groupError");
    if (err) {
      if (state.error) {
        err.hidden = false;
        err.textContent = state.error;
      } else {
        err.hidden = true;
        err.textContent = "";
      }
    }
    const hint = $("groupHint");
    if (hint) {
      hint.hidden = !state.hint;
      hint.textContent = state.hint || "";
    }
    const nameInput = $("groupNameInput");
    if (nameInput && document.activeElement !== nameInput) nameInput.value = state.groupName;
    const urlInput = $("groupGithubUrl");
    if (urlInput && document.activeElement !== urlInput) urlInput.value = state.githubUrl;
    fillScenarioSelect();
    renderAccount();

    const membersPanel = $("groupMembersPanel");
    const noClaim = $("groupNoClaim");
    if (membersPanel) membersPanel.hidden = !state.group?.can_edit_members;
    if (noClaim) {
      noClaim.hidden = Boolean(state.group?.can_edit_members);
      if (state.group && !state.group.can_edit_members) {
        const names = state.group.participant_names || [];
        noClaim.innerHTML = names.length
          ? `<p class="hint">Interview names: ${escapeHtml(names.join(", "))}. Member roster edits are only available for groups claimed from classmates.</p>`
          : `<p class="hint">Member roster edits are only available for groups claimed from classmates.</p>`;
      }
    }

    const status = $("groupRepoStatus");
    if (status) {
      const repo = state.group?.repository;
      if (repo) {
        status.innerHTML = `<span class="repo-toolbar-status${repoReady() ? " ready" : ""}">${escapeHtml(
          repo.repo || "repo",
        )}${repo.commit_sha ? `@${escapeHtml(String(repo.commit_sha).slice(0, 7))}` : ""} · ${escapeHtml(
          repo.index_status || "",
        )}</span>${
          repo.index_error ? `<span class="error repo-toolbar-hint">${escapeHtml(repo.index_error)}</span>` : ""
        }`;
      } else {
        status.innerHTML = '<span class="hint">No repository saved yet.</span>';
      }
    }

    renderSelected();
    renderSprintReports();
    syncMemberSaveEnabled();
    syncRepoSaveEnabled();
    const saveMembers = $("groupMembersSave");
    if (saveMembers) saveMembers.textContent = state.busy ? "Saving…" : "Save members";
    const saveRepo = $("groupRepoSave");
    if (saveRepo) saveRepo.textContent = state.busy ? "Saving…" : "Save settings";
  }

  async function load() {
    setBusy(true);
    state.error = null;
    state.hint = "";
    state.passwordOnce = null;
    state.claimCreds = readClaimCreds();
    render();
    try {
      const me = await global.SellmApi.me().catch(() => null);
      state.fallbackUsername = String(me?.username || "").trim();
      const [group, scenarios] = await Promise.all([
        global.SellmApi.myGroup(),
        global.SellmApi.listScenarios().catch(() => []),
      ]);
      state.scenarios = scenarios || [];
      syncFromGroup(group);
      if (!state.group.account_username && state.fallbackUsername) {
        state.group.account_username = state.fallbackUsername;
      }
    } catch (err) {
      state.group = null;
      state.selected = [];
      state.error = err instanceof Error ? err.message : "Could not load group";
      try {
        state.scenarios = await global.SellmApi.listScenarios();
      } catch (_) {
        state.scenarios = [];
      }
    } finally {
      setBusy(false);
      render();
    }
  }

  async function onResetPassword() {
    const username = loginUsername();
    if (!username) return;
    if (
      !confirm(
        `Reset password for ${username}? The new password is shown only once — save it before leaving this page.`,
      )
    ) {
      return;
    }
    setBusy(true);
    state.error = null;
    state.hint = "";
    state.passwordOnce = null;
    render();
    try {
      const result = await global.SellmApi.resetGroupPassword();
      state.passwordOnce = result;
      state.hint = "Password reset. Record the new password below.";
      clearClaimCreds();
    } catch (err) {
      state.error = err instanceof Error ? err.message : "Could not reset password";
    } finally {
      setBusy(false);
      render();
    }
  }

  async function onSaveMembers(event) {
    event.preventDefault();
    if (!state.group?.can_edit_members) return;
    if (state.selected.length < MIN || state.selected.length > MAX) {
      state.error = `Select ${MIN}–${MAX} classmates.`;
      render();
      return;
    }
    setBusy(true);
    state.error = null;
    state.hint = "";
    render();
    try {
      const group = await global.SellmApi.updateGroupMembers(state.selected.map((s) => s.id));
      syncFromGroup(group);
      state.hint = "Members updated.";
    } catch (err) {
      state.error = err instanceof Error ? err.message : "Could not save members";
    } finally {
      setBusy(false);
      render();
    }
  }

  async function onSaveRepo(event) {
    event.preventDefault();
    if (!state.githubUrl.trim() || !state.groupName.trim() || !state.scenarioSlug.trim()) return;
    setBusy(true);
    state.error = null;
    state.hint = "";
    render();
    try {
      const result = await global.SellmApi.setupGroup({
        name: state.groupName.trim(),
        github_url: state.githubUrl.trim(),
        scenario_slug: state.scenarioSlug.trim(),
        team_id: state.group?.team_id || null,
      });
      if (result?.team || result?.repository) {
        const refreshed = await global.SellmApi.myGroup().catch(() => null);
        if (refreshed) syncFromGroup(refreshed);
        else {
          state.group = {
            ...(state.group || {}),
            group_name: result.team?.name || state.groupName,
            scenario_slug: result.team?.scenario_slug || state.scenarioSlug,
            team_id: result.team?.id || state.group?.team_id,
            repository: result.repository,
            participant_names: result.team?.participant_names || state.group?.participant_names || [],
          };
          state.groupName = state.group.group_name;
          state.scenarioSlug = state.group.scenario_slug || state.scenarioSlug;
          if (result.repository?.github_url) state.githubUrl = result.repository.github_url;
        }
      }
      state.hint = "Group settings saved.";
    } catch (err) {
      state.error = err instanceof Error ? err.message : "Could not save settings";
    } finally {
      setBusy(false);
      render();
    }
  }

  function bind() {
    if (bound) return;
    bound = true;

    $("groupNameInput")?.addEventListener("input", (e) => {
      state.groupName = e.target.value;
      syncRepoSaveEnabled();
    });
    $("groupScenario")?.addEventListener("change", (e) => {
      state.scenarioSlug = e.target.value;
      syncRepoSaveEnabled();
    });
    $("groupGithubUrl")?.addEventListener("input", (e) => {
      state.githubUrl = e.target.value;
      syncRepoSaveEnabled();
    });
    $("groupMembersForm")?.addEventListener("submit", (e) => void onSaveMembers(e));
    $("groupRepoForm")?.addEventListener("submit", (e) => void onSaveRepo(e));
    $("groupResetPassword")?.addEventListener("click", () => void onResetPassword());
    $("groupSprintTasksSave")?.addEventListener("click", () => void saveSprintTasks({ verify: false }));
    $("groupSprintTasksVerify")?.addEventListener("click", () => void saveSprintTasks({ verify: true }));
    $("groupSprintTaskAdd")?.addEventListener("click", () => {
      const names = memberNames();
      state.draftTasks = state.draftTasks.concat([
        {
          id: newDraftTaskId(),
          sprint_number: 1,
          section: "review",
          owner: names[0] || "",
          task_number: "",
          title: "",
          link: "",
          status: "",
          comments: "",
          pr_urls: [],
          is_implementation: true,
        },
      ]);
      state.tasksDirty = true;
      renderSprintTasks();
    });
    $("groupSprintTasks")?.addEventListener("click", (e) => {
      const btn = e.target.closest?.(".sprint-task-remove");
      if (!btn) return;
      const index = Number(btn.dataset.index);
      if (Number.isNaN(index)) return;
      state.draftTasks = state.draftTasks.filter((_, i) => i !== index);
      state.tasksDirty = true;
      renderSprintTasks();
    });
    $("groupSprintTasks")?.addEventListener("input", (e) => {
      const el = e.target;
      const field = el?.dataset?.field;
      const index = Number(el?.dataset?.index);
      if (!field || Number.isNaN(index) || !state.draftTasks[index]) return;
      if (field === "is_implementation") {
        state.draftTasks[index].is_implementation = Boolean(el.checked);
      } else if (field === "pr_urls") {
        state.draftTasks[index].pr_urls = normalizePrUrls(el.value);
      } else if (field === "sprint_number") {
        state.draftTasks[index].sprint_number = Number(el.value) || 1;
      } else if (field === "task_number") {
        state.draftTasks[index].task_number = el.value;
      } else {
        state.draftTasks[index][field] = el.value;
      }
      state.tasksDirty = true;
      const saveBtn = $("groupSprintTasksSave");
      const verifiedBadge = $("groupSprintVerified");
      if (saveBtn) saveBtn.disabled = state.busy || !state.draftTasks.length;
      if (verifiedBadge) {
        verifiedBadge.dataset.state = "missing";
        verifiedBadge.textContent = "Unsaved";
      }
    });
    $("groupSprintTasks")?.addEventListener("change", (e) => {
      const el = e.target;
      if (!el?.dataset?.field) return;
      el.dispatchEvent(new Event("input", { bubbles: true }));
      if (el.dataset.field === "sprint_number" || el.dataset.field === "section") {
        renderSprintTasks();
      }
    });
    for (let n = 1; n <= 3; n += 1) {
      $(`groupSprintChoose${n}`)?.addEventListener("click", () => {
        $(`groupSprintFile${n}`)?.click();
      });
      $(`groupSprintFile${n}`)?.addEventListener("change", () => {
        renderSprintReports();
      });
      $(`groupSprintUpload${n}`)?.addEventListener("click", () => void onUploadSprint(n));
    }

    const search = $("groupSearch");
    const hits = $("groupHits");
    search?.addEventListener("input", () => {
      const q = search.value.trim();
      clearTimeout(searchTimer);
      if (q.length < 2 || !state.group?.can_edit_members) {
        if (hits) hits.innerHTML = "";
        return;
      }
      searchTimer = setTimeout(async () => {
        try {
          const rows = await global.SellmApi.searchRoster(q);
          const taken = new Set(state.selected.map((s) => s.id));
          const list = rows.filter((r) => !taken.has(r.id));
          if (!hits) return;
          hits.innerHTML = "";
          if (!list.length) return;
          const ul = document.createElement("ul");
          ul.className = "claim-hits";
          list.forEach((row) => {
            const li = document.createElement("li");
            const btn = document.createElement("button");
            btn.type = "button";
            btn.className = "ghost claim-hit";
            btn.innerHTML = `<strong>${escapeHtml(row.display_name)}</strong><span class="hint">${escapeHtml(
              row.email || "",
            )}</span>`;
            btn.addEventListener("click", () => {
              if (state.selected.length >= MAX || state.selected.some((s) => s.id === row.id)) return;
              state.selected = state.selected.concat([row]);
              search.value = "";
              hits.innerHTML = "";
              renderSelected();
              syncMemberSaveEnabled();
            });
            li.appendChild(btn);
            ul.appendChild(li);
          });
          hits.appendChild(ul);
        } catch (_) {
          if (hits) hits.innerHTML = "";
        }
      }, 200);
    });
  }

  async function mount({ serverRendered } = {}) {
    bind();
    if (serverRendered) {
      // Hydrate group + scenarios so render() does not wipe the server-rendered
      // scenario <select> with an empty disabled list.
      try {
        const [group, scenarios] = await Promise.all([
          global.SellmApi.myGroup(),
          global.SellmApi.listScenarios().catch(() => []),
        ]);
        state.group = group;
        state.scenarios = scenarios || [];
        syncFromGroup(state.group);
      } catch (_) {
        state.group = null;
        try {
          state.scenarios = await global.SellmApi.listScenarios();
        } catch (_) {
          state.scenarios = [];
        }
      }
      if (state.group?.can_edit_members) {
        state.selected = (state.group.members || []).map((m) => ({
          id: m.id,
          display_name: m.display_name,
          email: m.email,
        }));
      }
      render();
      return;
    }
    await load();
  }

  global.SellmGroup = { mount };
})(window);
