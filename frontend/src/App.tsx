import { useState } from "react";
import type { LoginResponse, UserProfile } from "@contracts/api";
import { LogOut, Map as MapIcon } from "lucide-react";
import { LoginPanel } from "./app/components/LoginPanel";
import { NetworkMapPage } from "./app/pages/NetworkMapPage";

export function App() {
  const [token, setToken] = useState<string | null>(null);
  const [user, setUser] = useState<UserProfile | null>(null);

  const handleAuthenticated = (session: LoginResponse) => {
    setToken(session.access_token);
    setUser(session.user);
  };

  const handleSignOut = () => {
    setToken(null);
    setUser(null);
  };

  if (!token || !user) {
    return <LoginPanel onAuthenticated={handleAuthenticated} />;
  }

  return (
    <div className="app-shell">
      <aside className="app-sidebar" aria-label="Application navigation">
        <div className="app-brand">
          <span className="app-brand-name">MEDNEXUS</span>
          <span className="app-brand-sub">Supply Intelligence · Simulated Data</span>
        </div>
        <nav className="app-nav" aria-label="Primary sections">
          <button type="button" className="app-nav-item app-nav-item--active" aria-current="page">
            <MapIcon size={16} aria-hidden="true" />
            <span>Network Map</span>
          </button>
        </nav>
      </aside>

      <div className="app-main">
        <header className="app-topbar">
          <h1 className="app-topbar-title">Geographic Supply Discovery</h1>
          <div className="app-topbar-meta">
            <span>
              {user.full_name} ({user.email})
            </span>
            <button type="button" className="btn" onClick={handleSignOut}>
              <LogOut size={14} aria-hidden="true" />
              <span>Sign out</span>
            </button>
          </div>
        </header>

        <main>
          <NetworkMapPage token={token} />
        </main>
      </div>
    </div>
  );
}

export default App;
