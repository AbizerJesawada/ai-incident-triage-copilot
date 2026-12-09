const API_BASE_URL = import.meta.env.VITE_API_BASE_URL
  || "http://localhost:8000";

const TOKEN_STORAGE_KEY = "incident-copilot-access-token";

// The demo API runs on a free instance that sleeps when idle. Render rejects
// requests while the instance boots, so retry briefly and tell the UI to show
// a wake-up notice instead of failing the first page load.
const WAKEUP_EVENT = "api-wakeup";
const RETRYABLE_STATUS = new Set([502, 503, 504]);
const MAX_ATTEMPTS = 4;
const RETRY_DELAY_MS = 5000;
const REQUEST_TIMEOUT_MS = 25000;

// Show the wake-up notice while a request is still pending rather than only
// after it fails; a cold instance takes ~30 seconds to answer the first call.
const SLOW_REQUEST_NOTICE_MS = 5000;

// AI endpoints call Gemini and regularly take 10-30 seconds, so they need a
// longer budget than ordinary reads. Aborting them made the post-incident
// review look like a failure while the server was still writing it.
const AI_REQUEST_TIMEOUT_MS = 120000;
const AI_PATH_MARKERS = ["/briefing", "/post-incident-review"];
const SAFE_METHODS = new Set(["GET", "HEAD", "OPTIONS"]);

// Login does not create domain rows, so retrying it during a cold start is
// harmless. Other writes are not retried: a lost response after the server
// applied the change would create a duplicate.
const IDEMPOTENT_WRITE_PATHS = new Set(["/auth/login"]);

function announceWakeup(active) {
  window.dispatchEvent(
    new CustomEvent(WAKEUP_EVENT, { detail: { active } }),
  );
}

function isAiPath(path) {
  return AI_PATH_MARKERS.some((marker) => path.includes(marker));
}

function requestTimeoutMs(path) {
  return isAiPath(path) ? AI_REQUEST_TIMEOUT_MS : REQUEST_TIMEOUT_MS;
}

async function fetchWithTimeout(url, options, timeoutMs) {
  const controller = new AbortController();
  const timer = setTimeout(
    () => controller.abort(),
    timeoutMs,
  );

  try {
    return await fetch(url, {
      ...options,
      signal: controller.signal,
    });
  } finally {
    clearTimeout(timer);
  }
}

function canRetry(method, path) {
  return SAFE_METHODS.has(method) || IDEMPOTENT_WRITE_PATHS.has(path);
}

function isRetryableFailure(error, method, path) {
  if (!canRetry(method, path)) {
    // Network failures and timeouts are ambiguous: the write may already
    // have been applied, so retrying could create a duplicate.
    return false;
  }

  if (error instanceof TypeError) {
    // For a read, a failed connection is safe to retry.
    return true;
  }

  if (error.name === "AbortError") {
    // Our own timeout fired. Reads are safe to retry.
    return true;
  }

  return false;
}

export function getAccessToken() {
  return sessionStorage.getItem(TOKEN_STORAGE_KEY);
}

export function saveAccessToken(token) {
  sessionStorage.setItem(TOKEN_STORAGE_KEY, token);
}

export function clearAccessToken() {
  sessionStorage.removeItem(TOKEN_STORAGE_KEY);
}

async function request(path, options = {}) {
  const headers = new Headers(options.headers);
  const token = getAccessToken();

  if (token) {
    headers.set("Authorization", `Bearer ${token}`);
  }

  const url = `${API_BASE_URL}${path}`;
  const fetchOptions = { ...options, headers };
  const method = (options.method || "GET").toUpperCase();
  const timeoutMs = requestTimeoutMs(path);
  const slowNoticeMs = isAiPath(path) ? 0 : SLOW_REQUEST_NOTICE_MS;
  let response;

  for (let attempt = 1; ; attempt += 1) {
    let attemptResponse;
    const slowTimer = slowNoticeMs
      ? setTimeout(() => announceWakeup(true), slowNoticeMs)
      : null;

    try {
      attemptResponse = await fetchWithTimeout(
        url,
        fetchOptions,
        timeoutMs,
      );
    } catch (error) {
      if (error.name === "AbortError" && !canRetry(method, path)) {
        throw new Error(
          "The demo API is taking too long to respond. It may still be "
          + "waking up — wait a minute and try again.",
          { cause: error },
        );
      }

      if (!isRetryableFailure(error, method, path)) {
        if (error instanceof TypeError && !canRetry(method, path)) {
          throw new Error(
            "The demo API could not be reached. This action was not retried "
            + "automatically to avoid a duplicate — check whether it was "
            + "applied before trying again.",
            { cause: error },
          );
        }

        throw error;
      }
    } finally {
      if (slowTimer) {
        clearTimeout(slowTimer);
      }
    }

    response = attemptResponse;

    if (response && !RETRYABLE_STATUS.has(response.status)) {
      announceWakeup(false);
      break;
    }

    if (response && !canRetry(method, path)) {
      // A non-idempotent write hit a gateway error. The server may or may
      // not have applied it, so do not resend it automatically.
      announceWakeup(false);
      break;
    }

    if (attempt >= MAX_ATTEMPTS) {
      announceWakeup(false);

      if (!response) {
        throw new Error(
          "The demo API did not respond. It may still be waking up — "
          + "try again in about a minute.",
        );
      }

      break;
    }

    announceWakeup(true);
    await new Promise((resolve) => setTimeout(resolve, RETRY_DELAY_MS));
  }

  if (
    response.status === 401
    && path !== "/auth/login"
  ) {
    clearAccessToken();
    window.dispatchEvent(new Event("auth-expired"));
  }

  if (!response.ok) {
    if (RETRYABLE_STATUS.has(response.status) && !canRetry(method, path)) {
      throw new Error(
        "The demo API may be waking up. This action was not retried "
        + "automatically to avoid a duplicate — wait a minute, check "
        + "whether it was applied, and try again.",
      );
    }

    let message = "Something went wrong.";

    try {
      const body = await response.json();
      message = body.detail || message;
    } catch {
      // Keep the default message when the API has no JSON body.
    }

    throw new Error(message);
  }

  if (response.status === 204) {
    return null;
  }

  return response.json();
}

export function registerUser(data) {
  return request("/auth/register", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify(data),
  });
}

export async function loginUser(data) {
  const loginResult = await request("/auth/login", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify(data),
  });

  saveAccessToken(loginResult.access_token);

  return loginResult;
}

export function getCurrentUser() {
  return request("/auth/me");
}

export function createIncident(data) {
  return request("/incidents", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify(data),
  });
}

export function getIncidents({
  limit = 8,
  offset = 0,
  search = "",
  status = "all",
  severity = "all",
  serviceName = "all",
  slaStatus = "all",
} = {}) {
  const params = new URLSearchParams({
    limit: String(limit),
    offset: String(offset),
  });

  if (search.trim()) {
    params.set("search", search.trim());
  }

  if (status !== "all") {
    params.set("status", status);
  }

  if (severity !== "all") {
    params.set("severity", severity);
  }

  if (serviceName !== "all") {
    params.set("service_name", serviceName);
  }

  if (slaStatus !== "all") {
    params.set("sla_status", slaStatus);
  }

  return request(`/incidents/page?${params.toString()}`);
}

export function getIncident(incidentId) {
  return request(`/incidents/${incidentId}`);
}

export function getEngineerNotifications() {
  return request("/engineer-notifications?limit=100");
}

export function markEngineerNotificationRead(notificationId) {
  return request(
    `/engineer-notifications/${notificationId}/read`,
    { method: "PATCH" },
  );
}

export function markAllEngineerNotificationsRead() {
  return request("/engineer-notifications/read-all", {
    method: "PATCH",
  });
}

export function getEngineers() {
  return request("/engineers");
}

export function assignIncident(incidentId, assignedToUserId) {
  return request(`/incidents/${incidentId}/assignee`, {
    method: "PATCH",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify({
      assigned_to_user_id: assignedToUserId,
    }),
  });
}

export function getIncidentComments(incidentId) {
  return request(`/incidents/${incidentId}/comments`);
}

export function addIncidentComment(incidentId, body) {
  return request(`/incidents/${incidentId}/comments`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ body }),
  });
}

export function getDuplicateCandidates(incidentId) {
  return request(`/incidents/${incidentId}/duplicates`);
}

export function mergeDuplicateIncident(incidentId, duplicateIncidentId) {
  return request(`/incidents/${incidentId}/merge`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify({
      duplicate_incident_id: duplicateIncidentId,
    }),
  });
}

export function getPostIncidentReviews(incidentId) {
  return request(`/incidents/${incidentId}/post-incident-reviews`);
}

export function generatePostIncidentReview(incidentId) {
  return request(`/incidents/${incidentId}/post-incident-review`, {
    method: "POST",
  });
}

export function getSlaBurnRate(windowHours = 24) {
  return request(`/analytics/sla-burn?window_hours=${windowHours}`);
}

export function getLlmOperationsSummary(windowHours = 168) {
  return request(`/llm-operations/summary?hours=${windowHours}`);
}

export function getOnCallSchedules() {
  return request("/on-call");
}

export function createOnCallSchedule(data) {
  return request("/on-call", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify(data),
  });
}

export function deleteOnCallSchedule(scheduleId) {
  return request(`/on-call/${scheduleId}`, {
    method: "DELETE",
  });
}

export function getIncidentBriefingHistory(incidentId) {
  return request(`/incidents/${incidentId}/briefings`);
}

export function getSimilarIncidents(incidentId) {
  return request(`/incidents/${incidentId}/similar`);
}

export function getFixMemory(incidentId) {
  return request(`/incidents/${incidentId}/fix-memory`);
}

export function recordFixMemoryReuse(
  incidentId,
  sourceIncidentId,
) {
  return request(
    `/incidents/${incidentId}/fix-memory/reuse`,
    {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
      },
      body: JSON.stringify({
        source_incident_id: sourceIncidentId,
      }),
    },
  );
}

export function getFixMemoryInsights() {
  return request("/fix-memory/insights");
}

export function getCorrelationTimeline(incidentId) {
  return request(
    `/incidents/${incidentId}/correlation-timeline`,
  );
}

export function getRecommendations(incidentId) {
  return request(`/incidents/${incidentId}/recommendations`);
}

export function resolveIncident(incidentId, data) {
  return request(`/incidents/${incidentId}/resolve`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify(data),
  });
}

export function getIncidentBriefing(incidentId) {
  return request(`/incidents/${incidentId}/briefing`);
}

export function getReviewQueue() {
  return request("/review-queue");
}

export function getIncidentReviews(incidentId) {
  return request(`/incidents/${incidentId}/reviews`);
}

export function submitIncidentReview(incidentId, data) {
  return request(`/incidents/${incidentId}/reviews`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify(data),
  });
}

export function getIncidentAnalytics() {
  return request("/analytics/incidents");
}

export function getResolutionHistory() {
  return request("/analytics/resolutions");
}
