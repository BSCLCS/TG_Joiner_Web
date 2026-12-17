"use strict";
const $app = document.getElementById("app");
let csrf = "", state = {}, tab = "telegram", pollTimer = null;

function h(tag, props, ...kids) {
  const e = document.createElement(tag);
  if (tag === "input" || tag === "textarea") { e.setAttribute("autocomplete", "off"); e.setAttribute("spellcheck", "false"); }
  for (const [k, v] of Object.entries(props || {})) {
    if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (k === "class") e.className = v;
    else if (k.startsWith("data-")) e.setAttribute(k, v);
    else if (v !== false && v != null) e[k] = v;
  }
  for (const c of kids.flat()) if (c != null && c !== false) e.append(c.nodeType ? c : document.createTextNode(String(c)));
  return e;
}
async function api(path, body, method) {
  const opt = {credentials: "same-origin", headers: {"X-CSRF-Token": csrf}};
  if (body !== undefined || method === "POST") {
    opt.method = "POST"; opt.headers["Content-Type"] = "application/json"; opt.body = JSON.stringify(body || {});
  }
  const r = await fetch("/api/" + path, opt);
  let data = {}; try { data = await r.json(); } catch (_) {}
  if (data.csrf) csrf = data.csrf;
  if (r.status === 401 && state.authenticated) { state.authenticated = false; render(); }
  if (!r.ok) throw Object.assign(new Error(data.error || t("err.generic", {status: r.status})), {status: r.status, data});
  return data;
}
const msg = (text, kind) => h("div", {class: "msg " + (kind || "")}, text);
function flash(box, text, kind) { box.replaceChildren(msg(text, kind)); }
const field = (label, input) => h("div", {}, h("label", {}, label), input);
const dateText = v => (v || "").slice(0, 16).replace("T", " ");
const yesNo = v => v ? t("common.yes") : t("common.no");

function langSelect() {
  return h("select", {class: "lang", "aria-label": t("lang.label"), title: t("lang.label"),
    onchange: e => { setLang(e.target.value); render(); }},
    LANG_LIST.map(([code, name]) => h("option", {value: code, selected: code === LANG}, name)));
}
function langBar() { return h("div", {class: "langbar"}, langSelect()); }

async function init() {
  const s = await (await fetch("/api/session", {credentials: "same-origin"})).json();
  csrf = s.csrf; state = s; render();
}
function lockedView() {
  return h("div", {}, langBar(), h("div", {class: "card auth"}, h("h2", {}, t("locked.title")),
    h("p", {}, t("locked.p1")),
    h("p", {class: "muted"}, t("locked.p2"))));
}
function render() {
  document.documentElement.lang = LANG;
  if (state.mode === "local" && !state.authenticated) { $app.replaceChildren(lockedView()); return; }
  $app.replaceChildren(state.authenticated ? appView() : h("div", {}, langBar(), authView()));
  if (state.authenticated) showTab(tab);
}

function authView() {
  let register = state.first_user;
  const box = h("div"), wrap = h("div", {class: "card auth"});
  const draw = () => {
    const u = h("input", {autocomplete: "username", autofocus: true}), p = h("input", {type: "password", autocomplete: register ? "new-password" : "current-password"});
    const go = async () => {
      try {
        await api(register ? "register" : "login", {username: u.value, password: p.value});
        state = await (await fetch("/api/session", {credentials: "same-origin"})).json(); csrf = state.csrf; render();
      } catch (e) { flash(box, e.message, "err"); }
    };
    p.addEventListener("keydown", e => e.key === "Enter" && go());
    wrap.replaceChildren(
      h("h2", {}, register ? (state.first_user ? t("auth.first") : t("auth.create_title")) : t("auth.login_title")),
      field(t("auth.username"), u), field(register ? t("auth.password_min") : t("auth.password"), p),
      register ? h("p", {class: "muted"}, t("auth.warn")) : null,
      h("div", {class: "row"}, h("button", {class: "b primary", onclick: go}, register ? t("auth.create_btn") : t("auth.login_btn")),
        (state.registration_open && !state.first_user) ? h("button", {class: "b", onclick: () => { register = !register; draw(); }}, register ? t("auth.have_account") : t("auth.new_account")) : null),
      box);
  };
  draw(); return wrap;
}

const TABS = ["telegram", "groups", "search", "messages", "private", "users", "phones", "discover", "mail", "changes", "storage", "settings"];
function appView() {
  return h("div", {},
    h("header", {}, h("button", {class: "burger", "aria-label": "Menu", onclick: () => document.body.classList.toggle("nav-open")}, h("span"), h("span"), h("span")),
      h("h1", {}, "TG Service | Made by Badzley"), tasksButton(), langSelect(),
      state.mode === "accounts" ? [h("span", {class: "muted"}, state.username),
        h("button", {class: "b", onclick: async () => { await api("logout", {}); state.authenticated = false; render(); }}, t("header.logout"))] : null),
    h("div", {class: "navback", onclick: () => document.body.classList.remove("nav-open")}),
    h("nav", {}, h("div", {class: "navhead"}, h("strong", {}, "TG Service"),
        h("button", {class: "navclose", "aria-label": t("common.close"), onclick: () => document.body.classList.remove("nav-open")}, "×")),
      TABS.map(k => h("button", {"data-tab": k, onclick: () => showTab(k)}, t("tab." + k)))),
    h("main", {}, h("div", {class: "card", id: "panel"})));
}
let backTab = null, presetUser = null, presetKeywords = null, presetPrivateLink = null;
// Back button shown at the top of a tab when another tab sent you there.
function backButton() {
  const from = backTab; backTab = null;
  return from ? h("button", {class: "back", onclick: () => showTab(from)}, "← " + t("common.back_to", {page: t("tab." + from)})) : null;
}
function showTab(k) {
  tab = k;
  document.body.classList.remove("nav-open");
  document.querySelectorAll("nav button").forEach(b => b.classList.toggle("on", b.dataset.tab === k));
  const panel = document.getElementById("panel"); panel.replaceChildren();
  const run = ({telegram: tgTab, groups: groupsTab, search: searchTab, messages: messagesTab, private: privateTab, users: usersTab, phones: phonesTab, discover: discoverTab, mail: mailTab, changes: changesTab, storage: storageTab, settings: settingsTab})[k](panel);
  return run;
}

let tgEditing = false;
async function tgTab(p) {
  const st = await api("telegram/status"), box = h("div");
  const step = (n, title, mode, ...body) => h("div", {class: "step " + mode}, h("div", {class: "num"}, mode === "done" ? "✓" : String(n)),
    h("div", {class: "sbody"}, h("h3", {}, title), ...body));
  const again = () => showTab("telegram");
  const run = (fn, busy) => async (ev) => {
    const b = ev.currentTarget; if (b.disabled) return;
    const label = b.textContent; b.disabled = true; b.textContent = t("tg.busy");
    flash(box, busy || t("tg.busy_status"), "");
    try { await fn(); } catch (e) { flash(box, e.message, "err"); }
    if (b.isConnected) { b.disabled = false; b.textContent = label; }
  };
  p.append(h("h2", {}, t("tg.title")));
  if (st.logged_in) {
    p.append(h("div", {class: "msg ok"}, t("tg.logged_in")),
      h("button", {class: "b danger", onclick: async () => { if (confirm(t("tg.logout_confirm"))) { await api("telegram/logout", {}); again(); } }}, t("tg.logout_btn")), box);
    return;
  }
  p.append(h("p", {class: "muted"}, t("tg.intro")), box);

  const editing = !st.has_api || tgEditing;
  const id = h("input", {inputMode: "numeric"}), hash = h("input"), phone = h("input", {placeholder: "+12025550123", value: st.phone || ""});
  p.append(editing
    ? step(1, t("tg.s1_title"), "active", h("div", {class: "grid"}, field(t("tg.api_id"), id), field(t("tg.api_hash"), hash), field(t("tg.phone"), phone)),
        h("div", {class: "row"}, h("button", {class: "b primary", onclick: run(async () => { await api("telegram/credentials", {api_id: id.value, api_hash: hash.value, phone: phone.value}); tgEditing = false; again(); })}, t("tg.s1_save"))))
    : step(1, t("tg.s1_done_title"), "done", h("p", {class: "muted"}, t("tg.phone_line", {phone: st.phone})), h("button", {class: "b", onclick: () => { tgEditing = true; again(); }}, t("tg.change"))));

  const s2 = !st.has_api || tgEditing ? "locked" : st.code_pending ? "done" : "active";
  p.append(step(2, s2 === "done" ? t("tg.s2_title_done") : t("tg.s2_title"), s2,
    s2 === "locked" ? h("p", {class: "muted"}, t("tg.s2_locked")) : h("div", {},
      h("p", {class: "muted"}, s2 === "done" ? t("tg.s2_done_p") : t("tg.s2_p")),
      h("button", {class: "b" + (s2 === "active" ? " primary" : ""), onclick: run(async () => { await api("telegram/send-code", {}); again(); }, t("tg.s2_requesting"))}, s2 === "done" ? t("tg.s2_btn_new") : t("tg.s2_btn")))));

  const s3 = st.code_pending && st.has_api && !tgEditing ? "active" : "locked";
  const code = h("input", {inputMode: "numeric"}), pw = h("input", {type: "password", placeholder: t("tg.pw_placeholder")}), pwWrap = field(t("tg.pw_label"), pw);
  pwWrap.hidden = true;
  p.append(step(3, t("tg.s3_title"), s3, s3 === "locked" ? h("p", {class: "muted"}, t("tg.s3_locked")) : h("div", {},
    field(t("tg.code_label"), code), pwWrap,
    h("div", {class: "row"}, h("button", {class: "b primary", onclick: run(async () => {
      const r = await api("telegram/verify", {code: code.value, password: pw.value});
      if (r.password_needed) { pwWrap.hidden = false; pw.focus(); flash(box, t("tg.pw_needed"), "err"); } else again();
    }, t("tg.logging_in"))}, t("tg.s3_btn"))))));
}

const statusLabel = k => t("status." + k);
function statusView() {
  const pill = h("span", {class: "pill st-idle"}, statusLabel("idle")), text = h("span", {class: "st-text muted"}, ""), pct = h("span", {class: "st-pct"}, "");
  const fill = h("div"), bar = h("div", {class: "bar"}, fill);
  const el = h("div", {class: "status"}, h("div", {class: "st-head"}, pill, text, pct), bar);
  el.set = (kind, detail, done, total) => {
    pill.className = "pill st-" + kind; pill.textContent = statusLabel(kind);
    text.textContent = detail || ""; bar.classList.toggle("indet", kind === "run" && !total);
    const p = total ? Math.round(100 * done / total) : (kind === "ok" ? 100 : 0);
    fill.style.width = (kind === "run" && !total) ? "" : p + "%";
    fill.className = kind === "err" ? "bad" : kind === "ok" ? "good" : "";
    pct.textContent = total ? `${done} / ${total} (${p}%)` : "";
  };
  return el;
}

// Progress of a background task. Stays hidden until a task of this kind runs.
// keyFn (optional) limits it to one group, e.g. () => "messages:12".
function jobPanel(onDone, kind, keyFn) {
  let jobId = null, timer = null, was = false;
  const st = statusView(), log = h("pre", {class: "log"});
  const cancel = h("button", {class: "b", onclick: () => jobId && api("jobs/cancel", {id: jobId}).then(() => poll())}, t("job.cancel"));
  const box = h("div", {class: "jobpanel"}, st, log, h("div", {class: "row"}, cancel));
  box.hidden = true;
  const poll = async () => {
    clearTimeout(timer);
    if (!document.body.contains(box)) return;
    let q = "id=" + jobId;
    if (!jobId) {
      q = "kind=" + [].concat(kind).join(",");
      if (keyFn) { const k = keyFn(); if (!k) { box.hidden = true; return; } q += "&key=" + encodeURIComponent(k); }
    }
    let s; try { s = await api("jobs/status?" + q); } catch (_) { return; }
    if (!s.kind || (!jobId && !s.running)) { box.hidden = true; return; }
    jobId = s.id; box.hidden = false;
    const lines = s.log || [], last = lines.length ? lines[lines.length - 1] : "";
    log.hidden = !lines.length && !s.error; log.textContent = lines.join("\n") + (s.error ? "\n" + t("job.error_prefix") + s.error : "");
    log.scrollTop = log.scrollHeight; cancel.disabled = !s.running;
    if (s.running) st.set("run", last || t("job.starting"), s.done, s.total);
    else if (s.error) st.set("err", s.error, s.done, s.total);
    else if (s.cancelled) st.set("stop", t("job.cancelled_by_you"), s.done, s.total);
    else st.set("ok", last || t("job.done"), s.total || 1, s.total || 1);
    if (s.running) { timer = setTimeout(poll, 1500); was = true; }
    else if (was) { was = false; onDone && onDone(); }
  };
  box.refresh = () => { jobId = null; was = false; poll(); };
  box.start = async (path, body, errBox) => {
    // This panel already follows a running task: show the new one in its own panel, so both stay visible.
    if (jobId && was) { const np = jobPanel(onDone, kind, keyFn); box.after(np); return np.start(path, body, errBox); }
    box.hidden = false; st.set("run", t("job.starting"), 0, 0); log.hidden = true; cancel.disabled = false;
    try { const r = await api(path, body); jobId = r.job_id || null; was = true; tasksPoll(); poll(); }
    catch (e) { st.set("err", e.message, 0, 0); if (errBox) flash(errBox, e.message, "err"); }
  };
  setTimeout(poll, 0); return box;
}

// Tasks button (top right): every background task, running or done, with a cancel button.
const tasks = {open: false, timer: null};
function tasksButton() {
  const badge = h("span", {class: "tbadge"}), panel = h("div", {class: "tasks"});
  badge.hidden = true; panel.hidden = true;
  const btn = h("button", {class: "b tbtn", "aria-expanded": "false", onclick: e => {
    e.stopPropagation(); tasks.open = !tasks.open; panel.hidden = !tasks.open; btn.setAttribute("aria-expanded", String(tasks.open)); tasksPoll(); }}, t("tasks.btn"), badge);
  Object.assign(tasks, {panel, badge, btn});
  panel.addEventListener("click", e => e.stopPropagation());
  setTimeout(tasksPoll, 0);
  return h("div", {class: "twrap"}, btn, panel);
}
document.addEventListener("click", () => { if (tasks.open && tasks.panel) { tasks.open = false; tasks.panel.hidden = true; } });
async function tasksPoll() {
  clearTimeout(tasks.timer);
  if (!tasks.panel || !document.body.contains(tasks.panel)) return;
  let r; try { r = await api("jobs/list"); } catch (_) { tasks.timer = setTimeout(tasksPoll, 10000); return; }
  const run = r.jobs.filter(j => j.running).length;
  tasks.badge.hidden = !run; tasks.badge.textContent = run;
  if (tasks.open) {
    // Update items in place, so a click on Cancel is never lost to a redraw.
    const items = tasks.items || (tasks.items = new Map()), sig = r.jobs.map(j => j.id + ":" + j.running).join(",");
    const setItem = (it, j) => {
      const kind = j.running ? "run" : j.error ? "err" : j.cancelled ? "stop" : "ok";
      if (j.running) it.sv.set(kind, j.log[0] || t("job.starting"), j.done, j.total);
      else if (kind === "ok") it.sv.set(kind, j.log[0] || t("job.done"), j.total || 1, j.total || 1);
      else it.sv.set(kind, j.error || t("job.cancelled_by_you"), j.done, j.total);
    };
    if (sig !== tasks.sig || !tasks.panel.firstChild) {
      tasks.sig = sig; items.clear();
      tasks.panel.replaceChildren(h("div", {class: "thead"}, h("strong", {}, t("tasks.title")), h("span", {class: "muted small"}, t("tasks.max"))),
        r.jobs.length ? r.jobs.map(j => {
          const it = {sv: statusView()};
          it.el = h("div", {class: "titem", "data-job": j.id}, h("div", {class: "tlabel"}, j.label), it.sv,
            j.running ? h("button", {class: "b small", onclick: async ev => { ev.currentTarget.disabled = true; await api("jobs/cancel", {id: j.id}); setTimeout(tasksPoll, 400); }}, t("job.cancel")) : null);
          items.set(j.id, it); setItem(it, j); return it.el;
        }) : h("p", {class: "muted"}, t("tasks.none")),
        r.jobs.some(j => !j.running) ? h("div", {class: "row"}, h("button", {class: "b small", onclick: async () => { await api("jobs/forget", {}); tasksPoll(); }}, t("tasks.clear"))) : null);
    } else r.jobs.forEach(j => items.has(j.id) && setItem(items.get(j.id), j));
  } else tasks.sig = null;
  tasks.timer = setTimeout(tasksPoll, run || tasks.open ? 2000 : 8000);
}

// Button for groups where Telegram shows only part of the members: keeps searching slowly in the background.
function deepButton(g, jp, box) {
  if (!g.members_count || g.visible_members_count >= g.members_count) return null;
  return h("button", {class: "b small", title: t("deep.hint"), onclick: () => jp.start("jobs/deep_members", {group_id: g.id}, box)},
    t(g.deep_started ? "deep.continue" : "deep.start"));
}

async function groupsTab(p) {
  const box = h("div"), list = h("div"), sel = new Set();
  const area = h("textarea", {placeholder: "https://t.me/groupname\nt.me/anothergroup\n@oneMore"});
  const find = h("input", {placeholder: t("groups.find_ph")});
  const reload = async () => {
    const {groups} = await api("groups" + (find.value.trim() ? "?q=" + encodeURIComponent(find.value) : "")); sel.clear();
    list.replaceChildren(groups.length ? h("div", {class: "scroll"}, h("table", {},
      h("thead", {}, h("tr", {}, h("th"), ["col.group", "col.members", "col.visible", "col.status", "col.updated"].map(k => h("th", {}, t(k))))),
      h("tbody", {}, groups.map(g => h("tr", {}, h("td", {}, h("input", {type: "checkbox", onchange: e => e.target.checked ? sel.add(g.id) : sel.delete(g.id)})),
        h("td", {}, g.title || (isPrivate(g.telegram_link) ? t("priv.untitled") : g.telegram_link), h("div", {class: "muted"}, isPrivate(g.telegram_link) ? t("priv.private_label") : g.telegram_link)), h("td", {}, g.members_count), h("td", {}, g.visible_members_count),
        h("td", {}, g.status_message || "", deepButton(g, deepJp, box) ? h("div", {class: "row tight"}, deepButton(g, deepJp, box)) : null), h("td", {}, dateText(g.last_updated))))))) : h("p", {class: "muted"}, t("groups.none")));
  };
  const jp = jobPanel(reload, "update"), deepJp = jobPanel(reload, "deep");
  const deepAll = checkbox(t("groups.deep_all"));
  p.append(h("h2", {}, t("groups.add_title")), area,
    h("div", {class: "row"}, h("button", {class: "b primary", onclick: async () => {
      try { const r = await api("groups", {links: area.value}); area.value = ""; flash(box, t("groups.added", {n: r.added}) + (r.invalid.length ? " " + t("groups.invalid", {list: r.invalid.join(", ")}) : ""), r.invalid.length ? "err" : "ok"); reload(); }
      catch (e) { flash(box, e.message, "err"); } }}, t("groups.add_btn"))), box,
    h("h2", {}, t("groups.my")), find,
    h("div", {class: "row"},
      h("button", {class: "b primary", onclick: () => jp.start("jobs/update", {ids: [...sel], deep: deepAll.input.checked}, box)}, t("groups.update_btn")),
      h("button", {class: "b danger", onclick: async () => { if (sel.size && confirm(t("groups.delete_confirm", {n: sel.size}))) { await api("groups/delete", {ids: [...sel]}); reload(); } }}, t("groups.delete_btn")),
      h("a", {class: "b", href: "/api/groups/export.csv"}, t("common.export_csv"))), deepAll, jp, deepJp, list);
  let timer; find.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(reload, 250); });
  reload();
}

async function searchTab(p) {
  const {groups} = await api("groups");
  const q = h("input", {placeholder: t("search.q_ph")}), out = h("div"), st = statusView();
  const pick = h("select", {disabled: true}, h("option", {value: ""}, groups.length ? t("common.pick_group") : t("common.no_groups_imported")),
    groups.map(g => h("option", {value: g.id}, t("search.pick_opt", {title: g.title || g.telegram_link, n: g.visible_members_count}))));
  const allName = t("search.scope_all_name", {n: groups.length});
  let scope = "all";
  const radios = {}, cards = {};
  const mkScope = (val, title, sub, extra) => {
    radios[val] = h("input", {type: "radio", name: "scope", checked: val === scope, onchange: () => setScope(val)});
    cards[val] = h("label", {class: "scope"}, radios[val], h("div", {}, h("b", {}, title), h("div", {class: "muted"}, sub), extra || null));
    return cards[val];
  };
  const banner = h("div", {class: "msg scope-banner"});
  const setScope = v => {
    scope = v; pick.disabled = v !== "one";
    for (const k in cards) cards[k].classList.toggle("on", k === v);
    banner.textContent = v === "all" ? t("search.banner_all", {n: groups.length}) : (pick.value ? t("search.banner_one", {name: pick.selectedOptions[0].textContent}) : t("search.banner_choose"));
    st.set("idle", t("search.not_searched"));
  };
  pick.addEventListener("change", () => { radios.one.checked = true; setScope("one"); });
  const params = () => {
    if (scope === "one" && !pick.value) return {err: t("search.err_pick")};
    const o = {q: q.value}; if (scope === "one") o.group_id = pick.value;
    return {qs: new URLSearchParams(o)};
  };
  const whereText = () => scope === "all" ? allName : t("search.where_group", {name: pick.selectedOptions[0].textContent});
  const go = async () => {
    const pr = params(); if (pr.err) { st.set("err", pr.err); out.replaceChildren(); return; }
    st.set("run", t("search.running", {where: whereText()}), 0, 0);
    let r; try { r = await api("search?" + pr.qs); } catch (e) { st.set("err", e.message); return; }
    const where = whereText();
    st.set("ok", r.total ? t("search.done_found", {n: r.total, where}) : t("search.done_none", {where}), 1, 1);
    const showGroups = scope === "all" && q.value.trim() && r.groups_found.length;
    out.replaceChildren(...[
      showGroups ? h("div", {}, h("h2", {}, t("search.groups_h", {n: r.groups_found.length})),
        h("div", {class: "scroll"}, h("table", {}, h("thead", {}, h("tr", {}, ["col.group", "col.link", "col.members", "col.stored"].map(k => h("th", {}, t(k))))),
          h("tbody", {}, r.groups_found.map(x => h("tr", {}, h("td", {}, x.title || "-"), h("td", {}, x.telegram_link), h("td", {}, x.members_count), h("td", {}, x.visible_members_count))))))) : null,
      h("h2", {}, t("search.members_h", {n: r.total})),
      h("p", {class: "muted"}, t("search.searched_in", {where}) + (r.total > 500 ? " " + t("search.first500") : "")),
      r.rows.length ? h("div", {class: "scroll"}, h("table", {}, h("thead", {}, h("tr", {}, ["col.group", "col.telegram_id", "col.username", "col.first_name", "col.last_name", "col.source"].map(k => h("th", {}, t(k))))),
        h("tbody", {}, r.rows.map(x => h("tr", {}, h("td", {}, x[0] || x[1]), h("td", {}, x[2]), h("td", {}, x[3] || ""), h("td", {}, x[4] || ""), h("td", {}, x[5] || ""), h("td", {class: "muted"}, x[6] || "")))))) : h("p", {class: "muted"}, t("search.no_results"))
    ].filter(Boolean));
  };
  const exportCsv = () => {
    const pr = params(); if (pr.err) { st.set("err", pr.err); return; }
    st.set("ok", t("search.csv_dl"), 1, 1);
    h("a", {href: "/api/search/export.csv?" + pr.qs, download: ""}).click();
  };
  q.addEventListener("keydown", e => e.key === "Enter" && go());
  p.append(h("h2", {}, t("search.title")), h("p", {class: "muted"}, t("search.intro")),
    h("label", {}, t("search.where_label")),
    h("div", {class: "scopes"}, mkScope("all", t("search.scope_all_title"), t("search.scope_all_sub", {n: groups.length})),
      mkScope("one", t("search.scope_one_title"), t("search.scope_one_sub"), pick)),
    banner, field(t("search.term_label"), q),
    h("div", {class: "row"}, h("button", {class: "b primary", onclick: go}, t("search.btn")), h("button", {class: "b", onclick: exportCsv}, t("common.export_csv"))),
    st, out);
  setScope("all");
}

async function messagesTab(p) {
  const {groups} = await api("messages/groups");
  const box = h("div"), out = h("div"), detail = h("div"), find = h("input", {placeholder: t("msg.find_ph")});
  const optText = g => { const title = (g.title || (isPrivate(g.telegram_link) ? t("priv.untitled") : g.telegram_link)); return g.stored ? t("msg.opt_stored", {title, n: g.stored}) : t("msg.opt_none", {title}); };
  const pick = h("select", {}, h("option", {value: ""}, groups.length ? t("common.pick_group") : t("common.no_groups_imported")),
    groups.map(g => h("option", {value: g.id, "data-title": g.title || g.telegram_link}, optText(g))));
  const limit = h("select", {}, [["1000", "msg.limit_1000"], ["5000", "msg.limit_5000"], ["20000", "msg.limit_20000"], ["0", "msg.limit_all"]].map(([v, k]) => h("option", {value: v}, t(k))));
  limit.value = "5000";
  const back = backButton(), extras = mediaOptions();
  if (presetGroup != null) { pick.value = String(presetGroup); presetGroup = null; }
  const gid = () => pick.value ? Number(pick.value) : null;
  const person = x => x.name || (x.username ? "@" + x.username : "") || (x.sender_id == null ? t("msg.unknown") : t("common.id", {id: x.sender_id}));
  const showStats = async () => {
    detail.replaceChildren();
    if (!gid()) { out.replaceChildren(h("p", {class: "muted"}, t("msg.pick_to_see"))); return; }
    const qs = new URLSearchParams({group_id: gid(), q: find.value});
    const r = await api("messages/stats?" + qs);
    if (!r.rows.length) { out.replaceChildren(h("p", {class: "muted"}, find.value.trim() ? t("msg.none_found") : t("msg.none_stored"))); return; }
    out.replaceChildren(h("p", {class: "muted"}, t("msg.summary", {persons: r.persons, total: r.total}) + (r.persons > 2000 ? " " + t("msg.first2000") : "")),
      h("div", {class: "scroll"}, h("table", {}, h("thead", {}, h("tr", {}, ["#", "col.person", "col.username", "col.messages", "col.share", "col.first_msg", "col.last_msg", ""].map(k => h("th", {}, k && k !== "#" ? t(k) : k)))),
        h("tbody", {}, r.rows.map((x, i) => h("tr", {}, h("td", {}, i + 1), h("td", {}, person(x)), h("td", {}, x.username ? "@" + x.username : ""), h("td", {}, x.count),
          h("td", {}, (100 * x.count / r.total).toFixed(1) + "%"), h("td", {}, x.first), h("td", {}, x.last),
          h("td", {}, h("button", {class: "b", onclick: () => showMessages(x)}, t("msg.view")))))))));
  };
  const showMessages = async x => {
    const qs = new URLSearchParams({group_id: gid(), sender_id: x.sender_id == null ? "none" : x.sender_id});
    let r; try { r = await api("messages/list?" + qs); } catch (e) { flash(detail, e.message, "err"); return; }
    const exp = h("a", {class: "b", href: "/api/messages/export.csv?" + qs}, t("msg.export_msgs")), reacts = h("div");
    const ctx = m => [m.reply_to ? h("div", {class: "mctx"}, t("msg.reply_to", {name: m.reply_name || t("msg.earlier_msg")}), " ", m.reply_link ? extLink(m.reply_link, t("msg.original")) : null) : null,
      m.fwd_name ? h("div", {class: "mctx"}, t("msg.forwarded", {name: m.fwd_name}), " ", m.fwd_link ? extLink(m.fwd_link, t("msg.original")) : null) : null];
    detail.replaceChildren(h("h2", {}, t("msg.from", {name: person(x), n: r.total})),
      r.total > 200 ? h("p", {class: "muted"}, t("msg.newest200")) : null, h("div", {class: "row"}, exp,
        x.sender_id != null ? h("button", {class: "b", onclick: () => { presetUser = x.sender_id; backTab = "messages"; presetGroup = gid(); showTab("users"); }}, t("msg.profile")) : null,
        x.sender_id != null ? h("button", {class: "b", onclick: () => interactionList(reacts, {gid: gid(), type: "reaction", source: x.sender_id}, t("ia.reacted_title2", {name: person(x)}))}, t("ppl.react_btn")) : null),
      reacts,
      r.has_links ? null : h("p", {class: "muted"}, t("msg.no_links_group")),
      h("div", {class: "scroll"}, h("table", {}, h("thead", {}, h("tr", {}, ["col.date", "col.message", "msg.col_link"].map(k => h("th", {}, t(k))))),
        h("tbody", {}, r.rows.map(m => h("tr", {}, h("td", {class: "nowrap"}, m.date),
          h("td", {}, ctx(m), m.text ? h("div", {class: "msgtext"}, m.text) : (m.media ? null : h("div", {class: "muted"}, t("msg.media"))), mediaView(m, gid()),
            m.reacts ? h("div", {class: "muted"}, t("msg.reactions", {n: m.reacts})) : null),
          h("td", {class: "nowrap"}, m.link ? extLink(m.link, t("msg.open_tg")) : h("span", {class: "muted"}, "-"), " ",
            h("button", {class: "b small", onclick: () => evidenceDialog(gid(), m.id)}, t("ev.btn")))))))));
    detail.scrollIntoView({behavior: "smooth", block: "start"});
  };
  const jp = jobPanel(() => { showStats(); refreshOpt(); if (view !== "overview") openView(view); }, "messages", () => gid() ? "messages:" + gid() : null);
  // keep the "(n messages stored)" text in the group list up to date after a fetch
  const refreshOpt = async () => {
    const r = await api("messages/groups"); const g = r.groups.find(x => x.id === gid()); const o = pick.selectedOptions[0];
    if (g && o) o.textContent = optText(g);
    newBtn.disabled = !(g && g.stored);
  };
  const fetchBtn = h("button", {class: "b primary", onclick: () => {
    if (!gid()) { flash(box, t("common.pick_group_first"), "err"); return; }
    box.replaceChildren(); jp.start("jobs/messages", Object.assign({group_id: gid(), limit: Number(limit.value)}, extras.values()), box);
  }}, t("msg.fetch"));
  const newBtn = h("button", {class: "b", title: t("msg.fetch_new_hint"), onclick: () => {
    if (!gid()) { flash(box, t("common.pick_group_first"), "err"); return; }
    box.replaceChildren(); jp.start("jobs/messages", Object.assign({group_id: gid(), limit: 0, only_new: true}, extras.values()), box);
  }}, t("msg.fetch_new"));
  const exportBtn = h("button", {class: "b", onclick: () => { if (!gid()) { flash(box, t("common.pick_group_first"), "err"); return; }
    h("a", {href: "/api/messages/export.csv?" + new URLSearchParams({group_id: gid(), q: find.value}), download: ""}).click(); }}, t("common.export_csv"));
  const clearBtn = h("button", {class: "b danger", onclick: async () => {
    if (!gid() || !confirm(t("msg.clear_confirm"))) return;
    await api("messages/delete", {group_id: gid()}); box.replaceChildren(); flash(box, t("msg.cleared"), "ok"); showStats();
  }}, t("msg.clear"));
  const restartBtn = h("button", {class: "b", onclick: async () => {
    if (!gid()) { flash(box, t("common.pick_group_first"), "err"); return; }
    if (!confirm(t("msg.restart_confirm"))) return;
    try { await api("messages/delete", {group_id: gid()}); } catch (e) { flash(box, e.message, "err"); return; }
    const o = pick.selectedOptions[0]; o.textContent = t("msg.opt_none", {title: o.dataset.title});
    find.value = ""; box.replaceChildren(); detail.replaceChildren(); out.replaceChildren(h("p", {class: "muted"}, t("msg.restart_starting")));
    jp.start("jobs/messages", Object.assign({group_id: gid(), limit: Number(limit.value)}, extras.values()), box);
  }}, t("common.restart"));
  // Buttons at the top to go straight to each part, instead of scrolling down.
  const nav = {showPerson: sid => { openView("overview"); showMessages({sender_id: sid === "none" || sid == null ? null : sid, name: ""}); },
    openProfile: id => { presetUser = id; backTab = "messages"; presetGroup = gid(); showTab("users"); },
    searchText: q => openView("search", {q})};
  const VIEWS = [["overview", "msg.v_overview"], ["search", "msg.x_search"], ["patterns", "msg.x_patterns"], ["people", "msg.x_people"],
    ["network", "msg.x_network"], ["media", "msg.x_media"]];
  const FNS = {search: textSearch, patterns: patternView, people: peopleView, network: networkView, media: mediaGallery};
  let view = "overview";
  const overview = h("div", {}, field(t("msg.find_label"), find), out, detail), viewBox = h("div");
  const bar = h("div", {class: "seg", role: "tablist"}, VIEWS.map(([k, key]) => h("button", {"data-view": k, role: "tab", onclick: () => openView(k)}, t(key))));
  function openView(k, opts) {
    view = k;
    bar.querySelectorAll("button").forEach(b => { b.classList.toggle("on", b.dataset.view === k); b.setAttribute("aria-selected", String(b.dataset.view === k)); });
    overview.hidden = k !== "overview"; viewBox.hidden = k === "overview";
    if (k === "overview") return;
    viewBox.replaceChildren();
    if (!gid()) { viewBox.append(h("p", {class: "muted"}, t("common.pick_group_first"))); return; }
    const head = h("h3", {class: "vtitle"}, t(VIEWS.find(v => v[0] === k)[1]));
    viewBox.append(head);
    FNS[k](viewBox, gid(), nav, opts || {});
  }
  pick.addEventListener("change", () => { showStats(); jp.refresh(); refreshOpt(); openView(view); });
  let timer; find.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(showStats, 250); });
  p.append(back, h("h2", {}, t("msg.title")),
    h("p", {class: "muted"}, t("msg.intro")),
    h("div", {class: "grid"}, field(t("msg.group_label"), pick), field(t("msg.limit_label"), limit)), extras,
    h("div", {class: "row"}, fetchBtn, newBtn, restartBtn, exportBtn, clearBtn), box, jp,
    bar, overview, viewBox);
  openView("overview"); refreshOpt();
  showStats();
}

const isPrivate = l => (l || "").startsWith("private:");
let presetGroup = null;
function fmtBytes(n) {
  if (n < 1024) return n + " B";
  const u = ["KB", "MB", "GB", "TB"]; let i = -1;
  do { n /= 1024; i++; } while (n >= 1024 && i < u.length - 1);
  return n.toFixed(n < 10 ? 1 : 0) + " " + u[i];
}

// Private groups: works differently from public groups. The account must already be a member;
// the tool only reads what that account can see, and only when you press a button.
async function privateTab(p) {
  const msgBox = h("div"), storage = h("div"), result = h("div"), mine = h("div"), list = h("div");
  const stepBox = (n, title, ...kids) => h("div", {class: "step"}, h("div", {class: "num"}, n), h("div", {class: "sbody"}, h("h3", {}, title), ...kids));

  // --- storage meter (the database grows with every stored message) ---
  const loadStorage = async () => {
    let r; try { r = await api("private/storage"); } catch (e) { return; }
    const fill = h("div", {class: r.level === "ok" ? "good" : r.level === "warn" ? "warnfill" : "bad"});
    fill.style.width = Math.max(2, Math.min(100, Math.round(100 * r.bytes / r.high_at))) + "%";
    storage.replaceChildren(
      h("h3", {}, t("priv.storage_title")),
      h("p", {}, t("priv.storage_line", {size: fmtBytes(r.bytes), msgs: r.messages.toLocaleString(), members: r.members.toLocaleString()}) +
        (r.media_files ? " · " + t("priv.storage_media", {n: r.media_files, size: fmtBytes(r.media_bytes)}) : "")),
      h("div", {class: "bar"}, fill),
      r.level === "ok" ? h("p", {class: "muted"}, t("priv.storage_tip")) : msg(t(r.level === "high" ? "priv.storage_high" : "priv.storage_warn"), "err"),
      h("div", {class: "row"}, h("button", {class: "b", onclick: async () => {
        try { const c = await api("private/compact", {}); flash(msgBox, t("priv.compacted", {size: fmtBytes(c.freed)}), "ok"); loadStorage(); }
        catch (e) { flash(msgBox, e.message, "err"); } }}, t("priv.compact"))));
  };

  // --- step 1: look at an invite link without joining ---
  const link = h("input", {placeholder: "https://t.me/+AbCdEfGhIjKl"});
  const check = async () => {
    result.replaceChildren(h("p", {class: "muted"}, t("priv.checking")));
    let r; try { r = await api("private/preview", {link: link.value}); } catch (e) { flash(result, e.message, "err"); return; }
    const rows = [[t("priv.name"), r.title || "-"], [t("priv.type"), r.kind === "channel" ? t("priv.kind_channel") : t("priv.kind_group")],
      [t("priv.members"), r.members == null ? "?" : r.members.toLocaleString()], [t("priv.about"), r.about || "-"],
      [t("priv.membership"), r.member ? t("priv.is_member") : (r.request_needed ? t("priv.not_member_request") : t("priv.not_member"))]];
    const join = h("button", {class: "b primary", onclick: async () => {
      if (!confirm(t("priv.join_confirm", {name: r.title || ""}))) return;
      try { const j = await api("private/join", {link: link.value, confirm: true});
        flash(msgBox, t("priv.join_" + j.result), "ok"); check(); loadMine(); } catch (e) { flash(msgBox, e.message, "err"); } }}, r.request_needed ? t("priv.request_btn") : t("priv.join_btn"));
    result.replaceChildren(h("table", {class: "kv"}, h("tbody", {}, rows.map(([k, v]) => h("tr", {}, h("th", {}, k), h("td", {}, v))))),
      r.member ? msg(t("priv.hint_member"), "ok") : msg(t("priv.hint_not_member"), ""),
      r.member ? null : h("div", {class: "row"}, join));
  };

  // --- step 2: choose groups the account is already a member of ---
  const sel = new Map();
  const loadMine = async () => {
    mine.replaceChildren(h("p", {class: "muted"}, t("priv.loading_mine"))); sel.clear();
    let r; try { r = await api("private/dialogs"); } catch (e) { flash(mine, e.message, "err"); return; }
    if (!r.groups.length) { mine.replaceChildren(h("p", {class: "muted"}, t("priv.mine_none"))); return; }
    mine.replaceChildren(h("div", {class: "scroll"}, h("table", {}, h("thead", {}, h("tr", {}, h("th"), ["col.group", "priv.type", "priv.members", "col.status"].map(k => h("th", {}, t(k))))),
      h("tbody", {}, r.groups.map(g => h("tr", {}, h("td", {}, g.added ? "" : h("input", {type: "checkbox", onchange: e => e.target.checked ? sel.set(g.key, g.title) : sel.delete(g.key)})),
        h("td", {}, g.title || t("priv.untitled")), h("td", {}, g.kind === "channel" ? t("priv.kind_channel") : t("priv.kind_group")),
        h("td", {}, g.members == null ? "?" : g.members.toLocaleString()), h("td", {}, g.added ? t("priv.already_added") : "")))))),
      h("div", {class: "row"}, h("button", {class: "b primary", onclick: async () => {
        if (!sel.size) { flash(msgBox, t("priv.pick_first"), "err"); return; }
        try { const a = await api("private/add", {groups: [...sel].map(([key, title]) => ({key, title}))}); flash(msgBox, t("priv.added", {n: a.added}), "ok"); loadMine(); loadList(); }
        catch (e) { flash(msgBox, e.message, "err"); } }}, t("priv.add_btn"))));
  };

  // --- step 3: read (only on request) ---
  const period = h("select", {}, [["0", "priv.period_all"], ["7", "priv.period_7"], ["14", "priv.period_14"], ["30", "priv.period_30"]].map(([v, k]) => h("option", {value: v}, t(k))));
  const limit = h("select", {}, [["1000", "msg.limit_1000"], ["5000", "msg.limit_5000"], ["20000", "msg.limit_20000"], ["0", "msg.limit_all"]].map(([v, k]) => h("option", {value: v}, t(k))));
  limit.value = "5000";
  const jp = jobPanel(() => { loadList(); loadStorage(); if (viewing) showGroup(viewing, viewMode); }, ["private_read", "messages", "update", "deep"]);
  const pickSel = new Set(), wantMsgs = checkbox(t("priv.want_msgs"), true), wantMembers = checkbox(t("priv.want_members"), true);
  const viewer = h("div");
  let viewing = null, viewMode = "msgs";
  const readSelected = () => {
    if (!pickSel.size) { flash(msgBox, t("priv.pick_first"), "err"); return; }
    if (!wantMsgs.input.checked && !wantMembers.input.checked) { flash(msgBox, t("priv.pick_what"), "err"); return; }
    msgBox.replaceChildren();
    jp.start("jobs/private_read", Object.assign({ids: [...pickSel], messages: wantMsgs.input.checked, members: wantMembers.input.checked,
      limit: Number(limit.value), days: Number(period.value)}, extras.values()), msgBox);
  };
  // Show what was read, right here: messages or members of one group.
  const showGroup = (g, mode) => {
    viewing = g; viewMode = mode;
    const body = h("div"), nav = {showPerson: sid => { presetGroup = g.id; backTab = "private"; showTab("messages"); },
      openProfile: id => { presetUser = id; backTab = "private"; showTab("users"); }};
    viewer.replaceChildren(h("div", {class: "viewer"},
      h("div", {class: "vhead"}, h("h3", {}, g.title || t("priv.untitled")),
        h("div", {class: "seg"}, [["msgs", "priv.v_msgs"], ["members", "priv.v_members"]].map(([k, key]) =>
          h("button", {class: k === mode ? "on" : "", onclick: () => showGroup(g, k)}, t(key)))),
        h("button", {class: "b small", onclick: () => { presetGroup = g.id; backTab = "private"; showTab("messages"); }}, t("priv.open_full")),
        h("button", {class: "b small", onclick: () => { viewing = null; viewer.replaceChildren(); }}, t("common.close"))),
      body));
    (mode === "msgs" ? textSearch : peopleView)(body, g.id, nav, {});
    viewer.scrollIntoView({behavior: "smooth", block: "start"});
  };
  const loadList = async () => {
    const {groups} = await api("private/groups");
    for (const id of [...pickSel]) if (!groups.some(g => g.id === id)) pickSel.delete(id);
    const all = h("input", {type: "checkbox", "aria-label": t("priv.select_all"), checked: groups.length > 0 && groups.every(g => pickSel.has(g.id)),
      onchange: e => { groups.forEach(g => e.target.checked ? pickSel.add(g.id) : pickSel.delete(g.id)); loadList(); }});
    list.replaceChildren(groups.length ? h("div", {class: "scroll"}, h("table", {}, h("thead", {}, h("tr", {}, h("th", {}, all), ["col.group", "priv.col_messages", "priv.col_size", "priv.col_range", "priv.members", ""].map(k => h("th", {class: "nowrap"}, k ? t(k) : "")))),
      h("tbody", {}, groups.map(g => h("tr", {}, h("td", {}, h("input", {type: "checkbox", checked: pickSel.has(g.id), "aria-label": g.title || "",
          onchange: e => { e.target.checked ? pickSel.add(g.id) : pickSel.delete(g.id); all.checked = groups.every(x => pickSel.has(x.id)); }})),
        h("td", {class: "pcell"}, (g.title || t("priv.untitled")), g.status_message ? h("div", {class: "muted"}, g.status_message) : null),
        h("td", {}, g.stored.toLocaleString()), h("td", {}, fmtBytes(g.bytes)),
        h("td", {class: "nowrap"}, g.stored ? dateText(g.first_msg) + " → " + dateText(g.last_msg) : "-"),
        h("td", {}, g.visible_members_count + " / " + g.members_count),
        h("td", {class: "actions"},
          h("button", {class: "b", onclick: () => showGroup(g, "msgs")}, t("priv.open")),
          deepButton(g, jp, msgBox),
          h("button", {class: "b danger", onclick: async () => {
            if (!confirm(t("priv.remove_confirm", {name: g.title || ""}))) return;
            await api("groups/delete", {ids: [g.id]}); pickSel.delete(g.id); if (viewing && viewing.id === g.id) { viewing = null; viewer.replaceChildren(); }
            loadList(); loadStorage(); }}, t("priv.remove")))))))) : h("p", {class: "muted"}, t("priv.list_none")));
  };

  const extras = mediaOptions();
  p.append(backButton(), h("h2", {}, t("priv.title")),
    h("div", {class: "msg scope-banner"}, h("strong", {}, t("priv.how_title")), h("ul", {}, [1, 2, 3, 4].map(i => h("li", {}, t("priv.how" + i))))),
    msgBox, storage,
    stepBox(1, t("priv.step1"), h("p", {class: "muted"}, t("priv.step1_hint")), field(t("priv.link_label"), link),
      h("div", {class: "row"}, h("button", {class: "b primary", onclick: check}, t("priv.check_btn"))), result),
    stepBox(2, t("priv.step2"), h("p", {class: "muted"}, t("priv.step2_hint")),
      h("div", {class: "row"}, h("button", {class: "b", onclick: loadMine}, t("priv.load_mine"))), mine),
    stepBox(3, t("priv.step3"), h("p", {class: "muted"}, t("priv.step3_how")),
      h("div", {class: "olabel"}, t("priv.what_label")), h("div", {class: "checks"}, wantMsgs, wantMembers),
      h("div", {class: "grid"}, field(t("priv.period_label"), period), field(t("msg.limit_label"), limit)), extras,
      list, h("div", {class: "row"}, h("button", {class: "b primary", onclick: readSelected}, t("priv.read_selected"))), jp, viewer));
  loadStorage(); loadList();
  if (presetPrivateLink) { link.value = presetPrivateLink; presetPrivateLink = null; check(); }
}

async function usersTab(p) {
  const find = h("input", {placeholder: t("users.find_ph"), autofocus: true}), list = h("div"), card = h("div"), box = h("div");
  let current = null;
  const dl = rows => h("table", {class: "kv"}, h("tbody", {}, rows.filter(r => r[1] !== null && r[1] !== undefined && r[1] !== "").map(r => h("tr", {}, h("th", {}, r[0]), h("td", {class: "msgtext"}, String(r[1]))))));
  const label = x => x.name || (x.username ? "@" + x.username : t("common.id", {id: x.telegram_id}));
  const fetchProfile = x => { box.replaceChildren(); jp.start("jobs/profile", {telegram_id: x.telegram_id}, box); };
  const open = async (x, auto) => {
    current = x;
    let r; try { r = await api("users/detail?telegram_id=" + x.telegram_id); } catch (e) { flash(card, e.message, "err"); return; }
    const pr = r.profile;
    const photo = r.has_photo ? h("img", {class: "avatar", alt: t("users.avatar_alt"), src: "/api/users/photo?telegram_id=" + x.telegram_id + "&t=" + Date.now()})
                              : h("div", {class: "avatar none"}, (label(x)[0] || "?").toUpperCase());
    const username = pr ? [pr.username, ...(pr.usernames || [])].filter((v, i, a) => v && a.indexOf(v) === i).map(v => "@" + v).join(", ") : (x.username ? "@" + x.username : "");
    card.replaceChildren(
      h("div", {class: "profile-head"}, photo, h("div", {class: "profile-title"}, h("h2", {}, pr && pr.name ? pr.name : label(x)),
        h("div", {class: "muted"}, [username, t("common.id", {id: x.telegram_id})].filter(Boolean).join(" · ")),
        h("div", {class: "row"}, h("button", {class: "b primary", onclick: () => fetchProfile(x)}, pr ? t("users.refresh") : t("users.fetch")),
          pr ? h("button", {class: "b", onclick: e => downloadProfile(x.telegram_id, null, e.target)}, t("pf.download")) : null,
          pr ? h("span", {class: "muted"}, t("users.fetched_at", {date: pr.fetched_at})) : null))),
      jp, box,
      pr ? h("div", {}, h("h3", {}, t("users.tg_profile")), dl([
        [t("pf.about"), pr.about], [t("pf.phone"), pr.phone || t("pf.phone_hidden")],
        [t("pf.last_seen"), pr.status], [t("pf.birthday"), pr.birthday], [t("pf.lang"), pr.lang_code],
        [t("pf.photos"), pr.has_photo ? (pr.photos_total || 1) : t("pf.none")], [t("pf.common"), pr.common_chats],
        [t("pf.premium"), yesNo(pr.premium)], [t("pf.verified"), yesNo(pr.verified)], [t("pf.bot"), yesNo(pr.bot)], [t("pf.scam"), yesNo(pr.scam)], [t("pf.fake"), yesNo(pr.fake)],
        [t("pf.deleted"), yesNo(pr.deleted)], [t("pf.restricted"), pr.restriction || yesNo(pr.restricted)], [t("pf.blocked"), yesNo(pr.blocked)],
        [t("pf.contact"), yesNo(pr.contact)], [t("pf.mutual"), yesNo(pr.mutual_contact)], [t("pf.calls"), yesNo(pr.calls)], [t("pf.video"), yesNo(pr.video_calls)],
        [t("pf.voice"), yesNo(pr.voice_forbidden)], [t("pf.channel"), pr.personal_channel]])) : null,
      h("h3", {}, t("users.activity")),
      dl([[t("act.stored"), r.msg_total], [t("act.first"), r.msg_first], [t("act.last"), r.msg_last]]),
      h("h3", {}, t("users.groups_h", {n: r.groups.length})),
      r.groups.length ? h("div", {class: "scroll"}, h("table", {}, h("thead", {}, h("tr", {}, ["col.group", "col.member_stored", "col.messages"].map(k => h("th", {}, t(k))))),
        h("tbody", {}, r.groups.map(g => h("tr", {}, h("td", {}, g.title), h("td", {}, yesNo(g.is_member)), h("td", {}, g.messages)))))) : h("p", {class: "muted"}, t("users.no_groups")),
      r.recent.length ? h("div", {}, h("h3", {}, t("users.recent_h", {n: r.recent.length})), h("div", {class: "scroll"}, h("table", {}, h("thead", {}, h("tr", {}, ["col.date", "col.group", "col.message"].map(k => h("th", {}, t(k))))),
        h("tbody", {}, r.recent.map(m => h("tr", {}, h("td", {class: "nowrap"}, m[0]), h("td", {}, m[1]), h("td", {class: "msgtext"}, m[2] || t("msg.media")))))))) : null);
    card.scrollIntoView({behavior: "smooth", block: "nearest"});
    if (auto && !pr) fetchProfile(x);
  };
  const reload = async (enter) => {
    const r = await api("users?q=" + encodeURIComponent(find.value));
    list.replaceChildren(r.rows.length ? h("div", {}, h("p", {class: "muted"}, t("users.count", {n: r.total}) + (r.total > 200 ? " " + t("users.refine") : "")),
      h("div", {class: "scroll"}, h("table", {}, h("thead", {}, h("tr", {}, ["col.person", "col.username", "col.groups", "col.messages", "col.profile", ""].map(k => h("th", {}, k ? t(k) : k)))),
        h("tbody", {}, r.rows.map(x => h("tr", {}, h("td", {}, label(x)), h("td", {}, x.username ? "@" + x.username : ""), h("td", {}, x.groups), h("td", {}, x.messages),
          h("td", {}, x.has_profile ? "✓" : ""), h("td", {}, h("button", {class: "b", onclick: () => open(x, true)}, t("users.view"))))))))) : h("p", {class: "muted"}, t("users.none")));
    if (find.value.trim() && r.rows.length && (r.rows.length === 1 || enter) && (!current || current.telegram_id !== r.rows[0].telegram_id)) open(r.rows[0], !!enter || r.rows.length === 1);
  };
  const jp = jobPanel(() => { if (current) open(current, false); reload(); }, "profile");
  let timer; find.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(() => reload(false), 250); });
  find.addEventListener("keydown", e => e.key === "Enter" && reload(true));
  p.append(backButton(), h("h2", {}, t("users.title")),
    h("p", {class: "muted"}, t("users.intro")),
    field(t("users.find_label"), find), card, h("h3", {}, t("users.results")), list);
  if (presetUser != null) { find.value = String(presetUser); presetUser = null; }
  reload(false);
}

async function phonesTab(p) {
  const box = h("div"), list = h("div");
  const area = h("textarea", {placeholder: "+31612345678\n+447700900123\n0032470123456"});
  const reload = async () => {
    let r; try { r = await api("phones"); } catch (e) { flash(list, e.message, "err"); return; }
    if (!r.rows.length) { list.replaceChildren(h("p", {class: "muted"}, t("ph.none"))); return; }
    const found = r.rows.filter(x => x.found).length;
    list.replaceChildren(
      h("div", {class: "row"}, h("span", {class: "muted"}, t("ph.count", {n: r.rows.length, f: found})),
        h("a", {class: "b small", href: "/api/phones/export.csv"}, t("ph.csv")),
        h("button", {class: "b small danger", onclick: async () => { if (confirm(t("ph.clear_confirm"))) { await api("phones/delete", {}); reload(); } }}, t("ph.clear"))),
      h("div", {class: "scroll"}, h("table", {}, h("thead", {}, h("tr", {}, ["", "ph.c_phone", "ph.c_on", "col.person", "col.username", "pf.last_seen", "pf.about", ""].map(k => h("th", {}, k ? t(k) : "")))),
        h("tbody", {}, r.rows.map(x => h("tr", {},
          h("td", {}, x.found && x.has_photo ? h("img", {class: "avatar mini", alt: "", src: "/api/users/photo?telegram_id=" + x.telegram_id})
                                             : h("div", {class: "avatar none mini"}, x.found ? ((x.name || x.username || "?")[0] || "?").toUpperCase() : "?")),
          h("td", {class: "nowrap"}, x.phone, h("div", {class: "muted small"}, x.checked_at)),
          h("td", {}, x.found ? h("strong", {class: "okc"}, t("common.yes")) : h("span", {class: "muted"}, t("ph.not_found"))),
          h("td", {}, x.name || "", x.birthday ? h("div", {class: "muted small"}, t("pf.birthday") + ": " + x.birthday) : null,
            x.common_chats ? h("div", {class: "muted small"}, t("pf.common") + ": " + x.common_chats) : null,
            (x.flags || []).length ? h("div", {}, x.flags.map(f => badge(f))) : null),
          h("td", {}, x.username ? extLink("https://t.me/" + x.username, "@" + x.username) : ""),
          h("td", {}, x.status || ""),
          h("td", {class: "msgtext"}, x.about || ""),
          h("td", {class: "nowrap"},
            x.found ? h("button", {class: "b small", onclick: () => showProfile(x)}, t("ph.profile")) : null, " ",
            x.found ? h("button", {class: "b small", onclick: e => downloadProfile(x.telegram_id, x, e.target)}, t("pf.download")) : null, " ",
            h("button", {class: "b small", title: t("ph.remove"), "aria-label": t("ph.remove"), onclick: async () => { await api("phones/delete", {phone: x.phone}); reload(); }}, "×"))))))));
  };
  const card = h("div");
  const showProfile = async x => {
    let r; try { r = await api("users/detail?telegram_id=" + x.telegram_id); } catch (e) { flash(card, e.message, "err"); return; }
    const pr = r.profile || {};
    const dl = rows => h("table", {class: "kv"}, h("tbody", {}, rows.filter(v => v[1] !== null && v[1] !== undefined && v[1] !== "").map(v => h("tr", {}, h("th", {}, v[0]), h("td", {class: "msgtext"}, String(v[1]))))));
    const names = [pr.username, ...(pr.usernames || [])].filter((v, i, a) => v && a.indexOf(v) === i).map(v => "@" + v).join(", ");
    card.replaceChildren(h("div", {class: "addsec"},
      h("div", {class: "profile-head"},
        r.has_photo ? h("img", {class: "avatar", alt: "", src: "/api/users/photo?telegram_id=" + x.telegram_id + "&t=" + Date.now()}) : h("div", {class: "avatar none"}, ((pr.name || "?")[0] || "?").toUpperCase()),
        h("div", {class: "profile-title"}, h("h2", {}, pr.name || x.phone),
          h("div", {class: "muted"}, [names, x.phone, t("common.id", {id: x.telegram_id})].filter(Boolean).join(" · ")),
          h("div", {class: "row"}, h("button", {class: "b", onclick: e => downloadProfile(x.telegram_id, x, e.target)}, t("pf.download")),
            h("button", {class: "b", onclick: () => card.replaceChildren()}, t("common.close"))))),
      dl([[t("pf.about"), pr.about], [t("pf.phone"), pr.phone ? "+" + String(pr.phone).replace(/^\+/, "") : x.phone],
        [t("pf.last_seen"), pr.status], [t("pf.birthday"), pr.birthday], [t("pf.lang"), pr.lang_code],
        [t("pf.photos"), pr.has_photo ? (pr.photos_total || 1) : t("pf.none")], [t("pf.common"), pr.common_chats],
        [t("pf.premium"), yesNo(pr.premium)], [t("pf.verified"), yesNo(pr.verified)], [t("pf.bot"), yesNo(pr.bot)], [t("pf.scam"), yesNo(pr.scam)], [t("pf.fake"), yesNo(pr.fake)],
        [t("pf.deleted"), yesNo(pr.deleted)], [t("pf.restricted"), pr.restriction || yesNo(pr.restricted)],
        [t("pf.calls"), yesNo(pr.calls)], [t("pf.video"), yesNo(pr.video_calls)], [t("pf.channel"), pr.personal_channel],
        [t("users.fetched_at", {date: ""}).replace(/[:\s]+$/, ""), pr.fetched_at]])));
    card.scrollIntoView({behavior: "smooth", block: "nearest"});
  };
  const jp = jobPanel(reload, "phones");
  const start = () => {
    box.replaceChildren();
    const bad = area.value.split(/[,;\n\r\t]+/).map(v => v.trim()).filter(v => v && !/^(\+|00)\d{6,16}$/.test(v.replace(/[\s\-().]/g, "")));
    if (bad.length) flash(box, t("ph.invalid", {list: bad.slice(0, 10).join(", ")}), "err");
    jp.start("jobs/phones", {phones: area.value}, box);
  };
  const st = await api("telegram/status").catch(() => ({}));
  if (!st.logged_in) p.append(h("div", {class: "msg err"}, t("ph.login_first"), " ",
    h("button", {class: "b small", onclick: () => showTab("telegram")}, t("tab.telegram"))));
  p.append(h("h2", {}, t("ph.title")),
    h("p", {class: "muted"}, t("ph.intro")),
    h("p", {class: "muted small"}, t("ph.warn")),
    field(t("ph.label"), area),
    h("div", {class: "row"}, h("button", {class: "b primary", onclick: start}, t("ph.start"))),
    box, jp, card, h("h3", {}, t("ph.results")), list);
  reload();
}

async function discoverTab(p) {
  const box = h("div"), shared = h("div", {class: "shared"});
  const {groups} = await api("groups");
  const inGroup = h("select", {onchange: () => reload()}, h("option", {value: ""}, t("disc.all_groups")),
    groups.map(g => h("option", {value: g.id}, g.title || g.telegram_link)));
  // New groups whose link was shared in the messages of your own groups
  const reload = async () => {
    const sh = (await api("discover/shared?keywords=&group=" + inGroup.value)).rows;
    shared.replaceChildren(h("h3", {}, t("disc.shared_title")), h("p", {class: "muted"}, t("disc.shared_intro")),
      sh.length ? h("div", {class: "scroll"}, h("table", {}, h("thead", {}, h("tr", {}, ["col.group", "disc.c_kind", "col.link", "disc.c_first", "disc.c_last", "disc.c_where", ""].map(k => h("th", {}, k ? t(k) : "")))),
        h("tbody", {}, sh.map(r => h("tr", {},
          h("td", {}, r.title || h("span", {class: "muted"}, t("disc.name_unknown")), r.members ? h("div", {class: "muted"}, t("disc.members", {n: r.members})) : null),
          h("td", {}, badge(t(r.invite ? "disc.kind_private" : "disc.kind_public"))),
          h("td", {}, extLink(r.link)),
          h("td", {class: "nowrap"}, r.first), h("td", {class: "nowrap"}, r.last),
          h("td", {}, r.example.group, h("div", {class: "muted"}, t("disc.by", {who: r.example.sender, n: r.count}))),
          h("td", {class: "nowrap"},
            r.invite ? h("button", {class: "b", onclick: () => { presetPrivateLink = r.link; backTab = "discover"; showTab("private"); }}, t("disc.to_private")) : h("button", {class: "b", onclick: async () => {
              try { const a = await api("discover/add_link", {link: r.link}); if (a.group_id) { presetGroup = a.group_id; backTab = "discover"; showTab("messages"); } }
              catch (e) { flash(box, e.message, "err"); } }}, t("disc.view_msgs")), " ",
            (safeHref(r.link) ? h("a", {class: "b", href: safeHref(r.link), target: "_blank", rel: "noopener noreferrer"}, t("disc.to_group")) : null), " ",
            h("button", {class: "b", onclick: () => evidenceDialog(r.example.group_id, r.example.msg_id)}, t("ev.btn"))))))))
      : h("p", {class: "muted"}, t("disc.shared_none")));
  };
  const jp = jobPanel(reload, "discover");
  p.append(h("h2", {}, t("disc.title")), h("p", {class: "muted"}, t("disc.intro2")), field(t("disc.in_group"), inGroup),
    h("div", {class: "row"}, h("button", {class: "b primary", onclick: () => jp.start("jobs/discover", {keywords: ""}, box)}, t("disc.lookup")),
      h("button", {class: "b", onclick: () => { backTab = "discover"; showTab("mail"); }}, t("disc.to_mail"))), box, jp, shared);
  reload();
}

async function mailTab(p) {
  const box = h("div"), r = await api("mail/config"), c = r.config || {}, F = {}, W = {};
  const mk = (k, label, type, def) => { F[k] = h("input", {type: type || "text", value: c[k] ?? def ?? "", autocomplete: "off"}); W[k] = field(label, F[k]); return W[k]; };
  const method = h("select", {onchange: sync}, r.outlook_possible ? h("option", {value: "outlook"}, t("mail.outlook_opt")) : null, h("option", {value: "smtp"}, t("mail.smtp_opt")));
  method.value = c.method || (r.outlook_possible ? "outlook" : "smtp");
  function sync() { ["smtp_host", "smtp_port", "smtp_user", "smtp_password", "smtp_from"].forEach(k => { W[k].hidden = method.value !== "smtp"; }); }
  const mailGroup = h("select", {}, h("option", {value: ""}, t("disc.all_groups")), (r.groups || []).map(g => h("option", {value: g.id}, g.title || g.telegram_link)));
  mailGroup.value = c.mail_group != null ? String(c.mail_group) : "";
  const sendChanges = checkbox(t("mail.f.send_changes"), c.send_changes !== false), sendShared = checkbox(t("mail.f.send_shared"), c.send_shared !== false);
  const vals = () => Object.assign(Object.fromEntries(Object.entries(F).map(([k, i]) => [k, i.value])), {method: method.value, send_changes: sendChanges.input.checked, send_shared: sendShared.input.checked, mail_group: mailGroup.value});
  const act = (path, okKey) => async () => { try { await api(path, path === "mail/config" ? vals() : {}); flash(box, t(okKey), "ok"); setTimeout(() => showTab("mail"), 800); } catch (e) { flash(box, e.message, "err"); } };
  const s = r.status;
  let note = null;
  presetKeywords = null;
  p.append(backButton(), h("h2", {}, t("mail.title")), note,
    h("p", {class: "muted"}, t("mail.intro")), h("p", {}, t("mail.what")),
    h("div", {class: "mailwhat"}, sendChanges, sendShared, field(t("mail.f.group"), mailGroup)),
    h("div", {class: "grid"}, field(t("mail.method"), method), mk("receiver_email", t("mail.f.receiver")),
      mk("interval_minutes", t("mail.f.interval"), "number", 1440),
      mk("smtp_host", t("mail.f.host")), mk("smtp_port", t("mail.f.port"), "number", 587), mk("smtp_user", t("mail.f.user")),
      mk("smtp_password", r.has_password ? t("mail.f.password_keep") : t("mail.f.password"), "password"), mk("smtp_from", t("mail.f.from"))),
    h("div", {class: "row"}, h("button", {class: "b primary", onclick: act("mail/config", "mail.saved")}, t("mail.save")), h("button", {class: "b", onclick: act("mail/test", "mail.test_sent")}, t("mail.test")),
      s.active ? h("button", {class: "b danger", onclick: act("mail/stop", "mail.stopped")}, t("mail.stop")) : h("button", {class: "b", onclick: act("mail/start", "mail.started")}, t("mail.start"))),
    h("p", {}, t("mail.scheduler") + " ", h("span", {class: "pill"}, s.active ? t("mail.active", {result: s.result || ""}) : t("mail.off"))), box);
  sync();
}

function settingsTab(p) {
  const local = state.mode === "local", box = h("div"), cur = h("input", {type: "password", autocomplete: "current-password"}), nw = h("input", {type: "password", autocomplete: "new-password"});
  const rp = h("input", {type: "password", autocomplete: "current-password"}), rc = h("input", {placeholder: t("set.reset_ph")}), rbox = h("div");
  if (!local) p.append(h("h2", {}, t("set.pw_title")), h("div", {class: "grid"}, field(t("set.cur"), cur), field(t("set.new"), nw)),
    h("div", {class: "row"}, h("button", {class: "b", onclick: async () => { try { const r = await api("change-password", {current: cur.value, new: nw.value}); cur.value = nw.value = ""; flash(box, r.note, "ok"); } catch (e) { flash(box, e.message, "err"); } }}, t("set.change"))), box);
  p.append(h("div", {class: "danger-zone"}, h("h2", {}, t("set.reset_title")),
      h("p", {}, local ? t("set.reset_desc_local") : t("set.reset_desc_accounts")),
      h("div", {class: "grid"}, local ? null : field(t("set.your_pw"), rp), field(t("set.type_reset"), rc)),
      h("div", {class: "row"}, h("button", {class: "b danger", onclick: async () => {
        if (!confirm(t("set.confirm_all"))) return;
        try {
          const r = await api("factory-reset", local ? {confirm: rc.value} : {password: rp.value, confirm: rc.value});
          $app.replaceChildren(h("div", {}, langBar(), h("div", {class: "card auth"}, h("h2", {}, r.verified ? t("set.done_ok") : t("set.done_warn")),
            h("ul", {}, r.steps.map(s => h("li", {}, s))),
            h("p", {}, h("b", {}, t("set.todo"))),
            h("ul", {class: "muted"}, h("li", {}, t("set.todo1")), h("li", {}, t("set.todo2")), h("li", {}, t("set.todo3"))),
            r.restart ? h("p", {class: "msg ok"}, t("set.restarting"))
                      : h("button", {class: "b primary", onclick: () => location.assign(r.next || "/")}, t("set.to_start")))));
        } catch (e) { flash(rbox, e.message + (e.data && e.data.steps ? " " + e.data.steps.join("; ") : ""), "err"); }
      }}, t("set.reset_btn"))), rbox));
}

// ===================== Additions (evidence links, activity, network, media) =====================
// append/replaceChildren skip null and false and flatten arrays, like h() does.
for (const name of ["append", "replaceChildren"]) {
  const orig = Element.prototype[name];
  Element.prototype[name] = function (...kids) { return orig.apply(this, kids.flat(Infinity).filter(k => k != null && k !== false)); };
}
const SVGNS = "http://www.w3.org/2000/svg";
function svg(tag, attrs, ...kids) {
  const e = document.createElementNS(SVGNS, tag);
  for (const [k, v] of Object.entries(attrs || {})) if (v != null) e.setAttribute(k, v);
  for (const c of kids.flat()) if (c != null) e.append(c.nodeType ? c : document.createTextNode(String(c)));
  return e;
}
const num = v => (v == null ? "" : Number(v).toLocaleString(LANG));
// Only real web or Telegram links become clickable; anything else (javascript:, data:, ...) is shown as plain text.
const safeHref = u => /^(https?:\/\/|tg:\/\/)/i.test(String(u || "")) ? String(u) : null;
const extLink = (href, label) => safeHref(href) ? h("a", {href: safeHref(href), target: "_blank", rel: "noopener noreferrer", class: "ext"}, label || href) : h("span", {}, label || String(href || ""));
const badge = (text, kind) => h("span", {class: "badge " + (kind || "")}, text);
const download = href => h("a", {href, download: ""}).click();
const section = (title, ...kids) => h("div", {class: "addsec"}, title ? h("h3", {}, title) : null, ...kids);
function select(options, value) {
  const s = h("select", {}, options.map(([v, label]) => h("option", {value: v}, label)));
  if (value != null) s.value = String(value);
  return s;
}
function checkbox(label, checked) {
  const i = h("input", {type: "checkbox", checked: !!checked});
  const l = h("label", {class: "check"}, i, h("span", {}, label));
  l.input = i; return l;
}
// Optional extras when fetching messages: media download and who reacted.
function mediaOptions() {
  const kinds = {photo: checkbox(t("opt.photo")), video: checkbox(t("opt.video")), voice: checkbox(t("opt.voice")), document: checkbox(t("opt.document"))};
  const maxmb = select([["5", "5 MB"], ["20", "20 MB"], ["100", "100 MB"], ["500", "500 MB"]], "20");
  const small = checkbox(t("opt.small_photos"), true), thumbs = checkbox(t("opt.video_thumbs"), true), reacts = checkbox(t("opt.reactions"));
  const el = h("details", {class: "more"}, h("summary", {}, t("opt.more")),
    h("div", {class: "optgrid"},
      h("div", {}, h("div", {class: "olabel"}, t("opt.media_label")), Object.values(kinds)),
      h("div", {}, field(t("opt.maxmb"), maxmb), small, thumbs),
      h("div", {}, h("div", {class: "olabel"}, t("opt.react_label")), reacts, h("div", {class: "muted"}, t("opt.react_hint")))));
  el.values = () => ({reactions: reacts.input.checked,
    media: {kinds: Object.entries(kinds).filter(([, c]) => c.input.checked).map(([k]) => k), max_mb: Number(maxmb.value), small_photos: small.input.checked, video_thumbs: thumbs.input.checked}});
  return el;
}
const MEDIA_ICON = {photo: "opt.photo1", video: "opt.video1", videonote: "opt.video1", gif: "opt.gif1", voice: "opt.voice1", audio: "opt.audio1",
  document: "opt.document1", sticker: "opt.sticker1", poll: "opt.poll1", location: "opt.location1", contact: "opt.contact1"};
const personLabel = x => x.name || (x.username ? "@" + x.username : "") || (x.sender_id == null && x.telegram_id == null ? t("msg.unknown") : t("common.id", {id: x.sender_id ?? x.telegram_id ?? x.id}));

function mediaView(m, gid) {
  if (!m.media) return null;
  const label = t(MEDIA_ICON[m.media] || "opt.document1");
  if (!m.has_file) return h("div", {class: "media none"}, badge(label), " ", h("span", {class: "muted"}, t("msg.media_not_saved")));
  const src = `/api/media?group_id=${m.group_id || gid}&msg_id=${m.id}`;
  let el;
  if (m.media === "photo" || m.file_type === "image") el = h("a", {href: src, target: "_blank", rel: "noopener"}, h("img", {src, loading: "lazy", alt: label}));
  else if (["video", "videonote", "gif"].includes(m.media)) el = h("video", {src, controls: true, preload: "metadata"});
  else if (["voice", "audio"].includes(m.media)) el = h("audio", {src, controls: true, preload: "none"});
  return h("div", {class: "media"}, el, h("div", {}, badge(label), m.media !== "photo" && m.file_type === "image" ? [" ", h("span", {class: "muted small"}, t("media.preview_only"))] : null,
    " ", h("a", {href: src + "&download=1"}, t("msg.download_file"))));
}

function msgCard(m, gid, onPerson, opts) {
  const g = m.group_id || gid, o = opts || {};
  return h("article", {class: "mcard"},
    h("div", {class: "mhead"},
      h("button", {class: "linklike strong", onclick: () => onPerson && onPerson(m.sender_id == null ? "none" : m.sender_id)}, personLabel(m)),
      m.username ? h("span", {class: "muted"}, "@" + m.username) : null,
      h("span", {class: "muted"}, m.date),
      o.showGroup && m.group ? h("span", {class: "muted small"}, "· " + m.group) : null,
      h("span", {class: "spacer"}),
      m.link ? extLink(m.link, t("msg.open_tg")) : h("span", {class: "muted small", title: t("msg.no_link_hint")}, t("msg.no_link")),
      h("button", {class: "b small", onclick: () => evidenceDialog(g, m.id, o.reactor)}, t("ev.btn"))),
    m.emoji ? h("div", {class: "mctx react"}, t("ia.reacted_with", {emoji: m.emoji})) : null,
    m.reply_to ? h("div", {class: "mctx"}, t("msg.reply_to", {name: m.reply_name || t("msg.earlier_msg")}), " ", m.reply_link ? extLink(m.reply_link, t("msg.original")) : null) : null,
    m.fwd_name ? h("div", {class: "mctx"}, t("msg.forwarded", {name: m.fwd_name}), " ", m.fwd_link ? extLink(m.fwd_link, t("msg.original")) : null) : null,
    m.text ? h("div", {class: "msgtext"}, m.text) : (m.media ? null : h("div", {class: "muted"}, t("msg.media"))),
    mediaView(m, g),
    m.reacts ? h("div", {class: "mfoot muted"}, t("msg.reactions", {n: m.reacts})) : null);
}

// The messages behind an interaction, as evidence: what A reacted to, replied to or forwarded (optionally from B).
async function interactionList(el, q, title) {
  el.replaceChildren(h("p", {class: "muted"}, t("pat.searching")));
  const params = {type: q.type, source: q.source};
  if (q.target != null) params.target = q.target;
  if (q.gid) params.group_id = q.gid;
  let r; try { r = await api("interactions?" + new URLSearchParams(params)); } catch (e) { flash(el, e.message, "err"); return; }
  el.replaceChildren(section(title,
    h("p", {class: "muted"}, r.total > r.rows.length ? t("ia.count_more", {n: num(r.total), shown: num(r.rows.length)}) : t("ia.count", {n: num(r.total)})),
    r.rows.length ? h("div", {class: "mlist"}, r.rows.map(m => msgCard(m, q.gid, null, {showGroup: !q.gid, reactor: q.type === "reaction" ? q.source : null})))
      : h("p", {class: "muted"}, t(q.type === "reaction" ? "ia.none_react" : "ia.none"))));
  el.scrollIntoView({behavior: "smooth", block: "start"});
}

// Search in message texts of one group (optionally one person).
async function textSearch(el, gid, nav, opts) {
  const q = h("input", {type: "search", placeholder: t("msg.search_ph"), value: (opts && opts.q) || ""});
  const kind = select([["", t("msg.k_all")], ["media", t("msg.k_media")], ["forward", t("msg.k_forward")], ["reply", t("msg.k_reply")]]);
  const order = select([["", t("msg.o_newest")], ["oldest", t("msg.o_oldest")], ["reacts", t("msg.o_reacts")]]);
  const list = h("div", {class: "mlist"}), info = h("div", {class: "muted"}), more = h("div");
  let offset = 0;
  const qs = extra => new URLSearchParams(Object.assign({group_id: gid, q: q.value, kind: kind.value, order: order.value}, extra || {}));
  const load = async append => {
    if (!append) offset = 0;
    let r; try { r = await api("messages/list?" + qs({offset})); } catch (e) { flash(list, e.message, "err"); return; }
    if (!append) list.replaceChildren();
    if (!r.total) { list.append(h("p", {class: "muted"}, t("msg.none_found"))); info.textContent = ""; more.replaceChildren(); return; }
    r.rows.forEach(m => list.append(msgCard(m, gid, x => nav.showPerson(x))));
    offset += r.rows.length;
    info.textContent = t("msg.count", {shown: num(offset), total: num(r.total)}) + (r.has_links ? "" : " " + t("msg.no_links_group"));
    more.replaceChildren(offset < r.total ? h("button", {class: "b", onclick: () => load(true)}, t("msg.load_more")) : null);
  };
  let timer;
  q.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(() => load(false), 300); });
  kind.addEventListener("change", () => load(false)); order.addEventListener("change", () => load(false));
  el.append(h("div", {class: "toolbar"}, h("div", {class: "grow"}, q), kind, order,
    h("button", {class: "b", onclick: () => download("/api/messages/export.csv?" + new URLSearchParams({group_id: gid, all: "1", text: q.value, kind: kind.value}))}, t("common.export_csv"))),
    info, list, more);
  load(false);
}
async function mediaGallery(el, gid, nav) {
  const sum = await api("media/summary?group_id=" + gid);
  const grid = h("div", {class: "gallery"}), more = h("div"), info = h("div", {class: "muted"});
  let filter = "saved", offset = 0;
  const chips = h("div", {class: "chips"});
  const drawChips = () => chips.replaceChildren(
    h("button", {class: "chip" + (filter === "saved" ? " on" : ""), onclick: () => { filter = "saved"; drawChips(); load(false); }}, t("media.saved_all")),
    sum.kinds.map(k => h("button", {class: "chip" + (filter === "media:" + k.kind ? " on" : ""), onclick: () => { filter = "media:" + k.kind; drawChips(); load(false); }},
      t(MEDIA_ICON[k.kind] || "opt.document1"), " ", h("b", {}, num(k.count)), k.saved ? h("span", {class: "muted"}, " · " + t("media.n_saved", {n: num(k.saved)})) : null)));
  const tile = m => {
    const src = `/api/media?group_id=${gid}&msg_id=${m.id}`, label = t(MEDIA_ICON[m.media] || "opt.document1");
    let preview;
    if (m.has_file && (m.media === "photo" || m.file_type === "image")) preview = h("a", {href: src, target: "_blank", rel: "noopener"}, h("img", {src, loading: "lazy", alt: label}));
    else if (m.has_file && ["video", "videonote", "gif"].includes(m.media)) preview = h("video", {src, controls: true, preload: "metadata"});
    else if (m.has_file && ["voice", "audio"].includes(m.media)) preview = h("div", {class: "audiotile"}, badge(label), h("audio", {src, controls: true, preload: "none"}));
    else preview = h("div", {class: "placeholder"}, badge(label), h("div", {class: "muted small"}, m.has_file ? "" : t("msg.media_not_saved")));
    return h("figure", {class: "tile"}, preview, h("figcaption", {},
      h("div", {}, h("button", {class: "linklike strong", onclick: () => nav.showPerson(m.sender_id == null ? "none" : m.sender_id)}, personLabel(m)), " ", h("span", {class: "muted small"}, m.date)),
      m.text ? h("div", {class: "small clip2"}, m.text) : null,
      h("div", {class: "small"}, m.link ? extLink(m.link, t("msg.open_tg")) : null, m.has_file ? [" · ", h("a", {href: src + "&download=1"}, t("msg.download_file"))] : null)));
  };
  const load = async (append) => {
    if (!append) { offset = 0; grid.replaceChildren(); }
    const r = await api("messages/list?" + new URLSearchParams({group_id: gid, kind: filter, offset}));
    r.rows.forEach(m => grid.append(tile(m)));
    offset += r.rows.length;
    info.textContent = r.total ? t("msg.count", {shown: num(offset), total: num(r.total)}) : "";
    if (!r.total) grid.append(h("p", {class: "muted"}, filter === "saved" ? t("media.none_saved") : t("msg.none_found")));
    more.replaceChildren(offset < r.total ? h("button", {class: "b", onclick: () => load(true)}, t("msg.load_more")) : null);
  };
  const totalSaved = sum.kinds.reduce((a, k) => a + k.saved, 0), totalBytes = sum.kinds.reduce((a, k) => a + k.bytes, 0);
  el.append(section(null, h("p", {class: "muted"}, sum.kinds.length ? t("media.intro", {n: num(totalSaved), size: fmtBytes(totalBytes)}) : t("media.none")),
    chips, info, grid, more));
  drawChips(); load(false);
}

async function peopleView(el, gid, nav) {
  const q = h("input", {type: "search", placeholder: t("msg.find_ph")});
  const only = select([["", t("ppl.all")], ["both", t("src.both")], ["list", t("src.list")], ["active", t("src.active")]]);
  const out = h("div"), sum = h("div"), more = h("div");
  const srcBadge = s => badge(t("src." + s), s);
  const load = async () => {
    const r = await api("people?" + new URLSearchParams({group_id: gid, q: q.value, only: only.value}));
    sum.replaceChildren(h("div", {class: "stats small"},
      h("div", {class: "stat"}, h("div", {class: "n"}, num(r.total)), h("div", {class: "l"}, t("ppl.total"))),
      h("div", {class: "stat"}, h("div", {class: "n"}, num(r.in_list)), h("div", {class: "l"}, t("ppl.in_list"))),
      h("div", {class: "stat"}, h("div", {class: "n"}, num(r.active_only)), h("div", {class: "l"}, t("ppl.active_only")))));
    if (!r.rows.length) { out.replaceChildren(h("p", {class: "muted"}, t("ppl.none"))); return; }
    out.replaceChildren(h("div", {class: "scroll"}, h("table", {}, h("thead", {}, h("tr", {}, ["col.person", "col.source", "col.messages", "ppl.replies", "ppl.forwards", "ppl.reacts_given", "ppl.reacts_got", "col.last_msg", ""].map(k => h("th", {}, k ? t(k) : "")))),
      h("tbody", {}, r.rows.map(x => h("tr", {},
        h("td", {class: "pcell"}, h("div", {class: "strong"}, personLabel(x)), h("div", {class: "muted small"}, [x.username ? "@" + x.username : "", t("common.id", {id: x.telegram_id})].filter(Boolean).join(" · "))),
        h("td", {}, srcBadge(x.source)), h("td", {class: "numc"}, num(x.messages)), h("td", {class: "numc"}, num(x.replies)), h("td", {class: "numc"}, num(x.forwards)),
        h("td", {class: "numc"}, num(x.reactions)), h("td", {class: "numc"}, num(x.got_reactions)), h("td", {class: "nowrap"}, x.last),
        h("td", {class: "actions col"}, x.messages ? h("button", {class: "b small", onclick: () => nav.showPerson(x.telegram_id)}, t("ppl.msgs")) : null,
          x.reactions ? h("button", {class: "b small", onclick: () => interactionList(more, {gid, type: "reaction", source: x.telegram_id}, t("ia.reacted_title", {name: personLabel(x), n: num(x.reactions)}))}, t("ppl.react_btn")) : null,
          x.channel ? null : h("button", {class: "b small", onclick: () => nav.openProfile(x.telegram_id)}, t("msg.profile")))))))));
  };
  let timer; q.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(load, 250); });
  only.addEventListener("change", load);
  el.append(section(null, h("p", {class: "muted"}, t("ppl.intro")), sum,
    h("div", {class: "toolbar"}, h("div", {class: "grow"}, q), only, h("button", {class: "b", onclick: () => download("/api/people/export.csv?group_id=" + gid)}, t("common.export_csv"))),
    out), more);
  load();
}

// Simple force layout for the network picture. Deterministic start so the picture is the same each time.
function layoutGraph(nodes, links, W, H) {
  const n = nodes.length, idx = new Map(nodes.map((d, i) => [d.id, i]));
  nodes.forEach((d, i) => { const a = 2 * Math.PI * i / n, r = Math.min(W, H) * (0.18 + 0.25 * ((i * 7) % 5) / 5); d.x = W / 2 + r * Math.cos(a); d.y = H / 2 + r * Math.sin(a); });
  const L = links.map(l => [idx.get(l.source), idx.get(l.target), l.weight]).filter(l => l[0] != null && l[1] != null);
  const k = Math.sqrt(W * H / Math.max(n, 1)) * (n < 15 ? 1.1 : 0.95);
  for (let it = 0; it < 350; it++) {
    const temp = 0.12 * (1 - it / 350) * k;
    const dx = new Float64Array(n), dy = new Float64Array(n);
    for (let i = 0; i < n; i++) for (let j = i + 1; j < n; j++) {
      let x = nodes[i].x - nodes[j].x, y = nodes[i].y - nodes[j].y, d = Math.hypot(x, y) || 0.01;
      const f = k * k / d; x /= d; y /= d;
      dx[i] += x * f; dy[i] += y * f; dx[j] -= x * f; dy[j] -= y * f;
    }
    for (const [a, b, w] of L) {
      let x = nodes[a].x - nodes[b].x, y = nodes[a].y - nodes[b].y, d = Math.hypot(x, y) || 0.01;
      const f = d * d / k * Math.min(2, 0.6 + Math.log1p(w) / 3); x /= d; y /= d;
      dx[a] -= x * f; dy[a] -= y * f; dx[b] += x * f; dy[b] += y * f;
    }
    for (let i = 0; i < n; i++) {
      dx[i] += (W / 2 - nodes[i].x) * 0.02 * k / 10; dy[i] += (H / 2 - nodes[i].y) * 0.02 * k / 10;
      const d = Math.hypot(dx[i], dy[i]) || 1, s = Math.min(d, temp) / d;
      nodes[i].x = Math.max(30, Math.min(W - 30, nodes[i].x + dx[i] * s));
      nodes[i].y = Math.max(24, Math.min(H - 24, nodes[i].y + dy[i] * s));
    }
  }
}

// Who interacts with whom. To keep the picture readable it shows only the most active people and
// only connections that happened at least a few times. Click a person to see only their connections.
async function networkView(el, gid, nav) {
  const types = {reply: checkbox(t("net.k_reply"), true), forward: checkbox(t("net.k_forward"), true), reaction: checkbox(t("net.k_reaction"), true)};
  Object.entries(types).forEach(([k, c]) => c.classList.add("tchk", "t-" + k));
  const all = checkbox(t("net.all_groups"));
  const top = select([["10", "10"], ["20", "20"], ["40", "40"], ["80", "80"]], "20");
  const minw = select([["auto", t("net.min_auto")], ["1", "1×"], ["2", "2×"], ["3", "3×"], ["5", "5×"], ["10", "10×"]], "auto");
  const pic = h("div", {class: "netpic"}), detail = h("div"), table = h("div"), sum = h("p", {class: "muted"}), shown = h("p", {class: "netinfo"}), proof = h("div");
  const qs = extra => new URLSearchParams(Object.assign({kinds: Object.entries(types).filter(([, c]) => c.input.checked).map(([k]) => k).join(",")}, all.input.checked ? {} : {group_id: gid}, extra || {}));
  const label = n => n.name || (n.username ? "@" + n.username : (typeof n.id === "string" ? n.id.replace(/^name:/, "") : t("common.id", {id: n.id})));
  let byId = new Map(), focus = null, draw = () => {};
  const showProof = (e, a, b) => interactionList(proof, {gid: all.input.checked ? null : gid, type: e.type, source: e.source, target: e.target},
    t("ia.edge_title", {a: label(a), what: t("net." + e.type), b: label(b), n: num(e.weight)}));
  const edgeTable = edges => h("div", {class: "scroll"}, h("table", {}, h("thead", {}, h("tr", {}, ["net.from", "net.type", "net.to", "net.count", ""].map(k => h("th", {}, k ? t(k) : "")))),
    h("tbody", {}, edges.map(e => { const a = byId.get(e.source) || {id: e.source}, b = byId.get(e.target) || {id: e.target};
      return h("tr", {}, h("td", {}, label(a)), h("td", {}, h("i", {class: "lg e-" + e.type}), " ", t("net." + e.type)),
        h("td", {}, label(b)), h("td", {class: "numc"}, num(e.weight)),
        h("td", {}, h("button", {class: "b small", onclick: () => showProof(e, a, b)}, t("net.show_msgs"))));
    }))));
  const load = async () => {
    const r = await api("network?" + qs());
    sum.textContent = t("net.summary", {nodes: num(r.total_nodes), edges: num(r.total_edges), reply: num(r.counts.reply), forward: num(r.counts.forward), reaction: num(r.counts.reaction)});
    detail.replaceChildren(); proof.replaceChildren(); focus = null;
    if (!r.edges.length) { pic.replaceChildren(h("p", {class: "muted"}, t("net.none"))); table.replaceChildren(); shown.textContent = ""; return; }
    byId = new Map(r.nodes.map(n => [n.id, n]));
    // 1. the most active people; 2. connections between them; 3. drop rare connections until the picture is readable
    const keep = new Set(r.nodes.slice(0, Number(top.value)).map(n => n.id));
    const inPic = r.edges.filter(e => keep.has(e.source) && keep.has(e.target));
    let m = Number(minw.value);
    if (minw.value === "auto") { m = 1; for (const c of [1, 2, 3, 5, 10, 20, 50]) { m = c; if (inPic.filter(e => e.weight >= c).length <= 30) break; } }
    const links = inPic.filter(e => e.weight >= m).map(e => Object.assign({}, e));
    const used = new Set(links.flatMap(l => [l.source, l.target]));
    const N = r.nodes.filter(n => used.has(n.id)).map(n => Object.assign({}, n));
    shown.textContent = t("net.shown", {edges: num(links.length), people: num(N.length), min: m, top: top.value});
    if (!links.length) { pic.replaceChildren(h("p", {class: "muted"}, t("net.none_min"))); }
    else {
      const W = 900, H = Math.max(420, Math.min(640, 160 + N.length * 14));
      layoutGraph(N, links, W, H);
      const pos = new Map(N.map(n => [n.id, n]));
      const maxW = Math.max(...N.map(n => n.weight), 1), maxE = Math.max(...links.map(l => l.weight), 1);
      const rad = n => 6 + 10 * Math.sqrt(n.weight / maxW);
      const edgeEls = links.map(l => {
        const a = pos.get(l.source), b = pos.get(l.target), rb = rad(b) + 2;
        const d = Math.hypot(b.x - a.x, b.y - a.y) || 1, nx = -(b.y - a.y) / d, ny = (b.x - a.x) / d, bend = Math.min(30, d * 0.12);
        const cx = (a.x + b.x) / 2 + nx * bend, cy = (a.y + b.y) / 2 + ny * bend;
        const dc = Math.hypot(b.x - cx, b.y - cy) || 1, ex = b.x - (b.x - cx) * rb / dc, ey = b.y - (b.y - cy) * rb / dc;
        const p_ = svg("path", {d: `M${a.x},${a.y} Q${cx},${cy} ${ex},${ey}`, fill: "none", class: "e e-" + l.type, "stroke-width": 1 + 4 * l.weight / maxE, "marker-end": `url(#ar-${l.type})`},
          svg("title", {}, `${label(a)} ${t("net." + l.type)} ${label(b)}: ${l.weight}×`));
        p_.addEventListener("click", ev => { ev.stopPropagation(); showProof(l, a, b); });
        p_.dataset.s = String(l.source); p_.dataset.t = String(l.target);
        return p_;
      });
      const nodeEls = N.map(n => svg("g", {class: "node n-" + n.kind, tabindex: 0, transform: `translate(${n.x},${n.y})`, "data-id": String(n.id)},
        svg("circle", {r: rad(n)}), svg("title", {}, `${label(n)} (${n.weight})`),
        svg("text", {x: rad(n) + 4, y: 4}, label(n).slice(0, 22))));
      const g = svg("svg", {viewBox: `0 0 ${W} ${H}`, class: "net", role: "img", "aria-label": t("net.pic_label")},
        svg("defs", {}, ["reply", "forward", "reaction"].map(k => svg("marker", {id: "ar-" + k, viewBox: "0 0 10 10", refX: 9, refY: 5, markerWidth: 7, markerHeight: 7, markerUnits: "userSpaceOnUse", orient: "auto"}, svg("path", {d: "M0,0 L10,5 L0,10 z", class: "e-" + k})))),
        svg("rect", {x: 0, y: 0, width: W, height: H, fill: "transparent", class: "bg"}), edgeEls, nodeEls);
      draw = () => {
        g.classList.toggle("focus", focus != null);
        const near = new Set(focus == null ? [] : [String(focus)]);
        edgeEls.forEach(e => { const on = focus != null && (e.dataset.s === String(focus) || e.dataset.t === String(focus)); e.classList.toggle("hl", on); if (on) { near.add(e.dataset.s); near.add(e.dataset.t); } });
        nodeEls.forEach(n => { n.classList.toggle("hl", near.has(n.dataset.id)); n.classList.toggle("sel", n.dataset.id === String(focus)); });
      };
      g.addEventListener("click", ev => { const gEl = ev.target.closest("g.node"); if (gEl) showNode(gEl.dataset.id); else { focus = null; draw(); detail.replaceChildren(); } });
      g.addEventListener("keydown", ev => { const gEl = ev.target.closest("g.node"); if (gEl && ev.key === "Enter") showNode(gEl.dataset.id); });
      pic.replaceChildren(g, h("div", {class: "legend"},
        h("span", {}, h("i", {class: "lg e-reply"}), t("net.k_reply")), h("span", {}, h("i", {class: "lg e-forward"}), t("net.k_forward")),
        h("span", {}, h("i", {class: "lg e-reaction"}), t("net.k_reaction")), h("span", {}, h("i", {class: "dot n-person"}), t("net.person")),
        h("span", {}, h("i", {class: "dot n-channel"}), t("net.channel"))),
        h("p", {class: "muted small"}, t("net.click_hint2")));
    }
    const showNode = rawId => {
      const id = /^-?\d+$/.test(rawId) ? Number(rawId) : rawId, n = byId.get(id); if (!n) return;
      focus = focus === id ? null : id; draw();
      if (focus == null) { detail.replaceChildren(); return; }
      const out = r.edges.filter(e => e.source === id), inn = r.edges.filter(e => e.target === id);
      detail.replaceChildren(section(label(n),
        h("p", {class: "muted"}, [n.username ? "@" + n.username : "", typeof n.id === "number" ? t("common.id", {id: n.id}) : "", t("net.msgs_n", {n: n.messages})].filter(Boolean).join(" · ")),
        h("div", {class: "row"}, n.kind === "person" ? h("button", {class: "b small", onclick: () => nav.openProfile(n.id)}, t("msg.profile")) : null,
          n.messages && !all.input.checked ? h("button", {class: "b small", onclick: () => nav.showPerson(n.id)}, t("ppl.msgs")) : null,
          h("button", {class: "b small", onclick: () => { focus = null; draw(); detail.replaceChildren(); }}, t("net.show_all"))),
        out.length ? [h("h4", {}, t("net.from_person", {name: label(n)})), edgeTable(out.slice(0, 40))] : null,
        inn.length ? [h("h4", {}, t("net.to_person", {name: label(n)})), edgeTable(inn.slice(0, 40))] : null));
    };
    table.replaceChildren(h("h3", {}, t("net.top_h")), h("p", {class: "muted small"}, t("net.table_hint")), edgeTable(r.edges.slice(0, 50)));
  };
  Object.values(types).forEach(c => c.input.addEventListener("change", load));
  [all.input, top, minw].forEach(x => x.addEventListener("change", load));
  const exp = fmt => download("/api/network/export?" + qs({format: fmt}));
  el.append(section(null, h("p", {class: "muted"}, t("net.intro")),
    h("div", {class: "toolbar"}, Object.values(types), all),
    h("div", {class: "toolbar"}, field(t("net.top"), top), field(t("net.min"), minw)),
    sum, shown, pic, detail, proof,
    h("div", {class: "row"}, h("span", {class: "muted"}, t("net.export")),
      h("button", {class: "b small", onclick: () => exp("edges")}, t("net.exp_edges")),
      h("button", {class: "b small", onclick: () => exp("nodes")}, t("net.exp_nodes")),
      h("button", {class: "b small", onclick: () => exp("graphml")}, t("net.exp_graphml")))), section(null, table));
  load();
}


// One message as evidence: all details in the tool, a file to download, and the link explained.
async function evidenceDialog(gid, msgId, reactor) {
  const rq = reactor != null ? `&reactor=${encodeURIComponent(reactor)}` : "";
  let o; try { o = await api(`messages/one?group_id=${gid}&msg_id=${msgId}${rq}`); } catch (e) { alertBox(e.message); return; }
  const rows = [["ev.group", o.group], ["ev.group_id", o.group_tg_id], ["ev.msg_id", o.id], ["ev.date", o.date_full],
    ["ev.sender", o.name], ["ev.username", o.username ? "@" + o.username : ""], ["ev.sender_id", o.sender_id],
    ["ev.reply", o.reply_to], ["ev.forward", o.fwd_name], ["ev.reactions", o.reacts || ""],
    ["ev.reacted_by", o.reaction ? `${o.reaction.name || ""} ${o.reaction.username ? "@" + o.reaction.username : ""} (ID ${o.reaction.user_id})`.trim() : ""],
    ["ev.reaction", o.reaction ? o.reaction.emoji : ""], ["ev.media", o.media ? t(MEDIA_ICON[o.media] || "opt.document1") : ""],
    ["SHA-256", o.sha256]].filter(([, v]) => v !== "" && v != null);
  const copy = h("button", {class: "b", onclick: async () => {
    const txt = rows.map(([k, v]) => (k.includes(".") ? t(k) : k) + ": " + v).join("\n") + "\n" + t("ev.link") + ": " + (o.link || t("ev.no_link")) + "\n\n" + o.text;
    try { await navigator.clipboard.writeText(txt); copy.textContent = t("ev.copied"); } catch (_) { copy.textContent = t("ev.copy_failed"); } }}, t("ev.copy"));
  const recheckOut = h("div");
  const recheck = h("button", {class: "b", onclick: async () => {
    recheck.disabled = true; recheckOut.replaceChildren(h("p", {class: "muted"}, t("ev.rechecking")));
    try {
      const r = await api("messages/recheck", {group_id: gid, msg_id: msgId});
      const head = r.status === "same" ? t("ev.rc_same") : r.status === "deleted" ? t("ev.rc_deleted") : r.status === "blocked" ? t("ev.rc_blocked") : t("ev.rc_changed");
      recheckOut.replaceChildren(h("div", {class: "msg " + (r.status === "same" ? "ok" : "err")}, h("strong", {}, head),
        h("div", {class: "small"}, t("ev.rc_when", {at: r.checked_at})),
        r.edit_date ? h("div", {class: "small"}, t("ev.rc_edited", {at: r.edit_date})) : null,
        r.status === "changed" ? h("div", {}, h("div", {class: "small"}, h("b", {}, t("ev.rc_old"))), h("blockquote", {class: "msgtext"}, r.old || "-"),
          h("div", {class: "small"}, h("b", {}, t("ev.rc_new"))), h("blockquote", {class: "msgtext"}, r.new || "-")) : null));
    } catch (e) { recheckOut.replaceChildren(msg(e.message, "err")); }
    recheck.disabled = false;
  }}, t("ev.recheck"));
  const dlg = h("dialog", {class: "evd"},
    h("div", {class: "vhead"}, h("h3", {}, t("ev.title")), h("button", {class: "b small", onclick: () => dlg.close()}, t("common.close"))),
    o.text ? h("blockquote", {class: "msgtext"}, o.text) : null,
    mediaView(o, gid),
    h("table", {class: "kv"}, h("tbody", {}, rows.map(([k, v]) => h("tr", {}, h("th", {}, k.includes(".") ? t(k) : k), h("td", {class: "mono"}, String(v)))))),
    o.private ? msg(t("ev.private_hint"), "") : (o.link ? null : msg(t("ev.no_link_hint"), "")),
    h("div", {class: "row"},
      h("a", {class: "b primary", href: `/api/messages/evidence.html?group_id=${gid}&msg_id=${msgId}${rq}`, download: ""}, t("ev.download")),
      o.app_link ? h("a", {class: "b", href: o.app_link}, t("ev.open_app")) : null,
      o.link ? extLink(o.link, t("ev.open_web")) : null, copy),
    h("div", {class: "row"}, recheck), recheckOut,
    h("p", {class: "muted small"}, t("ev.hash_hint")));
  dlg.addEventListener("close", () => dlg.remove());
  document.body.append(dlg); dlg.showModal();
}
function alertBox(text) {
  const d = h("dialog", {class: "evd"}, msg(text, "err"), h("div", {class: "row"}, h("button", {class: "b", onclick: () => d.close()}, t("common.close"))));
  d.addEventListener("close", () => d.remove()); document.body.append(d); d.showModal();
}

// Find e-mail addresses, phone numbers, crypto wallets and links in the stored messages.
const PAT_TYPES = ["email", "phone", "crypto", "invite", "tglink", "url"];
async function patternView(el, gid, nav) {
  const all = checkbox(t("pat.all_groups")), types = new Set(PAT_TYPES);
  const chips = h("div", {class: "chips"}), out = h("div"), info = h("p", {class: "muted"});
  let counts = {};
  const drawChips = () => chips.replaceChildren(PAT_TYPES.map(k => h("button", {class: "chip" + (types.has(k) ? " on" : ""), "aria-pressed": String(types.has(k)),
    onclick: () => { types.has(k) ? types.delete(k) : types.add(k); drawChips(); load(); }}, t("pat." + k) + (counts[k] != null ? ` (${num(counts[k])})` : ""))));
  const qs = () => new URLSearchParams(Object.assign({types: [...types].join(",") || "none"}, all.input.checked ? {} : {group_id: gid}));
  const load = async () => {
    out.replaceChildren(h("p", {class: "muted"}, t("pat.searching")));
    let r; try { r = await api("patterns?" + qs()); } catch (e) { flash(out, e.message, "err"); return; }
    if (!types.size) { out.replaceChildren(h("p", {class: "muted"}, t("pat.pick"))); return; }
    counts = r.counts; drawChips();
    info.textContent = t("pat.summary", {n: num(r.total)});
    out.replaceChildren(r.rows.length ? h("div", {class: "scroll"}, h("table", {},
      h("thead", {}, h("tr", {}, ["pat.col_type", "pat.col_value", "pat.col_times", "pat.col_senders", "pat.col_when", "pat.col_example"].map(k => h("th", {}, t(k))))),
      h("tbody", {}, r.rows.map(x => h("tr", {},
        h("td", {class: "nowrap"}, t("pat." + x.type), x.coin ? h("div", {class: "muted small"}, x.coin) : null),
        h("td", {class: "mono"}, x.value),
        h("td", {}, num(x.count), x.groups > 1 ? h("div", {class: "muted small"}, t("pat.in_groups", {n: x.groups})) : null),
        h("td", {}, num(x.senders)),
        h("td", {class: "nowrap small"}, x.first, x.last !== x.first ? h("div", {}, x.last) : null),
        h("td", {class: "actions col"},
          h("span", {class: "muted small"}, x.example.sender + (all.input.checked ? " · " + x.example.group : "")),
          h("div", {class: "row tight"},
            !all.input.checked ? h("button", {class: "b small", onclick: () => nav.searchText(x.value)}, t("pat.show_msgs")) : null,
            h("button", {class: "b small", onclick: () => evidenceDialog(x.example.group_id, x.example.msg_id)}, t("ev.btn")),
            x.example.link ? extLink(x.example.link, t("msg.open_tg")) : null)))))))
      : h("p", {class: "muted"}, t("pat.none")));
  };
  all.input.addEventListener("change", load);
  el.append(h("p", {class: "muted"}, t("pat.intro")),
    h("div", {class: "toolbar"}, all, h("span", {class: "grow"}),
      h("button", {class: "b", onclick: () => download("/api/patterns/export.csv?" + qs())}, t("common.export_csv"))),
    chips, info, out);
  drawChips(); load();
}

// Changes per group: name, description, member count, who joined or left.
const CHG_KINDS = ["joined", "left", "title", "username", "about", "count", "photo", "pinned", "created"];
async function changesTab(p) {
  const {groups} = await api("messages/groups");
  const pick = select([["", t("chg.all_groups")], ...groups.map(g => [String(g.id), g.title || g.telegram_link])]);
  const kind = select([["", t("chg.all_kinds")], ...CHG_KINDS.map(k => [k, t("chg." + k)])]);
  const out = h("div"), box = h("div");
  const qs = () => new URLSearchParams({group_id: pick.value, kind: kind.value});
  const load = async () => {
    let r; try { r = await api("changes?" + qs()); } catch (e) { flash(out, e.message, "err"); return; }
    out.replaceChildren(
      h("div", {class: "chips"}, CHG_KINDS.filter(k => r.counts[k]).map(k => h("button", {class: "chip" + (kind.value === k ? " on" : ""),
        onclick: () => { kind.value = kind.value === k ? "" : k; load(); }}, `${t("chg." + k)} (${num(r.counts[k])})`))),
      r.rows.length ? h("div", {class: "scroll"}, h("table", {},
        h("thead", {}, h("tr", {}, ["col.date", "col.group", "chg.col_what", "chg.col_detail", "col.person", ""].map(k => h("th", {}, k ? t(k) : "")))),
        h("tbody", {}, r.rows.map(x => h("tr", {},
          h("td", {class: "nowrap"}, x.at), h("td", {}, x.group), h("td", {class: "nowrap"}, badge(t("chg." + x.kind), x.kind === "left" ? "priv" : x.kind === "joined" ? "both" : "")),
          h("td", {class: "msgtext"}, x.detail ? (x.kind === "joined" || x.kind === "left" ? t("chg.by", {name: x.detail}) : x.detail) : ""),
          h("td", {}, x.who || (x.who_id ? t("common.id", {id: x.who_id}) : ""), x.who && x.who_id ? h("div", {class: "muted small"}, String(x.who_id)) : null),
          h("td", {class: "nowrap"}, x.msg_id ? h("button", {class: "b small", onclick: () => evidenceDialog(x.group_id, x.msg_id)}, t("ev.btn")) : h("span", {class: "muted small"}, t("chg.from_scan"))))))),
        r.total > r.rows.length ? h("p", {class: "muted"}, t("chg.first1000")) : null)
      : h("p", {class: "muted"}, t("chg.none")));
  };
  const jp = jobPanel(load, "update");
  pick.addEventListener("change", load); kind.addEventListener("change", load);
  p.append(h("h2", {}, t("chg.heading")), h("p", {class: "muted"}, t("chg.intro")),
    h("div", {class: "grid"}, field(t("col.group"), pick), field(t("chg.col_what"), kind)),
    h("div", {class: "row"},
      h("button", {class: "b primary", onclick: () => jp.start("jobs/update", {ids: pick.value ? [Number(pick.value)] : []}, box)}, t("chg.check_now")),
      h("button", {class: "b", onclick: () => download("/api/changes/export.csv?" + qs())}, t("common.export_csv"))),
    box, jp, out);
  load();
}

// Storage: how much space each group and each kind of file takes, and delete what you no longer need.
const STORE_KINDS = [["photo", "opt.photo"], ["video", "opt.video"], ["audio", "store.audio"], ["document", "opt.document"]];
async function storageTab(p) {
  const out = h("div"), box = h("div"), sel = new Set();
  const what = Object.fromEntries([...STORE_KINDS, ["messages", "store.messages"], ["members", "store.members"], ["reactions", "store.reactions"], ["changes", "store.changes"]]
    .map(([k, key]) => [k, checkbox(t(key))]));
  const load = async () => {
    let r; try { r = await api("storage/overview"); } catch (e) { flash(out, e.message, "err"); return; }
    for (const id of [...sel]) if (!r.groups.some(g => g.id === id)) sel.delete(id);
    const cell = m => m.files ? h("td", {class: "numc"}, fmtBytes(m.bytes), h("div", {class: "muted small"}, t("store.files", {n: num(m.files)}))) : h("td", {class: "numc muted"}, "-");
    const all = h("input", {type: "checkbox", "aria-label": t("priv.select_all"), checked: r.groups.length > 0 && r.groups.every(g => sel.has(g.id)),
      onchange: e => { r.groups.forEach(g => e.target.checked ? sel.add(g.id) : sel.delete(g.id)); load(); }});
    out.replaceChildren(
      h("div", {class: "stats small"},
        h("div", {class: "stat"}, h("div", {class: "n"}, fmtBytes(r.bytes)), h("div", {class: "l"}, t("store.total"))),
        h("div", {class: "stat"}, h("div", {class: "n"}, fmtBytes(r.db_bytes)), h("div", {class: "l"}, t("store.db", {n: num(r.messages)}))),
        STORE_KINDS.map(([k, key]) => h("div", {class: "stat"}, h("div", {class: "n"}, fmtBytes(r.kinds[k].bytes)), h("div", {class: "l"}, t(key) + " · " + t("store.files", {n: num(r.kinds[k].files)}))))),
      r.groups.length ? h("div", {class: "scroll"}, h("table", {},
        h("thead", {}, h("tr", {}, h("th", {}, all), ["col.group", "store.messages", ...STORE_KINDS.map(x => x[1]), "store.members", "store.total"].map(k => h("th", {class: "numh"}, t(k))))),
        h("tbody", {}, r.groups.map(g => h("tr", {},
          h("td", {}, h("input", {type: "checkbox", checked: sel.has(g.id), "aria-label": g.title, onchange: e => { e.target.checked ? sel.add(g.id) : sel.delete(g.id); all.checked = r.groups.every(x => sel.has(x.id)); }})),
          h("td", {class: "pcell"}, g.title, g.private ? h("div", {class: "muted small"}, t("tab.private")) : null),
          h("td", {class: "numc"}, fmtBytes(g.text_bytes), h("div", {class: "muted small"}, t("store.msgs", {n: num(g.messages)}))),
          STORE_KINDS.map(([k]) => cell(g.media[k])),
          h("td", {class: "numc"}, num(g.members)),
          h("td", {class: "numc strong"}, fmtBytes(g.total))))))) : h("p", {class: "muted"}, t("groups.none")),
      r.profile_photos ? h("p", {class: "muted"}, t("store.profiles", {n: num(r.profile_photos), size: fmtBytes(r.profile_bytes)}), " ",
        h("button", {class: "b small", onclick: () => del(["profiles"], [])}, t("store.del_profiles"))) : null);
  };
  const del = async (kinds, ids) => {
    if (!kinds.length) { flash(box, t("store.pick_what"), "err"); return; }
    if (!ids.length && kinds[0] !== "profiles") { flash(box, t("store.pick_groups"), "err"); return; }
    const names = kinds.map(k => k === "profiles" ? t("store.del_profiles") : what[k].textContent).join(", ");
    if (!confirm(t("store.confirm", {what: names, n: ids.length}))) return;
    try { const r = await api("storage/delete", {group_ids: ids, what: kinds}); flash(box, t("store.deleted", {size: fmtBytes(r.freed)}), "ok"); load(); }
    catch (e) { flash(box, e.message, "err"); }
  };
  p.append(h("h2", {}, t("store.title")), h("p", {class: "muted"}, t("store.intro")), out,
    h("h3", {}, t("store.del_title")), h("p", {class: "muted"}, t("store.del_hint")),
    h("div", {class: "checks"}, Object.values(what)),
    h("div", {class: "row"},
      h("button", {class: "b danger", onclick: () => del(Object.keys(what).filter(k => what[k].input.checked), [...sel])}, t("store.del_btn")),
      h("button", {class: "b", onclick: async () => {
        try { const c = await api("private/compact", {}); flash(box, t("priv.compacted", {size: fmtBytes(c.freed)}), "ok"); load(); }
        catch (e) { flash(box, e.message, "err"); } }}, t("priv.compact"))),
    box, evidenceLogSection());
  load();
}

// Evidence log: every evidence/profile file with the SHA-256 of the whole file, and a check for a file you pick.
function evidenceLogSection() {
  const list = h("div"), res = h("div");
  const file = h("input", {type: "file", accept: ".html,.htm,text/html", onchange: async () => {
    const f = file.files[0]; if (!f) return;
    const hex = sha256hex(new Uint8Array(await f.arrayBuffer()));
    let r; try { r = await api("evidence/check", {sha256: hex}); } catch (e) { flash(res, e.message, "err"); return; }
    res.replaceChildren(h("div", {class: "msg " + (r.match ? "ok" : "err")},
      h("strong", {}, r.match ? t("evl.match") : t("evl.nomatch")),
      h("div", {class: "small"}, f.name + " · SHA-256: ", h("code", {}, hex)),
      r.match ? h("div", {class: "small"}, t("evl.made", {at: r.rows[0].at, name: r.rows[0].name})) : h("div", {class: "small"}, t("evl.nomatch_help")),
      r.intact ? null : h("div", {class: "small"}, h("strong", {}, t("evl.broken")))));
    file.value = "";
  }});
  const load = async () => {
    let r; try { r = await api("evidence/list"); } catch (e) { return; }
    list.replaceChildren(r.rows.length ? h("p", {class: "small " + (r.intact ? "muted" : "msg err")}, t(r.intact ? "evl.intact" : "evl.broken")) : null,r.rows.length ? h("div", {class: "scroll"}, h("table", {}, h("thead", {}, h("tr", {}, ["evl.at", "evl.kind", "evl.name", "SHA-256"].map(k => h("th", {}, k.startsWith("evl") ? t(k) : k)))),
      h("tbody", {}, r.rows.map(x => h("tr", {}, h("td", {class: "nowrap"}, x.at), h("td", {}, t(x.kind === "profile" ? "evl.k_profile" : "evl.k_message")), h("td", {}, x.name),
        h("td", {}, h("code", {class: "small"}, x.sha256))))))) : h("p", {class: "muted"}, t("evl.none")));
  };
  load();
  return section(t("evl.title"), h("p", {class: "muted"}, t("evl.intro")), field(t("evl.check"), file), res, list);
}

// SHA-256 in plain JavaScript (also works where the browser's crypto.subtle is not available, e.g. over plain http).
function sha256hex(bytes) {
  const K = new Uint32Array([0x428a2f98,0x71374491,0xb5c0fbcf,0xe9b5dba5,0x3956c25b,0x59f111f1,0x923f82a4,0xab1c5ed5,0xd807aa98,0x12835b01,0x243185be,0x550c7dc3,0x72be5d74,0x80deb1fe,0x9bdc06a7,0xc19bf174,
    0xe49b69c1,0xefbe4786,0x0fc19dc6,0x240ca1cc,0x2de92c6f,0x4a7484aa,0x5cb0a9dc,0x76f988da,0x983e5152,0xa831c66d,0xb00327c8,0xbf597fc7,0xc6e00bf3,0xd5a79147,0x06ca6351,0x14292967,
    0x27b70a85,0x2e1b2138,0x4d2c6dfc,0x53380d13,0x650a7354,0x766a0abb,0x81c2c92e,0x92722c85,0xa2bfe8a1,0xa81a664b,0xc24b8b70,0xc76c51a3,0xd192e819,0xd6990624,0xf40e3585,0x106aa070,
    0x19a4c116,0x1e376c08,0x2748774c,0x34b0bcb5,0x391c0cb3,0x4ed8aa4a,0x5b9cca4f,0x682e6ff3,0x748f82ee,0x78a5636f,0x84c87814,0x8cc70208,0x90befffa,0xa4506ceb,0xbef9a3f7,0xc67178f2]);
  const H = new Uint32Array([0x6a09e667,0xbb67ae85,0x3c6ef372,0xa54ff53a,0x510e527f,0x9b05688c,0x1f83d9ab,0x5be0cd19]);
  const len = bytes.length, total = Math.ceil((len + 9) / 64) * 64, m = new Uint8Array(total);
  m.set(bytes); m[len] = 0x80;
  const dv = new DataView(m.buffer), bits = len * 8;
  dv.setUint32(total - 8, Math.floor(bits / 0x100000000)); dv.setUint32(total - 4, bits >>> 0);
  const w = new Uint32Array(64), r = (x, n) => (x >>> n) | (x << (32 - n));
  for (let o = 0; o < total; o += 64) {
    for (let i = 0; i < 16; i++) w[i] = dv.getUint32(o + i * 4);
    for (let i = 16; i < 64; i++) {
      const s0 = r(w[i - 15], 7) ^ r(w[i - 15], 18) ^ (w[i - 15] >>> 3), s1 = r(w[i - 2], 17) ^ r(w[i - 2], 19) ^ (w[i - 2] >>> 10);
      w[i] = (w[i - 16] + s0 + w[i - 7] + s1) >>> 0;
    }
    let [a, b, c, d, e, f, g, hh] = H;
    for (let i = 0; i < 64; i++) {
      const t1 = (hh + (r(e, 6) ^ r(e, 11) ^ r(e, 25)) + ((e & f) ^ (~e & g)) + K[i] + w[i]) >>> 0;
      const t2 = ((r(a, 2) ^ r(a, 13) ^ r(a, 22)) + ((a & b) ^ (a & c) ^ (b & c))) >>> 0;
      hh = g; g = f; f = e; e = (d + t1) >>> 0; d = c; c = b; b = a; a = (t1 + t2) >>> 0;
    }
    H[0] += a; H[1] += b; H[2] += c; H[3] += d; H[4] += e; H[5] += f; H[6] += g; H[7] += hh;
  }
  return Array.from(H, x => x.toString(16).padStart(8, "0")).join("");
}

init();

// ===================== Profile as a file (one self-contained .html with photo, details and a SHA-256) =====================
async function downloadProfile(tid, phoneRow, btn) {
  if (btn) btn.disabled = true;
  try {
    const r = await api("users/detail?telegram_id=" + encodeURIComponent(tid));
    const pr = r.profile || {};
    let photo = "";
    if (r.has_photo) {
      try {
        const b = await (await fetch("/api/users/photo?telegram_id=" + encodeURIComponent(tid), {credentials: "same-origin"})).blob();
        photo = await new Promise(res => { const fr = new FileReader(); fr.onload = () => res(fr.result); fr.readAsDataURL(b); });
      } catch (e) { photo = ""; }
    }
    const esc = v => String(v ?? "").replace(/[&<>"']/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"})[c]);
    const yn = v => v === undefined || v === null ? "" : (v ? t("common.yes") : t("common.no"));
    const names = [pr.username, ...(pr.usernames || [])].filter((v, i, a) => v && a.indexOf(v) === i).map(v => "@" + v).join(", ");
    const phone = pr.phone ? "+" + String(pr.phone).replace(/^\+/, "") : (phoneRow && phoneRow.phone) || "";
    const rows = [[t("pf.name"), pr.name], [t("col.username"), names], ["Telegram ID", tid], [t("pf.phone"), phone],
      [t("pf.about"), pr.about], [t("pf.last_seen"), pr.status], [t("pf.birthday"), pr.birthday], [t("pf.lang"), pr.lang_code],
      [t("pf.photos"), pr.has_photo ? (pr.photos_total || 1) : t("pf.none")], [t("pf.common"), pr.common_chats],
      [t("pf.premium"), yn(pr.premium)], [t("pf.verified"), yn(pr.verified)], [t("pf.bot"), yn(pr.bot)], [t("pf.scam"), yn(pr.scam)], [t("pf.fake"), yn(pr.fake)],
      [t("pf.deleted"), yn(pr.deleted)], [t("pf.restricted"), pr.restriction || yn(pr.restricted)], [t("pf.contact"), yn(pr.contact)],
      [t("pf.calls"), yn(pr.calls)], [t("pf.video"), yn(pr.video_calls)], [t("pf.channel"), pr.personal_channel],
      [t("pf.checked_phone"), phoneRow ? phoneRow.phone + (phoneRow.checked_at ? " (" + phoneRow.checked_at + ")" : "") : ""],
      [t("pf.fetched"), pr.fetched_at], [t("act.stored"), r.msg_total], [t("act.first"), r.msg_first], [t("act.last"), r.msg_last]]
      .filter(v => v[1] !== null && v[1] !== undefined && v[1] !== "");
    const table = (head, body) => `<table><thead><tr>${head.map(x => `<th>${esc(x)}</th>`).join("")}</tr></thead><tbody>${body.map(r_ => `<tr>${r_.map(x => `<td>${esc(x)}</td>`).join("")}</tr>`).join("")}</tbody></table>`;
    const content = `<h1>${esc(pr.name || names || phone || tid)}</h1>` + (photo ? `<p><img src="${photo}" alt="" style="width:160px;height:160px;object-fit:cover;border-radius:50%"></p>` : "") +
      `<table class="kv">${rows.map(([k, v]) => `<tr><th>${esc(k)}</th><td>${esc(v)}</td></tr>`).join("")}</table>` +
      (r.groups.length ? `<h2>${esc(t("users.groups_h", {n: r.groups.length}))}</h2>` + table([t("col.group"), t("col.member_stored"), t("col.messages")], r.groups.map(g => [g.title, g.is_member ? t("common.yes") : t("common.no"), g.messages])) : "") +
      (r.recent.length ? `<h2>${esc(t("users.recent_h", {n: r.recent.length}))}</h2>` + table([t("col.date"), t("col.group"), t("col.message")], r.recent) : "");
    let hash = "";
    hash = sha256hex(new TextEncoder().encode(content));
    const now = new Date();
    const doc = `<!doctype html><html lang="${esc(LANG)}"><head><meta charset="utf-8"><title>${esc(t("pf.file_title"))}: ${esc(pr.name || tid)}</title>` +
      `<style>body{font:15px/1.5 system-ui,sans-serif;max-width:860px;margin:2rem auto;padding:0 1rem;color:#1a1d21}th{text-align:left;padding:.3rem 1rem .3rem 0;vertical-align:top;color:#555;font-weight:600}` +
      `td{padding:.3rem .5rem .3rem 0;vertical-align:top;white-space:pre-wrap;word-break:break-word}table{border-collapse:collapse;margin:.5rem 0 1.5rem}thead th{border-bottom:1px solid #ccc}tbody tr{border-bottom:1px solid #eee}.foot{color:#555;font-size:13px;border-top:1px solid #ccc;padding-top:.8rem}</style></head><body>` +
      content + `<div class="foot">${esc(t("pf.file_made", {date: now.toLocaleString(LANG)}))}<br>SHA-256 (${esc(t("pf.file_hash_of"))}): ${hash || "-"}<br>${esc(t("pf.file_note"))}</div></body></html>`;
    const bytes = new TextEncoder().encode(doc), name = `profiel_${tid}_${now.toISOString().slice(0, 19).replace(/[-:]/g, "").replace("T", "-")}.html`;
    try { await api("evidence/log", {kind: "profile", name, sha256: sha256hex(bytes), ref: String(tid)}); } catch (e) { /* the file itself is still fine */ }
    const a = h("a", {href: URL.createObjectURL(new Blob([bytes], {type: "text/html"})), download: name});
    document.body.append(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(a.href), 5000);
  } catch (e) { alertBox(e.message); }
  finally { if (btn) btn.disabled = false; }
}
