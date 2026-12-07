import { useEffect, useState } from "react";
import {
  BrowserRouter,
  NavLink,
  Navigate,
  Outlet,
  Route,
  Routes,
  useLocation,
  useNavigate,
  useSearchParams,
} from "react-router-dom";
import type { LoginResponse, UserProfile } from "@contracts/api";
import {
  AlertTriangle,
  ArrowLeftRight,
  ClipboardList,
  FlaskConical,
  GitCompareArrows,
  LayoutDashboard,
  LogOut,
  Map as MapIcon,
  Package,
} from "lucide-react";
import { apiClient } from "./app/api/client";
import { LoginPanel } from "./app/components/LoginPanel";
import { AuditLogPage } from "./app/pages/AuditLogPage";
import { InventoryPage } from "./app/pages/InventoryPage";
import { NetworkMapPage } from "./app/pages/NetworkMapPage";
import { OverviewPage } from "./app/pages/OverviewPage";
import { ShortagesPage } from "./app/pages/ShortagesPage";
import { SimulatorPage } from "./app/pages/SimulatorPage";
import { SupplyMatchingPage } from "./app/pages/SupplyMatchingPage";
import { TransfersPage } from "./app/pages/TransfersPage";
import { LandingPage } from "./public/LandingPage";

const TOKEN_STORAGE_KEY = "mednexus_access_token";

const ROUTE_TITLES: Record<string, string> = {
  "/app/overview": "Operational Overview",
  "/app/map": "Geographic Supply Discovery",
  "/app/inventory": "Inventory Management & Verification",
  "/app/shortages": "Shortage Detection & Risk",
  "/app/matching": "Constrained Supply Matching",
  "/app/simulator": "Disruption Simulator (Non-Mutating)",
  "/app/transfers": "Inter-Facility Transfer Coordination",
  "/app/audit": "Immutable Audit Log",
};

function AppShell({ user, onSignOut }: { user: UserProfile; onSignOut: () => void }) {
  const location = useLocation();
  const pageTitle = ROUTE_TITLES[location.pathname] ?? "MEDNEXUS Supply Coordination";

  const navItems = [
    { to: "/app/overview", label: "Overview", Icon: LayoutDashboard },
    { to: "/app/map", label: "Network Map", Icon: MapIcon },
    { to: "/app/inventory", label: "Inventory", Icon: Package },
    { to: "/app/shortages", label: "Shortages", Icon: AlertTriangle },
    { to: "/app/matching", label: "Supply Matching", Icon: GitCompareArrows },
    { to: "/app/simulator", label: "Disruption Simulator", Icon: FlaskConical },
    { to: "/app/transfers", label: "Transfers", Icon: ArrowLeftRight },
    { to: "/app/audit", label: "Audit Log", Icon: ClipboardList },
  ];

  return (
    <div className="app-shell">
      <aside className="app-sidebar" aria-label="Application navigation">
        <div className="app-brand">
          <span className="app-brand-name">MEDNEXUS</span>
          <span className="app-brand-sub">Supply Intelligence · Simulated Data</span>
        </div>
        <nav className="app-nav" aria-label="Primary sections">
          {navItems.map(({ to, label, Icon }) => (
            <NavLink
              key={to}
              to={to}
              className={({ isActive }) =>
                `app-nav-item ${isActive ? "app-nav-item--active" : ""}`
              }
            >
              <Icon size={16} aria-hidden="true" />
              <span>{label}</span>
            </NavLink>
          ))}
        </nav>
      </aside>

      <div className="app-main">
        <header className="app-topbar">
          <h1 className="app-topbar-title">{pageTitle}</h1>
          <div className="app-topbar-meta">
            <span>
              {user.full_name} ({user.email})
            </span>
            <button type="button" className="btn" onClick={onSignOut}>
              <LogOut size={14} aria-hidden="true" />
              <span>Sign out</span>
            </button>
          </div>
        </header>

        <main>
          <Outlet />
        </main>
      </div>
    </div>
  );
}

function TransfersRouteWrapper({ token, user }: { token: string; user: UserProfile }) {
  const [params] = useSearchParams();
  return <TransfersPage token={token} user={user} initialTransferId={params.get("transfer")} />;
}

function MatchingRouteWrapper({ token }: { token: string }) {
  const navigate = useNavigate();
  return (
    <SupplyMatchingPage
      token={token}
      onTransferCreated={(id) => navigate(`/app/transfers?transfer=${id}`)}
    />
  );
}

export function AppRoutes() {
  const navigate = useNavigate();
  const [token, setToken] = useState<string | null>(() =>
    typeof window !== "undefined" ? sessionStorage.getItem(TOKEN_STORAGE_KEY) : null,
  );
  const [user, setUser] = useState<UserProfile | null>(null);
  const [restoring, setRestoring] = useState<boolean>(Boolean(token));
  const [sessionNotice, setSessionNotice] = useState<string | null>(null);

  useEffect(() => {
    if (!token) {
      setRestoring(false);
      return;
    }
    if (user) {
      setRestoring(false);
      return;
    }
    let active = true;
    setRestoring(true);
    apiClient
      .getMe(token)
      .then((profile) => {
        if (active) setUser(profile);
      })
      .catch(() => {
        if (active) {
          sessionStorage.removeItem(TOKEN_STORAGE_KEY);
          setToken(null);
          setUser(null);
          setSessionNotice("Your session has expired. Please sign in again.");
        }
      })
      .finally(() => {
        if (active) setRestoring(false);
      });
    return () => {
      active = false;
    };
  }, [token, user]);

  useEffect(() => {
    const onUnauthorized = () => {
      sessionStorage.removeItem(TOKEN_STORAGE_KEY);
      setToken(null);
      setUser(null);
      setSessionNotice("Your session has expired. Please sign in again.");
      navigate("/login", { replace: true });
    };
    window.addEventListener("mednexus:unauthorized", onUnauthorized);
    return () => window.removeEventListener("mednexus:unauthorized", onUnauthorized);
  }, [navigate]);

  const handleAuthenticated = (session: LoginResponse) => {
    sessionStorage.setItem(TOKEN_STORAGE_KEY, session.access_token);
    setToken(session.access_token);
    setUser(session.user);
    setSessionNotice(null);
    navigate("/app/overview", { replace: true });
  };

  const handleSignOut = () => {
    sessionStorage.removeItem(TOKEN_STORAGE_KEY);
    setToken(null);
    setUser(null);
    setSessionNotice("Signed out cleanly.");
    navigate("/login", { replace: true });
  };

  const isAuthenticated = Boolean(token && user);

  return (
    <Routes>
      <Route path="/" element={<LandingPage />} />
      <Route
        path="/login"
        element={
          isAuthenticated ? (
            <Navigate to="/app/overview" replace />
          ) : (
            <LoginPanel onAuthenticated={handleAuthenticated} sessionNotice={sessionNotice} />
          )
        }
      />
      <Route
        path="/app"
        element={
          restoring ? (
            <main className="login-shell">
              <div className="panel-card state-box" role="status">
                Restoring authenticated session...
              </div>
            </main>
          ) : isAuthenticated && token && user ? (
            <AppShell user={user} onSignOut={handleSignOut} />
          ) : (
            <Navigate to="/login" replace />
          )
        }
      >
        <Route index element={<Navigate to="/app/overview" replace />} />
        <Route path="overview" element={<OverviewPage token={token ?? ""} />} />
        <Route path="map" element={<NetworkMapPage token={token ?? ""} />} />
        <Route
          path="inventory"
          element={user ? <InventoryPage token={token ?? ""} user={user} /> : null}
        />
        <Route path="shortages" element={<ShortagesPage token={token ?? ""} />} />
        <Route path="matching" element={<MatchingRouteWrapper token={token ?? ""} />} />
        <Route path="simulator" element={<SimulatorPage token={token ?? ""} />} />
        <Route
          path="transfers"
          element={user ? <TransfersRouteWrapper token={token ?? ""} user={user} /> : null}
        />
        <Route path="audit" element={<AuditLogPage token={token ?? ""} />} />
      </Route>
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}

export function App() {
  return (
    <BrowserRouter>
      <AppRoutes />
    </BrowserRouter>
  );
}

export default App;
