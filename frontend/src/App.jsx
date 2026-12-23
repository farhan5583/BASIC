import { useEffect, useRef, useState } from "react";

const API_URL = import.meta.env.VITE_API_URL || "http://127.0.0.1:8000";
const OP_LABEL = { "+": "+", "-": "−", "*": "×", "/": "÷" };
const THEMES = ["light", "dark", "system"];

const appendDigit = (val, d) => (val === "0" ? d : val === "-0" ? `-${d}` : val + d);
const appendDot = (val) => (val.includes(".") ? val : val === "" || val === "-" ? `${val}0.` : `${val}.`);
const toggleSign = (val) => (!val || val === "0" ? val : val.startsWith("-") ? val.slice(1) : `-${val}`);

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
  const [a, setA] = useState("");
  const [op, setOp] = useState("");
  const [b, setB] = useState("");
  const [lastExpr, setLastExpr] = useState("");
  const [justSolved, setJustSolved] = useState(false);
  const [rows, setRows] = useState([]);
  const [busy, setBusy] = useState(false);
  const [online, setOnline] = useState(true);
  const [error, setError] = useState("");
  const [toast, setToast] = useState(null);
  const toastTimer = useRef(null);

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

  async function loadHistory() {
    const res = await fetch(`${API_URL}/api/history`);
    if (!res.ok) throw new Error("Could not load history");
    setRows(await res.json());
    setOnline(true);
  }

  useEffect(() => {
    loadHistory().catch((err) => {
      setOnline(false);
      setError(err.message);
    });
  }, []);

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
      const res = await fetch(`${API_URL}/api/calculate`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ a: Number(a), op, b: Number(b) }),
      });
      const data = await res.json();
      if (!res.ok) {
        setError(data.detail || "Request failed");
        return;
      }
      setLastExpr(`${data.a} ${OP_LABEL[data.op]} ${data.b} =`);
      setA(String(data.result));
      setOp("");
      setB("");
      setJustSolved(true);
      await loadHistory();
    } catch {
      setOnline(false);
      setError("Cannot reach backend API");
    } finally {
      setBusy(false);
    }
  }

  async function handleDelete(row) {
    try {
      const res = await fetch(`${API_URL}/api/history/${row.id}`, { method: "DELETE" });
      if (!res.ok) throw new Error("Delete failed");
      await loadHistory();
      showToast(`Deleted ${row.a} ${OP_LABEL[row.op] || row.op} ${row.b}`);
    } catch (err) {
      setError(err.message);
    }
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
          </div>
        </header>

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
              <span className="count">{rows.length}</span>
            </div>

            {rows.length === 0 ? (
              <div className="empty">No calculations saved yet.</div>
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
                      aria-label={`Delete ${r.a} ${r.op} ${r.b}`}
                    >
                      <TrashIcon />
                    </button>
                  </article>
                ))}
              </div>
            )}
          </section>
        </div>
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
