import { useState } from "react";
import type { LoginResponse, UserProfile } from "@contracts/api";
import { ArrowLeftRight, FlaskConical, GitCompareArrows, LogOut, Map as MapIcon } from "lucide-react";
import { LoginPanel } from "./app/components/LoginPanel";
import { NetworkMapPage } from "./app/pages/NetworkMapPage";
import { SimulatorPage } from "./app/pages/SimulatorPage";
import { SupplyMatchingPage } from "./app/pages/SupplyMatchingPage";
import { TransfersPage } from "./app/pages/TransfersPage";

type ActiveTab = "map" | "matching" | "simulator" | "transfers";

const TAB_TITLES: Record<ActiveTab, string> = {
  map: "Geographic Supply Discovery",
  matching: "Constrained Supply Matching",
  simulator: "Disruption Simulator (Non-Mutating)",
  transfers: "Inter-Facility Transfer Coordination",
};

export function App() {
  const [token, setToken] = useState<string | null>(null);
  const [user, setUser] = useState<UserProfile | null>(null);
  const [activeTab, setActiveTab] = useState<ActiveTab>("map");
  const [lastCreatedTransferId, setLastCreatedTransferId] = useState<string | null>(null);

  const handleAuthenticated = (session: LoginResponse) => {
    setToken(session.access_token);
    setUser(session.user);
  };

  const handleSignOut = () => {
    setToken(null);
    setUser(null);
    setActiveTab("map");
    setLastCreatedTransferId(null);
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
          <button
            type="button"
            className={`app-nav-item ${activeTab === "map" ? "app-nav-item--active" : ""}`}
            aria-current={activeTab === "map" ? "page" : undefined}
            onClick={() => setActiveTab("map")}
          >
            <MapIcon size={16} aria-hidden="true" />
            <span>Network Map</span>
          </button>
          <button
            type="button"
            className={`app-nav-item ${activeTab === "matching" ? "app-nav-item--active" : ""}`}
            aria-current={activeTab === "matching" ? "page" : undefined}
            onClick={() => setActiveTab("matching")}
          >
            <GitCompareArrows size={16} aria-hidden="true" />
            <span>Supply Matching</span>
          </button>
          <button
            type="button"
            className={`app-nav-item ${activeTab === "simulator" ? "app-nav-item--active" : ""}`}
            aria-current={activeTab === "simulator" ? "page" : undefined}
            onClick={() => setActiveTab("simulator")}
          >
            <FlaskConical size={16} aria-hidden="true" />
            <span>Disruption Simulator</span>
          </button>
          <button
            type="button"
            className={`app-nav-item ${activeTab === "transfers" ? "app-nav-item--active" : ""}`}
            aria-current={activeTab === "transfers" ? "page" : undefined}
            onClick={() => setActiveTab("transfers")}
          >
            <ArrowLeftRight size={16} aria-hidden="true" />
            <span>Transfers</span>
          </button>
        </nav>
      </aside>

      <div className="app-main">
        <header className="app-topbar">
          <h1 className="app-topbar-title">{TAB_TITLES[activeTab]}</h1>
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
          {activeTab === "map" && <NetworkMapPage token={token} />}
          {activeTab === "matching" && (
            <SupplyMatchingPage
              token={token}
              onTransferCreated={(id) => {
                setLastCreatedTransferId(id);
                setActiveTab("transfers");
              }}
            />
          )}
          {activeTab === "simulator" && <SimulatorPage token={token} />}
          {activeTab === "transfers" && (
            <TransfersPage
              token={token}
              user={user}
              initialTransferId={lastCreatedTransferId}
            />
          )}
        </main>
      </div>
    </div>
  );
}

export default App;
