const $ = (id) => document.getElementById(id);
const jarvisToken = document.querySelector('meta[name="jarvis-token"]')?.content || "";

const examples = [
  "Riassumi le email",
  "Che impegni ho",
  "Crea una nota titolo: Spesa contenuto: Comprare il latte",
  "Ricordami di chiamare Marco domani",
  "Invia una email a mario@example.com oggetto: Ciao corpo: Ci sentiamo domani",
  "Elimina il file report.pdf"
];

const state = {
  sessions: [],
  activeId: null,
  messages: [],
  attachments: [],
  tools: [],
  logs: [],
  artifacts: [],
  notes: [],
  reminders: [],
  pending: [],
  tab: "activity",
  streaming: false,
  stopRequested: false,
  abort: null,
  stickToBottom: true,
  currentAssistant: null
};

function theme() {
  return localStorage.getItem("jarvis-theme") || "dark";
}

function applyTheme(next) {
  document.documentElement.dataset.theme = next;
  localStorage.setItem("jarvis-theme", next);
  const themeBtn = $("themeBtn");
  if (themeBtn) themeBtn.textContent = next === "dark" ? "Tema chiaro" : "Tema scuro";
  const meta = document.querySelector('meta[name="theme-color"]');
  if (meta) meta.setAttribute("content", next === "dark" ? "#000000" : "#f7f7f8");
}

function setStatus(kind, text) {
  const el = $("runStatus");
  el.className = "tag" + (kind ? " " + kind : "");
  el.textContent = text;
}

function addLog(kind, text) {
  state.logs.unshift({
    t: new Date().toLocaleTimeString("it-IT"),
    kind,
    text
  });
  if (state.tab === "logs") renderInspector();
}

function nearBottom(el) {
  return el.scrollHeight - el.scrollTop - el.clientHeight < 80;
}

function scrollLog(force) {
  const log = $("log");
  if (force || state.stickToBottom) log.scrollTop = log.scrollHeight;
  const jump = $("jumpLatest");
  if (jump) jump.classList.toggle("hidden", state.stickToBottom);
}

function visibleModels(models) {
  return (models || []).filter((item) => item.id !== "parser");
}

function hasVisibleModel() {
  const options = [...$("modelSelect").options];
  if (!options.length) return true;
  return options.some((option) => option.value && option.value !== "parser");
}

function renderEmpty() {
  const needsModel = !hasVisibleModel();
  $("log").innerHTML = `
    <div class="empty">
      <h2>Come posso aiutarti?</h2>
      <p>${needsModel
        ? "Aggiungi un modello in Impostazioni per conversare. Invio email e cancellazione file restano in attesa di conferma."
        : "Scrivi un messaggio oppure scegli un esempio. Invio email e cancellazione file restano in attesa di conferma."}</p>
      <div class="chips" id="chips"></div>
      ${needsModel ? `<div class="empty-actions"><button class="primary" type="button" id="emptySettings">Apri impostazioni</button></div>` : ""}
    </div>`;
  const chips = $("chips");
  examples.forEach((example) => {
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = example;
    button.addEventListener("click", () => {
      $("message").value = example;
      autosize();
      $("message").focus();
    });
    chips.appendChild(button);
  });
  const setup = $("emptySettings");
  if (setup) setup.addEventListener("click", () => $("settingsBtn").click());
}

function messageNode(item) {
  const wrap = document.createElement("article");
  wrap.className = "msg " + (item.role === "user" ? "user" : "assistant");
  const role = document.createElement("div");
  role.className = "role";
  role.textContent = item.role === "user" ? "Tu" : "J.A.R.V.I.S.";
  const bubble = document.createElement("div");
  bubble.className = "bubble md";
  if (item.role === "user") bubble.textContent = item.content;
  else bubble.innerHTML = JarvisMarkdown.render(item.content);
  wrap.append(role, bubble);
  return wrap;
}

function toolCard(tool, open, index) {
  const card = document.createElement("div");
  card.className = "tool-card";
  if (index != null) card.dataset.index = String(index);
  const args = JSON.stringify(tool.arguments || {}, null, 2);
  const result = tool.result || "";
  card.innerHTML = `
    <button type="button" data-toggle aria-expanded="${open ? "true" : "false"}">
      <span class="mono">${JarvisMarkdown.escapeHtml(tool.name || "tool")}</span>
      <span class="muted">${JarvisMarkdown.escapeHtml(tool.status || "done")}</span>
    </button>
    <div class="tool-body${open ? "" : " hidden"}">
      <div class="muted">Parametri</div>
      <div class="diff-grid">
        <pre>${JarvisMarkdown.escapeHtml(args)}</pre>
        <pre>${JarvisMarkdown.escapeHtml(result)}</pre>
      </div>
    </div>`;
  return card;
}

function pendingCard(action) {
  const card = document.createElement("article");
  card.className = "pending-card";
  card.dataset.id = String(action.id);
  const simulated = action.is_simulated !== false && action.mode !== "real";
  const title = action.action_type === "delete_file" ? "Conferma eliminazione" : "Conferma invio";
  card.innerHTML = `
    <div class="inner">
      <h3>${title}</h3>
      <p>${JarvisMarkdown.escapeHtml(action.summary || "")}</p>
      <p class="muted">Azione #${action.id} · ${JarvisMarkdown.escapeHtml(action.status || "pending")}</p>
    </div>`;
  const mode = document.createElement("p");
  mode.className = "action-mode " + (simulated ? "simulated" : "real");
  if (action.action_type === "delete_file") {
    mode.textContent = "Simulazione: nessun file verrà cancellato dal disco.";
  } else if (simulated) {
    mode.textContent = "Simulazione: l'email non uscirà da questo computer.";
  } else {
    mode.textContent = "Invio reale Gmail: confermando, il messaggio partirà davvero.";
  }
  card.appendChild(mode);
  if (action.status === "pending") {
    const actions = document.createElement("div");
    actions.className = "actions inner";
    const confirm = document.createElement("button");
    confirm.type = "button";
    confirm.className = "primary";
    confirm.textContent = "Conferma";
    const cancel = document.createElement("button");
    cancel.type = "button";
    cancel.className = "ghost";
    cancel.textContent = "Annulla";
    confirm.addEventListener("click", () => resolveAction(action.id, "confirm", card, confirm, cancel));
    cancel.addEventListener("click", () => resolveAction(action.id, "cancel", card, confirm, cancel));
    actions.append(confirm, cancel);
    card.appendChild(actions);
  }
  return card;
}

function renderThread() {
  const log = $("log");
  if (!state.messages.length && !state.tools.length && !state.pending.length && !state.streaming) {
    renderEmpty();
    return;
  }
  const col = document.createElement("div");
  col.className = "thread-col";
  state.messages.forEach((item) => col.appendChild(messageNode(item)));
  state.tools.forEach((tool, index) => col.appendChild(toolCard(tool, tool.open !== false, index)));
  state.pending.forEach((action) => col.appendChild(pendingCard(action)));
  if (state.streaming && !state.currentAssistant) {
    const status = document.createElement("p");
    status.className = "status-line";
    status.id = "liveStatus";
    status.textContent = "Sto pensando…";
    col.appendChild(status);
  }
  const jump = document.createElement("button");
  jump.type = "button";
  jump.className = "jump-latest" + (state.stickToBottom ? " hidden" : "");
  jump.id = "jumpLatest";
  jump.textContent = "Torna all'ultimo messaggio";
  jump.addEventListener("click", () => {
    state.stickToBottom = true;
    scrollLog(true);
  });
  col.appendChild(jump);
  log.innerHTML = "";
  log.appendChild(col);
  scrollLog();
}

function renderSessions() {
  const list = $("threadList");
  list.innerHTML = "";
  if (!state.sessions.length) {
    const empty = document.createElement("p");
    empty.className = "muted";
    empty.style.padding = "0 12px";
    empty.textContent = "Nessuna sessione trovata.";
    list.appendChild(empty);
    return;
  }
  state.sessions.forEach((session) => {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "thread" + (session.id === state.activeId ? " active" : "");
    button.innerHTML = `<strong>${JarvisMarkdown.escapeHtml(session.title)}</strong><span>${JarvisMarkdown.escapeHtml(session.preview || "Nessun messaggio")}</span>`;
    button.addEventListener("click", () => activateSession(session.id));
    list.appendChild(button);
  });
  const active = state.sessions.find((item) => item.id === state.activeId);
  $("sessionTitle").textContent = active ? active.title : "Nuova chat";
}

function renderAttachments() {
  $("attachRow").innerHTML = state.attachments.map((file, index) =>
    `<span class="attach-chip">${JarvisMarkdown.escapeHtml(file.name)} <button type="button" data-remove-attach="${index}" aria-label="Rimuovi allegato">×</button></span>`
  ).join("");
}

function renderInspector() {
  document.querySelectorAll("[data-tab]").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.tab === state.tab);
  });
  const body = $("inspectorBody");
  if (state.tab === "activity") {
    if (!state.tools.length && !state.pending.length) {
      body.innerHTML = `<div class="inspector-item muted">Nessun passo agente in questa sessione.</div>`;
      return;
    }
    body.innerHTML = "";
    state.tools.forEach((tool, index) => body.appendChild(toolCard(tool, tool.open !== false, index)));
    state.pending.forEach((action) => body.appendChild(pendingCard(action)));
    return;
  }
  if (state.tab === "artifacts") {
    if (!state.artifacts.length) {
      body.innerHTML = `<div class="inspector-item muted">Gli artefatti compariranno dopo una risposta.</div>`;
      return;
    }
    body.innerHTML = state.artifacts.map((item) =>
      `<article class="inspector-item md">${JarvisMarkdown.render(item)}</article>`
    ).join("");
    return;
  }
  if (state.tab === "context") {
    const notes = state.notes.map((note) => `<div class="inspector-item"><strong>${JarvisMarkdown.escapeHtml(note.title)}</strong><p class="muted">${JarvisMarkdown.escapeHtml(note.content)}</p></div>`).join("");
    const reminders = state.reminders.map((item) => `<div class="inspector-item"><strong>${JarvisMarkdown.escapeHtml(item.text)}</strong><p class="muted">${JarvisMarkdown.escapeHtml(item.due_date)}</p></div>`).join("");
    body.innerHTML = (notes || `<div class="inspector-item muted">Nessuna nota.</div>`) + (reminders || `<div class="inspector-item muted">Nessun promemoria.</div>`);
    return;
  }
  body.innerHTML = state.logs.map((log) =>
    `<div class="inspector-item"><div class="muted mono">${log.t} · ${log.kind}</div><div>${JarvisMarkdown.escapeHtml(log.text)}</div></div>`
  ).join("") || `<div class="inspector-item muted">Nessun evento ancora.</div>`;
}

function renderAll() {
  renderSessions();
  renderThread();
  renderAttachments();
  renderInspector();
}

function badgeText(model) {
  if (!model || model.id === "parser") {
    return hasVisibleModel() ? "Scegli un modello" : "Configura un modello";
  }
  const tools = model.supports_tools === false
    ? "solo chat"
    : (model.supports_tools === "unknown" ? "tool da verificare" : "tool");
  const availability = model.available === false ? " · non disponibile" : "";
  return model.label + " · " + tools + availability;
}

async function loadModels() {
  try {
    const response = await fetch("/api/models");
    if (!response.ok) throw new Error("models");
    let data = await response.json();
    let models = visibleModels(data.models);
    if (data.selected === "parser" && models.length) {
      const preferred = models.find((item) => item.available !== false) || models[0];
      const putResponse = await fetch("/api/models/selected", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ id: preferred.id })
      });
      if (putResponse.ok) {
        data = await putResponse.json();
        models = visibleModels(data.models);
      }
    }
    $("modelSelect").innerHTML = "";
    if (!models.length) {
      const option = document.createElement("option");
      option.value = "";
      option.textContent = "Nessun modello";
      option.disabled = true;
      option.selected = true;
      $("modelSelect").appendChild(option);
    } else {
      models.forEach((item) => {
        const option = document.createElement("option");
        option.value = item.id;
        option.textContent = item.label + (item.available === false ? " (non disponibile)" : "");
        $("modelSelect").appendChild(option);
      });
      if (models.some((item) => item.id === data.selected)) {
        $("modelSelect").value = data.selected;
      }
    }
    const current = models.find((item) => item.id === data.selected);
    $("mode").textContent = badgeText(current);
    if (!state.messages.length && !state.tools.length && !state.pending.length && !state.streaming) {
      renderEmpty();
    }
  } catch (error) {
    $("mode").textContent = "Offline";
    setStatus("err", "Offline");
  }
}

async function loadSessions(query) {
  const url = query ? "/api/chat/sessions?q=" + encodeURIComponent(query) : "/api/chat/sessions";
  const response = await fetch(url);
  const data = await response.json();
  state.sessions = data.sessions || [];
  state.activeId = data.active_id;
  renderSessions();
}

async function loadHistory() {
  const response = await fetch("/api/chat/history");
  const data = await response.json();
  state.messages = data.messages || [];
  state.activeId = data.session_id || state.activeId;
  state.artifacts = state.messages.filter((item) => item.role === "assistant").map((item) => item.content).slice(-3);
  renderThread();
  renderInspector();
}

async function loadPending() {
  try {
    const response = await fetch("/api/actions?status=pending");
    const data = await response.json();
    state.pending = data.actions || [];
    renderThread();
    renderInspector();
  } catch (error) {
    addLog("error", "Non riesco a leggere le azioni in attesa.");
  }
}

async function loadContext() {
  try {
    const [notes, reminders] = await Promise.all([
      fetch("/api/notes").then((res) => res.json()),
      fetch("/api/reminders").then((res) => res.json())
    ]);
    state.notes = notes.notes || [];
    state.reminders = reminders.reminders || [];
    if (state.tab === "context") renderInspector();
  } catch (error) {
    addLog("error", "Contesto non disponibile.");
  }
}

async function activateSession(id) {
  if (state.streaming) {
    setStatus("run", "Attendi la fine o premi Stop");
    return;
  }
  const response = await fetch("/api/chat/sessions/" + id + "/activate", { method: "PUT" });
  if (!response.ok) return;
  const data = await response.json();
  state.activeId = data.active_id;
  state.messages = data.messages || [];
  state.tools = [];
  state.logs = [];
  state.artifacts = state.messages.filter((item) => item.role === "assistant").map((item) => item.content).slice(-3);
  closeDrawers();
  setStatus("", "Pronto");
  await loadSessions($("sessionSearch").value.trim());
  await loadPending();
  renderAll();
}

async function newChat() {
  if (state.streaming) {
    setStatus("run", "Attendi la fine o premi Stop");
    return;
  }
  const active = state.sessions.find((item) => item.id === state.activeId);
  if (active && !state.messages.length && !active.preview) {
    closeDrawers();
    $("message").focus();
    return;
  }
  const response = await fetch("/api/chat/sessions", { method: "POST" });
  if (!response.ok) return;
  state.messages = [];
  state.tools = [];
  state.logs = [];
  state.artifacts = [];
  state.pending = [];
  closeDrawers();
  setStatus("", "Pronto");
  await loadSessions();
  renderAll();
  $("message").focus();
}

function parseSseBlock(block) {
  let eventName = "message";
  let dataLine = "";
  block.split("\n").forEach((line) => {
    if (line.startsWith("event:")) eventName = line.slice(6).trim();
    else if (line.startsWith("data:")) dataLine = line.slice(5).trim();
  });
  if (!dataLine) return { event: eventName, data: null };
  try {
    return { event: eventName, data: JSON.parse(dataLine) };
  } catch (error) {
    return { event: eventName, data: null };
  }
}

function ensureAssistant() {
  if (!state.currentAssistant) {
    state.currentAssistant = { role: "assistant", content: "" };
    state.messages.push(state.currentAssistant);
  }
  return state.currentAssistant;
}

async function consumeChatStream(response) {
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  while (true) {
        if (state.stopRequested) {
          await reader.cancel();
          break;
        }
        const { done, value } = await reader.read();
        if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const chunks = buffer.split("\n\n");
    buffer = chunks.pop() || "";
    for (const chunk of chunks) {
      if (!chunk.trim()) continue;
      const { event, data } = parseSseBlock(chunk);
      addLog(event, data ? JSON.stringify(data).slice(0, 180) : "");
      if (event === "status" && data) {
        if (data.phase === "thinking") setStatus("run", "Sto pensando");
        else if (data.phase === "streaming") setStatus("run", "Sto scrivendo");
        else if (data.phase === "tool") {
          setStatus("run", "Tool: " + (data.tool || "in corso"));
          state.tools.push({ name: data.tool, status: "running", arguments: {}, result: "", open: true });
        }
        const live = $("liveStatus");
        if (live) live.textContent = $("runStatus").textContent;
      } else if (event === "delta" && data && data.text) {
        ensureAssistant().content += data.text;
        renderThread();
      } else if (event === "tool" && data) {
        const running = [...state.tools].reverse().find((item) => item.name === data.name && item.status === "running");
        if (running) Object.assign(running, data, { open: true });
        else state.tools.push(Object.assign({ open: true }, data));
        renderThread();
        renderInspector();
      } else if (event === "pending_action" && data) {
        await loadPending();
      } else if (event === "error") {
        const message = (data && data.message) || "Errore durante lo streaming.";
        ensureAssistant().content += (ensureAssistant().content ? "\n" : "") + message;
        setStatus("err", "Errore");
        renderThread();
      } else if (event === "done") {
        if (data && data.reply && state.currentAssistant && !state.currentAssistant.content) {
          state.currentAssistant.content = data.reply;
        }
        await loadModels();
      }
    }
  }
}

async function resolveAction(id, kind, card, confirm, cancel) {
  confirm.disabled = true;
  cancel.disabled = true;
  try {
    const response = await fetch("/api/actions/" + id + "/" + kind, {
      method: "POST",
      headers: { "X-Jarvis-Token": jarvisToken }
    });
    const data = await response.json();
    if (!response.ok) {
      confirm.disabled = false;
      cancel.disabled = false;
      addLog("error", data.detail || "Azione non aggiornata.");
      return;
    }
    state.pending = state.pending.filter((item) => item.id !== id);
    const resolved = kind === "cancel" ? "cancelled" : "done";
    state.tools.forEach((tool) => {
      if (tool.status === "pending") {
        tool.status = resolved;
        tool.result = data.log || (kind === "cancel" ? "Azione annullata." : "Azione eseguita.");
      }
    });
    state.messages.push({ role: "assistant", content: data.log || "Azione aggiornata." });
    renderAll();
    await loadContext();
  } catch (error) {
    confirm.disabled = false;
    cancel.disabled = false;
    addLog("error", "Errore di rete durante la conferma.");
  }
}

function composeMessage() {
  const text = $("message").value.trim();
  if (!state.attachments.length) return text;
  const context = state.attachments.map((file) => `Allegato ${file.name}:\n${file.content}`).join("\n\n");
  return (context + "\n\n" + text).slice(0, 4000);
}

function autosize() {
  const input = $("message");
  input.style.height = "auto";
  input.style.height = Math.min(input.scrollHeight, 180) + "px";
  $("charCount").textContent = input.value.length + "/4000";
}

function setStreaming(on) {
  state.streaming = on;
  $("sendBtn").classList.toggle("hidden", on);
  $("stopBtn").classList.toggle("hidden", !on);
  $("message").disabled = on;
  $("newChat").disabled = on;
  $("modelSelect").disabled = on;
}

async function sendMessage(event) {
  event.preventDefault();
  const message = composeMessage();
  if (!message || state.streaming) return;
  state.messages.push({ role: "user", content: message });
  state.currentAssistant = null;
  $("message").value = "";
  state.attachments = [];
  autosize();
  renderAttachments();
  setStreaming(true);
  setStatus("run", "Sto pensando");
  state.stopRequested = false;
  renderThread();
  state.abort = new AbortController();
  let aborted = false;
  try {
    const response = await fetch("/api/chat/stream", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message }),
      signal: state.abort.signal
    });
    if (!response.ok) {
      const data = await response.json().catch(() => ({}));
      state.messages.push({ role: "assistant", content: data.detail || "Richiesta non valida." });
      setStatus("err", "Errore");
    } else {
      await consumeChatStream(response);
      if (state.stopRequested) {
        aborted = true;
        if (state.currentAssistant && state.currentAssistant.content && !state.currentAssistant.content.includes("Generazione interrotta.")) {
          state.currentAssistant.content += "\n\nGenerazione interrotta.";
        } else if (!state.currentAssistant) {
          state.messages.push({ role: "assistant", content: "Generazione interrotta." });
        }
        setStatus("", "Interrotto");
      } else if ($("runStatus").textContent !== "Errore") {
        setStatus("ok", "Completato");
      }
    }
  } catch (error) {
    if (error.name === "AbortError") {
      aborted = true;
      if (state.currentAssistant && state.currentAssistant.content) {
        state.currentAssistant.content += "\n\nGenerazione interrotta.";
      } else {
        state.messages.push({ role: "assistant", content: "Generazione interrotta." });
      }
      setStatus("", "Interrotto");
    } else {
      state.messages.push({ role: "assistant", content: "Il server non risponde. Controlla che Uvicorn sia avviato." });
      setStatus("err", "Errore");
    }
  } finally {
    state.currentAssistant = null;
    state.abort = null;
    setStreaming(false);
    const last = [...state.messages].reverse().find((item) => item.role === "assistant");
    if (last) state.artifacts = [last.content, ...state.artifacts].slice(0, 5);
    await loadSessions();
    if (!aborted) await loadHistory();
    else renderThread();
    await loadPending();
    await loadContext();
    $("message").focus();
  }
}

function reachStatusText(reachable) {
  if (reachable === true) return "raggiungibile";
  if (reachable === false) return "non raggiungibile";
  return "";
}

function providerStatusText(provider) {
  if (provider.configured) {
    const hint = provider.hint ? " · " + provider.hint : "";
    return "configurata" + hint;
  }
  return "mancante";
}

async function loadSettings() {
  $("settingsProviders").innerHTML = `<p class="muted">Caricamento impostazioni…</p>`;
  const response = await fetch("/api/settings");
  const data = await response.json();
  $("ollamaHost").value = data.ollama_host || "http://127.0.0.1:11434";
  $("ollamaHost").placeholder = "http://127.0.0.1:11434";
  $("localBaseUrl").placeholder = "http://127.0.0.1:1234/v1";
  $("localBaseUrl").value = data.local_llm_base_url || "";
  const ollamaRow = (data.providers || []).find((provider) => provider.id === "ollama");
  const compatRow = (data.providers || []).find((provider) => provider.id === "compat");
  $("ollamaReachStatus").textContent = reachStatusText(data.ollama_reachable ?? (ollamaRow && ollamaRow.reachable));
  $("compatReachStatus").textContent = reachStatusText(data.compat_reachable ?? (compatRow && compatRow.reachable));
  $("settingsProviders").innerHTML = "";
  (data.providers || []).filter((provider) => provider.kind === "cloud").forEach((provider) => {
    const row = document.createElement("div");
    row.className = "settings-provider";
    const title = document.createElement("strong");
    title.textContent = provider.label;
    const status = document.createElement("span");
    status.className = "status";
    status.textContent = providerStatusText(provider);
    const keyInput = document.createElement("input");
    keyInput.type = "password";
    keyInput.placeholder = "Nuova chiave API";
    keyInput.autocomplete = "off";
    const actions = document.createElement("div");
    actions.className = "provider-actions";
    const saveBtn = document.createElement("button");
    saveBtn.type = "button";
    saveBtn.className = "save-key";
    saveBtn.textContent = "Salva";
    const removeBtn = document.createElement("button");
    removeBtn.type = "button";
    removeBtn.className = "ghost";
    removeBtn.textContent = "Rimuovi";
    saveBtn.addEventListener("click", async () => {
      const apiKey = keyInput.value.trim();
      if (!apiKey) return;
      saveBtn.disabled = true;
      removeBtn.disabled = true;
      try {
        const putResponse = await fetch("/api/settings/providers/" + provider.id, {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ api_key: apiKey })
        });
        if (!putResponse.ok) {
          const err = await putResponse.json().catch(() => ({}));
          alert(err.detail || "Salvataggio non riuscito.");
          return;
        }
        keyInput.value = "";
        await loadSettings();
        await loadModels();
      } catch (error) {
        alert("Errore di rete durante il salvataggio.");
      } finally {
        saveBtn.disabled = false;
        removeBtn.disabled = false;
      }
    });
    removeBtn.addEventListener("click", async () => {
      saveBtn.disabled = true;
      removeBtn.disabled = true;
      try {
        await fetch("/api/settings/providers/" + provider.id, { method: "DELETE" });
        await loadSettings();
        await loadModels();
      } catch (error) {
        alert("Errore di rete durante la rimozione.");
      } finally {
        saveBtn.disabled = false;
        removeBtn.disabled = false;
      }
    });
    actions.append(saveBtn, removeBtn);
    row.append(title, status, keyInput, actions);
    $("settingsProviders").appendChild(row);
  });
}

function isMobile() {
  return window.matchMedia("(max-width: 980px)").matches;
}

function closeDrawers() {
  $("sidebar").classList.remove("open");
  $("inspector").classList.remove("open");
  $("backdrop").classList.remove("open");
}

function toggleDrawer(which) {
  const panel = $(which);
  const alreadyOpen = panel.classList.contains("open");
  closeDrawers();
  if (!alreadyOpen) {
    panel.classList.add("open");
    $("backdrop").classList.add("open");
  }
}

function toggleToolCard(event) {
  const toggle = event.target.closest("[data-toggle]");
  if (!toggle) return;
  const card = toggle.closest(".tool-card");
  const body = card && card.querySelector(".tool-body");
  if (!body) return;
  const hidden = body.classList.toggle("hidden");
  toggle.setAttribute("aria-expanded", hidden ? "false" : "true");
  const index = Number(card.dataset.index);
  if (!Number.isNaN(index) && state.tools[index]) state.tools[index].open = !hidden;
}

function bindUi() {
  $("composer").addEventListener("submit", sendMessage);
  $("message").addEventListener("input", autosize);
  $("message").addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      $("composer").requestSubmit();
    }
  });
  $("stopBtn").addEventListener("click", () => {
    state.stopRequested = true;
    if (state.abort) state.abort.abort();
  });
  $("newChat").addEventListener("click", newChat);
  $("sessionSearch").addEventListener("input", () => loadSessions($("sessionSearch").value.trim()));
  $("themeBtn").addEventListener("click", () => applyTheme(theme() === "dark" ? "light" : "dark"));
  $("attachBtn").addEventListener("click", () => $("attachInput").click());
  $("attachInput").addEventListener("change", async () => {
    const files = Array.from($("attachInput").files || []);
    for (const file of files) {
      const content = await file.text();
      state.attachments.push({ name: file.name, content: content.slice(0, 1500) });
    }
    $("attachInput").value = "";
    renderAttachments();
  });
  $("attachRow").addEventListener("click", (event) => {
    const idx = event.target.dataset.removeAttach;
    if (idx == null) return;
    state.attachments.splice(Number(idx), 1);
    renderAttachments();
  });
  $("modelSelect").addEventListener("change", async () => {
    const id = $("modelSelect").value;
    if (!id || id === "parser") return;
    await fetch("/api/models/selected", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ id })
    });
    await loadModels();
  });
  $("modeSelect").addEventListener("change", () => {
    $("sessionMeta").textContent = $("modeSelect").value === "agent"
      ? "Modalità agente: i tool sicuri partono da soli, quelli sensibili chiedono conferma."
      : "Modalità chat: stessa pipeline, con priorità alla risposta testuale.";
  });
  $("log").addEventListener("scroll", () => {
    state.stickToBottom = nearBottom($("log"));
    const jump = $("jumpLatest");
    if (jump) jump.classList.toggle("hidden", state.stickToBottom);
  });
  $("log").addEventListener("click", async (event) => {
    const copy = event.target.closest("[data-copy]");
    if (copy) {
      const figure = copy.closest(".code-block");
      await navigator.clipboard.writeText(decodeURIComponent(figure.dataset.code || ""));
      copy.textContent = "Copiato";
      setTimeout(() => { copy.textContent = "Copia"; }, 1200);
      return;
    }
    toggleToolCard(event);
  });
  $("inspectorBody").addEventListener("click", (event) => {
    toggleToolCard(event);
  });
  document.querySelectorAll("[data-tab]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.tab = btn.dataset.tab;
      renderInspector();
    });
  });
  $("settingsBtn").addEventListener("click", async () => {
    $("settingsDialog").showModal();
    $("settingsDialog").scrollTop = 0;
    try {
      await loadSettings();
      $("settingsDialog").scrollTop = 0;
      $("settingsForm").scrollTop = 0;
    } catch (error) {
      $("settingsDialog").close();
      alert("Non riesco a caricare le impostazioni.");
    }
  });
  $("settingsForm").addEventListener("submit", async (event) => {
    const action = event.submitter && event.submitter.value;
    if (action !== "save") return;
    event.preventDefault();
    const host = $("ollamaHost").value.trim() || "http://127.0.0.1:11434";
    const baseUrl = $("localBaseUrl").value.trim();
    try {
      const ollamaResponse = await fetch("/api/settings/providers/ollama", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ host })
      });
      if (!ollamaResponse.ok) {
        const err = await ollamaResponse.json().catch(() => ({}));
        alert(err.detail || "Host Ollama non valido.");
        return;
      }
      if (baseUrl) {
        const compatResponse = await fetch("/api/settings/providers/compat", {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ base_url: baseUrl })
        });
        if (!compatResponse.ok) {
          const err = await compatResponse.json().catch(() => ({}));
          alert(err.detail || "URL locale non valido.");
          return;
        }
      }
      await loadSettings();
      await loadModels();
    } catch (error) {
      alert("Errore di rete durante il salvataggio.");
    }
  });
  $("collapseSidebar").addEventListener("click", () => {
    if (isMobile()) closeDrawers();
    else $("app").classList.add("sidebar-collapsed");
  });
  $("collapseInspector").addEventListener("click", () => {
    if (isMobile()) closeDrawers();
    else $("app").classList.add("inspector-collapsed");
  });
  $("toggleSidebar").addEventListener("click", () => $("app").classList.toggle("sidebar-collapsed"));
  $("toggleInspector").addEventListener("click", () => $("app").classList.toggle("inspector-collapsed"));
  $("openSidebar").addEventListener("click", () => toggleDrawer("sidebar"));
  $("openInspector").addEventListener("click", () => toggleDrawer("inspector"));
  $("backdrop").addEventListener("click", closeDrawers);
  document.addEventListener("keydown", (event) => {
    const meta = event.ctrlKey || event.metaKey;
    if (meta && event.key.toLowerCase() === "k") {
      event.preventDefault();
      $("sessionSearch").focus();
    } else if (meta && event.key.toLowerCase() === "n") {
      event.preventDefault();
      newChat();
    } else if (meta && event.key.toLowerCase() === "b") {
      event.preventDefault();
      $("app").classList.toggle("sidebar-collapsed");
    } else if (event.key === "Escape") {
      if (state.streaming && state.abort) {
        state.stopRequested = true;
        state.abort.abort();
      }
      else closeDrawers();
    } else if (event.key === "/" && document.activeElement !== $("message") && document.activeElement.tagName !== "INPUT") {
      event.preventDefault();
      $("message").focus();
    }
  });
}

applyTheme(theme());
bindUi();
(async () => {
  await loadModels();
  await loadSessions();
  await loadHistory();
  await loadPending();
  await loadContext();
  renderInspector();
})();
