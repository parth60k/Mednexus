import { useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import type { LoginResponse } from "@contracts/api";
import { ShieldCheck } from "lucide-react";
import { apiClient, ApiClientError } from "../api/client";

const IS_DEMO_MODE =
  import.meta.env.VITE_APP_MODE === "simulated" ||
  (import.meta.env.DEV && import.meta.env.VITE_APP_MODE !== "production");

const DEMO_ACCOUNTS = [
  { label: "Network Coordinator (All Pune Facilities)", email: "coordinator@mednexus.demo" },
  { label: "Administrator / Approver", email: "approver@mednexus.demo" },
  { label: "Deccan Hospital Pharmacist (Recipient)", email: "pharmacist.sahyadri@mednexus.demo" },
  { label: "Chakan Warehouse Procurement (Donor)", email: "procurement.chakan@mednexus.demo" },
];

export function LoginPanel({
  onAuthenticated,
  sessionNotice,
}: {
  onAuthenticated: (session: LoginResponse) => void;
  sessionNotice?: string | null;
}) {
  const [email, setEmail] = useState(IS_DEMO_MODE ? "coordinator@mednexus.demo" : "");
  const [password, setPassword] = useState(IS_DEMO_MODE ? "DemoPass123!" : "");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    setSubmitting(true);
    setError(null);
    try {
      const session = await apiClient.login({ email, password });
      onAuthenticated(session);
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Unable to sign in.");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <main className="login-shell">
      <section className="login-card" aria-labelledby="login-heading">
        <div>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
            <span className="app-brand-name">MEDNEXUS</span>
            <Link to="/" style={{ fontSize: "0.8rem", color: "var(--app-primary)" }}>
              ← Public Overview
            </Link>
          </div>
          <h1 id="login-heading" className="app-topbar-title" style={{ marginTop: "0.25rem" }}>
            Sign in to Supply Coordination
          </h1>
          <p className="app-brand-sub" style={{ margin: "0.25rem 0 0" }}>
            Simulated Pune healthcare network prototype.
          </p>
        </div>

        {sessionNotice && (
          <div className="sim-banner" role="status">
            <span>{sessionNotice}</span>
          </div>
        )}

        <form className="login-form" onSubmit={handleSubmit}>
          <div className="filter-field">
            <label htmlFor="login-email">Email</label>
            <input
              id="login-email"
              type="email"
              required
              value={email}
              onChange={(e) => setEmail(e.target.value)}
            />
          </div>

          <div className="filter-field">
            <label htmlFor="login-password">Password</label>
            <input
              id="login-password"
              type="password"
              required
              value={password}
              onChange={(e) => setPassword(e.target.value)}
            />
          </div>

          {error && (
            <div className="state-box--error" role="alert" style={{ fontSize: "0.85rem" }}>
              {error}
            </div>
          )}

          <button type="submit" className="btn btn--primary" disabled={submitting}>
            <ShieldCheck size={16} aria-hidden="true" />
            <span>{submitting ? "Signing in..." : "Sign in"}</span>
          </button>
        </form>

        {IS_DEMO_MODE && (
          <div className="demo-accounts">
            <span className="drawer-kv-label">
              Demo Mode Warning — Simulated Prototype Accounts (password: DemoPass123!)
            </span>
            {DEMO_ACCOUNTS.map((acct) => (
              <button
                key={acct.email}
                type="button"
                className="btn"
                onClick={() => {
                  setEmail(acct.email);
                  setPassword("DemoPass123!");
                }}
              >
                {acct.label}
              </button>
            ))}
          </div>
        )}
      </section>
    </main>
  );
}
