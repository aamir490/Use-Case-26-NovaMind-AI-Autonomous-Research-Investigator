(function () {
  "use strict";

  const THEME_STORAGE_KEY = "novamind-theme";
  const REQUEST_TIMEOUT_MS = 8000;
  const API_BASE = window.NovaMindAuth.config.apiBase;
  const elements = {};
  const charts = new Map();
  const chartDefinitions = new Map();
  let authClient = null;
  let session = null;
  let expiryTimer = null;
  let refreshTimer = null;
  let refreshInFlight = false;

  document.addEventListener("DOMContentLoaded", async function () {
    cacheElements();
    initialiseTheme();
    bindControls();
    await initialiseAuthentication();
  });

  function cacheElements() {
    elements.root = document.documentElement;
    elements.themeToggle = document.getElementById("adminThemeToggle");
    elements.authCard = document.getElementById("adminAuthCard");
    elements.authStatus = document.getElementById("adminAuthStatus");
    elements.signIn = document.getElementById("adminSignIn");
    elements.signOut = document.getElementById("adminSignOut");
    elements.switchAccount = document.getElementById("adminSwitchAccount");
    elements.accessDenied = document.getElementById("adminAccessDenied");
    elements.dashboard = document.getElementById("adminDashboard");
    elements.refresh = document.getElementById("refreshMonitoring");
    elements.range = document.getElementById("monitoringRange");
    elements.interval = document.getElementById("refreshInterval");
    elements.dashboardSignOut = document.getElementById("adminDashboardSignOut");
    elements.refreshStatus = document.getElementById("adminRefreshStatus");
    elements.monitoringState = document.getElementById("monitoringState");
    elements.dependencies = document.getElementById("dependencyStatusList");
    elements.agentcoreStatus = document.getElementById("agentcoreStatus");
    elements.llmStatus = document.getElementById("llmStatus");
    elements.apiStatus = document.getElementById("apiStatus");
    elements.ragStatus = document.getElementById("ragStatus");
    elements.infrastructureStatus = document.getElementById("infrastructureStatus");
    elements.metricLists = {
      agentcore: document.getElementById("agentcoreMetrics"),
      bedrock: document.getElementById("llmMetrics"),
      apiGateway: document.getElementById("apiMetrics"),
      lambda: document.getElementById("lambdaMetrics"),
      rag: document.getElementById("ragMetrics"),
      dynamodb: document.getElementById("infrastructureMetrics"),
    };
    elements.charts = {
      research: document.getElementById("researchMetricsChart"),
      agentcore: document.getElementById("agentcoreMetricsChart"),
      bedrock: document.getElementById("llmMetricsChart"),
      api: document.getElementById("apiMetricsChart"),
      rag: document.getElementById("ragMetricsChart"),
      dynamodb: document.getElementById("infrastructureMetricsChart"),
    };
    elements.chartStates = {
      research: document.getElementById("researchChartState"),
      agentcore: document.getElementById("agentcoreChartState"),
      bedrock: document.getElementById("llmChartState"),
      api: document.getElementById("apiChartState"),
      rag: document.getElementById("ragChartState"),
      dynamodb: document.getElementById("infrastructureChartState"),
    };
    elements.kpis = {
      serviceHealth: document.getElementById("kpiServiceHealth"),
      serviceHealthDetail: document.getElementById("kpiServiceHealthDetail"),
      requests: document.getElementById("kpiRequests"),
      requestsDetail: document.getElementById("kpiRequestsDetail"),
      successes: document.getElementById("kpiSuccesses"),
      failures: document.getElementById("kpiFailures"),
      successRate: document.getElementById("kpiSuccessRate"),
      latency: document.getElementById("kpiLatency"),
    };
    elements.sidebarLinks = Array.from(document.querySelectorAll("[data-admin-section]"));
    elements.panels = Array.from(document.querySelectorAll("[data-admin-panel]"));
  }

  function bindControls() {
    elements.themeToggle.addEventListener("click", function () {
      applyTheme(elements.root.dataset.theme === "light" ? "dark" : "light");
      try {
        window.localStorage.setItem(THEME_STORAGE_KEY, elements.root.dataset.theme);
      } catch (_error) {
        // Theme persistence is optional.
      }
    });
    elements.signIn.addEventListener("click", startSignIn);
    elements.signOut.addEventListener("click", signOut);
    elements.dashboardSignOut.addEventListener("click", signOut);
    elements.switchAccount.addEventListener("click", switchAccount);
    elements.refresh.addEventListener("click", refreshMonitoring);
    elements.range.addEventListener("change", refreshMonitoring);
    elements.interval.addEventListener("change", scheduleRefresh);
    elements.sidebarLinks.forEach(function (control) {
      control.addEventListener("click", function () {
        showPanel(control.dataset.adminSection);
      });
    });
    document.addEventListener("visibilitychange", function () {
      if (document.hidden) {
        clearRefreshTimer();
      } else {
        scheduleRefresh();
      }
    });
  }

  async function initialiseAuthentication() {
    if (!window.NovaMindAuth) {
      setUnauthenticated("Sign-in unavailable", "Secure authentication resources are unavailable.");
      return;
    }
    authClient = window.NovaMindAuth.createClient();
    const result = await authClient.initialise();
    if (result.kind === "authenticated") {
      setAuthenticatedSession(result.session);
      return;
    }
    if (result.kind === "role_mismatch") {
      setUnauthenticated("Access denied", "This account is not assigned to the Admin workspace.");
      elements.accessDenied.textContent = "Use an account assigned to the Admin group and membership role.";
      elements.accessDenied.hidden = false;
      elements.switchAccount.hidden = false;
      return;
    }
    setUnauthenticated(
      result.kind === "rejected" ? "Sign-in rejected" : "Sign in required",
      result.kind === "rejected"
        ? "The sign-in response could not be verified."
        : "Continue with Cognito Admin sign-in.",
    );
  }

  async function startSignIn() {
    try {
      await authClient.startSignIn("Admin");
    } catch (_error) {
      setUnauthenticated("Sign-in unavailable", "Secure sign-in could not be started in this browser.");
    }
  }

  function setAuthenticatedSession(nextSession) {
    session = nextSession;
    elements.authCard.hidden = true;
    elements.dashboard.hidden = false;
    elements.accessDenied.hidden = true;
    showPanel("overview");
    if (expiryTimer) {
      window.clearTimeout(expiryTimer);
    }
    expiryTimer = window.setTimeout(function () {
      setUnauthenticated("Session expired", "Sign in again to access server-authorized monitoring.");
    }, Math.min(Math.max(session.expiresAt - Date.now(), 0), 2147483647));
    refreshMonitoring();
  }

  function setUnauthenticated(status, detail) {
    if (expiryTimer) {
      window.clearTimeout(expiryTimer);
      expiryTimer = null;
    }
    clearRefreshTimer();
    session = null;
    if (authClient) {
      authClient.clearSession();
    }
    resetMonitoring("Sign in required");
    elements.authStatus.textContent = status + ". " + detail;
    elements.authCard.hidden = false;
    elements.dashboard.hidden = true;
    elements.signIn.hidden = false;
    elements.signOut.hidden = true;
    elements.accessDenied.hidden = true;
    elements.switchAccount.hidden = true;
  }

  function signOut() {
    setUnauthenticated("Signed out", "No authenticated browser session is active.");
    authClient.signOut();
  }

  function switchAccount() {
    setUnauthenticated("Sign out required", "Use a permitted account to enter this workspace.");
    authClient.switchAccount();
  }

  function showPanel(section) {
    if (!section) {
      return;
    }
    elements.sidebarLinks.forEach(function (control) {
      const active = control.dataset.adminSection === section;
      control.classList.toggle("is-active", active);
      control.setAttribute("aria-current", active ? "page" : "false");
    });
    elements.panels.forEach(function (panel) {
      const active = panel.dataset.adminPanel === section;
      panel.hidden = !active;
      panel.classList.toggle("is-visible", active);
    });
  }

  async function refreshMonitoring() {
    if (refreshInFlight) {
      return;
    }
    if (!session || session.expiresAt <= Date.now()) {
      setUnauthenticated("Session expired", "Sign in again to access server-authorized monitoring.");
      return;
    }
    refreshInFlight = true;
    elements.refresh.disabled = true;
    elements.monitoringState.textContent = "Loading";
    elements.refreshStatus.textContent = "Loading server-authorized monitoring.";
    const selectedWindow = elements.range.value;
    try {
      const [health, observability] = await Promise.all([
        authenticatedGet("/private/admin/status"),
        authenticatedGet(
          "/private/admin/research-metrics?window=" +
            encodeURIComponent(selectedWindow) +
            "&detail=observability",
        ),
      ]);
      renderHealth(health);
      renderObservability(observability, selectedWindow);
      elements.refreshStatus.textContent = "Monitoring refreshed from protected server responses.";
    } catch (error) {
      if (error && (error.status === 401 || error.status === 403)) {
        setUnauthenticated("Access denied", "Your active membership does not permit monitoring.");
        elements.accessDenied.textContent = "Server authorization denied access to monitoring.";
        elements.accessDenied.hidden = false;
        elements.switchAccount.hidden = false;
        return;
      }
      resetMonitoring("Unavailable");
      elements.refreshStatus.textContent = "Monitoring is unavailable. No values were displayed.";
    } finally {
      refreshInFlight = false;
      elements.refresh.disabled = false;
      scheduleRefresh();
    }
  }

  function scheduleRefresh() {
    clearRefreshTimer();
    const seconds = Number(elements.interval.value);
    if (
      !session ||
      document.hidden ||
      !Number.isInteger(seconds) ||
      seconds < 30 ||
      refreshInFlight
    ) {
      return;
    }
    refreshTimer = window.setTimeout(refreshMonitoring, seconds * 1000);
  }

  function clearRefreshTimer() {
    if (refreshTimer) {
      window.clearTimeout(refreshTimer);
      refreshTimer = null;
    }
  }

  async function authenticatedGet(path) {
    const controller = new AbortController();
    const timeout = window.setTimeout(function () {
      controller.abort();
    }, REQUEST_TIMEOUT_MS);
    try {
      const response = await fetch(API_BASE + path, {
        method: "GET",
        headers: {
          Accept: "application/json",
          Authorization: "Bearer " + session.accessToken,
        },
        signal: controller.signal,
      });
      const payload = await responseJson(response);
      if (!response.ok) {
        const error = new Error("Monitoring request failed.");
        error.status = response.status;
        throw error;
      }
      if (!payload || typeof payload !== "object") {
        throw new Error("Monitoring response is invalid.");
      }
      return payload;
    } finally {
      window.clearTimeout(timeout);
    }
  }

  function renderHealth(payload) {
    const dependencies = Array.isArray(payload.dependencies) ? payload.dependencies : [];
    const unavailable = dependencies.filter(function (dependency) {
      return dependency && dependency.status !== "healthy" && dependency.status !== "disabled";
    });
    const healthy = dependencies.length > 0 && unavailable.length === 0;
    elements.monitoringState.textContent = healthy ? "Healthy" : "Attention required";
    elements.kpis.serviceHealth.textContent = healthy ? "Healthy" : "Unavailable";
    elements.kpis.serviceHealthDetail.textContent = dependencies.length
      ? unavailable.length
        ? "One or more scoped dependencies are unavailable."
        : "All reported dependencies are healthy or disabled."
      : "No verified dependency health response is available.";
    renderDependencyList(dependencies);
    renderDependencyPanels(dependencies);
  }

  function renderDependencyList(dependencies) {
    elements.dependencies.replaceChildren();
    if (!dependencies.length) {
      appendDependency("No verified dependency health response is available.", "unavailable");
      return;
    }
    dependencies.forEach(function (dependency) {
      const name = String(dependency && dependency.name ? dependency.name : "dependency");
      const status = String(dependency && dependency.status ? dependency.status : "unavailable");
      appendDependency(name + ": " + status, status);
    });
  }

  function appendDependency(label, state) {
    const item = document.createElement("li");
    item.className = "admin-dependency-status admin-dependency-status-" + state;
    item.textContent = label;
    elements.dependencies.appendChild(item);
  }

  function renderDependencyPanels(dependencies) {
    const byName = Object.fromEntries(
      dependencies
        .filter(function (dependency) {
          return dependency && typeof dependency.name === "string";
        })
        .map(function (dependency) {
          return [dependency.name, dependency.status];
        }),
    );
    elements.agentcoreStatus.textContent = "Runtime health: " + dependencyText(byName.agentcore_runtime);
    elements.ragStatus.textContent = "Knowledge Base: " + dependencyText(byName.knowledge_base);
    elements.infrastructureStatus.textContent = [
      "Membership table: " + dependencyText(byName.membership_table),
      "Document lifecycle table: " + dependencyText(byName.document_lifecycle_table),
    ].join(" · ");
  }

  function dependencyText(state) {
    return typeof state === "string" ? state : "Not configured";
  }

  function renderObservability(payload, selectedWindow) {
    const services = payload && typeof payload.services === "object" ? payload.services : {};
    const research = payload && typeof payload.research === "object" ? payload.research : null;
    renderOverview(research, selectedWindow);
    renderServiceSection("agentcore", services.agentcore, elements.metricLists.agentcore, elements.agentcoreStatus);
    renderServiceSection("bedrock", services.bedrock, elements.metricLists.bedrock, elements.llmStatus);
    renderServiceSection("api_gateway", services.api_gateway, elements.metricLists.apiGateway, elements.apiStatus);
    renderServiceSection("lambda", services.lambda, elements.metricLists.lambda, elements.apiStatus, true);
    renderServiceSection("rag", services.rag, elements.metricLists.rag, elements.ragStatus);
    renderServiceSection("dynamodb", services.dynamodb, elements.metricLists.dynamodb, elements.infrastructureStatus, true);

    const rag = payload && typeof payload.rag === "object" ? payload.rag : null;
    if (!rag || rag.available !== true) {
      elements.ragStatus.textContent = rag && rag.detail ? rag.detail : "Not configured";
    }
    renderObservabilityCharts(services);
  }

  function renderOverview(research, selectedWindow) {
    if (!hasMeasuredResearch(research)) {
      setMetricKpisUnavailable();
      destroyChart("research", "Measured research metrics are unavailable for the selected window.");
      return;
    }
    const successRate = ((research.success_count / research.request_count) * 100).toFixed(1) + "%";
    elements.kpis.requests.textContent = String(research.request_count);
    elements.kpis.requestsDetail.textContent = "Measured during " + selectedWindow + ".";
    elements.kpis.successes.textContent = String(research.success_count);
    elements.kpis.failures.textContent = String(research.failure_count);
    elements.kpis.successRate.textContent = successRate;
    elements.kpis.latency.textContent = formatNumber(research.average_latency_ms) + " ms";
  }

  function hasMeasuredResearch(research) {
    return (
      research &&
      research.available === true &&
      Number.isInteger(research.request_count) &&
      Number.isInteger(research.success_count) &&
      Number.isInteger(research.failure_count) &&
      Number.isFinite(research.average_latency_ms) &&
      research.request_count > 0 &&
      research.success_count >= 0 &&
      research.failure_count >= 0 &&
      research.success_count + research.failure_count === research.request_count
    );
  }

  function renderServiceSection(name, service, list, state, preserveState) {
    if (!service || typeof service !== "object") {
      renderMetricList(list, {});
      if (!preserveState) {
        state.textContent = "Not configured";
      }
      return;
    }
    renderMetricList(list, service.metrics);
    if (!preserveState) {
      state.textContent = service.complete
        ? "All configured measurements are complete."
        : service.available
          ? "Some configured measurements are unavailable."
          : "No measurements are available for this window.";
    }
  }

  function renderMetricList(list, metrics) {
    list.replaceChildren();
    const entries = metrics && typeof metrics === "object" ? Object.entries(metrics) : [];
    if (!entries.length) {
      const detail = document.createElement("dd");
      detail.textContent = "Unavailable";
      list.appendChild(detail);
      return;
    }
    entries.forEach(function ([key, measurement]) {
      const term = document.createElement("dt");
      term.textContent = metricLabel(key);
      const detail = document.createElement("dd");
      detail.textContent = formatMeasurement(measurement);
      const card = document.createElement("div");
      card.className = "admin-metric-card";
      card.append(term, detail);
      list.appendChild(card);
    });
  }

  function formatMeasurement(measurement) {
    if (!measurement || measurement.available !== true || !Number.isFinite(measurement.value)) {
      return "Unavailable";
    }
    const unit = typeof measurement.unit === "string" && measurement.unit ? " " + measurement.unit : "";
    return formatNumber(measurement.value) + unit;
  }

  function metricLabel(key) {
    return String(key)
      .replace(/_/g, " ")
      .replace(/\b\w/g, function (letter) {
        return letter.toUpperCase();
      });
  }

  function renderObservabilityCharts(services) {
    const research = services.research && services.research.metrics;
    renderSeriesChart("research", [series(research, "successes", "Successes", "#46c28f"), series(research, "failures", "Failures", "#f07f7f")], "Measured research outcomes.");
    const agentcore = services.agentcore && services.agentcore.metrics;
    renderSeriesChart("agentcore", [series(agentcore, "invocations", "Invocations", "#6da8ff"), series(agentcore, "errors", "Errors", "#f07f7f"), series(agentcore, "throttles", "Throttles", "#f4bd62")], "Measured AgentCore invocation outcomes.");
    const bedrock = services.bedrock && services.bedrock.metrics;
    renderSeriesChart("bedrock", [series(bedrock, "invocations", "Invocations", "#6da8ff"), series(bedrock, "input_tokens", "Input tokens", "#8e7dff"), series(bedrock, "output_tokens", "Output tokens", "#46c28f")], "Model-level AWS/Bedrock measurements; not exclusively NovaMind usage.");
    const api = services.api_gateway && services.api_gateway.metrics;
    const lambda = services.lambda && services.lambda.metrics;
    renderSeriesChart("api", [series(api, "requests", "API requests", "#6da8ff"), series(api, "server_errors", "API 5xx", "#f07f7f"), series(lambda, "invocations", "Lambda invocations", "#46c28f"), series(lambda, "errors", "Lambda errors", "#f4bd62")], "Measured API Gateway and Lambda count metrics.");
    const rag = services.rag && services.rag.metrics;
    renderSeriesChart(
      "rag",
      [
        series(rag, "retrieval_requests", "Retrieval requests", "#6da8ff"),
        series(rag, "retrieval_successes", "Retrieval successes", "#46c28f"),
        series(rag, "retrieval_failures", "Retrieval failures", "#f07f7f"),
        series(rag, "authorized_chunks", "Authorized chunks", "#8e7dff"),
      ],
      "Measured private RAG aggregates without document or identity content.",
    );
    const dynamodb = services.dynamodb && services.dynamodb.metrics;
    renderSeriesChart("dynamodb", [series(dynamodb, "membership_table_read_capacity_units", "Membership reads", "#6da8ff"), series(dynamodb, "membership_table_write_capacity_units", "Membership writes", "#8e7dff"), series(dynamodb, "document_lifecycle_table_read_capacity_units", "Lifecycle reads", "#46c28f"), series(dynamodb, "document_lifecycle_table_write_capacity_units", "Lifecycle writes", "#f4bd62")], "Measured DynamoDB consumed capacity units.");
  }

  function series(metrics, key, label, color) {
    const measurement = metrics && metrics[key];
    return {
      label: label,
      color: color,
      points:
        measurement && measurement.available === true && Array.isArray(measurement.datapoints)
          ? measurement.datapoints
          : [],
    };
  }


  function createObservabilityChart(key, canvas, config) {
    const unitFor = label => {
      const s = String(label || "").toLowerCase();
      if (/\bms\b|milliseconds?/.test(s)) return "Milliseconds";
      if (/\bseconds?\b|\bsec\b/.test(s)) return "Seconds";
      if (/%|percent/.test(s)) return "Percentage";
      if (/\brate\b|ratio|latency|duration/.test(s)) return label;
      if (/tokens?/.test(s)) return "Tokens";
      if (/bytes?/.test(s)) return label;
      if (/count|requests?|invocations?|errors?|success|failures?|throttl|retrievals?/.test(s)) return "Count";
      return label || "Measured value";
    };

    const groups = new Map();
    const originalY = config.options.scales.y;

    config.data.datasets.forEach(dataset => {
      const unit = unitFor(dataset.label);

      if (!groups.has(unit)) {
        groups.set(unit, groups.size === 0 ? "y" : "y" + groups.size);
      }

      dataset.yAxisID = groups.get(unit);

      const useBar =
        (key === "bedrock" && unit === "Tokens") ||
        (["api", "rag"].includes(key) && unit === "Count");

      dataset.type = useBar ? "bar" : "line";
      dataset.borderWidth = useBar ? 1 : 2;
      dataset.pointRadius = 2;
      dataset.pointHoverRadius = 5;
      dataset.tension = 0;
      dataset.spanGaps = false;

      dataset.fill =
        key === "research" &&
        /success/i.test(dataset.label || "") &&
        !useBar ? "origin" : false;

      if (useBar) {
        dataset.backgroundColor = dataset.borderColor;
        dataset.borderRadius = 4;
        dataset.maxBarThickness = 30;
      } else if (dataset.fill &&
                 /^#[0-9a-f]{6}$/i.test(dataset.borderColor || "")) {
        dataset.backgroundColor = dataset.borderColor + "22";
      }
    });

    for (const [unit, id] of groups) {
      config.options.scales[id] = {
        ...originalY,
        type: "linear",
        position: id === "y" ? "left" : "right",
        title: {
          display: groups.size > 1,
          text: unit,
          color: originalY.ticks.color
        },
        grid: {
          ...originalY.grid,
          drawOnChartArea: id === "y"
        }
      };
    }

    config.options.scales.x.ticks.maxTicksLimit = 7;

    config.options.interaction = {
      mode: "index",
      intersect: false
    };

    Object.assign(config.options.plugins.legend.labels, {
      usePointStyle: true,
      boxWidth: 10,
      padding: 16
    });

    config.options.plugins.tooltip = {
      ...config.options.plugins.tooltip,
      enabled: true,
      padding: 12,
      cornerRadius: 8
    };

    return new window.Chart(canvas.getContext("2d"), config);
  }

  function renderSeriesChart(key, definitions, availableMessage) {
    chartDefinitions.set(key, { definitions: definitions, availableMessage: availableMessage });
    const canvas = elements.charts[key];
    const state = elements.chartStates[key];
    const usable = definitions.filter(function (definition) {
      return Array.isArray(definition.points) && definition.points.length > 0;
    });
    if (typeof window.Chart !== "function") {
      destroyChart(key, "Chart rendering is not configured. Measured values remain available above.", false);
      return;
    }
    if (!usable.length) {
      destroyChart(key, "No complete measurements are available for the selected window.", false);
      return;
    }
    const labels = Array.from(
      new Set(
        usable.flatMap(function (definition) {
          return definition.points.map(function (point) {
            return point.timestamp;
          });
        }),
      ),
    ).sort();
    destroyChart(key, "", false);
    canvas.hidden = false;
    state.textContent = availableMessage;
    const isLight = elements.root.dataset.theme === "light";
    const textColor = isLight ? "#1f2a44" : "#eef2ff";
    const gridColor = isLight ? "rgba(31, 42, 68, 0.12)" : "rgba(238, 242, 255, 0.14)";
    charts.set(
      key,
      createObservabilityChart(key, canvas, {
        type: "line",
        data: {
          labels: labels,
          datasets: usable.map(function (definition) {
            const values = new Map(
              definition.points.map(function (point) {
                return [point.timestamp, point.value];
              }),
            );
            return {
              label: definition.label,
              data: labels.map(function (label) {
                return values.has(label) ? values.get(label) : null;
              }),
              borderColor: definition.color,
              backgroundColor: definition.color,
              borderWidth: 2,
              pointRadius: 2,
              spanGaps: false,
              tension: 0.25,
            };
          }),
        },
        options: {
          responsive: true,
          maintainAspectRatio: false,
          animation: false,
          plugins: { legend: { labels: { color: textColor } } },
          scales: {
            x: { ticks: { color: textColor, maxRotation: 0 }, grid: { color: gridColor } },
            y: { beginAtZero: true, ticks: { color: textColor }, grid: { color: gridColor } },
          },
        },
      }),
    );
  }

  function destroyChart(key, message, clearDefinition) {
    const existing = charts.get(key);
    if (existing) {
      existing.destroy();
      charts.delete(key);
    }
    if (clearDefinition) {
      chartDefinitions.delete(key);
    }
    const canvas = elements.charts[key];
    const state = elements.chartStates[key];
    if (canvas) {
      canvas.hidden = true;
    }
    if (state && message) {
      state.textContent = message;
    }
  }

  function setMetricKpisUnavailable() {
    elements.kpis.requests.textContent = "Unavailable";
    elements.kpis.requestsDetail.textContent = "No complete measurement";
    elements.kpis.successes.textContent = "Unavailable";
    elements.kpis.failures.textContent = "Unavailable";
    elements.kpis.successRate.textContent = "Unavailable";
    elements.kpis.latency.textContent = "Unavailable";
  }

  function resetMonitoring(state) {
    elements.monitoringState.textContent = state;
    elements.kpis.serviceHealth.textContent = state;
    elements.kpis.serviceHealthDetail.textContent = "No verified dependency health response is available.";
    setMetricKpisUnavailable();
    renderDependencyList([]);
    elements.agentcoreStatus.textContent = "Not configured";
    elements.llmStatus.textContent = "Not configured";
    elements.apiStatus.textContent = "Not configured";
    elements.ragStatus.textContent = "Not configured";
    elements.infrastructureStatus.textContent = "Not configured";
    Object.values(elements.metricLists).forEach(function (list) {
      renderMetricList(list, {});
    });
    Object.keys(elements.charts).forEach(function (key) {
      destroyChart(key, "No measured metrics are available.", true);
    });
  }

  function initialiseTheme() {
    let savedTheme = null;
    try {
      savedTheme = window.localStorage.getItem(THEME_STORAGE_KEY);
    } catch (_error) {
      // The default theme remains available without preference storage.
    }
    applyTheme(savedTheme === "light" ? "light" : "dark");
  }

  function applyTheme(theme) {
    const isLight = theme === "light";
    elements.root.dataset.theme = isLight ? "light" : "dark";
    elements.themeToggle.setAttribute("aria-label", isLight ? "Switch to dark theme" : "Switch to light theme");
    elements.themeToggle.firstElementChild.textContent = isLight ? "☾" : "☼";
    const definitions = Array.from(chartDefinitions.entries());
    definitions.forEach(function ([key, definition]) {
      renderSeriesChart(key, definition.definitions, definition.availableMessage);
    });
  }

  function formatNumber(value) {
    return new Intl.NumberFormat(undefined, { maximumFractionDigits: 2 }).format(value);
  }

  async function responseJson(response) {
    try {
      return await response.json();
    } catch (_error) {
      return null;
    }
  }
})();
