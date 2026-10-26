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

const TABS = ["telegram", "groups", "search", "messages", "users", "discover", "mail", "settings"];
function appView() {
  return h("div", {},
    h("header", {}, h("h1", {}, "📡 TG Service | Made by Badzley"), langSelect(),
      state.mode === "accounts" ? [h("span", {class: "muted"}, state.username),
        h("button", {class: "b", onclick: async () => { await api("logout", {}); state.authenticated = false; render(); }}, t("header.logout"))] : null),
    h("nav", {}, TABS.map(k => h("button", {"data-tab": k, onclick: () => showTab(k)}, t("tab." + k)))),
    h("main", {}, h("div", {class: "card", id: "panel"})));
}
function showTab(k) {
  tab = k;
  document.querySelectorAll("nav button").forEach(b => b.classList.toggle("on", b.dataset.tab === k));
  const panel = document.getElementById("panel"); panel.replaceChildren();
  ({telegram: tgTab, groups: groupsTab, search: searchTab, messages: messagesTab, users: usersTab, discover: discoverTab, mail: mailTab, settings: settingsTab})[k](panel);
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

function jobPanel(onDone, kind) {
  const st = statusView(), log = h("pre", {class: "log"}), cancel = h("button", {class: "b", onclick: () => api("jobs/cancel", {}).then(() => poll())}, t("job.cancel"));
  const box = h("div", {}, st, log, h("div", {class: "row"}, cancel));
  const idle = () => { st.set("idle", t("job.idle_hint")); log.hidden = true; log.textContent = ""; cancel.disabled = true; };
  idle();
  const poll = async () => {
    clearTimeout(pollTimer);
    if (!document.body.contains(box)) return;
    let s; try { s = await api("jobs/status"); } catch (_) { return; }
    if (!s.kind || s.kind !== kind) { idle(); return; }
    const lines = s.log || [], last = lines.length ? lines[lines.length - 1] : "";
    log.hidden = !lines.length && !s.error; log.textContent = lines.join("\n") + (s.error ? "\n" + t("job.error_prefix") + s.error : "");
    log.scrollTop = log.scrollHeight; cancel.disabled = !s.running;
    if (s.running) st.set("run", last || t("job.starting"), s.done, s.total);
    else if (s.error) st.set("err", s.error, s.done, s.total);
    else if (s.cancelled) st.set("stop", t("job.cancelled_by_you"), s.done, s.total);
    else st.set("ok", last || t("job.done"), s.total || 1, s.total || 1);
    if (s.running) { pollTimer = setTimeout(poll, 1500); box.dataset.was = "1"; }
    else if (box.dataset.was === "1") { box.dataset.was = ""; onDone && onDone(); }
  };
  box.refresh = poll;
  box.start = async (path, body, errBox) => {
    st.set("run", t("job.starting"), 0, 0); log.hidden = true; cancel.disabled = false;
    try { await api(path, body); box.dataset.was = "1"; poll(); } catch (e) { st.set("err", e.message, 0, 0); flash(errBox, e.message, "err"); }
  };
  setTimeout(poll, 0); return box;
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
        h("td", {}, g.title || g.telegram_link, h("div", {class: "muted"}, g.telegram_link)), h("td", {}, g.members_count), h("td", {}, g.visible_members_count),
        h("td", {}, g.status_message || ""), h("td", {}, dateText(g.last_updated))))))) : h("p", {class: "muted"}, t("groups.none")));
  };
  const jp = jobPanel(reload, "update");
  p.append(h("h2", {}, t("groups.add_title")), area,
    h("div", {class: "row"}, h("button", {class: "b primary", onclick: async () => {
      try { const r = await api("groups", {links: area.value}); area.value = ""; flash(box, t("groups.added", {n: r.added}) + (r.invalid.length ? " " + t("groups.invalid", {list: r.invalid.join(", ")}) : ""), r.invalid.length ? "err" : "ok"); reload(); }
      catch (e) { flash(box, e.message, "err"); } }}, t("groups.add_btn"))), box,
    h("h2", {}, t("groups.my")), find,
    h("div", {class: "row"},
      h("button", {class: "b primary", onclick: () => jp.start("jobs/update", {ids: [...sel]}, box)}, t("groups.update_btn")),
      h("button", {class: "b danger", onclick: async () => { if (sel.size && confirm(t("groups.delete_confirm", {n: sel.size}))) { await api("groups/delete", {ids: [...sel]}); reload(); } }}, t("groups.delete_btn")),
      h("a", {class: "b", href: "/api/groups/export.csv"}, t("common.export_csv"))), jp, list);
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
      r.rows.length ? h("div", {class: "scroll"}, h("table", {}, h("thead", {}, h("tr", {}, ["col.group", "col.telegram_id", "col.username", "col.first_name", "col.last_name"].map(k => h("th", {}, t(k))))),
        h("tbody", {}, r.rows.map(x => h("tr", {}, h("td", {}, x[0] || x[1]), h("td", {}, x[2]), h("td", {}, x[3] || ""), h("td", {}, x[4] || ""), h("td", {}, x[5] || "")))))) : h("p", {class: "muted"}, t("search.no_results"))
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
  const optText = g => { const title = g.title || g.telegram_link; return g.stored ? t("msg.opt_stored", {title, n: g.stored}) : t("msg.opt_none", {title}); };
  const pick = h("select", {}, h("option", {value: ""}, groups.length ? t("common.pick_group") : t("common.no_groups_imported")),
    groups.map(g => h("option", {value: g.id, "data-title": g.title || g.telegram_link}, optText(g))));
  const limit = h("select", {}, [["1000", "msg.limit_1000"], ["5000", "msg.limit_5000"], ["20000", "msg.limit_20000"], ["0", "msg.limit_all"]].map(([v, k]) => h("option", {value: v}, t(k))));
  limit.value = "5000";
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
    const exp = h("a", {class: "b", href: "/api/messages/export.csv?" + qs}, t("msg.export_msgs"));
    detail.replaceChildren(h("h2", {}, t("msg.from", {name: person(x), n: r.total})),
      r.total > 500 ? h("p", {class: "muted"}, t("msg.newest500")) : null, h("div", {class: "row"}, exp),
      h("div", {class: "scroll"}, h("table", {}, h("thead", {}, h("tr", {}, ["col.date", "col.message"].map(k => h("th", {}, t(k))))),
        h("tbody", {}, r.rows.map(m => h("tr", {}, h("td", {class: "nowrap"}, m[0]), h("td", {class: "msgtext"}, m[1] || t("msg.media"))))))));
    detail.scrollIntoView({behavior: "smooth", block: "start"});
  };
  const jp = jobPanel(() => { showStats(); }, "messages");
  const fetchBtn = h("button", {class: "b primary", onclick: () => {
    if (!gid()) { flash(box, t("common.pick_group_first"), "err"); return; }
    box.replaceChildren(); jp.start("jobs/messages", {group_id: gid(), limit: Number(limit.value)}, box);
  }}, t("msg.fetch"));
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
    jp.dataset.was = ""; await jp.refresh();
    jp.start("jobs/messages", {group_id: gid(), limit: Number(limit.value)}, box);
  }}, t("common.restart"));
  pick.addEventListener("change", showStats);
  let timer; find.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(showStats, 250); });
  p.append(h("h2", {}, t("msg.title")),
    h("p", {class: "muted"}, t("msg.intro")),
    h("div", {class: "grid"}, field(t("msg.group_label"), pick), field(t("msg.limit_label"), limit)),
    h("div", {class: "row"}, fetchBtn, restartBtn, exportBtn, clearBtn), box, jp,
    h("h2", {}, t("msg.overview")), field(t("msg.find_label"), find), out, detail);
  showStats();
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
    const username = pr ? [pr.username, ...pr.usernames].filter((v, i, a) => v && a.indexOf(v) === i).map(v => "@" + v).join(", ") : (x.username ? "@" + x.username : "");
    card.replaceChildren(
      h("div", {class: "profile-head"}, photo, h("div", {class: "profile-title"}, h("h2", {}, pr && pr.name ? pr.name : label(x)),
        h("div", {class: "muted"}, [username, t("common.id", {id: x.telegram_id})].filter(Boolean).join(" · ")),
        h("div", {class: "row"}, h("button", {class: "b primary", onclick: () => fetchProfile(x)}, pr ? t("users.refresh") : t("users.fetch")),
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
  p.append(h("h2", {}, t("users.title")),
    h("p", {class: "muted"}, t("users.intro")),
    field(t("users.find_label"), find), card, h("h3", {}, t("users.results")), list);
  reload(false);
}

async function discoverTab(p) {
  const box = h("div"), list = h("div"), kw = h("input", {placeholder: t("disc.kw_ph")}), sel = new Set();
  let ran = false;
  const reload = async () => {
    const {rows} = await api("discover"); sel.clear();
    list.replaceChildren(rows.length ? h("div", {}, h("div", {class: "row"},
      h("button", {class: "b", onclick: async () => { const r = await api("discover/add", {entity_ids: [...sel]}); flash(box, t("disc.added", {n: r.added}), "ok"); reload(); }}, t("disc.add_selected")),
      h("a", {class: "b", href: "/api/discover/export.csv"}, t("common.export_csv"))),
      h("div", {class: "scroll"}, h("table", {}, h("thead", {}, h("tr", {}, h("th"), ["col.group", "col.link", "col.oldest", "col.match"].map(k => h("th", {}, t(k))))),
        h("tbody", {}, rows.map(r => h("tr", {}, h("td", {}, h("input", {type: "checkbox", onchange: e => e.target.checked ? sel.add(r.entity_id) : sel.delete(r.entity_id)})),
          h("td", {}, r.group_name), h("td", {}, r.telegram_link), h("td", {}, dateText(r.oldest_date)), h("td", {}, r.matched_title)))))))
      : h("p", {class: "muted"}, ran ? t("disc.none_new") : t("disc.none_yet")));
  };
  const jp = jobPanel(() => { ran = true; reload(); }, "discover");
  const restart = async () => {
    try { await api("discover/reset", {}); } catch (e) { flash(box, e.message, "err"); return; }
    kw.value = ""; ran = false; sel.clear(); box.replaceChildren(); jp.dataset.was = ""; await jp.refresh(); await reload();
    kw.focus();
  };
  p.append(h("h2", {}, t("disc.title")), h("p", {class: "muted"}, t("disc.intro")),
    field(t("disc.kw_label"), kw),
    h("div", {class: "row"}, h("button", {class: "b primary", onclick: () => { ran = true; jp.start("jobs/discover", {keywords: kw.value}, box); }}, t("disc.search")),
      h("button", {class: "b", onclick: restart}, t("common.restart"))), box, jp, list);
  reload();
}

async function mailTab(p) {
  const box = h("div"), r = await api("mail/config"), c = r.config || {}, F = {}, W = {};
  const mk = (k, label, type, def) => { F[k] = h("input", {type: type || "text", value: c[k] ?? def ?? "", autocomplete: "off"}); W[k] = field(label, F[k]); return W[k]; };
  const method = h("select", {onchange: sync}, r.outlook_possible ? h("option", {value: "outlook"}, t("mail.outlook_opt")) : null, h("option", {value: "smtp"}, t("mail.smtp_opt")));
  method.value = c.method || (r.outlook_possible ? "outlook" : "smtp");
  function sync() { ["smtp_host", "smtp_port", "smtp_user", "smtp_password", "smtp_from"].forEach(k => { W[k].hidden = method.value !== "smtp"; }); }
  const vals = () => Object.assign(Object.fromEntries(Object.entries(F).map(([k, i]) => [k, i.value])), {method: method.value});
  const act = (path, okKey) => async () => { try { await api(path, path === "mail/config" ? vals() : {}); flash(box, t(okKey), "ok"); setTimeout(() => showTab("mail"), 800); } catch (e) { flash(box, e.message, "err"); } };
  const s = r.status;
  p.append(h("h2", {}, t("mail.title")),
    h("p", {class: "muted"}, t("mail.intro")),
    h("div", {class: "grid"}, field(t("mail.method"), method), mk("receiver_email", t("mail.f.receiver")), mk("keywords", t("mail.f.keywords")), mk("extra_targets", t("mail.f.extra")),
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
init();
