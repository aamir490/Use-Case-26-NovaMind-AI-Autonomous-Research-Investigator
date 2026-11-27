(function () {
  "use strict";

  const THEME_STORAGE_KEY = "novamind-theme";
  const MAX_TOPIC_LENGTH = 4000;
  const REQUEST_TIMEOUT_MS = 25000;
  const API_BASE = window.NovaMindAuth.config.apiBase;

  const state = {
    activeController: null,
    userStopped: false,
    runCompleted: false,
    runFailed: false,
    signingOut: false,
    expiryTimer: null,
    session: {
      authenticated: false,
      role: null,
      accessToken: null,
      expiresAt: 0,
    },
  };

  const documentState = {
    records: [],
    cursor: null,
    controller: null,
    loading: false,
    loaded: false,
    error: false,
  };

  let documentAccessController = null;
  let documentDownloadUrl = null;
  let documentDownloadTimer = null;

  const MAX_UPLOAD_BYTES = 3 * 1024 * 1024;
  const UPLOAD_POLL_INTERVAL_MS = 2000;
  const UPLOAD_POLL_LIMIT_MS = 60000;

  const uploadState = {
    current: null,
    xhr: null,
    controller: null,
    timer: null,
    busy: false,
  };

  const elements = {};
  let authClient = null;

  document.addEventListener("DOMContentLoaded", async function () {
    cacheElements();
    initialiseTheme();
    bindNavigation();
    bindDocuments();
    bindDocumentUpload();
    bindMobileNavigation();
    bindThemeToggle();
    bindResearchComposer();
    bindAccountControls();
    updateCharacterCount();
    await initialiseAuthentication();
  });

  function cacheElements() {
    elements.root = document.documentElement;
    elements.skipLink = document.querySelector(".skip-link");
    elements.welcomePage = document.getElementById("welcomePage");
    elements.appShell = document.getElementById("appShell");
    elements.welcomeThemeToggle = document.getElementById("welcomeThemeToggle");
    elements.welcomeUserLogin = document.getElementById("welcomeUserLogin");
    elements.welcomeAdminLogin = document.getElementById("welcomeAdminLogin");
    elements.welcomeAccessDenied = document.getElementById("welcomeAccessDenied");
    elements.welcomeSwitchAccount = document.getElementById("welcomeSwitchAccount");
    elements.topic = document.getElementById("topic");
    elements.topicCount = document.getElementById("topicCount");
    elements.researchButton = document.getElementById("researchButton");
    elements.stopButton = document.getElementById("stopButton");
    elements.progressSection = document.getElementById("progressSection");
    elements.progressStatus = document.getElementById("progressStatus");
    elements.progressBar = document.getElementById("progressBar");
    elements.progressLineFill = document.getElementById("progressLineFill");
    elements.activityList = document.getElementById("activityList");
    elements.resultSection = document.getElementById("resultSection");
    elements.reportContent = document.getElementById("reportContent");
    elements.reportJobId = document.getElementById("reportJobId");
    elements.error = document.getElementById("error");
    elements.authNotice = document.getElementById("authNotice");
    elements.liveRegion = document.getElementById("liveRegion");
    elements.connectionLabel = document.getElementById("connectionLabel");
    elements.connectionStatusDot = document.getElementById("connectionStatusDot");
    elements.workspaceStatus = document.getElementById("workspaceStatus");
    elements.workspaceStatusDot = document.getElementById("workspaceStatusDot");
    elements.overviewRunState = document.getElementById("overviewRunState");
    elements.overviewRunCaption = document.getElementById("overviewRunCaption");
    elements.currentViewLabel = document.getElementById("currentViewLabel");
    elements.themeToggle = document.getElementById("themeToggle");
    elements.themeIcon = document.getElementById("themeIcon");
    elements.mobileMenuButton = document.getElementById("mobileMenuButton");
    elements.appSidebar = document.getElementById("appSidebar");
    elements.appBackdrop = document.getElementById("appBackdrop");
    elements.adminNavItem = document.getElementById("adminNavItem");
    elements.accountStatus = document.getElementById("accountStatus");
    elements.accountDetail = document.getElementById("accountDetail");
    elements.accountRole = document.getElementById("accountRole");
    elements.signInButton = document.getElementById("signInButton");
    elements.signOutButton = document.getElementById("signOutButton");
  }

  function bindNavigation() {
    document.querySelectorAll("[data-view-target]").forEach(function (control) {
      control.addEventListener("click", function () {
        const targetId = control.dataset.viewTarget;
        if (targetId) {
          showView(targetId);
        }
      });
    });
  }

  function showView(targetId) {
    const target = document.getElementById(targetId);
    if (!target) {
      return;
    }

    document.querySelectorAll(".view-panel").forEach(function (panel) {
      const isTarget = panel === target;
      panel.hidden = !isTarget;
      panel.classList.toggle("is-visible", isTarget);
    });

    document.querySelectorAll(".nav-item[data-view-target]").forEach(function (item) {
      const isTarget = item.dataset.viewTarget === targetId;
      item.classList.toggle("is-active", isTarget);
      if (isTarget) {
        item.setAttribute("aria-current", "page");
      } else {
        item.removeAttribute("aria-current");
      }
    });

    if (targetId !== "documentsView") {
      clearDocumentAccess();
    }
    elements.currentViewLabel.textContent = viewLabel(targetId);
    if (targetId === "documentsView" && !documentState.loaded) {
      loadDocuments(false);
    }
    closeMobileNavigation();
  }

  function viewLabel(targetId) {
    const labels = {
      overviewView: "Overview",
      researchView: "Research Workspace",
      documentsView: "Documents",
    };
    return labels[targetId] || "Overview";
  }

  function bindDocuments() {
    document.getElementById("documentsRefresh").addEventListener("click", function () {
      loadDocuments(false);
    });
    document.getElementById("documentsMore").addEventListener("click", function () {
      loadDocuments(true);
    });
    document.getElementById("documentsSearch").addEventListener("input", renderDocuments);
    const accessClose = document.getElementById("documentAccessClose");
    if (accessClose) { accessClose.addEventListener("click", clearDocumentAccess); }
  }

  function clearDocumentAccess() {
    if (documentAccessController) {
      documentAccessController.abort();
      documentAccessController = null;
    }
    if (documentDownloadTimer !== null) {
      window.clearTimeout(documentDownloadTimer);
      documentDownloadTimer = null;
    }
    if (documentDownloadUrl) {
      URL.revokeObjectURL(documentDownloadUrl);
      documentDownloadUrl = null;
    }
    const panel = document.getElementById("documentAccessPanel");
    if (panel) {
      panel.hidden = true;
      document.getElementById("documentAccessTitle").textContent = "Document access";
      document.getElementById("documentAccessStatus").textContent = "";
      const content = document.getElementById("documentAccessText");
      content.textContent = "";
      content.hidden = true;
    }
  }

  async function accessDocument(record, preview) {
    if (!isAuthenticated() || state.signingOut || record.state !== "authorized") {
      return;
    }
    clearDocumentAccess();
    const session = state.session;
    const controller = new AbortController();
    documentAccessController = controller;
    const current = () => documentAccessController === controller &&
      state.session === session && isAuthenticated() && !state.signingOut;
    const panel = document.getElementById("documentAccessPanel");
    const status = document.getElementById("documentAccessStatus");
    const content = document.getElementById("documentAccessText");
    document.getElementById("documentAccessTitle").textContent = record.filename || "Private document";
    panel.hidden = false;
    status.textContent = preview ? "Loading preview..." : "Preparing download...";
    const timeout = window.setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS);
    try {
      const response = await fetch(API_BASE + "/private/documents/" +
        encodeURIComponent(record.document_id) + (preview ? "/preview" : "/download"), {
        method: "GET", headers: { Authorization: "Bearer " + session.accessToken },
        cache: "no-store", signal: controller.signal,
      });
      if (!current()) { return; }
      if (response.status === 401) {
        setSessionUnavailable("Session expired", "Sign in again to access documents.");
        return;
      }
      if (response.status === 403 || response.status === 404) {
        status.textContent = "Document is not available to this session.";
        return;
      }
      if (response.status === 409) {
        status.textContent = "Verified document source is not available yet.";
        return;
      }
      if (response.status === 415) {
        status.textContent = "Preview is unavailable for this format or encoding.";
        return;
      }
      if (!response.ok || response.headers.get("content-type") !== "application/octet-stream") {
        throw new Error("Document access failed.");
      }
      const bytes = await response.arrayBuffer();
      if (!current()) { return; }
      if (bytes.byteLength < 1 || bytes.byteLength > MAX_UPLOAD_BYTES ||
          bytes.byteLength !== record.size_bytes) {
        throw new Error("Unexpected document size.");
      }
      if (preview) {
        content.textContent = new TextDecoder("utf-8", {fatal: true}).decode(bytes);
        content.hidden = false;
        status.textContent = "Verified text preview";
      } else {
        const blob = new Blob([bytes], {type: "application/octet-stream"});
        documentDownloadUrl = URL.createObjectURL(blob);
        const link = document.createElement("a");
        link.href = documentDownloadUrl;
        link.download = record.filename || "document";
        document.body.appendChild(link);
        try { link.click(); } finally { link.remove(); }
        documentDownloadTimer = window.setTimeout(function () {
          if (documentDownloadUrl) { URL.revokeObjectURL(documentDownloadUrl); }
          documentDownloadUrl = null;
          documentDownloadTimer = null;
        }, 1000);
        status.textContent = "Download requested.";
      }
    } catch (_) {
      if (current()) { status.textContent = "Document access failed. Try again."; }
    } finally {
      window.clearTimeout(timeout);
      if (documentAccessController === controller) { documentAccessController = null; }
    }
  }


  // D5.7 consolidated deletion implementation
  let deletionTask = null;
  const deletionLocks = new Set();

  function deletionMessage(message, kind = "info") {
    const panel = document.getElementById("documentDeletionStatus");
    panel.textContent = message;
    panel.dataset.kind = kind;
    panel.hidden = !message;
  }

  function clearDocumentDeletion() {
    const task = deletionTask;
    deletionTask = null;
    if (task) { task.controller.abort(); }
    deletionLocks.clear();
    deletionMessage("");
  }

  function deletionCurrent(task) {
    return deletionTask === task &&
      state.session === task.session &&
      isAuthenticated() && !state.signingOut;
  }

  async function deletionRequest(task, method) {
    const timeout = window.setTimeout(
      () => task.controller.abort(), REQUEST_TIMEOUT_MS
    );

    try {
      return await fetch(
        API_BASE + "/private/documents/" + encodeURIComponent(task.id),
        {
          method,
          headers: {
            Authorization: "Bearer " + task.session.accessToken,
            Accept: "application/json"
          },
          cache: "no-store",
          redirect: "error",
          signal: task.controller.signal
        }
      );
    } finally {
      window.clearTimeout(timeout);
    }
  }

  async function refreshAfterDeletion(task) {
    if (!deletionCurrent(task)) { return; }

    if (documentState.controller) {
      documentState.controller.abort();
      documentState.controller = null;
    }

    documentState.loading = false;
    await loadDocuments(false);
  }

  async function deleteDocument(record, button) {
    const id = record && record.document_id;

    if (!isAuthenticated() || state.signingOut ||
        deletionTask || deletionLocks.has(id) ||
        (button && button.disabled) ||
        typeof id !== "string" ||
        !/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(id)) {
      return;
    }

    const live = documentState.records.find(
      item => item.document_id === id
    );

    if (!live || live.state !== "authorized" ||
        live.deletion_available !== true) {
      return;
    }

    if (!window.confirm(
      'Permanently delete "' + (live.filename || "this document") + '"?\n\n' +
      "Access will be revoked before storage and vector cleanup. " +
      "This cannot be undone."
    )) {
      return;
    }

    const task = {
      id,
      session: state.session,
      controller: new AbortController()
    };

    deletionTask = task;
    deletionLocks.add(id);

    clearDocumentAccess();
    renderDocuments();
    deletionMessage("Requesting secure deletion...", "pending");

    try {
      const response = await deletionRequest(task, "DELETE");

      if (!deletionCurrent(task)) { return; }

      if (response.status === 401) {
        setSessionUnavailable(
          "Session expired", "Sign in again to manage documents."
        );
        return;
      }

      if (response.status === 403) {
        deletionLocks.delete(id);
        deletionMessage("Permission denied.", "error");
        return;
      }

      if (!response.ok) {
        deletionMessage(
          "Deletion could not be confirmed (HTTP " + response.status +
          "). Refresh to check status. No automatic retry was sent.",
          "error"
        );

        await refreshAfterDeletion(task);
        return;
      }

      const result = await response.json();

      if (!deletionCurrent(task)) { return; }

      if (result.document_id !== id ||
          !["deletion_pending", "deleted"].includes(result.state)) {
        throw new Error("Unexpected deletion response");
      }

      // Preserve pending records, but immediately revoke UI actions.
      documentState.records = documentState.records.map(item =>
        item.document_id === id
          ? { ...item, state: result.state, deletion_available: false,
              cleanup_blocked: result.cleanup_blocked === true }
          : item
      );

      renderDocuments();
      await refreshAfterDeletion(task);

      if (!deletionCurrent(task)) { return; }

      if (result.state === "deleted") {
        deletionMessage("Document cleanup completed.", "success");
        return;
      }

      if (result.cleanup_blocked === true) {
        deletionMessage(
          "Access revoked; cleanup requires review.", "error"
        );
        return;
      }

      deletionMessage(
        "Access revoked; background cleanup pending.", "pending"
      );

      // Only read-only GET requests are used for status tracking.
      for (let i = 0; i < 4; i += 1) {
        if (!deletionCurrent(task)) { return; }

        const status = await deletionRequest(task, "GET");

        if (!deletionCurrent(task)) { return; }

        if (status.status === 404) {
          deletionMessage(
            "Document no longer accessible. Background cleanup may still be running.",
            "info"
          );
          return;
        }

        if (status.status === 401) {
          setSessionUnavailable(
            "Session expired", "Sign in again to check document status."
          );
          return;
        }

        if (!status.ok) { break; }

        const current = await status.json();

        if (!deletionCurrent(task)) { return; }

        if (current.document_id !== id) {
          throw new Error("Document status identity mismatch");
        }

        if (current.state === "deleted") {
          await refreshAfterDeletion(task);

          if (deletionCurrent(task)) {
            deletionMessage("Document cleanup completed.", "success");
          }
          return;
        }

        if (current.cleanup_blocked === true) {
          await refreshAfterDeletion(task);

          if (deletionCurrent(task)) {
            deletionMessage(
              "Access revoked; cleanup requires review.", "error"
            );
          }
          return;
        }

        if (i < 3) {
          await new Promise(resolve => window.setTimeout(resolve, 2000));
        }
      }

      if (deletionCurrent(task)) {
        deletionMessage(
          "Access revoked; cleanup completion not yet confirmed.", "info"
        );
      }

    } catch (_) {
      if (deletionCurrent(task)) {
        deletionMessage(
          "Deletion status could not be confirmed. " +
          "Refresh to check status. No automatic retry was sent.",
          "error"
        );

        await refreshAfterDeletion(task);
      }
    } finally {
      if (deletionTask === task) {
        deletionTask = null;
        renderDocuments();
      }
    }
  }

  function clearDocuments() {
    clearDocumentDeletion();
    clearDocumentAccess();
    clearDocumentUpload();
    if (documentState.controller) {
      documentState.controller.abort();
    }
    documentState.records = [];
    documentState.cursor = null;
    documentState.controller = null;
    documentState.loading = false;
    documentState.loaded = false;
    documentState.error = false;
    document.getElementById("documentsSearch").value = "";
    document.getElementById("documentsStatus").textContent = "Sign in to load documents.";
    renderDocuments();
  }

  async function loadDocuments(append) {
    if (!append) { clearDocumentAccess(); }
    if (!isAuthenticated()) {
      clearDocuments();
      return;
    }

    if (documentState.loading) {
      return;
    }
    if (append && !documentState.cursor) {
      return;
    }

    const session = state.session;
    const controller = new AbortController();
    documentState.controller = controller;
    documentState.loading = true;
    documentState.error = false;

    if (!append) {
      documentState.records = [];
      documentState.cursor = null;
      documentState.loaded = false;
    }

    const status = document.getElementById("documentsStatus");
    status.textContent = "Loading private documents...";
    renderDocuments();

    const params = new URLSearchParams({limit: "20"});
    if (append) {
      params.set("cursor", documentState.cursor);
    }

    const timeout = window.setTimeout(function () {
      controller.abort();
    }, REQUEST_TIMEOUT_MS);

    try {
      const response = await fetch(API_BASE + "/private/documents?" + params.toString(), {
        method: "GET",
        headers: {
          Accept: "application/json",
          Authorization: "Bearer " + session.accessToken,
        },
        cache: "no-store",
        signal: controller.signal,
      });

      if (documentState.controller !== controller ||
          state.session !== session || !isAuthenticated()) {
        return;
      }

      if (response.status === 401) {
        setSessionUnavailable("Session expired", "Sign in again to view private documents.");
        return;
      }

      if (response.status === 403) {
        clearDocuments();
        document.getElementById("documentsStatus").textContent = "Document access denied.";
        return;
      }

      if (!response.ok) {
        throw new Error("Document listing unavailable.");
      }

      const data = await response.json();

      if (documentState.controller !== controller ||
          state.session !== session || !isAuthenticated()) {
        return;
      }

      if (!Array.isArray(data.documents) ||
          (data.next_cursor !== null && typeof data.next_cursor !== "string") ||
          data.documents.some(function (record) {
            return !record || typeof record.document_id !== "string" ||
              typeof record.state !== "string";
          })) {
        throw new Error("Invalid document listing response.");
      }

      if (append && data.next_cursor && data.next_cursor === documentState.cursor) {
        throw new Error("Repeated document pagination cursor.");
      }

      const unique = new Map(documentState.records.map(function (record) {
        return [record.document_id, record];
      }));

      data.documents.forEach(function (record) {
        unique.set(record.document_id, record);
      });

      documentState.records = Array.from(unique.values());
      documentState.cursor = data.next_cursor;
      documentState.loaded = true;

      status.textContent = documentState.records.length
        ? "Private document library loaded."
        : documentState.cursor
          ? "No visible documents on this page. Load more to continue."
          : "No documents found for your account.";

    } catch (_error) {
      if (documentState.controller === controller &&
          state.session === session && isAuthenticated()) {
        documentState.records = [];
        documentState.cursor = null;
        documentState.loaded = false;
        documentState.error = true;
        status.textContent = "Unable to load documents. Please refresh.";
      }
    } finally {
      window.clearTimeout(timeout);
      if (documentState.controller === controller) {
        documentState.controller = null;
        documentState.loading = false;
        renderDocuments();
      }
    }
  }

  function documentSize(bytes) {
    if (!Number.isSafeInteger(bytes) || bytes < 0) {
      return "Unknown";
    }
    if (bytes < 1024) {
      return bytes + " B";
    }
    if (bytes < 1048576) {
      return (bytes / 1024).toFixed(1) + " KB";
    }
    return (bytes / 1048576).toFixed(1) + " MB";
  }

  function renderDocuments() {
    const records = documentState.records;
    const query = document.getElementById("documentsSearch").value.trim().toLowerCase();
    const rows = document.getElementById("documentsRows");
    rows.replaceChildren();

    document.getElementById("documentsCount").textContent =
      documentState.loaded ? String(records.length) : "-";

    document.getElementById("documentsIndexed").textContent =
      documentState.loaded
        ? String(records.filter(function (record) {
            return record.state === "authorized";
          }).length)
        : "-";

    const knownSizes = records.filter(function (record) {
      return Number.isSafeInteger(record.size_bytes) && record.size_bytes >= 0;
    });

    const total = knownSizes.reduce(function (sum, record) {
      return sum + record.size_bytes;
    }, 0);

    document.getElementById("documentsStorage").textContent =
      !documentState.loaded ? "-" :
        knownSizes.length !== records.length ? "Partial: " + documentSize(total) :
          documentSize(total);

    const filtered = records.filter(function (record) {
      const name = typeof record.filename === "string" ? record.filename : "";
      return name.toLowerCase().includes(query);
    });

    filtered.forEach(function (record) {
      const row = document.createElement("tr");
      const filename = document.createElement("td");
      filename.textContent = record.filename || "Unnamed document";

      const size = document.createElement("td");
      size.textContent = documentSize(record.size_bytes);

      const status = document.createElement("td");
      const labels = {
        created: "Storage unconfirmed",
        upload_accepted: "Awaiting indexing",
        ingestion_pending: "Queued",
        indexing: "Indexing",
        authorized: "Indexed",
        ingestion_failed: "Indexing failed",
        deletion_pending: record.cleanup_blocked ? "Cleanup blocked" : "Deletion pending",
      };

      status.textContent = Object.hasOwn(labels, record.state)
        ? labels[record.state]
        : "Status unavailable";
      if (record.state === "authorized") {
        status.className = "document-indexed";
      }

      const date = document.createElement("td");
      const timestamp = Date.parse(record.uploaded_at || "");
      date.textContent = Number.isFinite(timestamp)
        ? new Date(timestamp).toLocaleDateString()
        : "Unknown";

      const action = document.createElement("td"); action.classList.add("document-action-cell");
      const track = document.createElement("button");

      track.type = "button";
      track.className = "button document-track-button document-action-btn status-btn";
      track.textContent = "Track status";

      track.setAttribute(
        "aria-label",
        "Track status for " +
          (record.filename || "private document")
      );

      track.addEventListener("click", function () {
        recoverDocumentTracking(record);
      });

      if (record.state !== "deletion_pending") { action.appendChild(track); }
      if (record.state === "authorized" && document.getElementById("documentAccessPanel")) {
        const modes = /\.(txt|md)$/i.test(record.filename || "")
          ? ["Preview", "Download"] : ["Download"];
        modes.forEach(function (mode) {
          const button = document.createElement("button");
          button.type = "button";
          button.className = "button document-track-button document-action-btn " + (mode === "Preview" ? "preview-btn" : "download-btn");
          button.textContent = mode;
          button.setAttribute("aria-label", mode + " " + (record.filename || "private document"));
          button.addEventListener("click", function () { accessDocument(record, mode === "Preview"); });
          action.appendChild(button);
        });
      }

      if (record.state === "authorized" && record.deletion_available === true) {
        const remove = document.createElement("button");
        remove.type = "button";
        remove.className = "button document-track-button document-action-btn delete-btn";
        const locked = deletionLocks.has(record.document_id);
        remove.textContent = locked ? "Requested" : "Delete";
        remove.disabled = locked || Boolean(deletionTask) ||
          !isAuthenticated() || state.signingOut;
        remove.setAttribute("aria-label", "Delete " + (record.filename || "private document"));
        remove.addEventListener("click", function () { deleteDocument(record, remove); });
        action.appendChild(remove);
      }
      if (record.state === "deletion_pending") {
        action.textContent = record.cleanup_blocked ? "Access revoked; review required" : "Access revoked; cleanup pending";
      }
      row.append(filename, size, status, date, action);
      rows.appendChild(row);
    });

    document.getElementById("documentsSummary").textContent =
      documentState.loaded
        ? "Showing " + filtered.length + " of " + records.length + " loaded documents"
        : "";

    const more = document.getElementById("documentsMore");
    more.hidden = !documentState.cursor;
    more.disabled = documentState.loading;

    document.getElementById("documentsRefresh").disabled =
      documentState.loading || !isAuthenticated();

    updateUploadControls();
  }

  function uploadElement(id) {
    return document.getElementById(id);
  }

  function uploadIsCurrent(task) {
    return uploadState.current === task &&
      state.session === task.session &&
      isAuthenticated() &&
      !state.signingOut;
  }

  function updateUploadControls() {
    const allowed = isAuthenticated() &&
      !state.signingOut &&
      !uploadState.busy &&
      !(uploadState.current &&
        uploadState.current.needsConfirmation);

    uploadElement("documentBrowseButton").disabled = !allowed;
    uploadElement("documentFileInput").disabled = !allowed;

    uploadElement("documentDropzone").classList.toggle(
      "is-disabled", !allowed
    );
  }

  function uploadMessage(message, error) {
    const node = uploadElement("documentUploadMessage");
    node.textContent = message;
    node.dataset.status = error ? "error" : "normal";
  }

  function bindDocumentUpload() {
    const input = uploadElement("documentFileInput");
    const dropzone = uploadElement("documentDropzone");

    uploadElement("documentBrowseButton").addEventListener(
      "click", function () {
        if (isAuthenticated() && !uploadState.busy &&
            !state.signingOut) {
          input.click();
        }
      }
    );

    input.addEventListener("change", function () {
      const file = input.files && input.files[0];
      input.value = "";

      if (file) {
        startDocumentUpload(file);
      }
    });

    ["dragenter", "dragover"].forEach(function (name) {
      dropzone.addEventListener(name, function (event) {
        event.preventDefault();

        if (isAuthenticated() && !uploadState.busy &&
            !state.signingOut) {
          dropzone.classList.add("is-dragging");
        }
      });
    });

    ["dragleave", "drop"].forEach(function (name) {
      dropzone.addEventListener(name, function (event) {
        event.preventDefault();
        dropzone.classList.remove("is-dragging");
      });
    });

    dropzone.addEventListener("drop", function (event) {
      const files = event.dataTransfer.files;

      if (files.length !== 1) {
        uploadMessage("Select one document at a time.", true);
        return;
      }

      startDocumentUpload(files[0]);
    });

    uploadElement("documentCheckStatus").addEventListener(
      "click", function () {
        const task = uploadState.current;

        if (task && uploadIsCurrent(task) &&
            !uploadState.xhr && !uploadState.controller &&
            !uploadState.busy) {
          task.deadline = Date.now() + UPLOAD_POLL_LIMIT_MS;
          task.pollCount = 0;
          task.finished = false;
          uploadState.busy = true;

          uploadElement("documentCheckStatus").disabled = true;
          uploadElement("documentTrackerDismiss").disabled = true;
          updateUploadControls();
          pollDocumentUpload(task);
        }
      }
    );

    uploadElement("documentTrackerDismiss").addEventListener(
      "click", function () {
        if (!uploadState.busy) {
          if (uploadState.current &&
              uploadState.current.needsConfirmation &&
              !window.confirm(
                "The previous upload is unconfirmed. " +
                "Check your document library before uploading it again. " +
                "Dismiss tracking?"
              )) {
            return;
          }

          clearDocumentUpload();
          updateUploadControls();
          uploadMessage("Select a document to upload securely.", false);
        }
      }
    );

    updateUploadControls();
  }

  function clearDocumentUpload() {
    uploadState.current = null;

    if (uploadState.timer !== null) {
      window.clearTimeout(uploadState.timer);
    }

    if (uploadState.controller) {
      uploadState.controller.abort();
    }

    if (uploadState.xhr) {
      uploadState.xhr.abort();
    }

    uploadState.timer = null;
    uploadState.controller = null;
    uploadState.xhr = null;
    uploadState.busy = false;

    uploadElement("documentFileInput").value = "";
    uploadElement("documentTracker").hidden = true;
    uploadElement("documentTrackerName").textContent = "";
    uploadElement("documentTrackerSize").textContent = "";
    uploadElement("documentTrackerDetail").textContent = "";
    uploadElement("documentTrackerStatus").textContent = "Waiting";
    uploadElement("documentTrackerStatus").dataset.status = "normal";
    uploadElement("documentActivityList").replaceChildren();
    uploadElement("documentDropzone").classList.remove("is-dragging");

    ["documentCheckStatus", "documentTrackerDismiss"].forEach(
      function (id) {
        uploadElement(id).hidden = true;
        uploadElement(id).disabled = true;
      }
    );

    uploadElement("documentBrowseButton").disabled = true;
    uploadElement("documentFileInput").disabled = true;

    setUploadTransfer(0);
    setUploadPipeline(0, -1, -1);
    uploadMessage("Sign in to upload private documents.", false);
  }

  function setUploadTransfer(percent) {
    const progress = uploadElement("documentTransferProgress");
    const label = uploadElement("documentTransferPercent");

    if (percent === null) {
      progress.removeAttribute("value");
      label.textContent = "Transferring";
      return;
    }

    const bounded = Math.max(0, Math.min(100, Math.floor(percent)));
    progress.value = bounded;
    label.textContent = bounded + "%";
  }

  function setUploadPipeline(completed, active, failed) {
    const steps = uploadElement("documentPipeline")
      .querySelectorAll("[data-upload-stage]");

    steps.forEach(function (step, index) {
      let status = "waiting";
      let label = "Waiting";
      let node = String(index + 1);

      if (index < completed) {
        status = "complete";
        label = "Completed";
        node = "\u2713";
      } else if (index === failed) {
        status = "error";
        label = "Unconfirmed";
        node = "!";
      } else if (index === active) {
        status = "active";
        label = "In progress";
      }

      step.dataset.status = status;
      step.querySelector(".document-stage-node").textContent = node;
      step.querySelector("small").textContent = label;

      if (status === "active") {
        step.setAttribute("aria-current", "step");
      } else {
        step.removeAttribute("aria-current");
      }
    });
  }

  function uploadTrackerStatus(label, detail, status) {
    const badge = uploadElement("documentTrackerStatus");

    badge.textContent = label;
    badge.dataset.status = status;

    uploadElement("documentTrackerDetail").textContent = detail;
  }

  function addUploadActivity(task, key, message, status, timestamp) {
    if (!uploadIsCurrent(task) || task.events.has(key)) {
      return;
    }

    task.events.add(key);

    const item = document.createElement("li");
    const text = document.createElement("span");
    const time = document.createElement("time");

    const parsed = Date.parse(timestamp || "");
    const date = Number.isFinite(parsed)
      ? new Date(parsed)
      : new Date();

    text.textContent = message;
    time.dateTime = date.toISOString();
    time.textContent = date.toLocaleTimeString();

    item.dataset.status = status;
    item.append(text, time);

    const list = uploadElement("documentActivityList");
    list.prepend(item);

    while (list.children.length > 20) {
      list.lastElementChild.remove();
    }
  }

  function fileToBase64(file) {
    return file.arrayBuffer().then(function (buffer) {
      const bytes = new Uint8Array(buffer);
      const chunks = [];

      for (let offset = 0; offset < bytes.length; offset += 8192) {
        chunks.push(
          String.fromCharCode.apply(
            null, bytes.subarray(offset, offset + 8192)
          )
        );
      }

      return btoa(chunks.join(""));
    });
  }

  async function startDocumentUpload(file) {
    if (!isAuthenticated() ||
        state.signingOut || uploadState.busy ||
        (uploadState.current &&
         uploadState.current.needsConfirmation)) {
      uploadMessage(
        "Resolve the current upload status before starting another.",
        true
      );
      return;
    }

    const extension = file.name.split(".").pop().toLowerCase();

    if (!["pdf", "docx", "txt", "md"].includes(extension)) {
      uploadMessage("Only PDF, DOCX, TXT and MD are supported.", true);
      return;
    }

    if (file.size < 1 || file.size > MAX_UPLOAD_BYTES) {
      uploadMessage(
        "Select a non-empty document no larger than 3 MiB.", true
      );
      return;
    }

    if (!window.crypto ||
        typeof window.crypto.randomUUID !== "function") {
      uploadMessage("Secure upload is unavailable in this browser.", true);
      return;
    }

    clearDocumentUpload();

    const task = {
      session: state.session,
      requestId: window.crypto.randomUUID(),
      documentId: null,
      events: new Set(),
      completed: 0,
      deadline: 0,
      pollCount: 0,
      postDone: false,
      postRejected: false,
      finished: false,
      latestVersion: 0,
    };

    uploadState.current = task;
    uploadState.busy = true;

    updateUploadControls();

    uploadElement("documentTracker").hidden = false;
    uploadElement("documentTrackerName").textContent = file.name;
    uploadElement("documentTrackerSize").textContent =
      documentSize(file.size);

    setUploadTransfer(0);
    setUploadPipeline(0, 0, -1);

    uploadMessage("Preparing your private document...", false);

    uploadTrackerStatus(
      "Preparing", "Preparing document for secure transfer.", "active"
    );

    addUploadActivity(
      task, "selected", "Document selected.", "complete"
    );

    try {
      const content = await fileToBase64(file);

      if (!uploadIsCurrent(task)) {
        return;
      }

      const types = {
        pdf: "application/pdf",
        docx: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        txt: "text/plain",
        md: "text/markdown",
      };

      const body = JSON.stringify({
        filename: file.name,
        content_base64: content,
        content_type: types[extension],
        request_id: task.requestId,
      });

      sendDocumentUpload(task, body);

    } catch (_) {
      if (uploadIsCurrent(task)) {
        finishDocumentUpload(
          task, "Preparation failed",
          "The selected file could not be prepared for upload.",
          "error", false
        );
      }
    }
  }

  function sendDocumentUpload(task, body) {
    const xhr = new XMLHttpRequest();

    uploadState.xhr = xhr;

    xhr.open("POST", API_BASE + "/private/documents");
    xhr.timeout = 45000;

    xhr.setRequestHeader("Accept", "application/json");
    xhr.setRequestHeader("Content-Type", "application/json");
    xhr.setRequestHeader(
      "Authorization", "Bearer " + task.session.accessToken
    );

    xhr.upload.onprogress = function (event) {
      if (!uploadIsCurrent(task) || task.finished ||
          uploadState.xhr !== xhr) {
        return;
      }

      setUploadTransfer(
        event.lengthComputable && event.total > 0
          ? event.loaded / event.total * 100
          : null
      );
    };

    xhr.upload.onload = function () {
      if (!uploadIsCurrent(task) || task.finished ||
          uploadState.xhr !== xhr) {
        return;
      }

      setUploadTransfer(100);

      if (task.completed < 1) {
        task.completed = 1;

        setUploadPipeline(1, 1, -1);

        uploadTrackerStatus(
          "Validating",
          "Transfer completed. Awaiting server validation.",
          "active"
        );
      }

      addUploadActivity(
        task, "transferred",
        "Browser request transfer completed.", "complete"
      );

      task.deadline = Date.now() + UPLOAD_POLL_LIMIT_MS;

      scheduleUploadPoll(task, 500);
    };

    function settlePost() {
      if (!uploadIsCurrent(task) || task.finished ||
          uploadState.xhr !== xhr) {
        return false;
      }

      uploadState.xhr = null;
      task.postDone = true;

      return true;
    }

    xhr.onload = function () {
      if (!settlePost()) {
        return;
      }

      if (xhr.status === 401) {
        setSessionUnavailable("Session expired", "Sign in again.");
        return;
      }

      if (xhr.status === 403) {
        clearDocuments();
        uploadMessage("Document upload access denied.", true);
        return;
      }

      if (xhr.status === 201) {
        try {
          const result = JSON.parse(xhr.responseText);

          if (result.status !== "success" ||
              typeof result.document_id !== "string") {
            throw new Error("Invalid upload response.");
          }

          task.documentId = result.document_id;
        } catch (_) {
          uploadMessage(
            "Upload response could not be verified. Checking status.",
            true
          );
        }

      } else if (xhr.status === 422 || xhr.status === 413) {
        task.postRejected = true;

        setUploadPipeline(
          task.completed, -1, Math.min(task.completed, 2)
        );

        finishDocumentUpload(
          task, "Upload rejected",
          "The document was rejected. Check file format and size.",
          "error", false
        );

        return;

      } else {
        uploadMessage(
          "Upload confirmation is unavailable. Checking saved status.",
          true
        );
      }

      if (!task.deadline) {
        task.deadline = Date.now() + UPLOAD_POLL_LIMIT_MS;
      }

      scheduleUploadPoll(task, 0);
    };

    function uncertainPost() {
      if (!settlePost()) {
        return;
      }

      uploadMessage(
        "Connection interrupted. Checking whether the upload was saved.",
        true
      );

      if (!task.deadline) {
        task.deadline = Date.now() + UPLOAD_POLL_LIMIT_MS;
      }

      scheduleUploadPoll(task, 0);
    }

    xhr.onerror = uncertainPost;
    xhr.ontimeout = uncertainPost;
    xhr.onabort = uncertainPost;

    uploadTrackerStatus(
      "Uploading", "Transferring your document securely.", "active"
    );

    addUploadActivity(
      task, "started", "Secure upload request started.", "active"
    );

    xhr.send(body);
  }

  function recoverDocumentTracking(record) {
    if (!isAuthenticated() ||
        state.signingOut ||
        uploadState.busy ||
        !record ||
        typeof record.document_id !== "string" ||
        (uploadState.current &&
         uploadState.current.needsConfirmation)) {
      return;
    }

    clearDocumentUpload();

    const task = {
      session: state.session,
      requestId: null,
      documentId: record.document_id,
      events: new Set(),
      completed: 0,
      deadline: Date.now() + UPLOAD_POLL_LIMIT_MS,
      pollCount: 0,
      postDone: true,
      postRejected: false,
      finished: false,
      latestVersion: 0,
      recovered: true,
    };

    uploadState.current = task;
    uploadState.busy = true;

    updateUploadControls();

    uploadElement("documentTracker").hidden = false;
    uploadElement("documentTrackerName").textContent =
      record.filename || "Private document";
    uploadElement("documentTrackerSize").textContent =
      documentSize(record.size_bytes);

    setUploadTransfer(null);
    setUploadPipeline(0, -1, -1);

    uploadTrackerStatus(
      "Checking status",
      "Retrieving saved document processing status.",
      "active"
    );

    uploadMessage("Recovering saved document status...", false);

    addUploadActivity(
      task, "recovery-started",
      "Checking the saved document status.", "active"
    );

    uploadElement("documentTracker").scrollIntoView({
      block: "nearest",
      behavior: "auto",
    });

    pollDocumentUpload(task);
  }

  function scheduleUploadPoll(task, delay) {
    if (!uploadIsCurrent(task) || !uploadState.busy ||
        task.finished || task.postRejected || uploadState.controller) {
      return;
    }

    if (uploadState.timer !== null) {
      window.clearTimeout(uploadState.timer);
    }

    uploadState.timer = window.setTimeout(function () {
      uploadState.timer = null;
      pollDocumentUpload(task);
    }, delay);
  }

  async function pollDocumentUpload(task) {
    if (!uploadIsCurrent(task) || !uploadState.busy ||
        task.finished || task.postRejected || uploadState.controller) {
      return;
    }

    if (Date.now() >= task.deadline || task.pollCount >= 30) {
      if (uploadState.xhr) {
        uploadState.xhr.abort();
      }

      finishDocumentUpload(
        task, "Confirmation pending",
        "Upload status is not confirmed. Check status before uploading again.",
        "error", true
      );

      return;
    }

    task.pollCount += 1;

    const controller = new AbortController();
    uploadState.controller = controller;

    const timeout = window.setTimeout(function () {
      controller.abort();
    }, 8000);

    try {
      const response = await fetch(
        API_BASE + (
          task.requestId
            ? "/private/documents/uploads/" +
              encodeURIComponent(task.requestId)
            : "/private/documents/" +
              encodeURIComponent(task.documentId)
        ),
        {
          method: "GET",
          headers: {
            Accept: "application/json",
            Authorization: "Bearer " + task.session.accessToken,
          },
          cache: "no-store",
          signal: controller.signal,
        }
      );

      if (!uploadIsCurrent(task) || task.finished ||
          uploadState.controller !== controller) {
        return;
      }

      if (response.status === 401) {
        setSessionUnavailable("Session expired", "Sign in again.");
        return;
      }

      if (response.status === 403) {
        clearDocuments();
        uploadMessage("Document status access denied.", true);
        return;
      }

      if (response.ok) {
        const record = await response.json();

        if (!uploadIsCurrent(task) || task.finished ||
            uploadState.controller !== controller) {
          return;
        }

        applyUploadStatus(task, record);

      } else if (response.status === 404) {
        if (task.recovered || task.latestVersion > 0) {
          clearDocuments();
          uploadMessage(
            "Document is no longer available to this session.", true
          );
          return;
        }

        uploadTrackerStatus(
          "Awaiting confirmation",
          "No saved upload reservation has been confirmed yet.",
          "active"
        );

      } else {
        uploadMessage("Document status is temporarily unavailable.", true);
      }

    } catch (_) {
      if (uploadIsCurrent(task) && !task.finished &&
          uploadState.controller === controller) {
        uploadMessage("Unable to confirm the latest upload status.", true);
      }

    } finally {
      window.clearTimeout(timeout);

      if (uploadState.controller === controller) {
        uploadState.controller = null;
      }

      if (uploadIsCurrent(task) && !task.finished && uploadState.busy) {
        scheduleUploadPoll(task, UPLOAD_POLL_INTERVAL_MS);
      }
    }
  }

  function applyUploadStatus(task, record) {
    if (!record ||
        typeof record.document_id !== "string" ||
        !Number.isSafeInteger(record.version) ||
        record.version < 1 ||
        typeof record.state !== "string") {
      throw new Error("Invalid document status.");
    }

    if (task.documentId &&
        task.documentId !== record.document_id) {
      throw new Error("Document identifier mismatch.");
    }

    if (record.version < task.latestVersion) {
      return;
    }

    if (record.version === task.latestVersion &&
        task.latestState &&
        task.latestState !== record.state) {
      throw new Error("Conflicting document lifecycle status.");
    }

    task.latestState = record.state;

    task.latestVersion = record.version;
    task.documentId = record.document_id;

    const states = {
      created: [
        2, 2, "Storage unconfirmed",
        "Validation passed. Awaiting verified S3 storage."
      ],
      upload_accepted: [
        3, -1, "Uploaded",
        "Securely uploaded - Awaiting indexing."
      ],
      ingestion_pending: [
        3, 3, "Queued",
        "Waiting for Knowledge Base processing."
      ],
      indexing: [
        3, 3, "Indexing",
        "Knowledge Base processing and indexing."
      ],
      authorized: [
        6, -1, "Ready",
        "Document is ready for AI research."
      ],
      ingestion_failed: [
        3, -1, "Indexing failed",
        "Document uploaded, but indexing did not complete."
      ],
    };

    if (!Object.hasOwn(states, record.state)) {
      throw new Error("Unsupported document state.");
    }

    const next = states[record.state];

    task.completed = next[0];

    if (task.recovered) {
      uploadElement("documentTrackerName").textContent =
        record.filename || "Private document";

      uploadElement("documentTrackerSize").textContent =
        documentSize(record.size_bytes);
    }

    setUploadTransfer(task.recovered ? null : 100);

    setUploadPipeline(
      next[0],
      next[1],
      record.state === "ingestion_failed" ? 3 : -1
    );

    const terminal = [
      "upload_accepted", "authorized", "ingestion_failed"
    ].includes(record.state);

    const status = record.state === "ingestion_failed"
      ? "error"
      : terminal ? "complete" : "active";

    uploadTrackerStatus(next[2], next[3], status);

    addUploadActivity(
      task,
      "server-" + record.version + "-" + record.state,
      next[3],
      status,
      record.updated_at || record.created_at || record.uploaded_at
    );

    if (terminal && task.postDone) {
      finishDocumentUpload(
        task, next[2], next[3], status, false
      );

      if (!task.recovered && !documentState.loading) {
        loadDocuments(false);
      }
    }
  }

  function finishDocumentUpload(
    task, label, detail, status, canCheck
  ) {
    if (!uploadIsCurrent(task)) {
      return;
    }

    task.finished = true;
    uploadState.busy = false;

    if (uploadState.timer !== null) {
      window.clearTimeout(uploadState.timer);
      uploadState.timer = null;
    }

    if (uploadState.controller) {
      const controller = uploadState.controller;
      uploadState.controller = null;
      controller.abort();
    }

    if (uploadState.xhr) {
      const xhr = uploadState.xhr;
      uploadState.xhr = null;
      xhr.abort();
    }

    uploadTrackerStatus(label, detail, status);
    uploadMessage(detail, status === "error");

    if (status === "error" && canCheck) {
      setUploadPipeline(
        task.completed, -1, Math.min(task.completed, 5)
      );
    }

    addUploadActivity(
      task, "finished-" + label, detail, status
    );

    task.needsConfirmation = canCheck;

    uploadElement("documentCheckStatus").hidden = !canCheck;
    uploadElement("documentCheckStatus").disabled = !canCheck;

    uploadElement("documentTrackerDismiss").hidden = false;
    uploadElement("documentTrackerDismiss").disabled = false;

    updateUploadControls();
  }

  function bindMobileNavigation() {
    elements.mobileMenuButton.addEventListener("click", function () {
      const isOpen = elements.appSidebar.classList.toggle("is-open");
      elements.appBackdrop.hidden = !isOpen;
      document.body.classList.toggle("nav-open", isOpen);
      elements.mobileMenuButton.setAttribute("aria-expanded", String(isOpen));
      elements.mobileMenuButton.setAttribute(
        "aria-label",
        isOpen ? "Close navigation" : "Open navigation",
      );
    });

    elements.appBackdrop.addEventListener("click", closeMobileNavigation);
    document.addEventListener("keydown", function (event) {
      if (event.key === "Escape") {
        closeMobileNavigation();
      }
    });
  }

  function closeMobileNavigation() {
    elements.appSidebar.classList.remove("is-open");
    elements.appBackdrop.hidden = true;
    document.body.classList.remove("nav-open");
    elements.mobileMenuButton.setAttribute("aria-expanded", "false");
    elements.mobileMenuButton.setAttribute("aria-label", "Open navigation");
  }

  function bindThemeToggle() {
    [elements.themeToggle, elements.welcomeThemeToggle].forEach(function (toggle) {
      toggle.addEventListener("click", function () {
      const nextTheme = elements.root.dataset.theme === "light" ? "dark" : "light";
      applyTheme(nextTheme);
      try {
        window.localStorage.setItem(THEME_STORAGE_KEY, nextTheme);
      } catch (_error) {
        // Theme persistence is optional and must never affect the research flow.
      }
      });
    });
  }

  function initialiseTheme() {
    let savedTheme = null;
    try {
      savedTheme = window.localStorage.getItem(THEME_STORAGE_KEY);
    } catch (_error) {
      // Use the document default when visual preference storage is unavailable.
    }

    applyTheme(savedTheme === "light" ? "light" : "dark");
  }

  function applyTheme(theme) {
    const isLight = theme === "light";
    elements.root.dataset.theme = isLight ? "light" : "dark";
    elements.themeIcon.textContent = isLight ? "☾" : "☼";
    elements.themeToggle.setAttribute(
      "aria-label",
      isLight ? "Switch to dark theme" : "Switch to light theme",
    );
    elements.welcomeThemeToggle.setAttribute(
      "aria-label",
      isLight ? "Switch to dark theme" : "Switch to light theme",
    );
    elements.welcomeThemeToggle.firstElementChild.textContent = elements.themeIcon.textContent;
  }

  function bindResearchComposer() {
    elements.refreshResearchButton =
      document.getElementById("refreshResearchButton");
    elements.refreshResearchButton.addEventListener(
      "click", refreshResearchWorkspace
    );

    elements.topic.addEventListener("input", updateCharacterCount);
    elements.researchButton.addEventListener("click", function () {
      const topic = elements.topic.value.trim();
      if (!topic) {
        showError("Enter a research question before starting.");
        elements.topic.focus();
        return;
      }

      if (topic.length > MAX_TOPIC_LENGTH) {
        showError("Keep the research question within 4000 characters.");
        elements.topic.focus();
        return;
      }

      startResearch(topic);
    });

    elements.stopButton.addEventListener("click", stopResearch);
  }

  function bindAccountControls() {
    elements.signInButton.addEventListener("click", function () {
      startSignIn("User");
    });
    elements.signOutButton.addEventListener("click", signOut);
    elements.welcomeUserLogin.addEventListener("click", function () {
      startSignIn("User");
    });
    elements.welcomeAdminLogin.addEventListener("click", function () {
      startSignIn("Admin");
    });
    elements.welcomeSwitchAccount.addEventListener("click", switchCognitoAccount);
  }

  async function initialiseAuthentication() {
    const introEntry =
      window.location.pathname === "/" &&
      !window.location.hash &&
      Array.from(new URLSearchParams(window.location.search).keys())
        .every(key =>
          /^utm_[a-z0-9_]+$/i.test(key) ||
          ["gclid", "fbclid", "msclkid", "li_fat_id",
           "igshid", "dclid", "gbraid", "wbraid"].includes(key)
        );

    if (!window.NovaMindAuth) {
      setSessionUnavailable("Sign-in unavailable", "Secure authentication resources are unavailable.");
      return;
    }
    authClient = window.NovaMindAuth.createClient();
    const result = await authClient.initialise();
    if (result.kind === "authenticated") {
      setAuthenticatedSession(result.session.accessToken, result.session.claims, result.session.expiresAt);
      announce("Signed in. Private research is available.");
      return;
    }
    if (result.kind === "role_mismatch") {
      showRoleMismatch(result.expectedRole, result.actualRole);
      return;
    }

    if (introEntry && result.kind !== "rejected") {
      window.location.replace("intro.html");
      return;
    }

    setSessionUnavailable(
      result.kind === "rejected" ? "Sign-in rejected" : "Sign in required",
      result.kind === "rejected"
        ? "The sign-in response could not be verified."
        : "Sign in with Cognito to access private research.",
    );
  }

  function setSessionUnavailable(status, detail) {
    clearDocuments();
    if (authClient) {
      authClient.clearSession();
    }
    if (state.expiryTimer) {
      window.clearTimeout(state.expiryTimer);
      state.expiryTimer = null;
    }
    state.session = {
      authenticated: false,
      role: null,
      accessToken: null,
      expiresAt: 0,
    };
    elements.accountStatus.textContent = status;
    elements.accountDetail.textContent = detail;
    elements.accountRole.hidden = true;
    elements.signInButton.hidden = false;
    elements.signOutButton.hidden = true;
    elements.adminNavItem.hidden = true;
    clearRoleMismatch();
    elements.connectionLabel.textContent = "Access not verified";
    elements.connectionStatusDot.classList.add("status-dot-warning");
    elements.connectionStatusDot.classList.remove("status-dot-active");
    showWelcomePage();
    updateUploadControls();
  }

  function showWelcomePage() {
    elements.welcomePage.hidden = false;
    elements.appShell.hidden = true;
    elements.skipLink.setAttribute("href", "#welcomeMain");
  }

  function showApplication() {
    elements.welcomePage.hidden = true;
    elements.appShell.hidden = false;
    elements.skipLink.setAttribute("href", "#main-content");
  }

  function clearRoleMismatch() {
    elements.welcomeAccessDenied.hidden = true;
    elements.welcomeAccessDenied.textContent = "";
    elements.welcomeSwitchAccount.hidden = true;
  }

  function showRoleMismatch(expectedRole, actualRole) {
    setSessionUnavailable(
      "Access denied",
      "This account is not assigned to the requested workspace.",
    );
    elements.welcomeAccessDenied.textContent =
      "This account has " + actualRole + " access, not " + expectedRole + " access. " +
      "Sign out to use a permitted account.";
    elements.welcomeAccessDenied.hidden = false;
    elements.welcomeSwitchAccount.hidden = false;
    announce("Access denied for the requested workspace.");
  }

  async function startSignIn(roleIntent) {
    try {
      clearRoleMismatch();
      if (!authClient) {
        throw new Error("Authentication is unavailable.");
      }
      if (roleIntent === "Admin") {
        window.location.assign("admin.html");
        return;
      }
      await authClient.startSignIn(roleIntent);
    } catch (_error) {
      showError("Secure sign-in could not be started in this browser.");
      updateRunStatus("Sign-in unavailable", "Access unavailable");
    }
  }

  function setAuthenticatedSession(accessToken, claims, expiresAt) {
    clearDocuments();
    const role = roleFromGroups(claims["cognito:groups"]);
    state.session = {
      authenticated: true,
      role: role,
      accessToken: accessToken,
      expiresAt: expiresAt,
    };
    if (state.expiryTimer) {
      window.clearTimeout(state.expiryTimer);
    }
    state.expiryTimer = window.setTimeout(function () {
      setSessionUnavailable("Session expired", "Sign in again to continue private research.");
      announce("Your browser session expired.");
    }, Math.min(Math.max(expiresAt - Date.now(), 0), 2147483647));

    elements.accountStatus.textContent = "Authenticated";
    elements.accountDetail.textContent =
      role === "Admin"
        ? "Token indicates Admin. Backend authorization remains required."
        : role === "User"
          ? "Token indicates User. Backend authorization remains required."
          : "Token group display is unavailable. Backend authorization remains required.";
    elements.accountRole.textContent = role;
    elements.accountRole.hidden = false;
    elements.signInButton.hidden = true;
    elements.signOutButton.hidden = false;
    elements.adminNavItem.hidden = role !== "Admin";
    elements.connectionLabel.textContent = "Authenticated";
    elements.connectionStatusDot.classList.remove("status-dot-warning");
    elements.connectionStatusDot.classList.add("status-dot-active");
    clearRoleMismatch();
    showApplication();
    state.signingOut = false;
    updateUploadControls();
    uploadMessage("Select a document to upload securely.", false);

    if (!document.getElementById("documentsView").hidden) {
      loadDocuments(false);
    }

    updateRunStatus("Ready for a question", "Authenticated");
  }

  function isAuthenticated() {
    return (
      state.session.authenticated === true &&
      typeof state.session.accessToken === "string" &&
      state.session.expiresAt > Date.now()
    );
  }

  function roleFromGroups(groups) {
    if (Array.isArray(groups) && groups.includes("Admin")) {
      return "Admin";
    }
    if (Array.isArray(groups) && groups.includes("User")) {
      return "User";
    }
    return "Authenticated";
  }

  async function signOut() {
    if (!isAuthenticated() || state.signingOut) {
      return;
    }

    state.signingOut = true;
    elements.signOutButton.disabled = true;
    elements.signOutButton.textContent = "Signing out...";

    setSessionUnavailable("Signed out", "No authenticated browser session is active.");
    authClient.signOut();
  }

  function switchCognitoAccount() {
    setSessionUnavailable("Sign out required", "Use a permitted account to enter this workspace.");
    authClient.switchAccount();
  }

  function updateCharacterCount() {
    const length = elements.topic.value.length;
    elements.topicCount.textContent = length + " / " + MAX_TOPIC_LENGTH;
    elements.topicCount.classList.toggle("is-near-limit", length > 450);
  }

  async function startResearch(topic) {
    if (state.activeController) {
      return;
    }
    if (!isAuthenticated()) {
      showAuthRequired();
      return;
    }
    if (!topic || topic.length > MAX_TOPIC_LENGTH) {
      showError("Keep the research question between 1 and 4000 characters.");
      return;
    }

    state.activeController = new AbortController();
    state.userStopped = false;
    state.runCompleted = false;
    state.runFailed = false;
    state.requestTimedOut = false;

    resetRunOutput();
    setRunningState(true);
    updateRunStatus("Research request active", "Researching...");
    addActivity("Authenticated research request sent.", "Started");
    setProgress(25);
    const timeout = window.setTimeout(function () {
      state.requestTimedOut = true;
      state.activeController.abort();
    }, REQUEST_TIMEOUT_MS);

    try {
      const response = await fetch(API_BASE + "/private/research", {
        method: "POST",
        headers: {
          Accept: "application/json",
          Authorization: "Bearer " + state.session.accessToken,
          "Content-Type": "application/json",
        },
        body: JSON.stringify({ question: topic }),
        signal: state.activeController.signal,
      });

      if (response.status === 401 || response.status === 403) {
        showAuthRequired();
        return;
      }

      if (!response.ok) {
        const errorPayload = await responseJson(response);
        if (response.status === 422) {
          throw new Error("The research question was rejected. Use 1 to 4000 characters.");
        }
        throw new Error(apiErrorMessage(errorPayload, "The research service is not available right now."));
      }

      const payload = await responseJson(response);
      if (!payload || typeof payload !== "object") {
        throw new Error("The research service returned an invalid response.");
      }
      renderResearchResponse(payload);
    } catch (error) {
      if (error.name === "AbortError" && state.userStopped) {
        updateRunStatus("Browser request cancelled", "Request cancelled");
        addActivity(
          "The browser request was cancelled. Server-side cancellation is not guaranteed.",
          "Cancelled",
        );
        announce("Research request cancelled in the browser.");
        return;
      }

      if (error.name === "AbortError" && state.requestTimedOut) {
        showError("The research request timed out. Please try a more focused question.");
        updateRunStatus("Research timed out", "Needs attention");
        return;
      }

      if (!state.userStopped) {
        showError(error instanceof Error ? error.message : "We could not complete this research run.");
        updateRunStatus("Research unavailable", "Needs attention");
      }
    } finally {
      window.clearTimeout(timeout);
      state.activeController = null;
      setRunningState(false);
    }
  }

  async function responseJson(response) {
    try {
      return await response.json();
    } catch (_error) {
      return null;
    }
  }

  function apiErrorMessage(payload, fallback) {
    if (payload && typeof payload === "object") {
      if (typeof payload.detail === "string" && payload.detail.trim()) {
        return payload.detail;
      }
      if (payload.error && typeof payload.error.message === "string") {
        return payload.error.message;
      }
    }
    return fallback;
  }

  function renderResearchResponse(payload) {
    const status = typeof payload.status === "string" ? payload.status : "unknown";
    const answer = typeof payload.answer === "string" ? payload.answer : "";
    const evidence = Array.isArray(payload.evidence) ? payload.evidence : [];
    const citations = Array.isArray(payload.citations) ? payload.citations : [];
    renderReport(answer);
    renderEvidenceAndCitations(evidence, citations);
    renderJobId("");
    elements.resultSection.hidden = false;
    elements.progressStatus.textContent = status === "success" ? "Complete" : "Response received";
    setProgress(100);
    addActivity("Research response received.", status === "success" ? "Complete" : "Response", true);

    if (status === "success") {
      state.runCompleted = true;
      updateRunStatus("Research complete", "Complete");
      announce("Research response is ready.");
      return;
    }

    state.runFailed = true;
    const message = typeof payload.error_code === "string" && payload.error_code
      ? "Research completed without a final answer: " + payload.error_code + "."
      : "Research completed without a final answer.";
    showError(message);
    updateRunStatus("Research needs attention", "Needs attention");
  }

  function renderEvidenceAndCitations(evidence, citations) {
    if (!evidence.length && !citations.length) {
      return;
    }
    const container = document.createElement("section");
    container.className = "report-evidence";

    if (evidence.length) {
      const heading = document.createElement("h3");
      heading.textContent = "Evidence";
      const list = document.createElement("ul");
      evidence.forEach(function (item) {
        if (!item || typeof item !== "object") {
          return;
        }
        const entry = document.createElement("li");
        const text = typeof item.text === "string" ? item.text : "Evidence text unavailable.";
        const title = typeof item.title === "string" ? item.title : "Untitled source";
        entry.textContent = title + ": " + text;
        list.appendChild(entry);
      });
      if (list.childElementCount) {
        container.append(heading, list);
      }
    }

    if (citations.length) {
      const heading = document.createElement("h3");
      heading.textContent = "Citations";
      const list = document.createElement("ul");
      citations.forEach(function (item) {
        if (!item || typeof item !== "object") {
          return;
        }
        const entry = document.createElement("li");
        const title = typeof item.title === "string" ? item.title : "Untitled source";
        const documentId = typeof item.document_id === "string" ? item.document_id : "";
        entry.textContent = documentId ? title + " (" + documentId + ")" : title;
        list.appendChild(entry);
      });
      if (list.childElementCount) {
        container.append(heading, list);
      }
    }

    if (container.childElementCount) {
      elements.reportContent.appendChild(container);
    }
  }

  function addActivity(message, kind, highlighted) {
    const item = document.createElement("li");
    item.className = "activity-item";
    item.classList.toggle("is-highlighted", Boolean(highlighted));

    const marker = document.createElement("span");
    marker.className = "activity-marker";
    marker.setAttribute("aria-hidden", "true");
    marker.textContent = highlighted ? "✓" : "•";

    const text = document.createElement("span");
    text.textContent = message;

    const label = document.createElement("span");
    label.className = "activity-kind";
    label.textContent = kind;

    item.append(marker, text, label);
    elements.activityList.appendChild(item);
    elements.activityList.scrollTop = elements.activityList.scrollHeight;
  }


  function renderReport(report) {
    const output = elements.reportContent;
    output.replaceChildren();

    function create(tag, parent) {
      const node = document.createElement(tag);
      parent.appendChild(node);
      return node;
    }

    function inline(parent, text) {
      const pattern = /(`[^`\n]+`|\*\*[^*\n]+\*\*|__[^_\n]+__|\*[^*\n]+\*|_[^_\n]+_)/g;
      let position = 0;

      for (const match of text.matchAll(pattern)) {
        parent.appendChild(document.createTextNode(
          text.slice(position, match.index)
        ));

        const value = match[0];
        const bold = value.startsWith("**") ||
                     value.startsWith("__");
        const code = value.startsWith("`");
        const node = create(
          code ? "code" : bold ? "strong" : "em",
          parent
        );
        node.textContent = value.slice(
          bold ? 2 : 1, bold ? -2 : -1
        );
        position = match.index + value.length;
      }

      parent.appendChild(document.createTextNode(
        text.slice(position)
      ));
    }

    function cells(line) {
      return line.trim()
        .replace(/^\|/, "")
        .replace(/\|$/, "")
        .split("|").map(cell => cell.trim());
    }

    const lines = String(report || "").split(/\r?\n/);
    let list = null;
    let listType = null;

    for (let i = 0; i < lines.length; i++) {
      const text = lines[i].trim();

      if (!text) {
        list = null;
        continue;
      }

      const item = text.match(/^([-+*]|\d+\.)\s+(.+)$/);

      if (item) {
        const type = /^\d/.test(item[1]) ? "ol" : "ul";

        if (!list || listType !== type) {
          list = create(type, output);
          listType = type;
          if (type === "ol") {
            list.start = parseInt(item[1], 10);
          }
        }

        inline(create("li", list), item[2]);
        continue;
      }

      list = null;

      if (/^```/.test(text)) {
        const code = [];
        while (++i < lines.length &&
               !/^```\s*$/.test(lines[i].trim())) {
          code.push(lines[i]);
        }
        create("code", create("pre", output))
          .textContent = code.join("\n");
        continue;
      }

      const heading = text.match(/^(#{1,6})\s+(.+)$/);

      if (heading) {
        inline(
          create("h" + heading[1].length, output),
          heading[2]
        );
        continue;
      }

      if (/^(---+|\*\*\*+|___+)$/.test(text)) {
        create("hr", output);
        continue;
      }

      const next = lines[i + 1] || "";

      if (text.includes("|") && next.includes("|")) {
        const headers = cells(text);
        const separator = cells(next);

        if (headers.length === separator.length &&
            separator.every(cell => /^:?-{3,}:?$/.test(cell))) {

          const wrapper = create("div", output);
          wrapper.className = "report-table-wrap";

          const table = create("table", wrapper);
          const head = create("tr", create("thead", table));
          headers.forEach(cell => {
            inline(create("th", head), cell);
          });

          const body = create("tbody", table);
          i++;

          while (i + 1 < lines.length &&
                 lines[i + 1].includes("|")) {
            const row = cells(lines[i + 1]);
            if (row.length !== headers.length) break;

            i++;
            const tr = create("tr", body);
            row.forEach(cell => {
              inline(create("td", tr), cell);
            });
          }
          continue;
        }
      }

      if (text.startsWith("> ")) {
        inline(create("blockquote", output), text.slice(2));
        continue;
      }

      inline(create("p", output), text);
    }

    if (!output.childElementCount) {
      create("p", output).textContent =
        "No report content was provided by the research service.";
    }
  }

  function renderJobId(jobId) {
    elements.reportJobId.textContent =
      typeof jobId === "string" && jobId ? jobId : "";
  }

  function stopResearch() {
    if (!state.activeController) {
      return;
    }

    state.userStopped = true;
    state.activeController.abort();
  }


  function refreshResearchWorkspace() {
    if (state.activeController || state.signingOut) {
      return;
    }

    state.userStopped = false;
    state.runCompleted = false;
    state.runFailed = false;
    state.requestTimedOut = false;

    elements.topic.value = "";
    resetRunOutput();
    elements.error.textContent = "";
    elements.progressSection.hidden = true;
    elements.resultSection.hidden = true;

    setProgress(0);
    updateCharacterCount();
    setRunningState(false);

    if (isAuthenticated()) {
      updateRunStatus("Ready for a question", "Authenticated");
    } else {
      updateRunStatus("Authentication required", "Sign-in required");
    }

    elements.topic.focus();
  }

  function resetRunOutput() {
    elements.error.hidden = true;
    elements.authNotice.hidden = true;
    elements.progressSection.hidden = false;
    elements.resultSection.hidden = true;
    elements.activityList.replaceChildren();
    elements.reportContent.replaceChildren();
    elements.reportJobId.textContent = "";
    elements.progressStatus.textContent = "Preparing...";
    elements.progressLineFill.style.width = "0%";
  }

  function setRunningState(isRunning) {
    elements.researchButton.disabled = isRunning;
    elements.stopButton.disabled = !isRunning;
    elements.refreshResearchButton.disabled = isRunning;
    elements.topic.disabled = isRunning;
    elements.researchButton.innerHTML = isRunning
      ? '<span aria-hidden="true">◌</span> Researching...'
      : '<span aria-hidden="true">✦</span> Start research';
  }

  function setProgress(percent) {
    elements.progressLineFill.style.width = percent + "%";
    elements.progressBar.setAttribute("aria-valuenow", String(percent));
  }

  function updateRunStatus(workspaceLabel, connectionLabel) {
    elements.workspaceStatus.textContent = workspaceLabel;
    elements.connectionLabel.textContent = connectionLabel;
    const statusText = (workspaceLabel + " " + connectionLabel).toLowerCase();
    const isWarning =
      /not verified|required|failed|unavailable|incomplete|attention|stopped/.test(
        statusText,
      );
    const isActive = /researching|planning|investigating|verifying/.test(statusText);
    [elements.connectionStatusDot, elements.workspaceStatusDot].forEach(function (dot) {
      dot.classList.toggle("status-dot-warning", isWarning);
      dot.classList.toggle("status-dot-active", isActive && !isWarning);
    });
    elements.overviewRunState.textContent = workspaceLabel;
    elements.overviewRunCaption.textContent =
      workspaceLabel === "Ready for a question"
        ? "No research run has started in this session."
        : "The current session reflects the latest research response.";
    announce(workspaceLabel);
  }

  function showError(message) {
    elements.error.textContent = message;
    elements.error.hidden = false;
    elements.authNotice.hidden = true;
    announce(message);
  }

  function showAuthRequired() {
    state.runFailed = true;
    elements.authNotice.hidden = false;
    elements.error.hidden = true;
    addActivity(
      "Authenticated access is required by the research service.",
      "Access",
      true,
    );
    updateRunStatus("Authentication required", "Sign-in required");
    announce("Authentication is required to run research in this environment.");
  }

  function announce(message) {
    elements.liveRegion.textContent = "";
    window.setTimeout(function () {
      elements.liveRegion.textContent = message;
    }, 0);
  }

  function escapeHtml(value) {
    return value
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#039;");
  }
})();
