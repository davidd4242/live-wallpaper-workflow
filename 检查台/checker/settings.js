"use strict";

// 生图设置. The page never keeps a key: it hands what was typed to the service
// on this computer (`wallpaper.py studio`) and only reads back whether one is
// set. Opened by double-clicking, there is no service, so it says how to start it.
const GenSettings = (() => {
  const $ = id => document.getElementById(id);
  const dialog = $("genDialog"), names = ["updream", "tapnow", "api"];
  const SAVED = "已保存";
  let state = null, tab = null, polling = 0;
  // What the services answered since the page opened.
  const checked = {updream: null}, models = {}, projects = {list: null};
  const visit = {models: 0, projects: 0, check: 0};

  class ServiceError extends Error {
    constructor(code, message) { super(message); this.code = code; }
  }
  async function call(path, body) {
    let response;
    try {
      response = await fetch("/api/gen/" + path, body === undefined ? {cache: "no-store"} : {
        method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)
      });
    } catch { throw new ServiceError("OFFLINE", "本机服务没有回应，请确认终端中的 studio 仍在运行。"); }
    const data = await response.json().catch(() => null);
    if (!response.ok || !data) throw new ServiceError(data?.error?.code ?? "BAD_REPLY", data?.error?.message ?? `本机服务返回了错误（HTTP ${response.status}）。`);
    return data;
  }

  function say(text, kind = "") { $("genStatus").textContent = text; $("genStatus").dataset.kind = kind; }
  function mark(item, text, kind = "") { item.textContent = text; item.dataset.kind = kind; }
  // One button at a time shows that it is working, and reports its own failure.
  async function during(button, run) {
    if (button.getAttribute("aria-busy") === "true") return;
    button.setAttribute("aria-busy", "true");
    button.disabled = true;
    say("");
    try { await run(); } catch (error) { say(error.message, "error"); }
    button.removeAttribute("aria-busy");
    button.disabled = false;
    draw();
  }
  async function save(patch, quiet = false) {
    try {
      state = await call("config", patch);
      if (!quiet) say(SAVED);
      return true;
    } catch (error) { say(error.message, "error"); return false; } finally { draw(); }
  }

  // ---- what each source says about itself ----
  function connection(name) {
    if (!state) return ["", ""];
    if (name === "tapnow") return state.tapnow.connected ? ["已登录", "ok"] : state.tapnow.loginPending ? ["等待授权…", ""] : ["未登录", ""];
    if (name === "api") return !state.api.baseUrl ? ["未设置", ""] : state.api.hasKey ? ["已保存 Key", "ok"] : ["没有 Key", ""];
    const found = checked.updream;
    if (!found) return state.updream.resolvedPath ? ["未检查", ""] : ["未安装", ""];
    if (!found.installed) return ["未安装", "bad"];
    if (found.authenticated) return ["已登录", "ok"];
    return found.authenticated === false ? ["未登录", "bad"] : ["连接失败", "bad"];
  }

  function options(select, entries, value) {
    const rows = entries.map(([id, label]) => new Option(label, id, false, id === value));
    // A saved choice the service no longer lists stays visible.
    if (value && !entries.some(([id]) => id === value)) rows.unshift(new Option(value, value, true, true));
    if (!value) rows.unshift(new Option("请选择", "", true, true));
    select.replaceChildren(...rows);
    select.value = value;
  }

  function drawModels() {
    const saved = state[tab], list = models[tab], own = tab === "api";
    $("genModelText").hidden = !own;
    $("genModelPick").hidden = own;
    $("genResolutionField").hidden = false;
    if (own) {
      if (document.activeElement !== $("genModelName")) $("genModelName").value = saved.model;
      $("genModelNames").replaceChildren(...(list ?? []).map(model => new Option(model.id, model.id)));
    } else {
      // Parts need a clear background, so models that can give one come first.
      const rank = model => model.transparent === true ? 0 : 1;
      const ordered = [...list ?? []].sort((a, b) => rank(a) - rank(b));
      options($("genModel"), ordered.map(model => [model.id, model.name + (model.transparent ? "（透明背景）" : model.note ? `（${model.note}）` : "")]), saved.model);
      $("genModel").disabled = !list;
    }
    const model = list?.find(item => item.id === saved.model);
    const sizes = model?.resolutions?.length ? model.resolutions : ["1K", "2K", "4K"];
    options($("genResolution"), sizes.map(size => [size, size]), saved.resolution);
    const opaque = tab === "tapnow" || model?.transparent === false;
    $("genOpaque").hidden = !opaque;
    $("genOpaqueText").textContent = tab === "tapnow"
      ? "TapNow 目前不提供透明背景。生成的图要先去背，才能对位成图层。"
      : "这个模型不提供透明背景。生成的图要先去背，才能对位成图层。";
    $("genModelHint").textContent = own ? "填写接口支持的图片模型名称。接口要支持参考图（images/edits）和透明背景。"
      : list ? "" : tab === "tapnow" ? "登录之后会列出可用的模型。" : "登录之后会列出可用的模型和项目。";
  }

  function draw() {
    const online = !!state;
    $("genOffline").hidden = online;
    $("genOnline").hidden = !online;
    if (!online) return;
    for (const name of names) {
      const row = dialog.querySelector(`input[name=genProvider][value=${name}]`);
      row.checked = name === tab;
      mark(row.closest("label").querySelector(".gen-state"), ...connection(name));
      $("gen-" + name).hidden = name !== tab;
    }
    $("genModels").hidden = !tab;
    if (!tab) return;
    drawModels();

    const found = checked.updream, cli = state.updream;
    if (document.activeElement !== $("genCliPath")) $("genCliPath").value = cli.cliPath;
    $("genCliPath").placeholder = cli.resolvedPath ? "自动：" + cli.resolvedPath : "没有找到，请填写完整路径";
    const text = !found ? "" : !found.installed ? "没有找到 updream，请先安装。"
      : found.authenticated ? `updream ${found.version}，已登录。`
      : found.authenticated === false ? `updream ${found.version}，还没有登录。`
      : found.message || "现在连接不到 UPdream。";
    mark($("genCliState"), text, found ? found.authenticated ? "ok" : "bad" : "");
    $("genCliOld").hidden = !found?.outdated;
    $("genCliColor").hidden = !found?.colorActive;
    $("genProjectField").hidden = tab !== "updream";
    options($("genProject"), (projects.list ?? []).map(item => [item.id, item.name]), cli.projectId);
    // The name was saved with the number, for when the list cannot be read.
    const kept = $("genProject").selectedOptions[0];
    if (kept && kept.value && kept.textContent === cli.projectId && cli.projectName) kept.textContent = cli.projectName;
    $("genProject").disabled = !projects.list;

    const tapnow = state.tapnow;
    $("genTapnowLogin").hidden = tapnow.connected;
    $("genTapnowLogin").textContent = tapnow.loginPending ? "重新打开登录页" : "登录 TapNow";
    $("genTapnowLogout").hidden = !tapnow.connected;
    mark($("genTapnowState"), tapnow.connected ? "已登录 TapNow。" : tapnow.loginError || (tapnow.loginPending ? "请在新打开的页面中同意授权，完成后这里会自动更新。" : "还没有登录。"),
      tapnow.connected ? "ok" : tapnow.loginError ? "bad" : "");

    if (document.activeElement !== $("genBaseUrl")) $("genBaseUrl").value = state.api.baseUrl;
    $("genApiKey").placeholder = state.api.hasKey ? `已保存，末四位 ${state.api.keyHint}` : "粘贴 API Key";
    $("genApiKey").disabled = $("genApiSave").disabled = !state.api.baseUrl;
    $("genApiClear").hidden = !state.api.hasKey;
  }

  // ---- asking the services ----
  async function loadModels(name) {
    const mine = ++visit.models;
    const {models: list} = await call("models?provider=" + name);
    if (mine !== visit.models) return;
    models[name] = list;
    draw();
  }
  async function loadProjects() {
    const mine = ++visit.projects;
    const {projects: list} = await call("updream/projects");
    if (mine !== visit.projects) return;
    projects.list = list;
    draw();
  }
  async function useCheck(answer) {
    checked.updream = answer;
    draw();
    if (answer.authenticated) await Promise.all([loadProjects(), loadModels("updream")]);
  }
  async function checkUpdream() {
    const mine = ++visit.check;
    mark($("genCliState"), "正在检查…");
    const answer = await call("updream/check", {});
    if (mine === visit.check) await useCheck(answer);
  }
  async function look(name) {
    if (name === "updream" && !checked.updream) return during($("genCliCheck"), checkUpdream);
    if (name === "tapnow" && state.tapnow.connected && !models.tapnow) await loadModels("tapnow");
    if (name === "api" && state.api.baseUrl && state.api.hasKey && !models.api) await loadModels("api");
  }
  const lookQuietly = name => look(name).catch(error => say(error.message, "error"));

  async function choose(name) {
    tab = name;
    say("");
    draw();
    if (await save({provider: name})) await lookQuietly(name);
  }

  // ---- TapNow: the person signs in on TapNow's own page ----
  function trusted(address) {
    try {
      const url = new URL(address);
      return url.protocol === "https:" && (url.hostname === "tapnow.ai" || url.hostname.endsWith(".tapnow.ai"));
    } catch { return false; }
  }
  function watchLogin() {
    clearTimeout(polling);
    polling = setTimeout(async () => {
      if (!dialog.open) return;
      try { state = await call("state"); } catch (error) { say(error.message, "error"); return; }
      draw();
      if (state.tapnow.loginPending) watchLogin();
      else if (state.tapnow.connected) { say("TapNow 登录成功"); lookQuietly("tapnow"); }
    }, 1500);
  }
  $("genTapnowLogin").onclick = () => {
    // Opened by the press itself, before the answer, or the browser blocks it.
    const page = window.open("about:blank", "_blank");
    during($("genTapnowLogin"), async () => {
      try {
        const {authorizeUrl} = await call("tapnow/login", {});
        if (!trusted(authorizeUrl)) throw new ServiceError("BAD_URL", "登录地址不属于 TapNow，已停止。");
        if (!page) throw new ServiceError("POPUP", "浏览器拦截了登录页，请允许此页面打开新窗口后重试。");
        page.opener = null;
        page.location.replace(authorizeUrl);
        state = await call("state");
        watchLogin();
      } catch (error) { page?.close(); throw error; }
    });
  };
  $("genTapnowLogout").onclick = () => during($("genTapnowLogout"), async () => {
    state = await call("tapnow/logout", {});
    delete models.tapnow;
    say("已退出 TapNow");
  });

  // ---- UPdream ----
  $("genCliCheck").onclick = () => during($("genCliCheck"), checkUpdream);
  $("genCliPath").onchange = async event => {
    if (!await save({updream: {cliPath: event.target.value.trim()}})) return;
    checked.updream = null;
    await lookQuietly("updream");
  };
  function secret(input, button, send) {
    const go = () => {
      const apiKey = input.value.trim();
      if (!apiKey) return input.focus();
      input.value = "";
      during(button, () => send(apiKey));
    };
    button.onclick = go;
    input.onkeydown = event => { if (event.key === "Enter") { event.preventDefault(); go(); } };
  }
  secret($("genUpdreamKey"), $("genUpdreamLogin"), async apiKey => {
    const answer = await call("updream/login", {apiKey});
    if (answer.authenticated) say("UPdream 登录成功");
    else say(answer.message || "UPdream 没有接受这个 Key。", "error");
    await useCheck(answer);
  });
  $("genProject").onchange = event => {
    const item = projects.list?.find(entry => entry.id === event.target.value);
    if (item) save({updream: {projectId: item.id, projectName: item.name}});
  };

  // ---- own API ----
  $("genBaseUrl").onchange = async event => {
    delete models.api;
    const had = state.api.hasKey;
    if (await save({api: {baseUrl: event.target.value.trim()}}) && had && !state.api.hasKey) say("接口地址换了主机，旧的 Key 已清除，请重新填写。");
  };
  secret($("genApiKey"), $("genApiSave"), async apiKey => {
    state = await call("api/key", {apiKey});
    say("Key 已保存在本机");
  });
  $("genApiClear").onclick = () => during($("genApiClear"), async () => {
    state = await call("api/key", {apiKey: ""});
    delete models.api;
    say("Key 已清除");
  });
  $("genApiTest").onclick = () => during($("genApiTest"), async () => {
    const answer = await call("api/test", {});
    say(answer.message || (answer.ok ? "连接正常" : "连接失败"), answer.ok ? "" : "error");
    if (answer.ok) await loadModels("api");
  });

  // ---- model ----
  $("genModel").onchange = event => {
    const name = tab, model = models[name]?.find(item => item.id === event.target.value);
    if (!model) return;
    const patch = {model: model.id}, sizes = model.resolutions ?? [];
    if (sizes.length && !sizes.includes(state[name].resolution)) patch.resolution = sizes.includes("2K") ? "2K" : sizes[0];
    save({[name]: patch});
  };
  $("genModelName").onchange = event => save({api: {model: event.target.value.trim()}});
  $("genResolution").onchange = event => { if (event.target.value) save({[tab]: {resolution: event.target.value}}); };

  for (const row of dialog.querySelectorAll("input[name=genProvider]")) row.onchange = () => choose(row.value);
  for (const id of ["genModel", "genResolution", "genProject"]) Popup.selector($(id));
  $("genCopyCommand").onclick = async () => {
    try { await navigator.clipboard.writeText($("genCommand").textContent); say("已复制"); }
    catch { getSelection().selectAllChildren($("genCommand")); say("请按复制快捷键"); }
  };
  // Enter in a field keeps what was typed; it must not press the close button.
  dialog.addEventListener("keydown", event => {
    if (event.key !== "Enter" || event.isComposing || !event.target.matches("input")) return;
    event.preventDefault();
    if (event.target.type !== "password") event.target.blur();
  });
  dialog.addEventListener("close", () => {
    clearTimeout(polling);
    for (const input of dialog.querySelectorAll("input[type=password]")) input.value = "";
  });

  async function open() {
    say("");
    state = null;
    draw();
    dialog.showModal();
    if (!location.protocol.startsWith("http")) return;
    try { state = await call("state"); } catch { return; }
    tab = names.includes(state.provider) ? state.provider : null;
    draw();
    if (state.tapnow.loginPending) watchLogin();
    if (tab) lookQuietly(tab);
  }
  $("genSettings").onclick = open;
  return {open};
})();
