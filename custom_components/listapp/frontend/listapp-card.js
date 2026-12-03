/*
 * Listapp-kort för Home Assistant.
 *
 * Visar en eller flera handlingslistor och att göra-listor från Listapp-integrationen med flikar för
 * att byta lista, ett fält för att lägga till varor, avbockning med ett tryck och
 * en knapp som tar bort allt avbockat. Kortet använder bara HA:s vanliga
 * att göra-API (todo/item/subscribe och todo-tjänsterna).
 *
 * Konfiguration (alla fält valfria):
 *   type: custom:listapp-card
 *   title: Handla
 *   entities: [todo.listapp_coop, todo.listapp_hemma]   # standard: alla Listapp-listor
 *   show_completed: true
 */

const VERSION = "0.2.2";

// Väntetid före nytt försök när prenumerationen misslyckas (ms), dubblas upp till taket.
const RETRY_MIN = 2000;
const RETRY_MAX = 30000;

const TEXT = {
  sv: {
    add: "Lägg till vara",
    addTask: "Lägg till uppgift",
    addButton: "Lägg till",
    clear: "Ta bort avbockade",
    done: "Avbockade",
    empty: "Listan är tom.",
    noLists: "Hittade inga Listapp-listor. Lägg till integrationen och välj listor först.",
    unavailable: "Listan är inte tillgänglig.",
    error: "Det gick inte att spara.",
    remove: "Ta bort",
  },
  en: {
    add: "Add item",
    addTask: "Add task",
    addButton: "Add",
    clear: "Remove checked",
    done: "Checked",
    empty: "The list is empty.",
    noLists: "No Listapp lists found. Add the integration and choose lists first.",
    unavailable: "The list is unavailable.",
    error: "Could not save.",
    remove: "Remove",
  },
};

function listappEntities(hass) {
  return Object.keys(hass.states)
    .filter((id) => id.startsWith("todo.") && hass.entities?.[id]?.platform === "listapp")
    .sort((a, b) => friendly(hass, a).localeCompare(friendly(hass, b)));
}

function friendly(hass, entityId) {
  const state = hass.states[entityId];
  const name = state?.attributes?.friendly_name ?? entityId;
  // Enhetsnamnet "Listapp (e-post)" står först; i kortet räcker listans namn.
  return name.replace(/^Listapp( \([^)]*\))? /, "");
}

function escapeHtml(value) {
  return String(value ?? "").replace(
    /[&<>"']/g,
    (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c],
  );
}

class ListappCard extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._items = [];
    this._active = null;
    this._subscribed = null;
    this._unsub = null;
    this._error = "";
    this._draft = "";
    this._retryTimer = null;
    this._retryDelay = RETRY_MIN;
    this._wasAvailable = false;
  }

  static getStubConfig() {
    return { title: "Handla" };
  }

  setConfig(config) {
    if (config.entities && !Array.isArray(config.entities)) {
      throw new Error("entities måste vara en lista");
    }
    this._config = { show_completed: true, ...config };
    this._render();
  }

  getCardSize() {
    return 2 + Math.min(this._items.length, 8);
  }

  getGridOptions() {
    return { columns: 12, min_columns: 6, rows: "auto" };
  }

  set hass(hass) {
    const first = !this._hass;
    this._hass = hass;
    const entities = this._entities();
    if (!this._active || !entities.includes(this._active)) {
      this._active = entities[0] ?? null;
    }
    // Efter en omstart eller omladdning av integrationen försvinner listan en stund.
    // Prenumerationen på den gamla entiteten tystnar då, så börja om när den är tillbaka.
    const available = this._isAvailable();
    const cameBack = available && !this._wasAvailable;
    this._wasAvailable = available;
    if (cameBack && !first) this._resubscribe();
    else this._subscribe();
    if (first || cameBack || !available) this._render();
    else this._renderHeader();
  }

  connectedCallback() {
    this._subscribe();
    document.addEventListener("visibilitychange", this._onVisible);
  }

  disconnectedCallback() {
    document.removeEventListener("visibilitychange", this._onVisible);
    this._unsubscribe();
  }

  // När fliken eller appen visas igen efter att ha legat i bakgrunden hämtas listan på nytt,
  // ifall uppdateringar har missats medan anslutningen sov.
  _onVisible = () => {
    if (document.visibilityState === "visible") this._resubscribe();
  };

  _isAvailable() {
    const state = this._active ? this._hass?.states?.[this._active]?.state : undefined;
    return state !== undefined && state !== "unavailable";
  }

  _resubscribe() {
    this._unsubscribe();
    this._subscribe();
  }

  get _t() {
    const lang = (this._hass?.locale?.language ?? this._hass?.language ?? "en").slice(0, 2);
    return TEXT[lang] ?? TEXT.en;
  }

  _entities() {
    if (!this._hass) return [];
    if (this._config?.entities?.length) {
      return this._config.entities.filter((id) => id in this._hass.states);
    }
    return listappEntities(this._hass);
  }

  _unsubscribe() {
    clearTimeout(this._retryTimer);
    this._retryTimer = null;
    if (this._unsub) {
      this._unsub.then((unsub) => unsub()).catch(() => {});
    }
    this._unsub = null;
    this._subscribed = null;
  }

  _subscribe() {
    if (!this._hass || !this.isConnected) return;
    if (this._subscribed === this._active) return;
    // Ett nytt försök är redan planerat; vänta på det i stället för att försöka vid varje uppdatering.
    if (this._retryTimer && this._retryFor === this._active) return;
    this._unsubscribe();
    this._items = [];
    if (!this._active) {
      this._render();
      return;
    }
    const entityId = this._active;
    this._subscribed = entityId;
    const unsub = this._hass.connection.subscribeMessage(
      (msg) => {
        if (this._subscribed !== entityId) return;
        this._retryDelay = RETRY_MIN;
        this._items = msg.items ?? [];
        this._render();
      },
      { type: "todo/item/subscribe", entity_id: entityId },
    );
    this._unsub = unsub;
    unsub.catch(() => {
      // Till exempel när Home Assistant startar och listan inte har laddats än.
      // Försök igen i stället för att visa en tom lista tills sidan laddas om.
      if (this._unsub !== unsub) return;
      this._unsub = null;
      this._subscribed = null;
      this._items = [];
      this._render();
      this._retryFor = entityId;
      this._retryTimer = setTimeout(() => {
        this._retryTimer = null;
        this._subscribe();
      }, this._retryDelay);
      this._retryDelay = Math.min(this._retryDelay * 2, RETRY_MAX);
    });
  }

  async _call(service, data) {
    this._error = "";
    try {
      await this._hass.callService("todo", service, data, { entity_id: this._active });
    } catch (err) {
      this._error = `${this._t.error} ${err?.message ?? ""}`.trim();
      this._render();
    }
  }

  _select(entityId) {
    if (entityId === this._active) return;
    this._active = entityId;
    this._error = "";
    this._retryDelay = RETRY_MIN;
    this._subscribe();
    this._render();
  }

  _add() {
    const input = this.shadowRoot.querySelector("#new");
    const summary = input.value.trim();
    if (!summary) return;
    input.value = "";
    this._draft = "";
    this._call("add_item", { item: summary });
    input.focus();
  }

  _toggle(uid) {
    const item = this._items.find((i) => i.uid === uid);
    if (!item) return;
    const status = item.status === "completed" ? "needs_action" : "completed";
    // Visa ändringen direkt; prenumerationen bekräftar den.
    item.status = status;
    this._render();
    this._call("update_item", { item: uid, status });
  }

  _remove(uid) {
    this._items = this._items.filter((i) => i.uid !== uid);
    this._render();
    this._call("remove_item", { item: uid });
  }

  _renderHeader() {
    // Uppdatera bara flikarna (namn kan ändras) utan att tappa fokus i fältet.
    const tabs = this.shadowRoot.querySelector(".tabs");
    if (tabs) tabs.outerHTML = this._tabsHtml();
    this._bindTabs();
  }

  _tabsHtml() {
    const entities = this._entities();
    if (entities.length < 2) return '<div class="tabs"></div>';
    return `<div class="tabs" role="tablist">${entities
      .map(
        (id) => `<button role="tab" class="tab${id === this._active ? " active" : ""}"
          aria-selected="${id === this._active}" data-entity="${escapeHtml(id)}">
          ${escapeHtml(friendly(this._hass, id))}</button>`,
      )
      .join("")}</div>`;
  }

  _itemHtml(item) {
    const done = item.status === "completed";
    // Att göra-listor: vem uppgiften är tilldelad, från entitetens attribut.
    const assignee = this._hass.states[this._active]?.attributes?.assignees?.[item.uid];
    return `<li class="item${done ? " done" : ""}">
      <button class="check" data-toggle="${escapeHtml(item.uid)}" role="checkbox"
        aria-checked="${done}" aria-label="${escapeHtml(item.summary)}">
        <span class="box">${done ? "✓" : ""}</span>
        <span class="text">
          <span class="summary">${escapeHtml(item.summary)}</span>
          ${item.description ? `<span class="note">${escapeHtml(item.description)}</span>` : ""}
          ${assignee ? `<span class="assignee">${escapeHtml(assignee)}</span>` : ""}
        </span>
      </button>
      <button class="remove" data-remove="${escapeHtml(item.uid)}" title="${this._t.remove}"
        aria-label="${this._t.remove}: ${escapeHtml(item.summary)}">×</button>
    </li>`;
  }

  _render() {
    if (!this._config) return;
    const t = this._t;
    const hasFocus = this.shadowRoot.activeElement?.id === "new";
    const draft = this.shadowRoot.querySelector("#new")?.value ?? this._draft;
    this._draft = draft;

    const title = this._config.title
      ? `<h1 class="title">${escapeHtml(this._config.title)}</h1>`
      : "";
    let body;
    if (!this._hass) {
      body = "";
    } else if (!this._active) {
      body = `<p class="muted">${t.noLists}</p>`;
    } else if (this._hass.states[this._active]?.state === "unavailable") {
      body = `<p class="muted">${t.unavailable}</p>`;
    } else {
      const open = this._items.filter((i) => i.status !== "completed");
      const done = this._items.filter((i) => i.status === "completed");
      const isTodo = this._hass.states[this._active]?.attributes?.list_kind === "todo";
      const placeholder = isTodo ? t.addTask : t.add;
      body = `
        <form class="add">
          <input id="new" type="text" autocomplete="off" placeholder="${placeholder}"
            aria-label="${placeholder}" value="${escapeHtml(draft)}">
          <button type="submit" class="add-button">${t.addButton}</button>
        </form>
        ${this._error ? `<p class="error" role="alert">${escapeHtml(this._error)}</p>` : ""}
        ${open.length ? `<ul>${open.map((i) => this._itemHtml(i)).join("")}</ul>` : ""}
        ${!open.length && !done.length ? `<p class="muted">${t.empty}</p>` : ""}
        ${
          done.length && this._config.show_completed
            ? `<div class="done-header">
                 <span>${t.done} (${done.length})</span>
                 <button class="clear">${t.clear}</button>
               </div>
               <ul>${done.map((i) => this._itemHtml(i)).join("")}</ul>`
            : ""
        }`;
    }

    this.shadowRoot.innerHTML = `
      <style>${STYLE}</style>
      <ha-card>
        ${title}
        ${this._hass ? this._tabsHtml() : ""}
        <div class="content">${body}</div>
      </ha-card>`;

    const root = this.shadowRoot;
    this._bindTabs();
    root.querySelector("form.add")?.addEventListener("submit", (ev) => {
      ev.preventDefault();
      this._add();
    });
    root.querySelector("#new")?.addEventListener("input", (ev) => {
      this._draft = ev.target.value;
    });
    root.querySelectorAll("[data-toggle]").forEach((el) =>
      el.addEventListener("click", () => this._toggle(el.dataset.toggle)),
    );
    root.querySelectorAll("[data-remove]").forEach((el) =>
      el.addEventListener("click", () => this._remove(el.dataset.remove)),
    );
    root.querySelector(".clear")?.addEventListener("click", () =>
      this._call("remove_completed_items", {}),
    );
    if (hasFocus) root.querySelector("#new")?.focus();
  }

  _bindTabs() {
    this.shadowRoot.querySelectorAll("[data-entity]").forEach((el) =>
      el.addEventListener("click", () => this._select(el.dataset.entity)),
    );
  }
}

const STYLE = `
  :host { display: block; }
  ha-card { overflow: hidden; }
  .title {
    margin: 0; padding: 16px 16px 0;
    font-size: var(--ha-card-header-font-size, 24px); font-weight: 400;
    color: var(--ha-card-header-color, var(--primary-text-color));
  }
  .tabs { display: flex; gap: 8px; padding: 12px 16px 0; overflow-x: auto; scrollbar-width: none; }
  .tabs:empty { display: none; }
  .tab {
    flex: none; border: 1px solid var(--divider-color); background: none;
    color: var(--primary-text-color); border-radius: 18px; padding: 6px 14px;
    font: inherit; font-size: 14px; cursor: pointer;
  }
  .tab.active {
    background: var(--primary-color); border-color: var(--primary-color);
    color: var(--text-primary-color, #fff);
  }
  .content { padding: 12px 16px 16px; }
  .add { display: flex; gap: 8px; margin-bottom: 8px; }
  #new {
    flex: 1; min-width: 0; font: inherit; font-size: 16px; padding: 10px 12px;
    border-radius: 8px; border: 1px solid var(--divider-color);
    background: var(--card-background-color, var(--ha-card-background));
    color: var(--primary-text-color);
  }
  #new:focus { outline: 2px solid var(--primary-color); outline-offset: -1px; }
  .add-button, .clear {
    font: inherit; font-size: 14px; border: none; border-radius: 8px; cursor: pointer;
  }
  .add-button { padding: 0 16px; background: var(--primary-color); color: var(--text-primary-color, #fff); }
  ul { list-style: none; margin: 0; padding: 0; }
  .item { display: flex; align-items: center; border-bottom: 1px solid var(--divider-color); }
  .item:last-child { border-bottom: none; }
  .check {
    flex: 1; min-width: 0; display: flex; align-items: center; gap: 12px; padding: 10px 0;
    background: none; border: none; text-align: left; cursor: pointer;
    font: inherit; color: var(--primary-text-color);
  }
  .box {
    flex: none; width: 22px; height: 22px; border-radius: 6px;
    border: 2px solid var(--secondary-text-color); display: grid; place-items: center;
    font-size: 14px; color: var(--text-primary-color, #fff); box-sizing: border-box;
  }
  .done .box { background: var(--primary-color); border-color: var(--primary-color); }
  .text { display: flex; flex-direction: column; min-width: 0; }
  .summary { font-size: 16px; overflow-wrap: anywhere; }
  .note { font-size: 13px; color: var(--secondary-text-color); overflow-wrap: anywhere; }
  .assignee {
    align-self: flex-start; margin-top: 2px; padding: 1px 8px; border-radius: 10px;
    font-size: 12px; color: var(--primary-color);
    background: rgba(var(--rgb-primary-color, 3, 169, 244), 0.12);
  }
  .done .summary { text-decoration: line-through; color: var(--secondary-text-color); }
  .remove {
    flex: none; width: 36px; height: 36px; border: none; background: none; cursor: pointer;
    color: var(--secondary-text-color); font-size: 20px; border-radius: 50%;
  }
  .remove:hover { background: var(--secondary-background-color); }
  .done-header {
    display: flex; align-items: center; justify-content: space-between;
    margin-top: 12px; padding-bottom: 4px; color: var(--secondary-text-color); font-size: 14px;
  }
  .clear { padding: 6px 10px; background: var(--secondary-background-color); color: var(--primary-text-color); }
  .muted { color: var(--secondary-text-color); margin: 8px 0; }
  .error { color: var(--error-color, #db4437); margin: 4px 0 8px; font-size: 14px; }
`;

if (!customElements.get("listapp-card")) {
  customElements.define("listapp-card", ListappCard);
  window.customCards = window.customCards || [];
  window.customCards.push({
    type: "listapp-card",
    name: "Listapp",
    description: "Handlingslistor från Listapp med flikar, snabb avbockning och rensning.",
    preview: true,
  });
  console.info(`%c LISTAPP-CARD %c ${VERSION} `, "background:#2b6cb0;color:#fff", "");
}
