"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const APP_PATH = path.join(__dirname, "..", "frontend", "app.js");

class FakeElement {
  constructor() {
    this.attributes = new Map();
    this.children = [];
    this.classList = {
      add() {},
      remove() {},
      toggle() {},
    };
    this.dataset = {};
    this.disabled = false;
    this.hidden = false;
    this.listeners = new Map();
    this.textContent = "";
    this.value = "";
  }

  addEventListener(name, callback) {
    this.listeners.set(name, callback);
  }

  dispatch(name) {
    this.listeners.get(name)();
  }

  append(...nodes) {
    this.children.push(...nodes);
  }

  prepend(node) {
    this.children.unshift(node);
  }

  removeAttribute(name) {
    this.attributes.delete(name);
  }

  setAttribute(name, value) {
    this.attributes.set(name, value);
  }

  replaceChildren(...nodes) {
    this.children = nodes;
  }

  scrollIntoView() {}

  querySelector() {
    return new FakeElement();
  }

  querySelectorAll() {
    return [];
  }
}

function createHarness(fetchImplementation) {
  const elements = new Map();
  const get = (id) => {
    if (!elements.has(id)) {
      elements.set(id, new FakeElement());
    }
    return elements.get(id);
  };
  const stages = Array.from({ length: 6 }, () => {
    const stage = new FakeElement();
    const node = new FakeElement();
    const label = new FakeElement();
    stage.querySelector = (selector) => (
      selector === ".document-stage-node" ? node : label
    );
    return stage;
  });
  get("documentPipeline").querySelectorAll = () => stages;

  const requests = [];

  class FakeXmlHttpRequest {
    constructor() {
      this.headers = new Map();
      this.upload = {};
      requests.push(this);
    }

    abort() {
      this.aborted = true;
    }

    open() {}

    send() {}

    setRequestHeader(name, value) {
      this.headers.set(name, value);
    }
  }

  let nextTimer = 0;
  const timers = new Map();
  const window = {
    NovaMindAuth: { config: { apiBase: "https://api.example.test" } },
    clearTimeout(id) {
      timers.delete(id);
    },
    confirm() {
      return true;
    },
    setTimeout(callback, delay) {
      const id = ++nextTimer;
      timers.set(id, { callback, delay });
      return id;
    },
  };
  const document = {
    addEventListener() {},
    body: new FakeElement(),
    createElement() {
      return new FakeElement();
    },
    getElementById: get,
    querySelector() {
      return new FakeElement();
    },
    querySelectorAll() {
      return [];
    },
  };
  const source = fs.readFileSync(APP_PATH, "utf8").replace(
    /\}\)\(\);\s*$/,
    "globalThis.__uploadTrackerHooks = {"
      + "cacheElements, bindDocumentUpload, clearDocumentUpload, "
      + "finishDocumentUpload, pollDocumentUpload, applyUploadStatus, "
      + "sendDocumentUpload, setSessionUnavailable, state, uploadState"
      + "};\n})();",
  );
  const context = {
    AbortController,
    Date,
    Map,
    Object,
    Promise,
    Set,
    URLSearchParams,
    XMLHttpRequest: FakeXmlHttpRequest,
    console,
    document,
    fetch: fetchImplementation,
    globalThis: null,
    window,
  };
  context.globalThis = context;
  vm.runInNewContext(source, context, { filename: APP_PATH });
  const hooks = context.__uploadTrackerHooks;
  hooks.cacheElements();
  hooks.bindDocumentUpload();
  return { elements, hooks, requests, timers };
}

function activateTask(hooks, overrides = {}) {
  const session = {
    accessToken: "test-access-token",
    authenticated: true,
    expiresAt: Date.now() + 60_000,
  };
  const task = {
    completed: 1,
    deadline: Date.now() + 60_000,
    documentId: "document-1",
    events: new Set(),
    finished: false,
    latestVersion: 0,
    pollCount: 0,
    postDone: true,
    postRejected: false,
    requestId: "request-1",
    session,
    ...overrides,
  };
  hooks.state.session = session;
  hooks.uploadState.busy = true;
  hooks.uploadState.current = task;
  return task;
}

test("terminal tracker state cancels an active poll and ignores its late response", async () => {
  let resolveResponse;
  const { elements, hooks } = createHarness(() => new Promise((resolve) => {
    resolveResponse = resolve;
  }));
  const task = activateTask(hooks);
  const poll = hooks.pollDocumentUpload(task);

  hooks.finishDocumentUpload(
    task, "Upload rejected", "The document was rejected.", "error", false,
  );
  resolveResponse({
    ok: true,
    status: 200,
    json: async () => ({ document_id: "document-1", state: "authorized", version: 2 }),
  });
  await poll;

  assert.equal(task.finished, true);
  assert.equal(hooks.uploadState.busy, false);
  assert.equal(hooks.uploadState.controller, null);
  assert.equal(elements.get("documentTrackerStatus").textContent, "Upload rejected");
});

test("recovered tracking never presents historical processing as browser transfer", () => {
  const { elements, hooks } = createHarness(async () => {
    throw new Error("not used");
  });
  const task = activateTask(hooks, { recovered: true });

  hooks.applyUploadStatus(task, {
    document_id: "document-1",
    state: "indexing",
    version: 1,
  });

  assert.equal(elements.get("documentTransferPercent").textContent, "Transferring");
  assert.equal(elements.get("documentTransferProgress").attributes.has("value"), false);
});

test("stale XHR callbacks cannot modify a newer upload task", () => {
  const { elements, hooks, requests } = createHarness(async () => {
    throw new Error("not used");
  });
  const staleTask = activateTask(hooks);
  hooks.sendDocumentUpload(staleTask, "{}");
  const staleRequest = requests[0];

  hooks.clearDocumentUpload();
  const newerTask = activateTask(hooks, { requestId: "request-2" });
  elements.get("documentTrackerStatus").textContent = "New upload";
  elements.get("documentTransferPercent").textContent = "42%";

  staleRequest.upload.onprogress({
    lengthComputable: true,
    loaded: 100,
    total: 100,
  });
  staleRequest.upload.onload();
  staleRequest.status = 201;
  staleRequest.responseText = '{"status":"success","document_id":"document-1"}';
  staleRequest.onload();

  assert.equal(hooks.uploadState.current, newerTask);
  assert.equal(elements.get("documentTrackerStatus").textContent, "New upload");
  assert.equal(elements.get("documentTransferPercent").textContent, "42%");
});

test("session teardown aborts uploads and manual confirmation restarts status checking", async () => {
  let fetchCalls = 0;
  const { elements, hooks } = createHarness(async () => {
    fetchCalls += 1;
    return { ok: false, status: 404 };
  });
  const task = activateTask(hooks);
  let aborts = 0;
  hooks.uploadState.controller = { abort() { aborts += 1; } };
  hooks.uploadState.xhr = { abort() { aborts += 1; } };
  hooks.uploadState.timer = 1;

  hooks.setSessionUnavailable("Signed out", "No session.");
  assert.equal(aborts, 2);
  assert.equal(hooks.uploadState.current, null);
  assert.equal(hooks.uploadState.busy, false);

  const pending = activateTask(hooks);
  hooks.finishDocumentUpload(
    pending, "Confirmation pending", "Check status.", "error", true,
  );
  elements.get("documentCheckStatus").dispatch("click");
  await new Promise((resolve) => setImmediate(resolve));

  assert.equal(fetchCalls, 1);
  assert.equal(pending.finished, false);
  assert.equal(hooks.uploadState.busy, true);
});
