import { useEffect, useState } from "react";
import { API_ROOT } from "./api/client";

export default function UnlockGate({ children }) {
  const [state, setState] = useState({ loading: true, required: false, unlocked: true, configured: true });
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let cancelled = false;
    fetch(`${API_ROOT}/unlock`, { credentials: "include" })
      .then(async (response) => {
        if (!response.ok) {
          throw new Error("unlock status unavailable");
        }
        return response.json();
      })
      .then((payload) => {
        if (!cancelled) {
          setState({
            loading: false,
            required: Boolean(payload.required),
            unlocked: Boolean(payload.unlocked),
            configured: payload.configured !== false,
          });
        }
      })
      .catch(() => {
        if (!cancelled) {
          setState({ loading: false, required: true, unlocked: false, configured: true });
          setError("Could not check the password.");
        }
      });
    return () => {
      cancelled = true;
    };
  }, []);

  async function submit(event) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      const response = await fetch(`${API_ROOT}/unlock`, {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ password }),
      });
      const payload = await response.json().catch(() => ({}));
      if (!response.ok) {
        setError(payload.message || "That password is not correct.");
        return;
      }
      setState((current) => ({ ...current, unlocked: true }));
    } catch {
      setError("Could not check the password.");
    } finally {
      setBusy(false);
    }
  }

  if (state.loading) {
    return null;
  }
  if (state.required && !state.configured) {
    return (
      <div className="unlock-screen">
        <p>This app is locked until its password is set.</p>
      </div>
    );
  }
  if (state.required && !state.unlocked) {
    return (
      <div className="unlock-screen">
        <form className="unlock-card" onSubmit={submit}>
          <h1>MALSTAR Toolkit</h1>
          <p>Enter the shared password to open the toolkit.</p>
          <label htmlFor="unlock-password">Password</label>
          <input
            id="unlock-password"
            type="password"
            autoComplete="current-password"
            value={password}
            onChange={(event) => setPassword(event.target.value)}
            required
          />
          <button className="primary" type="submit" disabled={busy}>
            Open
          </button>
          <div className="unlock-error">{error}</div>
        </form>
      </div>
    );
  }
  return children;
}
