import { useEffect, useRef, useState } from "react";
import "./App.css";
import {
  addIncidentComment,
  assignIncident,
  clearAccessToken,
  createIncident,
  createOnCallSchedule,
  deleteOnCallSchedule,
  generatePostIncidentReview,
  getAccessToken,
  getCorrelationTimeline,
  getCurrentUser,
  getDuplicateCandidates,
  getEngineerNotifications,
  getEngineers,
  getFixMemory,
  getFixMemoryInsights,
  getIncident,
  getIncidentBriefing,
  getIncidentBriefingHistory,
  getIncidentComments,
  getIncidentReviews,
  getIncidents,
  getIncidentAnalytics,
  getOnCallSchedules,
  getPostIncidentReviews,
  getRecommendations,
  getResolutionHistory,
  getReviewQueue,
  getSimilarIncidents,
  getLlmOperationsSummary,
  getSlaBurnRate,
  loginUser,
  markAllEngineerNotificationsRead,
  markEngineerNotificationRead,
  mergeDuplicateIncident,
  recordFixMemoryReuse,
  registerUser,
  resolveIncident,
  submitIncidentReview,
} from "./api";

const initialReportForm = {
  title: "",
  description: "",
  service_name: "",
  source: "user_report",
};

const initialResolutionForm = {
  resolution_note: "",
};

const initialAuthForm = {
  full_name: "",
  email: "",
  password: "",
};

const initialReviewForm = {
  decision: "approved",
  review_note: "",
  actual_category: "",
  actual_severity: "",
};

const INCIDENT_PAGE_SIZE = 8;

const severityOptions = [
  "unknown",
  "low",
  "medium",
  "high",
  "critical",
];

const categoryOptions = [
  "application_error",
  "authentication",
  "database",
  "network",
];

function formatLabel(value) {
  return (value || "").replaceAll("_", " ");
}

function formatDate(value) {
  if (!value) {
    return "Not available";
  }

  return new Date(value).toLocaleString();
}

function formatSlaStatus(value) {
  return (value || "on_track").replace("_", " ");
}

function formatRecurrenceStatus(value) {
  if (value === "chronic") {
    return "Recurring problem";
  }

  if (value === "repeat") {
    return "Seen before";
  }

  return "New problem";
}

function formatResolutionTime(minutes) {
  if (minutes === null || minutes === undefined) {
    return "No data";
  }

  const roundedMinutes = Math.round(minutes);
  const days = Math.floor(roundedMinutes / 1440);
  const hours = Math.floor(
    (roundedMinutes % 1440) / 60,
  );
  const remainingMinutes = roundedMinutes % 60;

  if (days > 0) {
    return `${days}d ${hours}h`;
  }

  if (hours > 0) {
    return `${hours}h ${remainingMinutes}m`;
  }

  return `${remainingMinutes} min`;
}


function App() {
  const [currentUser, setCurrentUser] = useState(null);
  const [authState, setAuthState] = useState(() => {
    return getAccessToken() ? "checking" : "ready";
  });
  const [authMode, setAuthMode] = useState("login");
  const [authForm, setAuthForm] = useState(initialAuthForm);
  const [authError, setAuthError] = useState("");
  const [authSuccess, setAuthSuccess] = useState("");
  const [apiWaking, setApiWaking] = useState(false);

  useEffect(() => {
    function handleWakeup(event) {
      setApiWaking(Boolean(event.detail?.active));
    }

    window.addEventListener("api-wakeup", handleWakeup);

    return () => {
      window.removeEventListener("api-wakeup", handleWakeup);
    };
  }, []);

  const [activeView, setActiveView] = useState("report");
  const [reportForm, setReportForm] = useState(
    initialReportForm,
  );
  const [reportState, setReportState] = useState("idle");
  const [reportError, setReportError] = useState("");
  const [submittedIncident, setSubmittedIncident] = useState(
    null,
  );

  const [incidents, setIncidents] = useState([]);
  const [incidentTotal, setIncidentTotal] = useState(0);
  const [serviceOptions, setServiceOptions] = useState([]);
  const [workspaceState, setWorkspaceState] = useState("idle");
  const [workspaceError, setWorkspaceError] = useState("");
  const [analytics, setAnalytics] = useState(null);
  const [analyticsState, setAnalyticsState] = useState("idle");
  const [analyticsError, setAnalyticsError] = useState("");
  const [fixMemoryInsights, setFixMemoryInsights] = useState(null);
  const [insightsState, setInsightsState] = useState("idle");
  const [insightsError, setInsightsError] = useState("");
  const [resolutionHistory, setResolutionHistory] = useState([]);
  const [historyState, setHistoryState] = useState("idle");
  const [historyError, setHistoryError] = useState("");
  const [searchText, setSearchText] = useState("");
  const [statusFilter, setStatusFilter] = useState("all");
  const [severityFilter, setSeverityFilter] = useState("all");
  const [serviceFilter, setServiceFilter] = useState("all");
  const [slaFilter, setSlaFilter] = useState("all");

  const [selectedIncident, setSelectedIncident] = useState(null);
  const [detailsState, setDetailsState] = useState("idle");
  const [similarIncidents, setSimilarIncidents] = useState([]);
  const [correlations, setCorrelations] = useState([]);
  const [recommendations, setRecommendations] = useState([]);
  const [fixMemory, setFixMemory] = useState(null);
  const [fixMemoryState, setFixMemoryState] = useState("idle");
  const [fixMemoryError, setFixMemoryError] = useState("");
  const [reuseState, setReuseState] = useState("idle");
  const [reuseError, setReuseError] = useState("");
  const fixMemoryRequestRef = useRef(0);
  const detailsRequestRef = useRef(0);
  const selectedIncidentIdRef = useRef(null);
  const incidentRequestRef = useRef(0);
  const searchTimerRef = useRef(null);

  const [resolutionForm, setResolutionForm] = useState(
    initialResolutionForm,
  );
  const [resolutionState, setResolutionState] = useState("idle");
  const [resolutionError, setResolutionError] = useState("");

  const [briefing, setBriefing] = useState(null);
  const [briefingState, setBriefingState] = useState("idle");
  const [briefingError, setBriefingError] = useState("");
  const briefingRequestRef = useRef(0);

  const [reviewQueue, setReviewQueue] = useState([]);
  const [queueState, setQueueState] = useState("idle");
  const [queueError, setQueueError] = useState("");

  const [reviews, setReviews] = useState([]);
  const [reviewsState, setReviewsState] = useState("idle");
  const [reviewsError, setReviewsError] = useState("");
  const [reviewForm, setReviewForm] = useState(initialReviewForm);
  const [reviewState, setReviewState] = useState("idle");
  const [reviewError, setReviewError] = useState("");
  const reviewsRequestRef = useRef(0);

  const [incidentPage, setIncidentPage] = useState(1);

  const [briefingHistory, setBriefingHistory] = useState([]);
  const [briefingHistoryState, setBriefingHistoryState] = useState(
    "idle",
  );
  const [briefingHistoryError, setBriefingHistoryError] = useState("");
  const briefingHistoryRequestRef = useRef(0);

  const [notifications, setNotifications] = useState([]);
  const [notificationsState, setNotificationsState] = useState("idle");
  const [notificationsError, setNotificationsError] = useState("");
  const [notificationPanelOpen, setNotificationPanelOpen] = useState(
    false,
  );
  const [notificationActionId, setNotificationActionId] = useState(
    null,
  );
  const notificationCenterRef = useRef(null);

  const [engineers, setEngineers] = useState([]);
  const [assignmentState, setAssignmentState] = useState("idle");
  const [assignmentError, setAssignmentError] = useState("");

  const [comments, setComments] = useState([]);
  const [commentsState, setCommentsState] = useState("idle");
  const [commentsError, setCommentsError] = useState("");
  const [commentText, setCommentText] = useState("");
  const [commentSubmitState, setCommentSubmitState] = useState("idle");
  const [commentSubmitError, setCommentSubmitError] = useState("");

  const [duplicates, setDuplicates] = useState([]);
  const [duplicatesState, setDuplicatesState] = useState("idle");
  const [duplicatesError, setDuplicatesError] = useState("");
  const [mergeState, setMergeState] = useState("idle");
  const [mergeError, setMergeError] = useState("");

  const [pirHistory, setPirHistory] = useState([]);
  const [pirState, setPirState] = useState("idle");
  const [pirError, setPirError] = useState("");

  const [burnRate, setBurnRate] = useState(null);
  const [burnState, setBurnState] = useState("idle");
  const [burnError, setBurnError] = useState("");
  const [llmOps, setLlmOps] = useState(null);
  const [llmOpsState, setLlmOpsState] = useState("idle");
  const [llmOpsError, setLlmOpsError] = useState("");
  const [onCallSchedules, setOnCallSchedules] = useState([]);
  const [onCallState, setOnCallState] = useState("idle");
  const [onCallError, setOnCallError] = useState("");
  const [onCallForm, setOnCallForm] = useState({
    service_name: "",
    engineer_user_id: "",
    starts_at: "",
    ends_at: "",
  });
  const [onCallSubmitState, setOnCallSubmitState] = useState("idle");
  const [onCallSubmitError, setOnCallSubmitError] = useState("");

  const isEngineer = currentUser?.role === "engineer";
  const unreadNotificationCount = notifications.filter(
    (notification) => notification.status === "pending",
  ).length;

  useEffect(() => {
    if (!getAccessToken()) {
      return;
    }

    getCurrentUser()
      .then((user) => {
        setCurrentUser(user);
        setAuthState("ready");
      })
      .catch(() => {
        clearAccessToken();
        setAuthState("ready");
      });
  }, []);

  useEffect(() => {
    function handleExpiredSession() {
      selectedIncidentIdRef.current = null;
      setCurrentUser(null);
      setActiveView("report");
      setIncidents([]);
      setSelectedIncident(null);
      setFixMemory(null);
      setBriefing(null);
      setBriefingHistory([]);
      setBriefingHistoryState("idle");
      setBriefingHistoryError("");
      setReviews([]);
      setReviewQueue([]);
      setNotifications([]);
      setNotificationsState("idle");
      setNotificationPanelOpen(false);
      setAuthMode("login");
      setAuthError(
        "Your session expired. Please sign in again.",
      );
      setAuthState("ready");
    }

    window.addEventListener(
      "auth-expired",
      handleExpiredSession,
    );

    return () => {
      window.removeEventListener(
        "auth-expired",
        handleExpiredSession,
      );
    };
  }, []);

  useEffect(() => {
    if (!notificationPanelOpen) {
      return;
    }

    function handlePointerDown(event) {
      if (
        notificationCenterRef.current
        && !notificationCenterRef.current.contains(event.target)
      ) {
        setNotificationPanelOpen(false);
      }
    }

    function handleKeyDown(event) {
      if (event.key === "Escape") {
        setNotificationPanelOpen(false);
      }
    }

    document.addEventListener("mousedown", handlePointerDown);
    document.addEventListener("keydown", handleKeyDown);

    return () => {
      document.removeEventListener("mousedown", handlePointerDown);
      document.removeEventListener("keydown", handleKeyDown);
    };
  }, [notificationPanelOpen]);

  useEffect(() => {
    if (currentUser?.role !== "engineer") {
      return undefined;
    }

    let cancelled = false;

    getEngineerNotifications()
      .then((loadedNotifications) => {
        if (cancelled) {
          return;
        }

        setNotifications(loadedNotifications);
        setNotificationsState("ready");
      })
      .catch((error) => {
        if (cancelled) {
          return;
        }

        setNotificationsError(error.message);
        setNotificationsState("error");
      });

    return () => {
      cancelled = true;
    };
  }, [currentUser]);

  async function loadIncidents(overrides = {}) {
    const nextPage = overrides.page ?? incidentPage;
    const nextSearch = overrides.search ?? searchText;
    const nextStatus = overrides.status ?? statusFilter;
    const nextSeverity = overrides.severity ?? severityFilter;
    const nextService = overrides.service ?? serviceFilter;
    const nextSla = overrides.sla ?? slaFilter;
    const requestId = incidentRequestRef.current + 1;
    incidentRequestRef.current = requestId;

    if (workspaceState !== "ready") {
      setWorkspaceState("loading");
    }

    setWorkspaceError("");

    try {
      const result = await getIncidents({
        limit: INCIDENT_PAGE_SIZE,
        offset: (nextPage - 1) * INCIDENT_PAGE_SIZE,
        search: nextSearch,
        status: nextStatus,
        severity: nextSeverity,
        serviceName: nextService,
        slaStatus: nextSla,
      });

      if (requestId !== incidentRequestRef.current) {
        return;
      }

      setIncidents(result.items);
      setIncidentTotal(result.total);
      setServiceOptions(result.services);
      setWorkspaceState("ready");
    } catch (error) {
      if (requestId !== incidentRequestRef.current) {
        return;
      }

      setWorkspaceError(error.message);
      setWorkspaceState("error");
    }
  }

  async function loadAnalytics() {
    setAnalyticsState("loading");
    setAnalyticsError("");

    try {
      const summary = await getIncidentAnalytics();

      setAnalytics(summary);
      setAnalyticsState("ready");
    } catch (error) {
      setAnalyticsError(error.message);
      setAnalyticsState("error");
    }
  }

  async function loadResolutionHistory() {
    setHistoryState("loading");
    setHistoryError("");

    try {
      const history = await getResolutionHistory();

      setResolutionHistory(history);
      setHistoryState("ready");
    } catch (error) {
      setHistoryError(error.message);
      setHistoryState("error");
    }
  }

  async function loadFixMemoryInsights() {
    setInsightsState("loading");
    setInsightsError("");

    try {
      const insights = await getFixMemoryInsights();

      setFixMemoryInsights(insights);
      setInsightsState("ready");
    } catch (error) {
      setInsightsError(error.message);
      setInsightsState("error");
    }
  }

  async function loadFixMemory(incidentId) {
    const requestId = fixMemoryRequestRef.current + 1;
    fixMemoryRequestRef.current = requestId;
    setFixMemoryState("loading");
    setFixMemoryError("");

    try {
      const memory = await getFixMemory(incidentId);

      if (requestId !== fixMemoryRequestRef.current) {
        return;
      }

      setFixMemory(memory);
      setFixMemoryState("ready");
    } catch (error) {
      if (requestId !== fixMemoryRequestRef.current) {
        return;
      }

      setFixMemoryError(error.message);
      setFixMemoryState("error");
    }
  }

  async function loadReviewQueue() {
    setQueueState("loading");
    setQueueError("");

    try {
      const queue = await getReviewQueue();

      setReviewQueue(queue);
      setQueueState("ready");
    } catch (error) {
      setQueueError(error.message);
      setQueueState("error");
    }
  }

  async function loadIncidentReviews(incidentId) {
    const requestId = reviewsRequestRef.current + 1;
    reviewsRequestRef.current = requestId;
    setReviewsState("loading");
    setReviewsError("");

    try {
      const history = await getIncidentReviews(incidentId);

      if (
        requestId !== reviewsRequestRef.current
        || selectedIncidentIdRef.current !== incidentId
      ) {
        return;
      }

      setReviews(history);
      setReviewsState("ready");
    } catch (error) {
      if (
        requestId !== reviewsRequestRef.current
        || selectedIncidentIdRef.current !== incidentId
      ) {
        return;
      }

      setReviewsError(error.message);
      setReviewsState("error");
    }
  }

  async function loadBriefing() {
    if (!selectedIncident) {
      return;
    }

    const incidentId = selectedIncident.id;
    const requestId = briefingRequestRef.current + 1;
    briefingRequestRef.current = requestId;
    setBriefingState("loading");
    setBriefingError("");

    try {
      const result = await getIncidentBriefing(incidentId);

      if (
        requestId !== briefingRequestRef.current
        || selectedIncidentIdRef.current !== incidentId
      ) {
        return;
      }

      setBriefing(result);
      setBriefingState("ready");
      loadBriefingHistory(incidentId);
    } catch (error) {
      if (
        requestId !== briefingRequestRef.current
        || selectedIncidentIdRef.current !== incidentId
      ) {
        return;
      }

      setBriefingError(error.message);
      setBriefingState("error");
    }
  }

  async function loadBriefingHistory(incidentId) {
    const requestId = briefingHistoryRequestRef.current + 1;
    briefingHistoryRequestRef.current = requestId;
    setBriefingHistoryState("loading");
    setBriefingHistoryError("");

    try {
      const history = await getIncidentBriefingHistory(incidentId);

      if (
        requestId !== briefingHistoryRequestRef.current
        || selectedIncidentIdRef.current !== incidentId
      ) {
        return;
      }

      setBriefingHistory(history);
      setBriefingHistoryState("ready");
    } catch (error) {
      if (
        requestId !== briefingHistoryRequestRef.current
        || selectedIncidentIdRef.current !== incidentId
      ) {
        return;
      }

      setBriefingHistoryError(error.message);
      setBriefingHistoryState("error");
    }
  }

  async function loadNotifications() {
    setNotificationsState("loading");
    setNotificationsError("");

    try {
      const loadedNotifications = await getEngineerNotifications();

      setNotifications(loadedNotifications);
      setNotificationsState("ready");
    } catch (error) {
      setNotificationsError(error.message);
      setNotificationsState("error");
    }
  }

  function markNotificationLocallyRead(notificationId) {
    setNotifications((currentNotifications) => {
      return currentNotifications.map((notification) => {
        return notification.id === notificationId
          ? {
            ...notification,
            status: "read",
            read_at: notification.read_at
              || new Date().toISOString(),
          }
          : notification;
      });
    });
  }

  async function markAllNotificationsRead() {
    const unread = notifications.filter((notification) => {
      return notification.status === "pending";
    });

    if (unread.length === 0) {
      return;
    }

    setNotificationActionId("all");
    setNotificationsError("");

    try {
      await markAllEngineerNotificationsRead();
      setNotifications((currentNotifications) => {
        return currentNotifications.map((notification) => {
          return notification.status === "pending"
            ? {
              ...notification,
              status: "read",
              read_at: new Date().toISOString(),
            }
            : notification;
        });
      });
    } catch (error) {
      setNotificationsError(error.message);
    } finally {
      setNotificationActionId(null);
    }
  }

  async function openNotification(notification) {
    setNotificationActionId(notification.id);
    setNotificationsError("");

    try {
      if (notification.status === "pending") {
        await markEngineerNotificationRead(notification.id);
        markNotificationLocallyRead(notification.id);
      }

      let incident = incidents.find((row) => {
        return row.id === notification.incident_id;
      });

      if (!incident) {
        incident = await getIncident(notification.incident_id);
        loadIncidents();
      }

      setNotificationPanelOpen(false);
      setActiveView("workspace");
      selectIncident(incident);
    } catch (error) {
      setNotificationsError(error.message);
    } finally {
      setNotificationActionId(null);
    }
  }

  function updateReviewField(event) {
    const { name, value } = event.target;

    setReviewForm((currentForm) => ({
      ...currentForm,
      [name]: value,
    }));
  }

  async function submitReview(event) {
    event.preventDefault();

    if (!selectedIncident) {
      return;
    }

    const incidentId = selectedIncident.id;
    const keepsReviewOpen = (
      reviewForm.decision === "needs_investigation"
    );
    const payload = {
      decision: reviewForm.decision,
    };
    const reviewNote = reviewForm.review_note.trim();

    if (reviewNote) {
      payload.review_note = reviewNote;
    }

    if (reviewForm.actual_category) {
      payload.actual_category = reviewForm.actual_category;
    }

    if (reviewForm.actual_severity) {
      payload.actual_severity = reviewForm.actual_severity;
    }

    setReviewState("submitting");
    setReviewError("");

    try {
      await submitIncidentReview(incidentId, payload);

      if (selectedIncidentIdRef.current !== incidentId) {
        return;
      }

      setReviewForm(initialReviewForm);
      setReviewState("success");
      setSelectedIncident((currentIncident) => {
        if (!currentIncident || currentIncident.id !== incidentId) {
          return currentIncident;
        }

        return {
          ...currentIncident,
          human_review_required: keepsReviewOpen,
        };
      });
      setIncidents((currentIncidents) => {
        return currentIncidents.map((incident) => {
          return incident.id === incidentId
            ? {
              ...incident,
              human_review_required: keepsReviewOpen,
            }
            : incident;
        });
      });
      setReviewQueue((currentQueue) => {
        return keepsReviewOpen
          ? currentQueue
          : currentQueue.filter((incident) => {
            return incident.id !== incidentId;
          });
      });

      loadIncidentReviews(incidentId);
      loadReviewQueue();
    } catch (error) {
      if (selectedIncidentIdRef.current !== incidentId) {
        return;
      }

      setReviewError(error.message);
      setReviewState("error");
    }
  }

  const incidentPageCount = Math.max(
    1,
    Math.ceil(incidentTotal / INCIDENT_PAGE_SIZE),
  );
  const visibleIncidentPage = Math.min(
    incidentPage,
    incidentPageCount,
  );
  const hasActiveIncidentFilters = Boolean(
    searchText.trim(),
  )
    || statusFilter !== "all"
    || severityFilter !== "all"
    || serviceFilter !== "all"
    || slaFilter !== "all";

  function goToIncidentPage(page) {
    window.clearTimeout(searchTimerRef.current);
    setIncidentPage(page);
    loadIncidents({ page });
  }

  function applyIncidentFilters(overrides = {}) {
    window.clearTimeout(searchTimerRef.current);
    setIncidentPage(1);
    loadIncidents({ page: 1, ...overrides });
  }

  function handleSearchChange(event) {
    const value = event.target.value;
    setSearchText(value);
    setIncidentPage(1);
    window.clearTimeout(searchTimerRef.current);
    searchTimerRef.current = window.setTimeout(() => {
      loadIncidents({ page: 1, search: value });
    }, 250);
  }

  useEffect(() => {
    return () => {
      window.clearTimeout(searchTimerRef.current);
    };
  }, []);

  function updateAuthField(event) {
    const { name, value } = event.target;

    setAuthForm((currentForm) => ({
      ...currentForm,
      [name]: value,
    }));
  }

  function updateReportField(event) {
    const { name, value } = event.target;

    setReportForm((currentForm) => ({
      ...currentForm,
      [name]: value,
    }));
  }

  function updateResolutionField(event) {
    const { name, value } = event.target;

    setResolutionForm((currentForm) => ({
      ...currentForm,
      [name]: value,
    }));
  }

  async function submitAuthentication(event) {
    event.preventDefault();

    setAuthState("submitting");
    setAuthError("");
    setAuthSuccess("");

    try {
      if (authMode === "register") {
        await registerUser({
          full_name: authForm.full_name,
          email: authForm.email,
          password: authForm.password,
        });

        setAuthForm({
          full_name: "",
          email: authForm.email,
          password: "",
        });
        setAuthMode("login");
        setAuthSuccess(
          "Account created. Sign in with your email and password.",
        );
        setAuthState("ready");

        return;
      }

      await loginUser({
        email: authForm.email,
        password: authForm.password,
      });

      const user = await getCurrentUser();

      setCurrentUser(user);
      setActiveView(
        user.role === "engineer" ? "workspace" : "report",
      );

      if (user.role === "engineer") {
        loadIncidents();
        loadAnalytics();
        loadResolutionHistory();
        loadFixMemoryInsights();
      }

      setAuthForm(initialAuthForm);
      setAuthState("ready");
    } catch (error) {
      setAuthError(error.message);
      setAuthState("error");
    }
  }

  function logout() {
    clearAccessToken();
    selectedIncidentIdRef.current = null;
    setCurrentUser(null);
    setActiveView("report");
    setIncidents([]);
    setSelectedIncident(null);
    setFixMemory(null);
    setBriefing(null);
    setBriefingHistory([]);
    setBriefingHistoryState("idle");
    setBriefingHistoryError("");
    setReviews([]);
    setReviewQueue([]);
    setNotifications([]);
    setNotificationsState("idle");
    setNotificationPanelOpen(false);
    setSubmittedIncident(null);
    setAuthForm(initialAuthForm);
    setAuthError("");
    setAuthSuccess("");
    setAuthState("ready");
  }

  async function submitIncident(event) {
    event.preventDefault();

    setReportState("submitting");
    setReportError("");
    setSubmittedIncident(null);

    try {
      const incident = await createIncident({
        ...reportForm,
        severity: "unknown",
        status: "open",
      });

      setSubmittedIncident(incident);
      setReportForm(initialReportForm);
      setReportState("success");
    } catch (error) {
      setReportError(error.message);
      setReportState("error");
    }
  }

  async function selectIncident(incident) {
    const requestId = detailsRequestRef.current + 1;
    detailsRequestRef.current = requestId;
    fixMemoryRequestRef.current += 1;
    selectedIncidentIdRef.current = incident.id;

    setSelectedIncident(incident);
    setResolutionForm(initialResolutionForm);
    setResolutionState("idle");
    setResolutionError("");
    setFixMemory(null);
    setFixMemoryState("idle");
    setFixMemoryError("");
    setReuseState("idle");
    setReuseError("");
    briefingRequestRef.current += 1;
    reviewsRequestRef.current += 1;
    briefingHistoryRequestRef.current += 1;
    setBriefing(null);
    setBriefingState("idle");
    setBriefingError("");
    setBriefingHistory([]);
    setBriefingHistoryState("idle");
    setBriefingHistoryError("");
    setReviews([]);
    setReviewsState("idle");
    setReviewsError("");
    setReviewForm(initialReviewForm);
    setReviewState("idle");
    setReviewError("");
    setComments([]);
    setCommentsState("idle");
    setCommentsError("");
    setCommentText("");
    setCommentSubmitState("idle");
    setCommentSubmitError("");
    setDuplicates([]);
    setDuplicatesState("idle");
    setDuplicatesError("");
    setMergeState("idle");
    setMergeError("");
    setPirHistory([]);
    setPirState("idle");
    setPirError("");
    setAssignmentState("idle");
    setAssignmentError("");
    setDetailsState("loading");
    loadComments(incident.id);

    if (!isEngineer) {
      setSimilarIncidents([]);
      setCorrelations([]);
      setRecommendations([]);
      setDetailsState("ready");

      return;
    }

    loadEngineers();
    loadDuplicateCandidates(incident.id);
    loadPirHistory(incident.id);

    try {
      const [
        freshIncident,
        similar,
        correlationTimeline,
        remediationRecommendations,
      ] = await Promise.all([
        getIncident(incident.id),
        getSimilarIncidents(incident.id),
        getCorrelationTimeline(incident.id),
        getRecommendations(incident.id),
      ]);

      if (requestId !== detailsRequestRef.current) {
        return;
      }

      setSelectedIncident(freshIncident);
      setSimilarIncidents(similar);
      setCorrelations(correlationTimeline);
      setRecommendations(remediationRecommendations);
      setDetailsState("ready");
    } catch {
      if (requestId !== detailsRequestRef.current) {
        return;
      }

      setDetailsState("error");
    }

    loadFixMemory(incident.id);
    loadIncidentReviews(incident.id);
    loadBriefingHistory(incident.id);
  }

  async function useKnownFix() {
    if (!selectedIncident || !fixMemory?.known_fix) {
      return;
    }

    const incidentId = selectedIncident.id;
    const sourceIncidentId = fixMemory.known_fix.incident_id;

    setReuseState("submitting");
    setReuseError("");
    setResolutionForm({
      resolution_note: fixMemory.known_fix.resolution_note,
    });

    try {
      const reuse = await recordFixMemoryReuse(
        incidentId,
        sourceIncidentId,
      );

      if (selectedIncidentIdRef.current !== incidentId) {
        return;
      }

      setFixMemory((currentMemory) => {
        if (!currentMemory) {
          return currentMemory;
        }

        return {
          ...currentMemory,
          reuse_count: reuse.reuse_count,
          previously_reused: true,
        };
      });
      setReuseState("success");
    } catch (error) {
      if (selectedIncidentIdRef.current !== incidentId) {
        return;
      }

      setReuseError(error.message);
      setReuseState("error");
    }
  }

  async function loadEngineers() {
    try {
      setEngineers(await getEngineers());
    } catch {
      setEngineers([]);
    }
  }

  async function loadComments(incidentId) {
    setCommentsState("loading");
    setCommentsError("");

    try {
      const rows = await getIncidentComments(incidentId);

      if (selectedIncidentIdRef.current !== incidentId) {
        return;
      }

      setComments(rows);
      setCommentsState("ready");
    } catch (error) {
      if (selectedIncidentIdRef.current !== incidentId) {
        return;
      }

      setCommentsError(error.message);
      setCommentsState("error");
    }
  }

  async function submitComment(event) {
    event.preventDefault();

    if (!selectedIncident || !commentText.trim()) {
      return;
    }

    const incidentId = selectedIncident.id;

    setCommentSubmitState("submitting");
    setCommentSubmitError("");

    try {
      const comment = await addIncidentComment(
        incidentId,
        commentText.trim(),
      );

      if (selectedIncidentIdRef.current !== incidentId) {
        return;
      }

      setComments((currentComments) => [
        ...currentComments,
        comment,
      ]);
      setCommentText("");
      setCommentSubmitState("success");
    } catch (error) {
      if (selectedIncidentIdRef.current !== incidentId) {
        return;
      }

      setCommentSubmitError(error.message);
      setCommentSubmitState("error");
    }
  }

  async function changeAssignee(event) {
    if (!selectedIncident) {
      return;
    }

    const incidentId = selectedIncident.id;
    const assigneeId = event.target.value;

    setAssignmentState("saving");
    setAssignmentError("");

    try {
      const updated = await assignIncident(
        incidentId,
        assigneeId || null,
      );

      if (selectedIncidentIdRef.current !== incidentId) {
        return;
      }

      setSelectedIncident(updated);
      setIncidents((currentIncidents) => {
        return currentIncidents.map((incident) => {
          return incident.id === updated.id
            ? {
              ...incident,
              assigned_to_user_id: updated.assigned_to_user_id,
              assigned_to_name: updated.assigned_to_name,
            }
            : incident;
        });
      });
      setAssignmentState("ready");
    } catch (error) {
      if (selectedIncidentIdRef.current !== incidentId) {
        return;
      }

      setAssignmentError(error.message);
      setAssignmentState("error");
    }
  }

  async function loadDuplicateCandidates(incidentId) {
    setDuplicatesState("loading");
    setDuplicatesError("");

    try {
      const rows = await getDuplicateCandidates(incidentId);

      if (selectedIncidentIdRef.current !== incidentId) {
        return;
      }

      setDuplicates(rows);
      setDuplicatesState("ready");
    } catch (error) {
      if (selectedIncidentIdRef.current !== incidentId) {
        return;
      }

      setDuplicatesError(error.message);
      setDuplicatesState("error");
    }
  }

  async function mergeDuplicate(candidate) {
    if (!selectedIncident) {
      return;
    }

    const incidentId = selectedIncident.id;

    setMergeState(candidate.id);
    setMergeError("");

    try {
      const canonical = await mergeDuplicateIncident(
        incidentId,
        candidate.id,
      );

      if (selectedIncidentIdRef.current !== incidentId) {
        return;
      }

      setSelectedIncident(canonical);
      setDuplicates((currentDuplicates) => {
        return currentDuplicates.filter((row) => {
          return row.id !== candidate.id;
        });
      });
      loadIncidents();
      loadComments(incidentId);
      setMergeState("success");
    } catch (error) {
      if (selectedIncidentIdRef.current !== incidentId) {
        return;
      }

      setMergeError(error.message);
      setMergeState("error");
    }
  }

  async function loadPirHistory(incidentId) {
    setPirState("loading");
    setPirError("");

    try {
      const rows = await getPostIncidentReviews(incidentId);

      if (selectedIncidentIdRef.current !== incidentId) {
        return;
      }

      setPirHistory(rows);
      setPirState("ready");
    } catch (error) {
      if (selectedIncidentIdRef.current !== incidentId) {
        return;
      }

      setPirError(error.message);
      setPirState("error");
    }
  }

  async function generatePir() {
    if (!selectedIncident) {
      return;
    }

    const incidentId = selectedIncident.id;

    setPirState("generating");
    setPirError("");

    try {
      const review = await generatePostIncidentReview(incidentId);

      if (selectedIncidentIdRef.current !== incidentId) {
        return;
      }

      setPirHistory((currentReviews) => [
        review,
        ...currentReviews,
      ]);
      setPirState("ready");
    } catch (error) {
      if (selectedIncidentIdRef.current !== incidentId) {
        return;
      }

      setPirError(error.message);
      setPirState("error");
    }
  }

  async function loadBurnRate() {
    setBurnState("loading");
    setBurnError("");

    try {
      setBurnRate(await getSlaBurnRate(24));
      setBurnState("ready");
    } catch (error) {
      setBurnError(error.message);
      setBurnState("error");
    }
  }

  async function loadLlmOperations() {
    setLlmOpsState("loading");
    setLlmOpsError("");

    try {
      setLlmOps(await getLlmOperationsSummary(720));
      setLlmOpsState("ready");
    } catch (error) {
      setLlmOpsError(error.message);
      setLlmOpsState("error");
    }
  }

  async function loadOnCallSchedules() {
    setOnCallState("loading");
    setOnCallError("");

    try {
      setOnCallSchedules(await getOnCallSchedules());
      setOnCallState("ready");
    } catch (error) {
      setOnCallError(error.message);
      setOnCallState("error");
    }
  }

  function updateOnCallField(event) {
    const { name, value } = event.target;

    setOnCallForm((currentForm) => ({
      ...currentForm,
      [name]: value,
    }));
  }

  async function submitOnCallSchedule(event) {
    event.preventDefault();

    if (
      !onCallForm.service_name.trim()
      || !onCallForm.engineer_user_id
      || !onCallForm.starts_at
      || !onCallForm.ends_at
    ) {
      return;
    }

    setOnCallSubmitState("submitting");
    setOnCallSubmitError("");

    try {
      await createOnCallSchedule({
        service_name: onCallForm.service_name.trim(),
        engineer_user_id: onCallForm.engineer_user_id,
        starts_at: new Date(onCallForm.starts_at).toISOString(),
        ends_at: new Date(onCallForm.ends_at).toISOString(),
      });
      setOnCallForm({
        service_name: "",
        engineer_user_id: "",
        starts_at: "",
        ends_at: "",
      });
      setOnCallSubmitState("success");
      loadOnCallSchedules();
      loadBurnRate();
    } catch (error) {
      setOnCallSubmitError(error.message);
      setOnCallSubmitState("error");
    }
  }

  async function removeOnCallSchedule(scheduleId) {
    setOnCallError("");

    try {
      await deleteOnCallSchedule(scheduleId);
      setOnCallSchedules((currentSchedules) => {
        return currentSchedules.filter((schedule) => {
          return schedule.id !== scheduleId;
        });
      });
      loadBurnRate();
    } catch (error) {
      setOnCallError(error.message);
    }
  }

  async function submitResolution(event) {
    event.preventDefault();

    if (!selectedIncident) {
      return;
    }

    const incidentId = selectedIncident.id;

    setResolutionState("submitting");
    setResolutionError("");

    try {
      const resolvedIncident = await resolveIncident(
        incidentId,
        resolutionForm,
      );

      setIncidents((currentIncidents) => {
        return currentIncidents.map((incident) => {
          return incident.id === resolvedIncident.id
            ? resolvedIncident
            : incident;
        });
      });

      // Do not overwrite a different incident the engineer selected while
      // the resolve request was in flight.
      if (selectedIncidentIdRef.current !== incidentId) {
        return;
      }

      setSelectedIncident(resolvedIncident);
      setResolutionForm(initialResolutionForm);
      setResolutionState("success");
    } catch (error) {
      if (selectedIncidentIdRef.current !== incidentId) {
        return;
      }

      setResolutionError(error.message);
      setResolutionState("error");
    }
  }

  function openWorkspace() {
    setActiveView("workspace");
    loadIncidents();

    if (isEngineer) {
      loadAnalytics();
      loadResolutionHistory();
      loadFixMemoryInsights();
      loadReviewQueue();
      loadNotifications();
      loadEngineers();
      loadBurnRate();
      loadOnCallSchedules();
      loadLlmOperations();
    }
  }

  if (authState === "checking") {
    return (
      <main className="auth-page">
        {apiWaking && (
          <div className="wakeup-banner" role="status">
            Waking up the demo API — on the free tier the first
            request can take up to a minute.
          </div>
        )}

        <p className="state-message">Checking your session...</p>
      </main>
    );
  }

  if (!currentUser) {
    const isRegistering = authMode === "register";

    return (
      <main className="auth-page">
        {apiWaking && (
          <div className="wakeup-banner" role="status">
            Waking up the demo API — on the free tier the first
            request can take up to a minute.
          </div>
        )}

        <section className="auth-panel">
          <p className="product-name">
            AI Incident Triage Copilot
          </p>
          <h1>
            {isRegistering ? "Create account" : "Sign in"}
          </h1>

          <form
            className="auth-form"
            onSubmit={submitAuthentication}
          >
            {isRegistering && (
              <>
                <label htmlFor="full_name">Full name</label>
                <input
                  id="full_name"
                  name="full_name"
                  type="text"
                  value={authForm.full_name}
                  onChange={updateAuthField}
                  minLength="2"
                  maxLength="100"
                  required
                />
              </>
            )}

            <label htmlFor="email">Email address</label>
            <input
              id="email"
              name="email"
              type="email"
              value={authForm.email}
              onChange={updateAuthField}
              required
            />

            <label htmlFor="password">Password</label>
            <input
              id="password"
              name="password"
              type="password"
              value={authForm.password}
              onChange={updateAuthField}
              minLength="8"
              required
            />

            <button
              className="primary-button"
              type="submit"
              disabled={authState === "submitting"}
            >
              {authState === "submitting"
                ? "Please wait..."
                : isRegistering
                  ? "Create account"
                  : "Sign in"}
            </button>

            {authError && (
              <p className="error-message">{authError}</p>
            )}

            {authSuccess && (
              <p className="success-message">{authSuccess}</p>
            )}
          </form>

          <button
            className="text-button"
            type="button"
            onClick={() => {
              setAuthMode(
                isRegistering ? "login" : "register",
              );
              setAuthError("");
              setAuthSuccess("");
            }}
          >
            {isRegistering
              ? "Already have an account? Sign in"
              : "Need an account? Create one"}
          </button>
        </section>
      </main>
    );
  }

  return (
    <main className="app-shell">
      {apiWaking && (
        <div className="wakeup-banner" role="status">
          Waking up the demo API — on the free tier the first request
          can take up to a minute.
        </div>
      )}

      <header className="topbar">
        <div>
          <p className="product-name">
            AI Incident Triage Copilot
          </p>
          <h1>Incident operations</h1>
        </div>

        <div className="header-actions">
          <div className="current-user">
            <strong>{currentUser.full_name}</strong>
            <span>{currentUser.role}</span>
          </div>

          {isEngineer && (
            <div
              className="notification-center"
              ref={notificationCenterRef}
            >
              <button
                className={
                  unreadNotificationCount > 0
                    ? "notification-button notification-has-unread"
                    : "notification-button"
                }
                type="button"
                aria-label={
                  unreadNotificationCount > 0
                    ? `Notifications, ${unreadNotificationCount} unread`
                    : "Notifications"
                }
                aria-expanded={notificationPanelOpen}
                onClick={() => {
                  if (
                    !notificationPanelOpen
                    && notificationsState === "idle"
                  ) {
                    loadNotifications();
                  }

                  setNotificationPanelOpen((isOpen) => !isOpen);
                }}
              >
                <span aria-hidden="true">🔔</span>
                {unreadNotificationCount > 0 && (
                  <span className="notification-badge">
                    {unreadNotificationCount > 99
                      ? "99+"
                      : unreadNotificationCount}
                  </span>
                )}
              </button>

              {notificationPanelOpen && (
                <section
                  className="notification-panel"
                  aria-label="Engineer notifications"
                >
                  <div className="notification-panel-heading">
                    <div>
                      <strong>Notifications</strong>
                      <span>
                        {unreadNotificationCount} unread
                      </span>
                    </div>

                    <button
                      className="link-button"
                      type="button"
                      onClick={markAllNotificationsRead}
                      disabled={
                        unreadNotificationCount === 0
                        || notificationActionId === "all"
                      }
                    >
                      {notificationActionId === "all"
                        ? "Marking..."
                        : "Mark all read"}
                    </button>
                  </div>

                  {notificationsError && (
                    <p className="error-message">
                      {notificationsError}
                    </p>
                  )}

                  {notificationsState === "loading"
                    && notifications.length === 0 && (
                    <p className="empty-note">
                      Loading notifications...
                    </p>
                  )}

                  {notificationsState === "ready"
                    && notifications.length === 0 && (
                    <p className="empty-note">
                      No engineer notifications yet.
                    </p>
                  )}

                  {notifications.length > 0 && (
                    <ul className="notification-list">
                      {notifications.map((notification) => (
                        <li key={notification.id}>
                          <button
                            className={
                              notification.status === "pending"
                                ? "notification-item unread"
                                : "notification-item"
                            }
                            type="button"
                            onClick={() => {
                              openNotification(notification);
                            }}
                            disabled={
                              notificationActionId
                              === notification.id
                            }
                          >
                            <span
                              className="notification-dot"
                              aria-hidden="true"
                            />
                            <span className="notification-copy">
                              <strong>
                                {notification.message}
                              </strong>
                              <span>
                                {formatDate(
                                  notification.created_at,
                                )}
                                {notification.status === "pending"
                                  ? " · Unread"
                                  : ""}
                              </span>
                            </span>
                          </button>
                        </li>
                      ))}
                    </ul>
                  )}
                </section>
              )}
            </div>
          )}

          <nav className="view-tabs" aria-label="Application views">
            <button
              className={
                activeView === "report"
                  ? "tab-button tab-active"
                  : "tab-button"
              }
              type="button"
              onClick={() => setActiveView("report")}
            >
              {isEngineer ? "New incident" : "Report issue"}
            </button>
            <button
              className={
                activeView === "workspace"
                  ? "tab-button tab-active"
                  : "tab-button"
              }
              type="button"
              onClick={openWorkspace}
            >
              {isEngineer
                ? "Engineer workspace"
                : "My incidents"}
            </button>
          </nav>

          <button
            className="secondary-button"
            type="button"
            onClick={logout}
          >
            Log out
          </button>
        </div>
      </header>

      {activeView === "report" && (
        <section className="report-page">
          <div className="report-intro">
            <p className="eyebrow">
              {isEngineer ? "For engineers" : "For users"}
            </p>
            <h2>
              {isEngineer ? "Create incident" : "Report an issue"}
            </h2>
            <p>
              Describe what is not working and submit the issue
              for triage.
            </p>
          </div>

          <div className="report-layout">
            <form
              className="report-form"
              onSubmit={submitIncident}
            >
              <label htmlFor="title">Issue title</label>
              <input
                id="title"
                name="title"
                type="text"
                value={reportForm.title}
                onChange={updateReportField}
                placeholder="Unable to complete checkout"
                minLength="5"
                maxLength="200"
                required
              />

              <label htmlFor="service_name">
                Affected service
              </label>
              <input
                id="service_name"
                name="service_name"
                type="text"
                value={reportForm.service_name}
                onChange={updateReportField}
                placeholder="payment-api"
                minLength="2"
                maxLength="100"
                required
              />

              <label htmlFor="description">
                What happened?
              </label>
              <textarea
                id="description"
                name="description"
                value={reportForm.description}
                onChange={updateReportField}
                placeholder={
                  "Describe what you expected and what "
                  + "happened instead."
                }
                minLength="10"
                maxLength="5000"
                required
              />

              <button
                className="primary-button"
                type="submit"
                disabled={reportState === "submitting"}
              >
                {reportState === "submitting"
                  ? "Submitting..."
                  : "Submit incident"}
              </button>

              {reportState === "error" && (
                <p className="error-message">{reportError}</p>
              )}
            </form>

            <aside className="info-panel">
              <h3>Report status</h3>
              <p>
                You can view incidents reported from your account
                in My incidents.
              </p>
            </aside>
          </div>

          {reportState === "success" && submittedIncident && (
            <section className="success-panel">
              <p className="success-label">Incident submitted</p>
              <h3>{submittedIncident.title}</h3>
              <p>
                Reference ID:{" "}
                <code>{submittedIncident.id}</code>
              </p>
              <p>
                Initial assessment:{" "}
                <strong>
                  {submittedIncident.predicted_severity}
                </strong>{" "}
                severity,{" "}
                <strong>
                  {submittedIncident.predicted_category}
                </strong>{" "}
                category.
              </p>
              <button
                className="text-button"
                type="button"
                onClick={openWorkspace}
              >
                {isEngineer
                  ? "Open engineer workspace"
                  : "View my incidents"}
              </button>
            </section>
          )}
        </section>
      )}

      {activeView === "workspace" && (
        <section className="workspace-page">
          <div className="workspace-heading">
            <div>
              <p className="eyebrow">
                {isEngineer ? "For engineers" : "For users"}
              </p>
              <h2>
                {isEngineer
                  ? "Engineer workspace"
                  : "My incidents"}
              </h2>
              <p>
                {isEngineer
                  ? "Search incidents, investigate evidence, and record resolutions."
                  : "Review the incidents submitted from your account."}
              </p>
            </div>

            <button
              className="secondary-button"
              type="button"
              onClick={loadIncidents}
            >
              Refresh incidents
            </button>
          </div>

          {isEngineer && (
            <section className="analytics-section">
              <div className="analytics-heading">
                <div>
                  <p className="eyebrow">Operations overview</p>
                  <h3>Incident analytics</h3>
                </div>

                <button
                  className="secondary-button"
                  type="button"
                  onClick={() => {
                    loadAnalytics();
                    loadResolutionHistory();
                    loadFixMemoryInsights();
                  }}
                >
                  Refresh analytics
                </button>
              </div>

              {analyticsState === "loading" && (
                <p className="state-message">
                  Loading analytics...
                </p>
              )}

              {analyticsState === "error" && (
                <p className="error-message">
                  {analyticsError}
                </p>
              )}

              {analyticsState === "ready" && analytics && (
                <>
                  <div className="analytics-metrics">
                    <article className="analytics-metric">
                      <span>Open incidents</span>
                      <strong>{analytics.open_incidents}</strong>
                    </article>

                    <article className="analytics-metric">
                      <span>Critical incidents</span>
                      <strong>{analytics.critical_incidents}</strong>
                    </article>

                    <article className="analytics-metric metric-breach">
                      <span>SLA breached</span>
                      <strong>{analytics.sla_breached}</strong>
                    </article>

                    <article className="analytics-metric metric-risk">
                      <span>SLA at risk</span>
                      <strong>{analytics.sla_at_risk}</strong>
                    </article>

                    <article className="analytics-metric">
                      <span>Average resolution</span>
                      <strong>
                        {formatResolutionTime(
                          analytics.average_resolution_minutes,
                        )}
                      </strong>
                    </article>
                  </div>

                  <div className="analytics-breakdown">
                    <section>
                      <h4>Open incidents by service</h4>
                      {Object.entries(
                        analytics.incidents_by_service,
                      ).map(([serviceName, count]) => (
                        <p key={serviceName}>
                          <span>{serviceName}</span>
                          <strong>{count}</strong>
                        </p>
                      ))}
                    </section>

                    <section>
                      <h4>Incidents by severity</h4>
                      {Object.entries(
                        analytics.incidents_by_severity,
                      ).map(([severity, count]) => (
                        <p key={severity}>
                          <span>{severity}</span>
                          <strong>{count}</strong>
                        </p>
                      ))}
                    </section>
                  </div>

                  <div className="fix-memory-insights">
                    <div className="insights-heading">
                      <div>
                        <p className="eyebrow">
                          Knowledge reuse
                        </p>
                        <h4>Fix memory coverage</h4>
                      </div>
                      <span>
                        {insightsState === "loading"
                          ? "Loading..."
                          : "Live"}
                      </span>
                    </div>

                    {insightsState === "error" && (
                      <p className="error-message">
                        {insightsError}
                      </p>
                    )}

                    {insightsState === "ready"
                      && fixMemoryInsights && (
                      <>
                        <div className="insight-metrics">
                          <div>
                            <strong>
                              {fixMemoryInsights.coverage_percent}%
                            </strong>
                            <span>
                              of resolved incidents have a reusable fix
                            </span>
                          </div>
                          <div>
                            <strong>
                              {fixMemoryInsights.memories_available}
                            </strong>
                            <span>fix memories available</span>
                          </div>
                          <div>
                            <strong>
                              {fixMemoryInsights.total_reuses}
                            </strong>
                            <span>fixes reused by engineers</span>
                          </div>
                        </div>

                        {fixMemoryInsights.top_fixes.length > 0 ? (
                          <ul className="insight-list">
                            {fixMemoryInsights.top_fixes.map(
                              (fix) => (
                                <li key={fix.incident_id}>
                                  <div>
                                    <strong>{fix.title}</strong>
                                    <span>{fix.service_name}</span>
                                  </div>
                                  <strong>
                                    {fix.reuse_count}x
                                  </strong>
                                </li>
                              ),
                            )}
                          </ul>
                        ) : (
                          <p className="empty-note">
                            No fixes have been reused yet. Open an
                            incident to try Fix Memory.
                          </p>
                        )}
                      </>
                    )}
                  </div>
                </>
              )}
            </section>
          )}

          {isEngineer && (
            <section className="reliability-section">
              <div className="analytics-heading">
                <div>
                  <p className="eyebrow">Reliability</p>
                  <h3>SLO burn rate and on-call</h3>
                </div>

                <button
                  className="secondary-button"
                  type="button"
                  onClick={() => {
                    loadBurnRate();
                    loadOnCallSchedules();
                    loadLlmOperations();
                  }}
                >
                  Refresh reliability
                </button>
              </div>

              {burnState === "loading" && (
                <p className="state-message">
                  Loading burn rate...
                </p>
              )}

              {burnState === "error" && (
                <p className="error-message">{burnError}</p>
              )}

              {burnState === "ready" && burnRate && (
                <>
                  <p className="empty-note">
                    24-hour window · {burnRate.budget_percent}% error
                    budget
                  </p>

                  {burnRate.services.length === 0 ? (
                    <p className="empty-note">
                      No active incidents in the last 24 hours.
                    </p>
                  ) : (
                    <div className="burn-table">
                      <div className="burn-row burn-header">
                        <span>Service</span>
                        <span>Open</span>
                        <span>Breached</span>
                        <span>Burn</span>
                        <span>On-call</span>
                      </div>
                      {burnRate.services.map((service) => (
                        <div
                          className={
                            "burn-row burn-" + service.status
                          }
                          key={service.service_name}
                        >
                          <span>{service.service_name}</span>
                          <span>{service.open_incidents}</span>
                          <span>{service.breached}</span>
                          <span>
                            {service.burn_rate}x{" "}
                            <em>{service.status}</em>
                          </span>
                          <span>
                            {service.current_on_call
                              || "Unassigned"}
                          </span>
                        </div>
                      ))}
                    </div>
                  )}
                </>
              )}

              <div className="oncall-panel">
                <h4>On-call schedule</h4>

                <form
                  className="oncall-form"
                  onSubmit={submitOnCallSchedule}
                >
                  <label htmlFor="oncall_service">
                    Service
                    <input
                      id="oncall_service"
                      name="service_name"
                      type="text"
                      value={onCallForm.service_name}
                      onChange={updateOnCallField}
                      placeholder="payment-api"
                      required
                    />
                  </label>

                  <label htmlFor="oncall_engineer">
                    Engineer
                    <select
                      id="oncall_engineer"
                      name="engineer_user_id"
                      value={onCallForm.engineer_user_id}
                      onChange={updateOnCallField}
                      required
                    >
                      <option value="">Select engineer</option>
                      {engineers.map((engineer) => (
                        <option
                          key={engineer.id}
                          value={engineer.id}
                        >
                          {engineer.full_name}
                        </option>
                      ))}
                    </select>
                  </label>

                  <label htmlFor="oncall_start">
                    Starts
                    <input
                      id="oncall_start"
                      name="starts_at"
                      type="datetime-local"
                      value={onCallForm.starts_at}
                      onChange={updateOnCallField}
                      required
                    />
                  </label>

                  <label htmlFor="oncall_end">
                    Ends
                    <input
                      id="oncall_end"
                      name="ends_at"
                      type="datetime-local"
                      value={onCallForm.ends_at}
                      onChange={updateOnCallField}
                      required
                    />
                  </label>

                  <button
                    className="primary-button"
                    type="submit"
                    disabled={
                      onCallSubmitState === "submitting"
                    }
                  >
                    {onCallSubmitState === "submitting"
                      ? "Saving..."
                      : "Add on-call window"}
                  </button>
                </form>

                {onCallSubmitError && (
                  <p className="error-message">
                    {onCallSubmitError}
                  </p>
                )}

                {onCallState === "error" && (
                  <p className="error-message">{onCallError}</p>
                )}

                {onCallState === "ready"
                  && onCallSchedules.length === 0 && (
                  <p className="empty-note">
                    No upcoming on-call windows.
                  </p>
                )}

                {onCallSchedules.length > 0 && (
                  <ul className="oncall-list">
                    {onCallSchedules.map((schedule) => (
                      <li key={schedule.id}>
                        <div>
                          <strong>{schedule.engineer_name}</strong>
                          <span>
                            {schedule.service_name}
                            {" · "}
                            {formatDate(schedule.starts_at)}
                            {" → "}
                            {formatDate(schedule.ends_at)}
                          </span>
                        </div>
                        <button
                          className="text-button"
                          type="button"
                          onClick={() => {
                            removeOnCallSchedule(schedule.id);
                          }}
                        >
                          Remove
                        </button>
                      </li>
                    ))}
                  </ul>
                )}
              </div>

              <div className="oncall-panel llm-ops-panel">
                <h4>AI usage (last 30 days)</h4>

                {llmOpsState === "loading" && (
                  <p className="state-message">Loading AI usage...</p>
                )}

                {llmOpsState === "error" && (
                  <p className="error-message">{llmOpsError}</p>
                )}

                {llmOpsState === "ready" && llmOps
                  && llmOps.totals.calls === 0 && (
                  <p className="empty-note">
                    No AI generations recorded in this window.
                  </p>
                )}

                {llmOpsState === "ready" && llmOps
                  && llmOps.totals.calls > 0 && (
                  <>
                    <div className="burn-table">
                      <div className="burn-row burn-header">
                        <span>Model</span>
                        <span>Calls</span>
                        <span>Avg ms</span>
                        <span>p95 ms</span>
                        <span>Tokens in/out</span>
                      </div>
                      {Object.entries(llmOps.by_model).map(
                        ([model, stats]) => (
                          <div className="burn-row" key={model}>
                            <span>{model}</span>
                            <span>{stats.calls}</span>
                            <span>
                              {stats.average_latency_ms ?? "–"}
                            </span>
                            <span>{stats.p95_latency_ms ?? "–"}</span>
                            <span>
                              {stats.total_prompt_tokens}
                              {"/"}
                              {stats.total_response_tokens}
                            </span>
                          </div>
                        ),
                      )}
                    </div>
                    <p className="empty-note">
                      {`Fallback rate: ${
                        llmOps.fallback_rate == null
                          ? "n/a"
                          : Math.round(llmOps.fallback_rate * 100) + "%"
                      }`}
                      {" · "}
                      {`Surfaces: ${
                        Object.keys(llmOps.by_surface).join(", ")
                          || "unlabeled"
                      }`}
                    </p>
                  </>
                )}
              </div>
            </section>
          )}

          {isEngineer && (
            <section className="review-queue-section">
              <div className="analytics-heading">
                <div>
                  <p className="eyebrow">Human in the loop</p>
                  <h3>Review queue</h3>
                </div>

                <button
                  className="secondary-button"
                  type="button"
                  onClick={loadReviewQueue}
                >
                  Refresh queue
                </button>
              </div>

              {queueState === "loading" && (
                <p className="state-message">
                  Loading review queue...
                </p>
              )}

              {queueState === "error" && (
                <p className="error-message">{queueError}</p>
              )}

              {queueState === "ready"
                && reviewQueue.length === 0 && (
                <p className="empty-note">
                  No incidents are waiting for engineer review.
                </p>
              )}

              {queueState === "ready"
                && reviewQueue.length > 0 && (
                <ul className="review-queue-list">
                  {reviewQueue.map((incident) => (
                    <li key={incident.id}>
                      <div>
                        <strong>{incident.title}</strong>
                        <span>
                          {incident.service_name}
                          {" · "}
                          {incident.predicted_severity
                            || incident.severity}
                          {" · "}
                          {formatDate(incident.created_at)}
                        </span>
                        <p>
                          {incident.triage_reason
                            || "Engineer review requested."}
                        </p>
                      </div>
                      <button
                        className="secondary-button"
                        type="button"
                        onClick={() => selectIncident(incident)}
                      >
                        Open incident
                      </button>
                    </li>
                  ))}
                </ul>
              )}
            </section>
          )}

          {isEngineer && (
            <section className="resolution-history">
              <div className="analytics-heading">
                <div>
                  <p className="eyebrow">Recent activity</p>
                  <h3>Resolution history</h3>
                </div>
              </div>

              {historyState === "loading" && (
                <p className="state-message">
                  Loading resolution history...
                </p>
              )}

              {historyState === "error" && (
                <p className="error-message">{historyError}</p>
              )}

              {historyState === "ready"
                && resolutionHistory.length === 0 && (
                <p className="state-message">
                  No resolved incidents yet.
                </p>
              )}

              {historyState === "ready"
                && resolutionHistory.length > 0 && (
                <ul className="resolution-history-list">
                  {resolutionHistory.map((incident) => (
                    <li key={incident.id}>
                      <div>
                        <strong>{incident.title}</strong>
                        <span>
                          {incident.service_name}
                          {" · "}
                          Resolved by{" "}
                          {incident.resolved_by || "Unknown engineer"}
                        </span>
                      </div>

                      <div>
                        <strong>
                          {formatResolutionTime(
                            incident.resolution_minutes,
                          )}
                        </strong>
                        <span>
                          {formatDate(incident.resolved_at)}
                        </span>
                      </div>
                    </li>
                  ))}
                </ul>
              )}
            </section>
          )}

          <section className="filter-bar" aria-label="Filters">
            <input
              aria-label="Search incidents"
              type="search"
              value={searchText}
              onChange={handleSearchChange}
              placeholder="Search incidents"
            />

            <select
              aria-label="Filter by status"
              value={statusFilter}
              onChange={(event) => {
                setStatusFilter(event.target.value);
                applyIncidentFilters({
                  status: event.target.value,
                });
              }}
            >
              <option value="all">All statuses</option>
              <option value="open">Open</option>
              <option value="investigating">Investigating</option>
              <option value="resolved">Resolved</option>
            </select>

            <select
              aria-label="Filter by severity"
              value={severityFilter}
              onChange={(event) => {
                setSeverityFilter(event.target.value);
                applyIncidentFilters({
                  severity: event.target.value,
                });
              }}
            >
              <option value="all">All severities</option>
              <option value="critical">Critical</option>
              <option value="high">High</option>
              <option value="medium">Medium</option>
              <option value="low">Low</option>
            </select>

            <select
              aria-label="Filter by service"
              value={serviceFilter}
              onChange={(event) => {
                setServiceFilter(event.target.value);
                applyIncidentFilters({
                  service: event.target.value,
                });
              }}
            >
              <option value="all">All services</option>
              {serviceOptions.map((serviceName) => (
                <option key={serviceName} value={serviceName}>
                  {serviceName}
                </option>
              ))}
            </select>

            <select
              aria-label="Filter by SLA status"
              value={slaFilter}
              onChange={(event) => {
                setSlaFilter(event.target.value);
                applyIncidentFilters({
                  sla: event.target.value,
                });
              }}
            >
              <option value="all">All SLA states</option>
              <option value="on_track">On track</option>
              <option value="at_risk">At risk</option>
              <option value="breached">Breached</option>
              <option value="resolved">Resolved</option>
            </select>
          </section>

          {workspaceState === "loading" && (
            <p className="state-message">Loading incidents...</p>
          )}

          {workspaceState === "error" && (
            <p className="error-message">{workspaceError}</p>
          )}

          {workspaceState === "ready" && (
            <section className="workspace-layout">
              <section className="incident-table-panel">
                <div className="panel-title-row">
                  <h3>Incidents</h3>
                  <span>{incidentTotal} matching</span>
                </div>

                {incidentTotal === 0 ? (
                  <div className="empty-incidents">
                    <p className="state-message">
                      {!hasActiveIncidentFilters
                        ? "No incidents have been reported from this account."
                        : "No incidents match these filters."}
                    </p>

                    {!isEngineer
                      && incidentTotal === 0
                      && !hasActiveIncidentFilters && (
                      <button
                        className="primary-button"
                        type="button"
                        onClick={() => setActiveView("report")}
                      >
                        Report an issue
                      </button>
                    )}
                  </div>
                ) : (
                  <div className="incident-table-wrap">
                    <table>
                      <thead>
                        <tr>
                          <th>Incident</th>
                          <th>Service</th>
                          <th>Severity</th>
                          <th>SLA</th>
                          <th>Status</th>
                        </tr>
                      </thead>
                      <tbody>
                        {incidents.map((incident) => (
                          <tr
                            key={incident.id}
                            className={
                              selectedIncident?.id === incident.id
                                ? "selected-row"
                                : ""
                            }
                            tabIndex="0"
                            aria-label={`View ${incident.title}`}
                            onClick={() => selectIncident(incident)}
                            onKeyDown={(event) => {
                              if (
                                event.key === "Enter"
                                || event.key === " "
                              ) {
                                event.preventDefault();
                                selectIncident(incident);
                              }
                            }}
                          >
                            <td>
                              <strong>{incident.title}</strong>
                              <span className="table-subtext">
                                {formatDate(incident.created_at)}
                              </span>
                            </td>
                            <td>{incident.service_name}</td>
                            <td>
                              <span
                                className={
                                  `status-badge severity-`
                                  + `${
                                    incident.predicted_severity
                                    || incident.severity
                                  }`
                                }
                              >
                                {incident.predicted_severity
                                  || incident.severity}
                              </span>
                            </td>
                            <td>
                              <span
                                className={
                                  `status-badge sla-`
                                  + `${incident.sla_status}`
                                }
                              >
                                {formatSlaStatus(
                                  incident.sla_status,
                                )}
                              </span>
                            </td>
                            <td>{incident.status}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}

                {incidentTotal > 0 && (
                  <div className="pagination-bar">
                    <span>
                      Showing{" "}
                      {(visibleIncidentPage - 1)
                        * INCIDENT_PAGE_SIZE + 1}
                      {"–"}
                      {Math.min(
                        visibleIncidentPage * INCIDENT_PAGE_SIZE,
                        incidentTotal,
                      )}
                      {" of "}
                      {incidentTotal}
                    </span>

                    <div className="pagination-controls">
                      <button
                        className="secondary-button"
                        type="button"
                        onClick={() => {
                          goToIncidentPage(
                            visibleIncidentPage - 1,
                          );
                        }}
                        disabled={visibleIncidentPage === 1}
                      >
                        Previous
                      </button>
                      <span>
                        Page {visibleIncidentPage} of{" "}
                        {incidentPageCount}
                      </span>
                      <button
                        className="secondary-button"
                        type="button"
                        onClick={() => {
                          goToIncidentPage(
                            visibleIncidentPage + 1,
                          );
                        }}
                        disabled={
                          visibleIncidentPage === incidentPageCount
                        }
                      >
                        Next
                      </button>
                    </div>
                  </div>
                )}
              </section>

              <aside className="detail-panel">
                {!selectedIncident && (
                  <p className="state-message">
                    Select an incident to view its details.
                  </p>
                )}

                {selectedIncident && (
                  <>
                    <div className="detail-heading">
                      <div>
                        <p className="eyebrow">
                          Incident detail
                        </p>
                        <h3>{selectedIncident.title}</h3>
                      </div>
                      <span
                        className={
                          `status-badge sla-`
                          + `${selectedIncident.sla_status}`
                        }
                      >
                        {formatSlaStatus(
                          selectedIncident.sla_status,
                        )}
                      </span>
                    </div>

                    <p className="detail-description">
                      {selectedIncident.description}
                    </p>

                    <dl className="detail-grid">
                      <div>
                        <dt>Service</dt>
                        <dd>{selectedIncident.service_name}</dd>
                      </div>
                      <div>
                        <dt>Severity</dt>
                        <dd>
                          {selectedIncident.predicted_severity
                            || selectedIncident.severity}
                        </dd>
                      </div>
                      <div>
                        <dt>SLA due</dt>
                        <dd>
                          {formatDate(
                            selectedIncident.sla_due_at,
                          )}
                        </dd>
                      </div>
                      <div>
                        <dt>Triage route</dt>
                        <dd>
                          {selectedIncident.triage_route
                            || "Not available"}
                        </dd>
                      </div>
                      {isEngineer && (
                        <div>
                          <dt>Assignee</dt>
                          <dd>
                            <select
                              aria-label="Assign incident"
                              className="assignee-select"
                              value={
                                selectedIncident.assigned_to_user_id
                                || ""
                              }
                              onChange={changeAssignee}
                              disabled={assignmentState === "saving"}
                            >
                              <option value="">Unassigned</option>
                              {engineers.map((engineer) => (
                                <option
                                  key={engineer.id}
                                  value={engineer.id}
                                >
                                  {engineer.full_name}
                                </option>
                              ))}
                            </select>
                            {assignmentError && (
                              <span className="error-message">
                                {assignmentError}
                              </span>
                            )}
                          </dd>
                        </div>
                      )}
                    </dl>

                    <section
                      className="incident-timeline"
                      aria-label="Incident progress"
                    >
                      <h4>Incident progress</h4>

                      <ol>
                        <li className="timeline-complete">
                          <strong>Reported</strong>
                          <span>
                            {formatDate(selectedIncident.created_at)}
                          </span>
                        </li>

                        <li
                          className={
                            selectedIncident.triaged_at
                              ? "timeline-complete"
                              : "timeline-current"
                          }
                        >
                          <strong>Triaged</strong>
                          <span>
                            {selectedIncident.triaged_at
                              ? formatDate(selectedIncident.triaged_at)
                              : "Waiting for triage"}
                          </span>
                        </li>

                        <li
                          className={
                            selectedIncident.status === "resolved"
                              ? "timeline-complete"
                              : "timeline-current"
                          }
                        >
                          <strong>
                            {selectedIncident.status === "resolved"
                              ? "Resolved"
                              : "Awaiting resolution"}
                          </strong>
                          <span>
                            {selectedIncident.status === "resolved"
                              ? formatDate(selectedIncident.resolved_at)
                              : "An engineer is reviewing this incident."}
                          </span>
                        </li>
                      </ol>
                    </section>

                    <section
                      className="comments-panel"
                      aria-label="Incident timeline notes"
                    >
                      <h4>Timeline notes</h4>

                      {commentsState === "loading" && (
                        <p className="empty-note">
                          Loading notes...
                        </p>
                      )}

                      {commentsState === "error" && (
                        <p className="error-message">
                          {commentsError}
                        </p>
                      )}

                      {comments.length === 0
                        && commentsState === "ready" && (
                        <p className="empty-note">
                          No timeline notes yet.
                        </p>
                      )}

                      {comments.length > 0 && (
                        <ul className="comment-list">
                          {comments.map((comment) => (
                            <li key={comment.id}>
                              <div>
                                <strong>{comment.author_name}</strong>
                                <span>
                                  {formatDate(comment.created_at)}
                                </span>
                              </div>
                              <p>{comment.body}</p>
                            </li>
                          ))}
                        </ul>
                      )}

                      <form
                        className="comment-form"
                        onSubmit={submitComment}
                      >
                        <label htmlFor="incident_comment">
                          Add a note
                        </label>
                        <textarea
                          id="incident_comment"
                          value={commentText}
                          onChange={(event) => {
                            setCommentText(event.target.value);
                          }}
                          maxLength="4000"
                          required
                        />
                        <button
                          className="secondary-button"
                          type="submit"
                          disabled={
                            commentSubmitState === "submitting"
                          }
                        >
                          {commentSubmitState === "submitting"
                            ? "Adding..."
                            : "Add note"}
                        </button>
                        {commentSubmitError && (
                          <p className="error-message">
                            {commentSubmitError}
                          </p>
                        )}
                      </form>
                    </section>

                    {isEngineer && (
                      <>
                        <section
                          className={
                            "fix-memory-panel recurrence-"
                            + `${fixMemory?.recurrence_status || "new"}`
                          }
                          aria-label="Fix memory and recurrence radar"
                        >
                          <div className="fix-memory-heading">
                            <div>
                              <p className="eyebrow">Fix memory</p>
                              <h4>Recurrence radar</h4>
                            </div>

                            {fixMemoryState === "ready"
                              && fixMemory && (
                              <span
                                className={
                                  "recurrence-badge recurrence-"
                                  + `${fixMemory.recurrence_status}`
                                }
                              >
                                {formatRecurrenceStatus(
                                  fixMemory.recurrence_status,
                                )}
                              </span>
                            )}
                          </div>

                          {fixMemoryState === "loading" && (
                            <p className="empty-note">
                              Searching prior resolutions...
                            </p>
                          )}

                          {fixMemoryState === "error" && (
                            <p className="error-message">
                              {fixMemoryError}
                            </p>
                          )}

                          {fixMemoryState === "ready"
                            && fixMemory && (
                            <>
                              <p className="fix-memory-summary">
                                {fixMemory.summary}
                              </p>

                              <div className="fix-memory-metrics">
                                <div>
                                  <span>Recurrence risk</span>
                                  <strong>
                                    {fixMemory.recurrence_risk_score}/100
                                  </strong>
                                </div>
                                <div>
                                  <span>Prior matches</span>
                                  <strong>
                                    {fixMemory.recurrence_count}
                                  </strong>
                                </div>
                                <div>
                                  <span>Median prior fix</span>
                                  <strong>
                                    {formatResolutionTime(
                                      fixMemory.median_resolution_minutes,
                                    )}
                                  </strong>
                                </div>
                                {fixMemory.reuse_count > 0 && (
                                  <div>
                                    <span>Fix reused</span>
                                    <strong>
                                      {fixMemory.reuse_count}x
                                    </strong>
                                  </div>
                                )}
                              </div>

                              {fixMemory.known_fix ? (
                                <article className="known-fix">
                                  <div className="known-fix-heading">
                                    <div>
                                      <span>
                                        Known fix available
                                      </span>
                                      <strong>
                                        {fixMemory.known_fix.title}
                                      </strong>
                                    </div>
                                    <span>
                                      {Math.round(
                                        fixMemory.known_fix
                                          .similarity_score * 100,
                                      )}
                                      % match
                                    </span>
                                  </div>

                                  <p className="known-fix-source">
                                    {fixMemory.known_fix.service_name}
                                    {" · "}
                                    Resolved by{" "}
                                    {fixMemory.known_fix.resolved_by
                                      || "Unknown engineer"}
                                    {" · "}
                                    {formatDate(
                                      fixMemory.known_fix.resolved_at,
                                    )}
                                  </p>

                                  <p className="known-fix-note">
                                    {
                                      fixMemory.known_fix
                                        .resolution_note
                                    }
                                  </p>

                                  {fixMemory.known_fix_steps.length
                                    > 0 && (
                                    <ol className="known-fix-steps">
                                      {fixMemory.known_fix_steps.map(
                                        (step) => (
                                          <li key={step}>
                                            {step}
                                          </li>
                                        ),
                                      )}
                                    </ol>
                                  )}

                                  {selectedIncident.status
                                    !== "resolved" && (
                                    <button
                                      className="primary-button"
                                      type="button"
                                      onClick={useKnownFix}
                                      disabled={
                                        reuseState === "submitting"
                                      }
                                    >
                                      {reuseState === "submitting"
                                        ? "Recording..."
                                        : "Use this fix"}
                                    </button>
                                  )}

                                  {reuseState === "success" && (
                                    <p className="success-message">
                                      Fix copied into the resolution
                                      note. Confirm it before resolving.
                                    </p>
                                  )}

                                  {reuseState === "error" && (
                                    <p className="error-message">
                                      {reuseError}
                                    </p>
                                  )}
                                </article>
                              ) : (
                                <p className="empty-note">
                                  No known fix yet. Resolve this
                                  incident and it becomes reusable
                                  memory for the next engineer.
                                </p>
                              )}

                              {fixMemory.matches.length > 1 && (
                                <ul className="fix-memory-matches">
                                  {fixMemory.matches
                                    .slice(1, 4)
                                    .map((match) => (
                                      <li key={match.incident_id}>
                                        <div>
                                          <strong>
                                            {match.title}
                                          </strong>
                                          <span>
                                            {match.service_name}
                                            {" · "}
                                            {match.resolved_by
                                              || "Unknown engineer"}
                                          </span>
                                        </div>
                                        <span>
                                          {Math.round(
                                            match.similarity_score
                                              * 100,
                                          )}
                                          % match
                                        </span>
                                      </li>
                                    ))}
                                </ul>
                              )}
                            </>
                          )}
                        </section>

                        <section className="evidence-section briefing-section">
                          <div className="briefing-heading">
                            <h4>Grounded briefing</h4>
                            {briefingState === "ready"
                              && briefing && (
                              <span
                                className={
                                  "grounding-badge grounding-"
                                  + briefing.grounding_status
                                }
                              >
                                {briefing.grounding_status}
                              </span>
                            )}
                          </div>

                          {briefingState === "idle" && (
                            <>
                              <p>
                                Generate an evidence-grounded summary
                                with Gemini. Only this incident&apos;s
                                saved evidence is supplied.
                              </p>
                              <button
                                className="secondary-button"
                                type="button"
                                onClick={loadBriefing}
                              >
                                Generate briefing
                              </button>
                            </>
                          )}

                          {briefingState === "loading" && (
                            <p>Generating grounded briefing...</p>
                          )}

                          {briefingState === "error" && (
                            <>
                              <p className="error-message">
                                {briefingError}
                              </p>
                              <button
                                className="secondary-button"
                                type="button"
                                onClick={loadBriefing}
                              >
                                Try again
                              </button>
                            </>
                          )}

                          {briefingState === "ready" && briefing && (
                            <>
                              <p className="briefing-text">
                                {briefing.briefing}
                              </p>

                              {briefing.evidence_sources.length > 0 ? (
                                <div className="briefing-evidence">
                                  <strong>Evidence used</strong>
                                  <ul>
                                    {briefing.evidence_sources.map(
                                      (source) => (
                                        <li
                                          key={
                                            `${source.source_type}-`
                                            + `${source.source_id}`
                                          }
                                        >
                                          <span>
                                            {formatLabel(
                                              source.source_type,
                                            )}
                                          </span>
                                          {source.reference_id
                                            ? ` · ${source.reference_id}`
                                            : ""}
                                          {" — "}
                                          {source.description}
                                        </li>
                                      ),
                                    )}
                                  </ul>
                                </div>
                              ) : (
                                <p className="empty-note">
                                  No evidence records are attached to this
                                  incident, so the briefing cannot cite
                                  specific sources.
                                </p>
                              )}

                              {briefing.evidence_validation
                                .unsupported_reference_ids.length > 0 ? (
                                <p className="error-message">
                                  The briefing mentioned unsupported
                                  references:{" "}
                                  {briefing.evidence_validation
                                    .unsupported_reference_ids.join(", ")}
                                </p>
                              ) : (
                                <p className="success-message">
                                  All referenced evidence is supported.
                                </p>
                              )}

                              <button
                                className="secondary-button"
                                type="button"
                                onClick={loadBriefing}
                              >
                                Regenerate briefing
                              </button>
                            </>
                          )}

                          {briefingHistoryState === "loading"
                            && briefingHistory.length === 0 && (
                            <p className="empty-note">
                              Loading earlier briefings...
                            </p>
                          )}

                          {briefingHistoryState === "error" && (
                            <p className="error-message">
                              {briefingHistoryError}
                            </p>
                          )}

                          {briefingHistory.length > 0 && (
                            <div className="briefing-history">
                              <h4>
                                Previous briefings
                                <span>{briefingHistory.length}</span>
                              </h4>

                              <ul>
                                {briefingHistory.map((snapshot) => (
                                  <li key={snapshot.id}>
                                    <details>
                                      <summary>
                                        <span>
                                          {formatDate(
                                            snapshot.created_at,
                                          )}
                                        </span>
                                        <span
                                          className={
                                            "grounding-badge grounding-"
                                            + snapshot.grounding_status
                                          }
                                        >
                                          {snapshot.grounding_status}
                                        </span>
                                        <span>
                                          {snapshot.model_name}
                                        </span>
                                      </summary>

                                      <p className="briefing-text">
                                        {snapshot.briefing}
                                      </p>

                                      {snapshot
                                        .unsupported_reference_ids
                                        .length > 0 && (
                                        <p className="error-message">
                                          Unsupported references:{" "}
                                          {snapshot
                                            .unsupported_reference_ids
                                            .join(", ")}
                                        </p>
                                      )}
                                    </details>
                                  </li>
                                ))}
                              </ul>
                            </div>
                          )}
                        </section>

                        <section className="evidence-section pir-section">
                          <div className="briefing-heading">
                            <h4>Post-incident review</h4>
                            {pirHistory.length > 0 && (
                              <span className="review-count">
                                {pirHistory.length} saved
                              </span>
                            )}
                          </div>

                          {selectedIncident.status !== "resolved" ? (
                            <p className="empty-note">
                              Resolve the incident before generating a
                              post-incident review.
                            </p>
                          ) : (
                            <>
                              <p>
                                Generate a structured review from the
                                saved resolution, reviews, and timeline
                                notes. An engineer must approve it before
                                it is shared.
                              </p>
                              <button
                                className="secondary-button"
                                type="button"
                                onClick={generatePir}
                                disabled={pirState === "generating"}
                              >
                                {pirState === "generating"
                                  ? "Generating review..."
                                  : "Generate post-incident review"}
                              </button>

                              {pirError && (
                                <p className="error-message">
                                  {pirError}
                                </p>
                              )}

                              {pirHistory.length > 0 && (
                                <div className="pir-history">
                                  <ul>
                                    {pirHistory.map((review) => (
                                      <li key={review.id}>
                                        <details
                                          open={
                                            review.id
                                            === pirHistory[0].id
                                          }
                                        >
                                          <summary>
                                            <span>
                                              {formatDate(
                                                review.created_at,
                                              )}
                                            </span>
                                            <span>
                                              {review.model_name}
                                            </span>
                                            <span
                                              className={
                                                "grounding-badge "
                                                + "grounding-"
                                                + review.grounding_status
                                              }
                                            >
                                              {review.grounding_status}
                                            </span>
                                          </summary>
                                          <p className="briefing-text">
                                            {review.content}
                                          </p>
                                          <p className="empty-note">
                                            Generated by{" "}
                                            {review.generated_by}. Engineer
                                            review is required before
                                            sharing.
                                          </p>
                                        </details>
                                      </li>
                                    ))}
                                  </ul>
                                </div>
                              )}
                            </>
                          )}
                        </section>

                        <section className="evidence-section duplicates-section">
                          <h4>Possible duplicates</h4>

                          {selectedIncident.status === "resolved" ? (
                            <p className="empty-note">
                              This incident is resolved and cannot be
                              merged as a duplicate.
                            </p>
                          ) : (
                            <>
                              {duplicatesState === "loading" && (
                                <p>Checking for duplicates...</p>
                              )}

                              {duplicatesState === "error" && (
                                <p className="error-message">
                                  {duplicatesError}
                                </p>
                              )}

                              {duplicatesState === "ready"
                                && duplicates.length === 0 && (
                                <p>No likely duplicates found.</p>
                              )}

                              {duplicates.length > 0 && (
                                <ul className="duplicate-list">
                                  {duplicates.map((candidate) => (
                                    <li key={candidate.id}>
                                      <div>
                                        <strong>
                                          {candidate.title}
                                        </strong>
                                        <span>
                                          {candidate.service_name}
                                          {" · "}
                                          {Math.round(
                                            candidate.similarity_score
                                            * 100,
                                          )}
                                          % similar
                                        </span>
                                      </div>
                                      <button
                                        className="secondary-button"
                                        type="button"
                                        onClick={() => {
                                          mergeDuplicate(candidate);
                                        }}
                                        disabled={
                                          mergeState === candidate.id
                                        }
                                      >
                                        {mergeState === candidate.id
                                          ? "Merging..."
                                          : "Merge duplicate"}
                                      </button>
                                    </li>
                                  ))}
                                </ul>
                              )}

                              {mergeError && (
                                <p className="error-message">
                                  {mergeError}
                                </p>
                              )}

                              {mergeState === "success" && (
                                <p className="success-message">
                                  Duplicate resolved and linked to this
                                  incident.
                                </p>
                              )}
                            </>
                          )}
                        </section>

                        <section className="evidence-section">
                          <h4>Similar past incidents</h4>
                          {detailsState === "loading" && (
                            <p>
                              Loading investigation evidence...
                            </p>
                          )}
                          {detailsState === "error" && (
                            <p className="error-message">
                              Could not load investigation evidence.
                              Select the incident again to retry.
                            </p>
                          )}
                          {detailsState === "ready"
                            && similarIncidents.length === 0 && (
                            <p>No similar incidents found.</p>
                          )}
                          {detailsState === "ready"
                            && similarIncidents.length > 0 && (
                            <ul>
                              {similarIncidents.map((incident) => (
                                <li key={incident.id}>
                                  <strong>{incident.title}</strong>
                                  <span>
                                    {Math.round(
                                      incident.similarity_score * 100,
                                    )}
                                    % similar
                                  </span>
                                </li>
                              ))}
                            </ul>
                          )}
                        </section>

                        <section className="evidence-section">
                          <h4>Change evidence</h4>
                          {detailsState === "ready"
                            && correlations.length === 0 && (
                            <p>No saved change evidence.</p>
                          )}
                          {detailsState === "ready"
                            && correlations.length > 0 && (
                            <p>
                              {correlations[0].correlation_reason}
                            </p>
                          )}
                        </section>

                        <section className="evidence-section">
                          <h4>Recommendations</h4>
                          {detailsState === "ready"
                            && recommendations.length === 0 && (
                            <p>No recommendations saved.</p>
                          )}
                          {detailsState === "ready"
                            && recommendations.length > 0 && (
                            <p>
                              {recommendations[0].recommendation}
                            </p>
                          )}
                        </section>

                        <section
                          className="review-panel"
                          aria-label="Human review"
                        >
                          <div className="review-heading">
                            <div>
                              <h4>Human review</h4>
                              {selectedIncident.human_review_required
                                && selectedIncident.status
                                !== "resolved" && (
                                <p>
                                  {selectedIncident.triage_reason
                                    || "Triage requested engineer review."}
                                </p>
                              )}
                            </div>

                            {reviews.length > 0 && (
                              <span className="review-count">
                                {reviews.length} recorded
                              </span>
                            )}
                          </div>

                          {selectedIncident.human_review_required
                            && selectedIncident.status
                            !== "resolved" && (
                            <form
                              className="review-form"
                              onSubmit={submitReview}
                            >
                              <label htmlFor="review_decision">
                                Decision
                              </label>
                              <select
                                id="review_decision"
                                name="decision"
                                value={reviewForm.decision}
                                onChange={updateReviewField}
                              >
                                <option value="approved">
                                  Approve triage
                                </option>
                                <option value="needs_investigation">
                                  Needs investigation
                                </option>
                                <option value="rejected">
                                  Reject incident
                                </option>
                              </select>

                              <div className="review-form-row">
                                <div>
                                  <label htmlFor="review_severity">
                                    Corrected severity (optional)
                                  </label>
                                  <select
                                    id="review_severity"
                                    name="actual_severity"
                                    value={
                                      reviewForm.actual_severity
                                    }
                                    onChange={updateReviewField}
                                  >
                                    <option value="">
                                      Keep current
                                    </option>
                                    {severityOptions.map(
                                      (severity) => (
                                        <option
                                          key={severity}
                                          value={severity}
                                        >
                                          {severity}
                                        </option>
                                      ),
                                    )}
                                  </select>
                                </div>

                                <div>
                                  <label htmlFor="review_category">
                                    Corrected category (optional)
                                  </label>
                                  <select
                                    id="review_category"
                                    name="actual_category"
                                    value={
                                      reviewForm.actual_category
                                    }
                                    onChange={updateReviewField}
                                  >
                                    <option value="">
                                      Keep current
                                    </option>
                                    {categoryOptions.map(
                                      (category) => (
                                        <option
                                          key={category}
                                          value={category}
                                        >
                                          {formatLabel(category)}
                                        </option>
                                      ),
                                    )}
                                  </select>
                                </div>
                              </div>

                              <label htmlFor="review_note">
                                Review note
                              </label>
                              <textarea
                                id="review_note"
                                name="review_note"
                                value={reviewForm.review_note}
                                onChange={updateReviewField}
                                maxLength="2000"
                                placeholder={
                                  "What did you verify or correct?"
                                }
                              />

                              <button
                                className="primary-button"
                                type="submit"
                                disabled={
                                  reviewState === "submitting"
                                }
                              >
                                {reviewState === "submitting"
                                  ? "Saving review..."
                                  : "Submit review"}
                              </button>
                            </form>
                          )}

                          {reviewState === "success" && (
                            <p className="success-message">
                              Review saved.
                            </p>
                          )}

                          {reviewState === "error" && (
                            <p className="error-message">
                              {reviewError}
                            </p>
                          )}

                          {reviewsState === "loading" && (
                            <p>Loading review history...</p>
                          )}

                          {reviewsState === "error" && (
                            <p className="error-message">
                              {reviewsError}
                            </p>
                          )}

                          {reviewsState === "ready"
                            && reviews.length > 0 && (
                            <ul className="review-history">
                              {reviews.map((review) => (
                                <li key={review.id}>
                                  <div>
                                    <strong>
                                      {formatLabel(review.decision)}
                                    </strong>
                                    <span>
                                      {review.reviewer_name}
                                      {" · "}
                                      {formatDate(review.created_at)}
                                    </span>
                                  </div>

                                  {review.actual_severity && (
                                    <p>
                                      Corrected severity:{" "}
                                      {review.actual_severity}
                                    </p>
                                  )}

                                  {review.actual_category && (
                                    <p>
                                      Corrected category:{" "}
                                      {formatLabel(
                                        review.actual_category,
                                      )}
                                    </p>
                                  )}

                                  {review.review_note && (
                                    <p>{review.review_note}</p>
                                  )}
                                </li>
                              ))}
                            </ul>
                          )}

                          {reviewsState === "ready"
                            && reviews.length === 0
                            && !selectedIncident.human_review_required
                            && (
                            <p className="empty-note">
                              No review recorded yet.
                            </p>
                          )}
                        </section>
                      </>
                    )}

                    {selectedIncident.status === "resolved" && (
                      <section className="resolution-record">
                        <h4>Resolution record</h4>
                        <p>
                          Resolved by:{" "}
                          <strong>
                            {selectedIncident.resolved_by}
                          </strong>
                        </p>
                        <p>{selectedIncident.resolution_note}</p>
                        <p>
                          Resolved at:{" "}
                          {formatDate(selectedIncident.resolved_at)}
                        </p>
                      </section>
                    )}

                    {isEngineer
                      && selectedIncident.status !== "resolved" && (
                      <form
                        className="resolution-form"
                        onSubmit={submitResolution}
                      >
                        <h4>Resolve incident</h4>

                        <label htmlFor="resolution_note">
                          Resolution note
                        </label>
                        <textarea
                          id="resolution_note"
                          name="resolution_note"
                          value={resolutionForm.resolution_note}
                          onChange={updateResolutionField}
                          placeholder="Describe the fix and verification."
                          minLength="10"
                          maxLength="4000"
                          required
                        />

                        <button
                          className="resolve-button"
                          type="submit"
                          disabled={
                            resolutionState === "submitting"
                          }
                        >
                          {resolutionState === "submitting"
                            ? "Resolving..."
                            : "Mark as resolved"}
                        </button>

                        {resolutionState === "error" && (
                          <p className="error-message">
                            {resolutionError}
                          </p>
                        )}
                      </form>
                    )}

                    {resolutionState === "success" && (
                      <p className="success-message">
                        Incident resolved successfully.
                      </p>
                    )}
                  </>
                )}
              </aside>
            </section>
          )}
        </section>
      )}
    </main>
  );
}

export default App;