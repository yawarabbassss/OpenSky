// The Control Center page. No framework, no build step. Text from apps and
// models only ever goes in through textContent (h() below), never as HTML.

const KEY = "opensky-token";
const PAGES = [["home", "Home"], ["workflows", "Workflows"], ["history", "History"], ["permissions", "Permissions"],
  ["memory", "Memory"], ["audit", "Audit log"], ["settings", "Settings"], ["about", "About"]];
const $ = (id) => document.getElementById(id);
const page = $("page");
let token = read(KEY);
let state = null;
let shownFrame = null;
let frameUrl = null;

function read(key) { try { return localStorage.getItem(key); } catch { return null; } }
function keep(key, value) { try { value ? localStorage.setItem(key, value) : localStorage.removeItem(key); } catch { /* this tab only */ } }

function h(tag, props = {}, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (v === undefined || v === null || v === false) continue;
    if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "class") el.className = v;
    else if (k in el && k !== "list") el[k] = v;
    else el.setAttribute(k, v === true ? "" : v);
  }
  el.append(...children.flat().filter((c) => c !== null && c !== undefined && c !== false));
  return el;
}

// replaceChildren that leaves out null and false (it would print them).
function put(el, ...children) { el.replaceChildren(...children.flat().filter((c) => c !== null && c !== undefined && c !== false)); }

async function api(path, body) {
  const res = await fetch("/api/" + path, {
    method: body === undefined ? "GET" : "POST",
    headers: { Authorization: "Bearer " + token, ...(body === undefined ? {} : { "Content-Type": "application/json" }) },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const data = await res.json().catch(() => ({ error: "OpenSky gave no answer." }));
  if (res.status === 401) signedOut();
  if (!res.ok) throw new Error(data.error || "That did not work.");
  return data;
}

let toastTimer;
function toast(text, bad = false) {
  const t = $("toast");
  t.textContent = text; t.className = bad ? "bad" : ""; t.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { t.hidden = true; }, bad ? 7000 : 3000);
}
// Run an action from a button; its button waits, and a refusal is shown in words.
const act = (fn, done) => async (e) => {
  e?.preventDefault?.();
  const button = e?.submitter || (e?.currentTarget?.tagName === "BUTTON" ? e.currentTarget : null);
  if (button) button.disabled = true;
  try { await fn(); if (done) toast(done); } catch (err) { toast(err.message, true); } finally { if (button) button.disabled = false; }
};

const when = (t) => t ? new Date(t * 1000).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" }) : "";
const count = (n) => n.toLocaleString();
const STATUS = { done: ["Done", "good"], asked: ["Asked you", "warn"], running: ["Running", "good"], stopped: ["Stopped", "soft"],
  interrupted: ["Interrupted", "warn"], max_turns: ["Ran out of turns", "warn"], unverified: ["Not verified", "warn"], timeout: ["Timed out", "bad"],
  stuck: ["Stuck", "bad"], error: ["Failed", "bad"], blocked: ["Blocked", "warn"], budget: ["Limit reached", "warn"], refused: ["Refused", "warn"], skipped: ["Skipped", "soft"] };
const badge = (s) => h("span", { class: (STATUS[s] || ["", "soft"])[1] }, (STATUS[s] || [s])[0]);
const MODES = { "dry-run": "Dry run: plans and shows, clicks nothing", background: "Background: acts in the app, your pointer stays yours",
  drive: "Drive: uses your mouse and keyboard", guide: "Guide: shows you how, never clicks" };

/* ---------------------------------------------------------------- pages */
const views = {
  async home() {
    const input = h("input", { placeholder: "What should OpenSky do?", "aria-label": "Task", maxLength: 4000, autocomplete: "off" });
    const go = h("button", { class: "main", type: "submit" }, "Run");
    const stop = h("button", { class: "stop", type: "button", hidden: true, onclick: act(() => api("stop", {}), "Stopped") }, "Stop");
    const mode = h("select", { "aria-label": "Mode", hidden: true, onchange: act(() => api("mode", { mode: mode.value })) });
    const status = h("div", { class: "status" });
    const screen = h("div", { class: "screen" });
    const now = h("div");
    const recent = h("div");
    put(page, h("h1", {}, "Your AI. Your Desktop. Your Freedom."),
      h("form", { class: "ask", onsubmit: act(async () => { await api("run", { text: input.value }); input.value = ""; await poll(); }) }, input, go, stop),
      h("div", { class: "row" }, status, mode),
      h("div", { class: "live" }, screen, now), recent);
    let modesShown = "";
    live = () => {
      const c = state.client;
      go.hidden = state.busy; stop.hidden = !state.busy; input.disabled = state.busy;
      const dot = h("span", { class: "dot " + (state.question ? "wait" : c ? "on" : "") });
      status.replaceChildren(
        h("span", {}, dot, c ? `Connected to ${{ macos: "the Mac app", windows: "Windows", linux: "Linux" }[c.platform] || "a client"}${c.app ? `, ${c.app} only` : ""}` : "No client connected: tasks are dry runs"),
        h("span", {}, state.status === "Listening" ? "Ready" : state.status), h("span", {}, state.provider),
        h("span", { class: "num" }, `${count(state.today.tokens)}${state.today.limit ? " of " + count(state.today.limit) : ""} tokens today`));
      if (c && c.modes.join() !== modesShown) {
        modesShown = c.modes.join();
        mode.replaceChildren(...c.modes.map((m) => h("option", { value: m }, MODES[m] || m)));
      }
      mode.hidden = !c || c.modes.length < 2; mode.disabled = state.busy;
      if (c && document.activeElement !== mode) mode.value = c.mode;
      if (state.held) { screen.replaceChildren(h("p", {}, `The screen is not shared: ${state.held}.`)); shownFrame = null; }
      else if (state.frame === null) {
        screen.replaceChildren(h("p", {}, c ? "Waiting for the first picture of the screen." : "Run a task to see what OpenSky sees. To let it act, connect a client: the Mac app, or opensky-windows or opensky-linux with --stay --mode background."));
        shownFrame = null;
      } else if (shownFrame !== state.frame) { shownFrame = state.frame; showFrame(screen); }
      put(now, h("h2", {}, state.workflow ? `${state.workflow.name}: step ${Math.min(state.workflow.step + 1, state.workflow.steps)} of ${state.workflow.steps}` : state.task ? "Now" : "Latest actions"),
        state.task ? h("p", {}, state.task.title) : null,
        state.steps.length ? h("ul", { class: "list" }, state.steps.map((s) => h("li", {}, h("span", { class: "grow mono" }, s.detail),
          h("span", { class: "side" }, s.verdict === "deny" ? h("span", { class: "warn", title: s.reason }, "refused") : s.result))))
          : h("p", { class: "soft" }, "Each click and key shows up here as it happens."));
      put(recent, state.next.length ? h("h2", {}, "Coming up") : null,
        state.next.length ? h("ul", { class: "list" }, state.next.map((n) => h("li", {}, h("span", { class: "grow" }, n.name), h("span", { class: "side" }, when(n.due))))) : null,
        state.recent.length ? h("h2", {}, "Recent") : null, runList(state.recent));
    };
    if (state) live();
    input.focus();
  },

  async history() {
    const list = h("div");
    const search = h("input", { type: "search", placeholder: "Search tasks and results", "aria-label": "Search", oninput: () => { clearTimeout(search.t); search.t = setTimeout(load, 200); } });
    const load = async () => {
      const { runs } = await api("history?q=" + encodeURIComponent(search.value));
      put(list, runs.length ? runList(runs) : h("p", { class: "empty" }, search.value ? "Nothing matches." : "Tasks you run appear here with how they ended."));
    };
    put(page, h("h1", {}, "History"), h("p", { class: "lead" }, "What OpenSky ran and how it ended. Kept on this computer for 90 days."),
      h("div", { class: "row" }, search, h("button", { onclick: act(async () => {
        if (!confirm("Delete the whole history? This cannot be undone.")) return;
        await api("history/clear", {}); await load();
      }) }, "Clear history")), h("h2", {}), list);
    await load();
  },

  async workflows(edit) {
    const data = await api("workflows");
    if (edit !== undefined) return editWorkflow(edit, data);
    put(page, h("h1", {}, "Workflows"),
      h("p", { class: "lead" }, "Steps in plain words that run in order. Each one is checked on screen before the next starts, and asks before it sends, deletes or pays."),
      h("button", { class: "main", onclick: () => views.workflows({}) }, "New workflow"), h("h2", {}),
      data.workflows.length ? h("ul", { class: "list" }, data.workflows.map((w) => h("li", {},
        h("div", { class: "grow" }, h("strong", {}, w.name), h("div", { class: "small soft" },
          `${w.steps.length} ${w.steps.length === 1 ? "step" : "steps"}${w.next_due ? ", next " + when(w.next_due) : ""}`)),
        h("button", { class: "main", onclick: act(() => runWorkflow(w)) }, "Run"),
        h("button", { class: "plain", onclick: () => views.workflows(w) }, "Edit"))))
        : h("p", { class: "empty" }, "No workflows yet. Write one here, or open History and save a task that went well."),
      data.runs.length ? h("h2", {}, "Runs") : null,
      data.runs.length ? h("ul", { class: "list" }, data.runs.map((r) => h("li", {},
        h("div", { class: "grow" }, r.name, r.message ? h("div", { class: "small soft" }, r.message) : null),
        badge(r.status), h("span", { class: "side" }, `${r.trigger === "schedule" ? "scheduled, " : ""}${when(r.started)}`),
        ["running", "done", "skipped"].includes(r.status) ? null
          : h("button", { class: "plain", onclick: act(async () => { await api("workflows/resume", { id: r.id }); location.hash = "home"; }) }, `Continue from step ${r.step + 1}`)))) : null);
  },

  async permissions() {
    const data = await api("permissions");
    const WORDS = { normal: "Normal checks", ask: "Ask every time", block: "Blocked" };
    const set = (app, level) => act(async () => { await api("permissions", { app, level }); await views.permissions(); }, "Saved");
    const name = h("input", { placeholder: "App name, such as Slack or chrome", "aria-label": "App", list: "apps", maxLength: 256 });
    const level = h("select", { "aria-label": "Rule" }, ["ask", "block"].map((l) => h("option", { value: l }, WORDS[l])));
    const rules = Object.entries(data.rules);
    const missing = data.suggested.filter((s) => !(s in data.rules));
    put(page, h("h1", {}, "Permissions"),
      h("p", { class: "lead" }, "Blocked: OpenSky does nothing in the app, and no model sees the screen while it is in front. Ask every time: each click and key waits for your yes. Rules can only make OpenSky stricter."),
      h("form", { class: "row", onsubmit: act(async () => { await api("permissions", { app: name.value, level: level.value }); await views.permissions(); }, "Saved") },
        name, level, h("button", { class: "main" }, "Add rule")),
      h("datalist", { id: "apps" }, [...new Set([data.front, ...data.seen])].filter(Boolean).map((a) => h("option", { value: a }))),
      data.front ? h("p", { class: "hint" }, `In front now: ${data.front}`) : null, h("h2", {}),
      rules.length ? h("ul", { class: "list" }, rules.map(([app, l]) => h("li", {}, h("strong", { class: "grow" }, app), h("span", { class: l === "block" ? "bad" : "warn" }, WORDS[l]),
        h("button", { class: "plain", onclick: set(app, "normal") }, "Remove"))))
        : h("p", { class: "empty" }, "No rules. Every app gets the normal checks: OpenSky asks before sending, deleting, paying or entering a password."),
      missing.length ? h("h2", {}, "Password managers worth blocking") : null,
      missing.length ? h("div", { class: "row" }, missing.map((a) => h("button", { onclick: set(a, "block") }, `Block ${a}`))) : null);
  },

  async memory() {
    const data = await api("memory");
    const text = h("input", { placeholder: "I sign emails as Yawar", "aria-label": "Fact", maxLength: 300 });
    put(page, h("h1", {}, "Memory"),
      h("p", { class: "lead" }, "Facts OpenSky keeps in mind for every task. Only you can add them, here or by saying “remember that …”. They go to the model you use with each task."),
      h("form", { class: "row", onsubmit: act(async () => { await api("memory/add", { text: text.value }); await views.memory(); }, "Remembered") }, text, h("button", { class: "main" }, "Remember")),
      data.recall ? null : h("p", { class: "hint warn" }, "Memory is off in Settings, so these are not sent."), h("h2", {}),
      data.facts.length ? h("ul", { class: "list" }, data.facts.map((f) => h("li", {}, h("span", { class: "grow" }, f.text),
        h("button", { class: "plain", onclick: act(async () => { await api("memory/remove", { id: f.id }); await views.memory(); }, "Forgotten") }, "Forget"))))
        : h("p", { class: "empty" }, "Nothing remembered yet."));
  },

  async audit(before, older = []) {
    const data = await api("audit" + (before ? `?before=${before}` : ""));
    const rows = [...older, ...data.rows];
    put(page, h("h1", {}, "Audit log"),
      h("p", { class: "lead" }, "Every click, key and rule change, allowed or refused. Typed words are never stored, only how many there were."),
      h("p", { class: data.ok ? "good" : "bad" }, data.ok ? `The log is intact: ${data.message}` : data.message),
      rows.length ? h("ul", { class: "list" }, rows.map((r) => h("li", {}, h("span", { class: "side num" }, when(r.t)),
        h("div", { class: "grow" }, h("span", { class: "mono" }, r.detail), r.reason ? h("div", { class: "small soft" }, r.reason) : null),
        h("span", { class: "side" }, r.app), h("span", { class: r.verdict === "deny" || r.result.startsWith("failed") ? "warn" : "soft" }, r.kind === "dry-run" ? "dry run" : r.verdict === "deny" ? "refused" : r.result))))
        : h("p", { class: "empty" }, "Nothing yet."),
      data.rows.length === 100 ? h("button", { onclick: act(() => views.audit(data.rows.at(-1).n, rows)) }, "Show older") : null);
  },

  async settings() {
    const { values: v, pinned, keys, vendors, file } = await api("settings");
    const fields = {};
    const field = (key, title, hint, input) => {
      fields[key] = input; input.id = "set-" + key;
      if (pinned[key]) input.disabled = true;
      return [h("label", { htmlFor: input.id }, title), input, h("p", { class: "hint" }, pinned[key] ? `Set in ${pinned[key]}. Change it there.` : hint)];
    };
    const recall = h("input", { type: "checkbox", checked: v.recall });
    const form = h("form", { onsubmit: act(async () => {
      const read = { provider: (i) => i.value.trim(), decider: (i) => i.value.trim(), stt_language: (i) => i.value.trim(), recall: (i) => i.checked,
        fallback_providers: (i) => i.value.split("\n").map((s) => s.trim()).filter(Boolean),
        max_task_tokens: (i) => Number(i.value || 0), max_daily_tokens: (i) => Number(i.value || 0) };
      const changed = Object.fromEntries(Object.entries(fields).filter(([k]) => !pinned[k]).map(([k, i]) => [k, read[k](i)])
        .filter(([k, x]) => JSON.stringify(x) !== JSON.stringify(v[k])));
      if (!Object.keys(changed).length) return toast("Nothing changed");
      await api("settings", changed); await views.settings(); toast("Saved. The next task uses it.");
    }) },
      h("div", { class: "panel" }, h("h2", {}, "Models"),
        field("provider", "Model", `vendor:model. Vendors: ${vendors.join(", ")}.`, h("input", { value: v.provider })),
        field("fallback_providers", "If it fails, try", "One model per line. OpenSky moves on only when nothing of the turn has run. Your screen then goes to that company too.", h("textarea", { value: v.fallback_providers.join("\n"), rows: 2 })),
        field("decider", "Safety checker", "Judges risky actions. local works offline with no key.", h("input", { value: v.decider })),
        h("label", {}, "Keys"), Object.entries(keys).map(([vendor, k]) => h("p", { class: "hint" }, `${vendor}: `, k.found ? h("span", { class: "good" }, `found in ${k.env}`) : h("span", { class: "warn" }, `${k.env} is not set. Set it and restart OpenSky.`))),
        h("p", { class: "hint" }, "Keys are read from the environment and never saved by this page.")),
      h("div", { class: "panel" }, h("h2", {}, "Limits"),
        field("max_daily_tokens", "Tokens a day", "0 means no limit. OpenSky stops before the next step once it is reached. Safety checker calls are not counted.", h("input", { type: "number", min: 0, value: v.max_daily_tokens })),
        field("max_task_tokens", "Tokens a task", "0 means no limit.", h("input", { type: "number", min: 0, value: v.max_task_tokens }))),
      h("div", { class: "panel" }, h("h2", {}, "Language and memory"),
        field("stt_language", "Spoken language", "A code such as en, ur or fr. Empty: detect it.", h("input", { value: v.stt_language, maxLength: 10 })),
        field("recall", "Use memory", "Send your saved facts, and how a similar earlier task went, with each task.", recall)),
      h("button", { class: "main" }, "Save"), h("p", { class: "hint" }, `Saved in ${file}`));
    put(page, h("h1", {}, "Settings"), h("p", { class: "lead" }, "These apply from the next task."), form);
  },

  async about() {
    const { about: a } = await api("settings");
    put(page, h("h1", {}, a.name), h("p", { class: "lead" }, `${a.tagline} Version ${a.version}.`),
      h("h2", {}, "Developer"), h("p", {}, a.credit),
      h("ul", { class: "list" }, a.links.map(([n, u]) => h("li", {}, h("span", { class: "side" }, n), h("a", { class: "grow", href: u, target: "_blank", rel: "noreferrer" }, u.replace("https://", ""))))),
      h("h2", {}, "License"), h("p", {}, "MIT License."));
  },
};

function runList(runs) {
  return h("ul", { class: "list" }, runs.map((r) => h("li", {},
    h("div", { class: "grow" }, r.title, r.summary ? h("div", { class: "small soft" }, r.summary) : null),
    badge(r.status), h("span", { class: "side num" }, when(r.started)),
    r.status === "done" && r.provider !== "instant" ? h("button", { class: "plain", onclick: () => { location.hash = "workflows"; pendingEdit = { name: r.title.slice(0, 80), steps: [r.title] }; } }, "Save as workflow") : null)));
}

let pendingEdit;
function editWorkflow(w, data) {
  const name = h("input", { id: "wf-name", value: w.name || "", maxLength: 80, required: true });
  const steps = h("textarea", { id: "wf-steps", value: (w.steps || []).join("\n"), rows: 7, required: true, placeholder: "Open the Sales sheet in the browser\nFilter the rows to {month}\nCopy the total into a new note" });
  const retries = h("select", { id: "wf-retries" }, [0, 1, 2, 3].map((n) => h("option", { value: n, selected: n === (w.retries ?? 1) }, n === 0 ? "Do not try again" : `${n} more ${n === 1 ? "try" : "tries"}`)));
  const timed = h("input", { type: "checkbox", checked: !!w.schedule, onchange: () => { when_.hidden = !timed.checked; } });
  const at = h("input", { type: "time", value: w.schedule?.at || "09:00", "aria-label": "Time" });
  const days = data.days.map((d) => h("input", { type: "checkbox", value: d, checked: w.schedule ? w.schedule.days.includes(d) : !["sat", "sun"].includes(d) }));
  const when_ = h("div", { hidden: !w.schedule }, h("div", { class: "row" }, at, days.map((d) => h("label", { class: "inline" }, d, d.value[0].toUpperCase() + d.value.slice(1)))),
    h("p", { class: "hint" }, "Runs if OpenSky is open with a client connected and idle. If nobody answers a confirmation, the answer is no."));
  const blanks = h("div");
  const defaults = { ...(w.defaults || {}) };
  const drawBlanks = () => {
    const names = [...new Set([...steps.value.matchAll(/\{([A-Za-z][A-Za-z0-9_ ]{0,39})\}/g)].map((m) => m[1]))];
    blanks.replaceChildren(...names.flatMap((n) => [h("label", {}, `Usual value for ${n}`), h("input", { value: defaults[n] || "", oninput: (e) => { defaults[n] = e.target.value; } })]));
    blanks.names = names;
  };
  steps.addEventListener("input", drawBlanks); drawBlanks();
  put(page, h("h1", {}, w.id ? "Edit workflow" : "New workflow"),
    h("form", { onsubmit: act(async () => {
      const workflow = { name: name.value, steps: steps.value.split("\n"), retries: Number(retries.value),
        schedule: timed.checked ? { at: at.value, days: days.filter((d) => d.checked).map((d) => d.value) } : null,
        defaults: Object.fromEntries(blanks.names.filter((n) => defaults[n]).map((n) => [n, defaults[n]])) };
      await api("workflows/save", { id: w.id, workflow }); await views.workflows();
    }, "Saved") },
      h("label", { htmlFor: "wf-name" }, "Name"), name,
      h("label", { htmlFor: "wf-steps" }, "Steps, one per line"), steps,
      h("p", { class: "hint" }, "Write {month} or any name in braces for a value you fill in on each run."), blanks,
      h("label", { htmlFor: "wf-retries" }, "When a step does not finish"), retries,
      h("p", {}, h("label", { class: "inline" }, timed, "Run on a schedule")), when_,
      h("p", { class: "row" }, h("button", { class: "main" }, "Save"), h("button", { type: "button", onclick: () => views.workflows() }, "Cancel"),
        w.id ? h("button", { type: "button", class: "stop", onclick: act(async () => {
          if (!confirm(`Delete ${w.name}?`)) return;
          await api("workflows/remove", { id: w.id }); await views.workflows();
        }) }, "Delete") : null)));
  name.focus();
}

async function runWorkflow(w) {
  const params = {};
  for (const b of w.blanks) {
    const value = prompt(`${w.name}: ${b}`, w.defaults[b] || "");
    if (value === null) return;
    params[b] = value;
  }
  await api("workflows/run", { id: w.id, params });
  location.hash = "home";
}

/* ----------------------------------------------------------------- live */
let live = null;

async function picture(path) {
  const res = await fetch("/api/" + path, { headers: { Authorization: "Bearer " + token } });
  return res.status === 200 ? URL.createObjectURL(await res.blob()) : null;
}

async function showFrame(box) {
  const url = await picture("frame");
  if (!url) return;
  const img = h("img", { src: url, alt: "What OpenSky sees now" });
  await img.decode().catch(() => {});
  box.replaceChildren(img);
  if (frameUrl) URL.revokeObjectURL(frameUrl);
  frameUrl = url;
}

// The safety gate's reasons, for people.
function why(reason) {
  if (/^risk [\d.]+ >= /.test(reason)) return "this may send, delete, pay or enter a password";
  if (reason.startsWith("no usable risk score")) return "the safety checker gave no answer";
  if (reason === "the focused element is unknown") return "OpenSky cannot tell which field this goes into";
  return reason;
}

let asked = null;
function showQuestion(q) {
  const box = $("question");
  if (!q) { box.hidden = true; asked = null; document.title = "OpenSky Control Center"; return; }
  if (asked === q.id) { box.querySelector(".num").textContent = `${q.seconds} s`; return; }
  asked = q.id;
  const yes = h("button", { class: "main", disabled: true, onclick: act(() => api("answer", { id: q.id, approved: true })) }, "Approve");
  setTimeout(() => { yes.disabled = false; }, 800);  // a click already on its way never approves
  put(box, h("h2", {}, q.summary), h("p", {}, `${q.app ? `In ${q.app}. ` : ""}Why it asks: ${why(q.reason)}. No answer counts as no. `, h("span", { class: "num" }, `${q.seconds} s`)),
    h("div", { class: "row" }, yes, h("button", { onclick: act(() => api("answer", { id: q.id, approved: false })) }, "Decline"),
      h("button", { class: "stop", onclick: act(() => api("stop", {}), "Stopped") }, "Stop the task")));
  box.hidden = false;
  if (q.picture) picture("question.jpg").then((url) => {
    if (url && asked === q.id) box.querySelector("p").after(h("img", { src: url, alt: "The spot it wants to act on, marked on the screen", onload: () => URL.revokeObjectURL(url) }));
  });
  document.title = "OpenSky needs an answer";
}

async function poll() {
  if (!token) return;
  try {
    state = await api("state");
    showQuestion(state.question);
    live?.();
  } catch (err) {
    if (token && live) page.querySelector(".status")?.replaceChildren(h("span", { class: "bad" }, "OpenSky is not answering. Is it still running?"));
  }
}

function signedOut() {
  token = null; keep(KEY, null); live = null; $("nav").hidden = true; $("question").hidden = true;
  put(page, h("h1", {}, "Open this page from OpenSky"),
    h("p", { class: "lead" }, "Run opensky start, or press Enter in the terminal where OpenSky is running. It prints a link that signs you in once."));
}

async function route() {
  if (!token) return signedOut();
  const name = views[location.hash.slice(1)] ? location.hash.slice(1) : "home";
  $("nav").hidden = false;
  $("nav").replaceChildren(...PAGES.map(([id, title]) => h("a", { href: "#" + id, "aria-current": id === name ? "page" : null }, title)));
  live = null; shownFrame = null;
  const edit = name === "workflows" ? pendingEdit : undefined;
  pendingEdit = undefined;
  try { await views[name](edit); } catch (err) { if (token) put(page, h("h1", {}, "That did not load"), h("p", {}, err.message)); }
}

const code = new URLSearchParams(location.hash.slice(1)).get("code");
if (code) {
  history.replaceState(null, "", "/");
  try {
    const res = await fetch("/api/login", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ code }) });
    const data = await res.json();
    if (res.ok) { token = data.token; keep(KEY, token); } else if (!token) toast(data.error, true);
  } catch { toast("OpenSky is not answering.", true); }
}
addEventListener("hashchange", route);
await poll();
await route();
setInterval(poll, 1000);
