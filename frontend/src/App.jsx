import { useEffect, useRef, useState } from "react";

const API_URL = import.meta.env.VITE_API_URL || "";
const OP_LABEL = { "+": "+", "-": "−", "*": "×", "/": "÷" };
const OP_FILTERS = ["", "+", "-", "*", "/"];
const PAGE_SIZE = 10;
const THEMES = ["light", "dark", "system"];

const appendDigit = (val, d) => (val === "0" ? d : val === "-0" ? `-${d}` : val + d);
const appendDot = (val) => (val.includes(".") ? val : val === "" || val === "-" ? `${val}0.` : `${val}.`);
const toggleSign = (val) => (!val || val === "0" ? val : val.startsWith("-") ? val.slice(1) : `-${val}`);

const formatDetail = (data, fallback) =>
  typeof data?.detail === "string"
    ? data.detail
    : data?.detail?.[0]?.msg || fallback;

function TrashIcon() {
  return (
    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M3 6h18" />
      <path d="M8 6V4a1 1 0 0 1 1-1h6a1 1 0 0 1 1 1v2" />
      <path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6" />
      <path d="M10 11v6M14 11v6" />
    </svg>
  );
}

function ThemeIcon({ mode }) {
  if (mode === "light") {
    return (
      <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true">
        <circle cx="12" cy="12" r="4" />
        <path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M4.93 19.07l1.41-1.41M17.66 6.34l1.41-1.41" />
      </svg>
    );
  }
  if (mode === "dark") {
    return (
      <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
        <path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z" />
      </svg>
    );
  }
  return (
    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <rect x="2" y="3" width="20" height="14" rx="2" />
      <path d="M8 21h8M12 17v4" />
    </svg>
  );
}

export default function App() {
  const [theme, setTheme] = useState(() => localStorage.getItem("theme") || "system");
  const [user, setUser] = useState(null);
  const [authChecked, setAuthChecked] = useState(false);
  const [authMode, setAuthMode] = useState("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [authBusy, setAuthBusy] = useState(false);
  const [authError, setAuthError] = useState("");
  const [a, setA] = useState("");
  const [op, setOp] = useState("");
  const [b, setB] = useState("");
  const [lastExpr, setLastExpr] = useState("");
  const [justSolved, setJustSolved] = useState(false);
  const [rows, setRows] = useState([]);
  const [total, setTotal] = useState(0);
  const [hasMore, setHasMore] = useState(false);
  const [opFilter, setOpFilter] = useState("");
  const [historyLoading, setHistoryLoading] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const [busy, setBusy] = useState(false);
  const [online, setOnline] = useState(true);
  const [error, setError] = useState("");
  const [view, setView] = useState("calc");
  const [stats, setStats] = useState(null);
  const [users, setUsers] = useState([]);
  const [auditLogs, setAuditLogs] = useState([]);
  const [adminBusy, setAdminBusy] = useState(false);
  const [pending, setPending] = useState({});
  const [logoutMenuOpen, setLogoutMenuOpen] = useState(false);
  const [toast, setToast] = useState(null);
  const toastTimer = useRef(null);
  const refreshPromise = useRef(null);
  const logoutMenuRef = useRef(null);
  const isAdmin = user?.role === "admin" || user?.role === "superadmin";
  const isPending = (key) => Boolean(pending[key]);

  useEffect(() => {
    if (!logoutMenuOpen) return;
    const onClick = (e) => {
      if (logoutMenuRef.current && !logoutMenuRef.current.contains(e.target)) {
        setLogoutMenuOpen(false);
      }
    };
    const onKey = (e) => {
      if (e.key === "Escape") setLogoutMenuOpen(false);
    };
    document.addEventListener("mousedown", onClick);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onClick);
      document.removeEventListener("keydown", onKey);
    };
  }, [logoutMenuOpen]);

  async function runPending(key, fn) {
    if (pending[key]) return;
    setPending((p) => ({ ...p, [key]: true }));
    try {
      await fn();
    } finally {
      setPending((p) => {
        const next = { ...p };
        delete next[key];
        return next;
      });
    }
  }

  useEffect(() => () => clearTimeout(toastTimer.current), []);

  function showToast(text) {
    clearTimeout(toastTimer.current);
    setToast(text);
    toastTimer.current = setTimeout(() => setToast(null), 2000);
  }

  useEffect(() => {
    localStorage.setItem("theme", theme);
    const mq = window.matchMedia("(prefers-color-scheme: dark)");
    const apply = () => {
      document.documentElement.dataset.theme =
        theme === "system" ? (mq.matches ? "dark" : "light") : theme;
    };
    apply();
    if (theme === "system") {
      mq.addEventListener("change", apply);
      return () => mq.removeEventListener("change", apply);
    }
  }, [theme]);

  function refreshSession() {
    if (!refreshPromise.current) {
      refreshPromise.current = fetch(`${API_URL}/api/auth/refresh`, {
        method: "POST",
        credentials: "include",
      })
        .then((res) => (res.ok ? res.json() : null))
        .catch(() => null)
        .finally(() => {
          refreshPromise.current = null;
        });
    }
    return refreshPromise.current;
  }

  async function apiFetch(path, options = {}, retried = false) {
    const res = await fetch(`${API_URL}${path}`, {
      ...options,
      credentials: "include",
      headers: {
        ...(options.body ? { "Content-Type": "application/json" } : {}),
        ...options.headers,
      },
    });
    if (res.status === 401 && user) {
      if (!retried) {
        const refreshed = await refreshSession();
        if (refreshed?.user) {
          return apiFetch(path, options, true);
        }
      }
      resetSession();
      throw new Error("Session expired, please sign in again");
    }
    return res;
  }

  async function loadHistory({
    showSkeleton = false,
    offset = 0,
    append = false,
    filterOp = opFilter,
  } = {}) {
    if (showSkeleton) setHistoryLoading(true);
    if (append) setLoadingMore(true);
    try {
      const params = new URLSearchParams({
        limit: String(PAGE_SIZE),
        offset: String(offset),
      });
      if (filterOp) params.set("op", filterOp);
      const res = await apiFetch(`/api/history?${params}`);
      if (!res.ok) throw new Error("Could not load history");
      const data = await res.json();
      setRows((prev) => (append ? [...prev, ...data.items] : data.items));
      setTotal(data.total);
      setHasMore(data.has_more);
      setOnline(true);
    } finally {
      if (showSkeleton) setHistoryLoading(false);
      if (append) setLoadingMore(false);
    }
  }

  function handleFilterChange(nextOp) {
    if (nextOp === opFilter) return;
    setOpFilter(nextOp);
    loadHistory({ showSkeleton: true, offset: 0, append: false, filterOp: nextOp }).catch(
      (err) => setError(err.message)
    );
  }

  async function loadAdmin() {
    setAdminBusy(true);
    setError("");
    try {
      const [sRes, uRes, aRes] = await Promise.all([
        apiFetch("/api/admin/stats"),
        apiFetch("/api/admin/users"),
        apiFetch("/api/admin/audit?limit=20"),
      ]);
      if (!sRes.ok || !uRes.ok || !aRes.ok) {
        const failed = !sRes.ok ? sRes : !uRes.ok ? uRes : aRes;
        const data = await failed.json();
        throw new Error(formatDetail(data, "Could not load admin data"));
      }
      setStats(await sRes.json());
      setUsers(await uRes.json());
      setAuditLogs(await aRes.json());
      setOnline(true);
    } catch (err) {
      setError(err.message);
    } finally {
      setAdminBusy(false);
    }
  }

  useEffect(() => {
    let active = true;
    fetch(`${API_URL}/api/auth/me`, { credentials: "include" })
      .then(async (res) => {
        if (!active) return;
        if (res.ok) {
          setUser(await res.json());
          setOnline(true);
        } else if (res.status === 401) {
          const refreshed = await refreshSession();
          if (!active) return;
          setUser(refreshed?.user || null);
        } else {
          setOnline(false);
          setAuthError("Could not verify session");
        }
      })
      .catch(() => {
        if (!active) return;
        setOnline(false);
        setAuthError("Cannot reach backend API");
      })
      .finally(() => {
        if (active) setAuthChecked(true);
      });
    return () => {
      active = false;
    };
  }, []);

  useEffect(() => {
    if (!user) return;
    loadHistory({ showSkeleton: true, offset: 0, filterOp: "" }).catch((err) => {
      setOnline(false);
      setError(err.message);
    });
  }, [user]);

  useEffect(() => {
    if (isAdmin && view === "admin") loadAdmin();
  }, [isAdmin, view]);

  async function handleAuthSubmit(e) {
    e.preventDefault();
    setAuthBusy(true);
    setAuthError("");
    const body = JSON.stringify({ email, password });
    const headers = { "Content-Type": "application/json" };
    try {
      if (authMode === "register") {
        const reg = await fetch(`${API_URL}/api/auth/register`, {
          method: "POST",
          headers,
          body,
        });
        const regData = await reg.json();
        if (!reg.ok) {
          setAuthError(formatDetail(regData, "Registration failed"));
          return;
        }
      }
      const res = await fetch(`${API_URL}/api/auth/login`, {
        method: "POST",
        credentials: "include",
        headers,
        body,
      });
      const data = await res.json();
      if (!res.ok) {
        setAuthError(formatDetail(data, "Sign in failed"));
        return;
      }
      setRows([]);
      setHistoryLoading(true);
      setUser(data.user);
      setPassword("");
      setOnline(true);
    } catch {
      setOnline(false);
      setAuthError("Cannot reach backend API");
    } finally {
      setAuthBusy(false);
    }
  }

  function resetSession() {
    setLogoutMenuOpen(false);
    setUser(null);
    setRows([]);
    setTotal(0);
    setHasMore(false);
    setOpFilter("");
    setStats(null);
    setUsers([]);
    setAuditLogs([]);
    setView("calc");
    pressClear();
  }

  async function handleLogout() {
    try {
      await fetch(`${API_URL}/api/auth/logout`, {
        method: "POST",
        credentials: "include",
      });
    } catch {
      // Clear local UI state even if network call fails.
    }
    resetSession();
  }

  async function handleLogoutAll() {
    setLogoutMenuOpen(false);
    try {
      await apiFetch("/api/auth/logout-all", { method: "POST" });
    } catch {
      // Clear local UI state even if network call fails.
    }
    resetSession();
    showToast("Logged out from all devices");
  }

  function pressClear() {
    setA("");
    setOp("");
    setB("");
    setLastExpr("");
    setJustSolved(false);
    setError("");
  }

  function pressDigit(d) {
    setError("");
    if (justSolved) {
      setA(d);
      setOp("");
      setB("");
      setLastExpr("");
      setJustSolved(false);
      return;
    }
    if (!op) setA((v) => appendDigit(v, d));
    else setB((v) => appendDigit(v, d));
  }

  function pressDot() {
    setError("");
    if (justSolved) {
      setA("0.");
      setOp("");
      setB("");
      setLastExpr("");
      setJustSolved(false);
      return;
    }
    if (!op) setA((v) => appendDot(v));
    else setB((v) => appendDot(v));
  }

  function pressOp(nextOp) {
    setError("");
    if (!a && nextOp === "-") {
      setA("-");
      return;
    }
    setA((v) => (v && v !== "-" ? v : "0"));
    setOp(nextOp);
    setLastExpr("");
    setJustSolved(false);
  }

  function pressSign() {
    setError("");
    if (justSolved) {
      setA((v) => toggleSign(v));
      setJustSolved(false);
      return;
    }
    if (!op) setA((v) => toggleSign(v));
    else setB((v) => toggleSign(v));
  }

  function pressBackspace() {
    setError("");
    if (justSolved) {
      pressClear();
      return;
    }
    if (b) setB((v) => v.slice(0, -1));
    else if (op) setOp("");
    else setA((v) => v.slice(0, -1));
  }

  async function pressEquals() {
    if (!a || a === "-" || !op || !b || b === "-" || busy) return;
    setBusy(true);
    setError("");
    try {
      const res = await apiFetch("/api/calculate", {
        method: "POST",
        body: JSON.stringify({ a: Number(a), op, b: Number(b) }),
      });
      const data = await res.json();
      if (!res.ok) {
        setError(formatDetail(data, "Request failed"));
        return;
      }
      setLastExpr(`${data.a} ${OP_LABEL[data.op]} ${data.b} =`);
      setA(String(data.result));
      setOp("");
      setB("");
      setJustSolved(true);
      await loadHistory();
    } catch (err) {
      setOnline(false);
      setError(err.message || "Cannot reach backend API");
    } finally {
      setBusy(false);
    }
  }

  function handleDelete(row) {
    return runPending(`hist-${row.id}`, async () => {
      try {
        const res = await apiFetch(`/api/history/${row.id}`, { method: "DELETE" });
        if (!res.ok) throw new Error("Delete failed");
        await loadHistory();
        showToast(`Deleted ${row.a} ${OP_LABEL[row.op] || row.op} ${row.b}`);
      } catch (err) {
        setError(err.message);
      }
    });
  }

  function canManage(target) {
    if (!isAdmin || target.id === user.id || target.role === "superadmin") return false;
    if (target.role === "admin" && user.role !== "superadmin") return false;
    return true;
  }

  function handleRoleChange(target) {
    return runPending(`role-${target.id}`, async () => {
      const nextRole = target.role === "admin" ? "user" : "admin";
      try {
        const res = await apiFetch(`/api/admin/users/${target.id}/role`, {
          method: "PATCH",
          body: JSON.stringify({ role: nextRole }),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(formatDetail(data, "Role update failed"));
        await loadAdmin();
        showToast(`${target.email} is now ${nextRole}`);
      } catch (err) {
        setError(err.message);
      }
    });
  }

  function handleDeleteUser(target) {
    return runPending(`user-${target.id}`, async () => {
      try {
        const res = await apiFetch(`/api/admin/users/${target.id}`, {
          method: "DELETE",
        });
        const data = await res.json();
        if (!res.ok) throw new Error(formatDetail(data, "Delete failed"));
        await loadAdmin();
        await loadHistory();
        showToast(`Deleted user ${target.email}`);
      } catch (err) {
        setError(err.message);
      }
    });
  }

  const exprLine = lastExpr || (op ? `${a} ${OP_LABEL[op]}` : "");
  const mainDisplay = b || a || "0";

  return (
    <>
      <div className="scene" aria-hidden="true">
        <div className="orb orb-1" />
        <div className="orb orb-2" />
        <div className="orb orb-3" />
      </div>

      <main className="shell">
        <header className="topbar">
          <div className="brand">
            <img src="/logo.svg" alt="" className="brand-mark" />
            <div>
              <h1>Simple Calculator</h1>
              <p className="subtitle">FastAPI · Supabase Postgres</p>
            </div>
          </div>

          <div className="topbar-controls">
            <div className="theme-switch" role="group" aria-label="Color theme">
              {THEMES.map((mode) => (
                <button
                  key={mode}
                  type="button"
                  className={`theme-btn${theme === mode ? " active" : ""}`}
                  onClick={() => setTheme(mode)}
                  aria-pressed={theme === mode}
                >
                  <ThemeIcon mode={mode} />
                  <span>{mode[0].toUpperCase() + mode.slice(1)}</span>
                </button>
              ))}
            </div>
            <span className="pill">
              <span className={`dot${online ? "" : " offline"}`} />
              {online ? "Database Synced" : "API Offline"}
            </span>
            {isAdmin && (
              <button
                type="button"
                className={`pill admin-toggle${view === "admin" ? " active" : ""}`}
                onClick={() => {
                  if (view !== "admin") setAdminBusy(true);
                  setView((v) => (v === "admin" ? "calc" : "admin"));
                }}
              >
                {view === "admin" ? "Calculator" : "Admin"}
              </button>
            )}
            {user && (
              <div className="logout-wrap" ref={logoutMenuRef}>
                <div className="pill logout-split">
                  <button
                    type="button"
                    className="logout-main"
                    onClick={handleLogout}
                    title={user.email}
                  >
                    <span className="user-email">{user.email}</span>
                    <span className="logout-label">Logout</span>
                  </button>
                  <button
                    type="button"
                    className="logout-caret"
                    aria-label="More logout options"
                    aria-haspopup="menu"
                    aria-expanded={logoutMenuOpen}
                    onClick={() => setLogoutMenuOpen((o) => !o)}
                  >
                    ▾
                  </button>
                </div>
                {logoutMenuOpen && (
                  <div className="logout-menu" role="menu">
                    <button
                      type="button"
                      role="menuitem"
                      className="logout-menu-item"
                      onClick={handleLogoutAll}
                    >
                      Log out from all devices
                    </button>
                  </div>
                )}
              </div>
            )}
          </div>
        </header>

        {!authChecked ? (
          <section className="glass-panel auth-card" aria-busy="true">
            <p className="subtitle">Checking session…</p>
          </section>
        ) : !user ? (
          <section className="glass-panel auth-card" aria-label="Account sign in">
            <div className="auth-tabs" role="tablist">
              <button
                type="button"
                role="tab"
                aria-selected={authMode === "login"}
                className={`theme-btn${authMode === "login" ? " active" : ""}`}
                onClick={() => { setAuthMode("login"); setAuthError(""); }}
              >
                Sign In
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={authMode === "register"}
                className={`theme-btn${authMode === "register" ? " active" : ""}`}
                onClick={() => { setAuthMode("register"); setAuthError(""); }}
              >
                Create Account
              </button>
            </div>

            <h2>{authMode === "login" ? "Welcome back" : "Create your account"}</h2>
            <p className="auth-hint">
              {authMode === "login"
                ? "Sign in with your email to open Simple Calculator."
                : "Passwords are hashed with Argon2 before saving."}
            </p>

            {authError && (
              <div className="error-banner" role="alert">
                {authError}
              </div>
            )}

            <form className="auth-form" onSubmit={handleAuthSubmit}>
              <label className="field">
                <span>Email</span>
                <input
                  type="email"
                  autoComplete="email"
                  placeholder="you@example.com"
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  required
                />
              </label>
              <label className="field">
                <span>Password</span>
                <input
                  type="password"
                  autoComplete={authMode === "login" ? "current-password" : "new-password"}
                  placeholder="Minimum 6 characters"
                  minLength={6}
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  required
                />
              </label>
              <button type="submit" className="key eq auth-submit" disabled={authBusy}>
                {authBusy ? "…" : authMode === "login" ? "Sign In" : "Create Account"}
              </button>
            </form>
          </section>
        ) : view === "admin" && isAdmin ? (
          <section className="glass-panel admin-panel" aria-label="Admin dashboard">
            <div className="history-header">
              <h2>Admin Dashboard</h2>
              <span className="role-badge role-super">{user.role}</span>
            </div>

            {error && (
              <div className="error-banner" role="alert">
                {error}
              </div>
            )}

            <div className="stats-grid">
              <div className="stat-card">
                <span className="stat-label">Total Users</span>
                <span className="stat-value">{stats ? stats.total_users : "…"}</span>
              </div>
              <div className="stat-card">
                <span className="stat-label">Total Calculations</span>
                <span className="stat-value">{stats ? stats.total_calculations : "…"}</span>
              </div>
              <div className="stat-card">
                <span className="stat-label">Today</span>
                <span className="stat-value">{stats ? stats.calculations_today : "…"}</span>
              </div>
              <div className="stat-card">
                <span className="stat-label">Top Operator</span>
                <span className="stat-value">
                  {stats ? (OP_LABEL[stats.top_operator] || stats.top_operator || "—") : "…"}
                </span>
              </div>
            </div>

            <div className="history-header admin-users-head">
              <h2>Users</h2>
              <span className="count">{adminBusy && users.length === 0 ? "…" : users.length}</span>
            </div>

            {adminBusy && users.length === 0 ? (
              <div className="users-list" aria-busy="true" aria-label="Loading users">
                {[0, 1].map((i) => (
                  <div className="history-row user-row skeleton-row" key={i} aria-hidden="true">
                    <div className="row-body">
                      <div className="skel skel-expr" />
                      <div className="skel skel-time" />
                    </div>
                    <div className="skel skel-btn" />
                  </div>
                ))}
              </div>
            ) : (
              <div className="users-list">
                {users.map((u) => (
                  <article className="history-row user-row" key={u.id}>
                    <div className="row-body">
                      <div className="user-row-top">
                        <span className="user-row-email">{u.email}</span>
                        <span className={`role-badge role-${u.role}`}>{u.role}</span>
                      </div>
                      <div className="row-time">
                        {u.calc_count} calc{u.calc_count === 1 ? "" : "s"} · Joined{" "}
                        {new Date(u.created_at).toLocaleDateString()}
                      </div>
                    </div>
                    {canManage(u) ? (
                      <div className="user-actions">
                        <button
                          type="button"
                          className="role-action-btn"
                          onClick={() => handleRoleChange(u)}
                          disabled={isPending(`role-${u.id}`) || isPending(`user-${u.id}`)}
                        >
                          {isPending(`role-${u.id}`) && <span className="spinner" aria-hidden="true" />}
                          <span>{u.role === "admin" ? "Demote" : "Make Admin"}</span>
                        </button>
                        <button
                          className="del-btn"
                          type="button"
                          onClick={() => handleDeleteUser(u)}
                          disabled={isPending(`user-${u.id}`) || isPending(`role-${u.id}`)}
                          aria-label={`Delete user ${u.email}`}
                        >
                          {isPending(`user-${u.id}`) ? (
                            <span className="spinner" aria-hidden="true" />
                          ) : (
                            <TrashIcon />
                          )}
                        </button>
                      </div>
                    ) : (
                      <span className="protected-label">
                        {u.id === user.id ? "You" : "Protected"}
                      </span>
                    )}
                  </article>
                ))}
              </div>
            )}

            <div className="history-header audit-head">
              <h2>Audit Log</h2>
              <span className="count">{adminBusy && auditLogs.length === 0 ? "…" : auditLogs.length}</span>
            </div>

            {adminBusy && auditLogs.length === 0 ? (
              <div className="audit-list" aria-busy="true" aria-label="Loading audit logs">
                {[0, 1].map((i) => (
                  <div className="history-row audit-row skeleton-row" key={i} aria-hidden="true">
                    <div className="row-body">
                      <div className="skel skel-expr" />
                      <div className="skel skel-time" />
                    </div>
                  </div>
                ))}
              </div>
            ) : auditLogs.length === 0 ? (
              <div className="empty audit-empty">No admin actions recorded yet.</div>
            ) : (
              <div className="audit-list">
                {auditLogs.map((log) => {
                  const target = log.target_email || `user #${log.target_id}`;
                  const isDelete = log.action === "user_deleted";
                  const isPromote = log.action === "role_changed" && log.details.to === "admin";
                  const badge = isDelete ? "Deleted" : isPromote ? "Promoted" : "Demoted";
                  return (
                    <article className="history-row audit-row" key={log.id}>
                      <div className="row-body">
                        <div className="user-row-top">
                          <span className={`role-badge ${isDelete ? "audit-del" : "role-admin"}`}>
                            {badge}
                          </span>
                          <span className="audit-msg">
                            {log.action === "role_changed" ? (
                              <>
                                <strong>{log.actor_email}</strong> changed <strong>{target}</strong>{" "}
                                from <strong>{log.details.from}</strong> to{" "}
                                <strong>{log.details.to}</strong>
                              </>
                            ) : (
                              <>
                                <strong>{log.actor_email}</strong> deleted <strong>{target}</strong>{" "}
                                ({log.details.role || "unknown"})
                              </>
                            )}
                          </span>
                        </div>
                        <div className="row-time">
                          {new Date(log.created_at).toLocaleString()}
                        </div>
                      </div>
                    </article>
                  );
                })}
              </div>
            )}
          </section>
        ) : (
        <div className="layout">
          <section className="glass-panel" aria-label="Calculator">
            <div className="display" aria-live="polite">
              <div className="expr-line">{exprLine}</div>
              <div className="main-value">{mainDisplay}</div>
            </div>

            {error && (
              <div className="error-banner" role="alert">
                {error}
              </div>
            )}

            <div className="keypad" aria-label="Calculator keypad">
              <button type="button" className="key fn" onClick={pressClear}>C</button>
              <button type="button" className="key fn" onClick={pressBackspace} aria-label="Backspace">⌫</button>
              <button type="button" className="key fn" onClick={pressSign} aria-label="Toggle sign">±</button>
              <button type="button" className={`key op${op === "/" ? " active" : ""}`} onClick={() => pressOp("/")}>÷</button>

              <button type="button" className="key" onClick={() => pressDigit("7")}>7</button>
              <button type="button" className="key" onClick={() => pressDigit("8")}>8</button>
              <button type="button" className="key" onClick={() => pressDigit("9")}>9</button>
              <button type="button" className={`key op${op === "*" ? " active" : ""}`} onClick={() => pressOp("*")}>×</button>

              <button type="button" className="key" onClick={() => pressDigit("4")}>4</button>
              <button type="button" className="key" onClick={() => pressDigit("5")}>5</button>
              <button type="button" className="key" onClick={() => pressDigit("6")}>6</button>
              <button type="button" className={`key op${op === "-" ? " active" : ""}`} onClick={() => pressOp("-")}>−</button>

              <button type="button" className="key" onClick={() => pressDigit("1")}>1</button>
              <button type="button" className="key" onClick={() => pressDigit("2")}>2</button>
              <button type="button" className="key" onClick={() => pressDigit("3")}>3</button>
              <button type="button" className={`key op${op === "+" ? " active" : ""}`} onClick={() => pressOp("+")}>+</button>

              <button type="button" className="key zero" onClick={() => pressDigit("0")}>0</button>
              <button type="button" className="key" onClick={pressDot}>.</button>
              <button type="button" className="key eq" onClick={pressEquals} disabled={busy}>
                {busy ? "…" : "="}
              </button>
            </div>
          </section>

          <section className="glass-panel history-panel" aria-label="Calculation history">
            <div className="history-header">
              <h2>Saved History</h2>
              <span className="count">{historyLoading ? "…" : total}</span>
            </div>

            <div className="filter-pills" role="group" aria-label="Filter history by operator">
              {OP_FILTERS.map((f) => (
                <button
                  key={f || "all"}
                  type="button"
                  className={`filter-pill${opFilter === f ? " active" : ""}`}
                  aria-pressed={opFilter === f}
                  onClick={() => handleFilterChange(f)}
                >
                  {f ? OP_LABEL[f] : "All"}
                </button>
              ))}
            </div>

            {historyLoading ? (
              <div className="history-list" aria-busy="true" aria-label="Loading history">
                {[0, 1, 2].map((i) => (
                  <div className="history-row skeleton-row" key={i} aria-hidden="true">
                    <div className="row-body">
                      <div className="skel skel-expr" />
                      <div className="skel skel-result" />
                      <div className="skel skel-time" />
                    </div>
                    <div className="skel skel-btn" />
                  </div>
                ))}
              </div>
            ) : rows.length === 0 ? (
              <div className="empty">
                {opFilter ? "No matching calculations." : "No calculations saved yet."}
              </div>
            ) : (
              <div className="history-list">
                {rows.map((r) => (
                  <article className="history-row" key={r.id}>
                    <div className="row-body">
                      <div className="row-expr">{`${r.a} ${OP_LABEL[r.op] || r.op} ${r.b}`}</div>
                      <div className="row-result">{r.result}</div>
                      <div className="row-time">{new Date(r.created_at).toLocaleString()}</div>
                    </div>
                    <button
                      className="del-btn"
                      type="button"
                      onClick={() => handleDelete(r)}
                      disabled={isPending(`hist-${r.id}`)}
                      aria-label={`Delete ${r.a} ${r.op} ${r.b}`}
                    >
                      {isPending(`hist-${r.id}`) ? (
                        <span className="spinner" aria-hidden="true" />
                      ) : (
                        <TrashIcon />
                      )}
                    </button>
                  </article>
                ))}
                {hasMore && (
                  <button
                    type="button"
                    className="load-more-btn"
                    disabled={loadingMore}
                    onClick={() =>
                      loadHistory({ offset: rows.length, append: true }).catch((err) =>
                        setError(err.message)
                      )
                    }
                  >
                    {loadingMore && <span className="spinner" aria-hidden="true" />}
                    <span>{loadingMore ? "Loading…" : `Load more (${total - rows.length} left)`}</span>
                  </button>
                )}
              </div>
            )}
          </section>
        </div>
        )}
      </main>

      {toast && (
        <div className="toast" role="status" aria-live="polite">
          <span className="toast-dot" aria-hidden="true" />
          <span>{toast}</span>
        </div>
      )}
    </>
  );
}
