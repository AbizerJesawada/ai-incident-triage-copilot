const API_BASE_URL = import.meta.env.VITE_API_BASE_URL
  || "http://localhost:8000";

const TOKEN_STORAGE_KEY = "incident-copilot-access-token";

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

  const response = await fetch(
    `${API_BASE_URL}${path}`,
    {
      ...options,
      headers,
    },
  );

  if (
    response.status === 401
    && path !== "/auth/login"
  ) {
    clearAccessToken();
    window.dispatchEvent(new Event("auth-expired"));
  }

  if (!response.ok) {
    let message = "Something went wrong.";

    try {
      const body = await response.json();
      message = body.detail || message;
    } catch {
      // Keep the default message when the API has no JSON body.
    }

    throw new Error(message);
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
