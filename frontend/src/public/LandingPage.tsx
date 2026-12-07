import { Link } from "react-router-dom";
import { ArrowRight } from "lucide-react";

const HERO_PHOTO_URL = "/images/hero-pharmacy-logistics.jpg";
const WAREHOUSE_PHOTO_URL =
  "https://images.unsplash.com/photo-1576602976047-174e57a47881?auto=format&fit=crop&w=1200&q=80";

export function LandingPage() {
  return (
    <div className="public-site">
      <header className="pub-header">
        <div className="pub-container pub-header-inner">
          <Link to="/" className="pub-logo">
            MEDNEXUS
          </Link>
          <nav className="pub-nav" aria-label="Landing page sections">
            <a href="#problem">The Problem</a>
            <a href="#workflow">How It Works</a>
            <a href="#capabilities">Capabilities</a>
            <a href="#governance">Human Oversight</a>
          </nav>
          <Link to="/login" className="pub-cta">
            <span>Open Demo App</span>
            <ArrowRight size={15} aria-hidden="true" />
          </Link>
        </div>
      </header>

      <main>
        <section className="pub-hero">
          <div className="pub-container pub-hero-grid">
            <div>
              <div className="pub-eyebrow">Healthcare Supply Coordination Prototype</div>
              <h1 className="pub-display">
                Know what medicine is truly deployable before a shortage turns critical.
              </h1>
              <p className="pub-lead">
                MEDNEXUS separates reported stock from verified usable stock across a simulated
                network of hospitals, medical stores, and warehouses—pairing deterministic shortage
                intelligence with human-authorised inter-facility transfers.
              </p>
              <div className="pub-hero-actions">
                <Link to="/login" className="pub-cta pub-cta--accent">
                  <span>Launch Simulated Pune Demo</span>
                  <ArrowRight size={16} aria-hidden="true" />
                </Link>
                <a href="#workflow" className="pub-cta">
                  Read How It Works
                </a>
              </div>
            </div>

            <div>
              <div className="pub-photo-frame">
                <img
                  src={HERO_PHOTO_URL}
                  alt="Medicine boxes and clinical pharmacy stock shelves"
                  loading="eager"
                />
              </div>
              <div className="pub-photo-caption">
                Documentary reference imagery · All network facilities and inventory in MEDNEXUS are
                simulated prototype data.
              </div>
            </div>
          </div>
        </section>

        <section id="problem" className="pub-section">
          <div className="pub-container">
            <div className="pub-eyebrow">01 · The Problem</div>
            <h2 className="pub-h2">Recorded on-hand stock is not transferable stock.</h2>
            <p className="pub-muted" style={{ maxWidth: "68ch" }}>
              Hospital inventory teams often work from fragmented spreadsheets where expired,
              quarantined, unverified, or already-reserved units are blended into a single on-hand
              figure. One facility can face an imminent shortage while a nearby warehouse holds
              verified surplus—yet moving stock safely requires protecting the donor&apos;s own
              safety buffer, checking expiry margins, and keeping an immutable audit trail.
            </p>
          </div>
        </section>

        <section id="workflow" className="pub-section">
          <div className="pub-container">
            <div className="pub-eyebrow">02 · How It Works</div>
            <h2 className="pub-h2">Verified inventory → deterministic intelligence → authorised action.</h2>
            <div className="pub-steps-grid">
              <div className="pub-step-card">
                <div className="pub-step-num">01</div>
                <h3>Verify</h3>
                <p className="pub-muted">
                  Classify every batch into mutually exclusive buckets—expired, quarantined,
                  reserved, unverified, and usable—so stock is never double-counted.
                </p>
              </div>
              <div className="pub-step-card">
                <div className="pub-step-num">02</div>
                <h3>Discover</h3>
                <p className="pub-muted">
                  Inspect network facilities on an interactive Pune map or keyboard-accessible list
                  with reconciled usable stock and shortage risk status.
                </p>
              </div>
              <div className="pub-step-card">
                <div className="pub-step-num">03</div>
                <h3>Match</h3>
                <p className="pub-muted">
                  Identify eligible donor facilities using hard eligibility rules, protected donor
                  safety stock, conservative expiry margins, and straight-line distance.
                </p>
              </div>
              <div className="pub-step-card">
                <div className="pub-step-num">04</div>
                <h3>Coordinate</h3>
                <p className="pub-muted">
                  Execute human-authorised transfers—request, approve &amp; reserve, dispatch, and
                  verified receipt—with full role separation and auditability.
                </p>
              </div>
            </div>
          </div>
        </section>

        <section id="capabilities" className="pub-section">
          <div className="pub-container">
            <div className="pub-eyebrow">03 · Platform Capabilities</div>
            <h2 className="pub-h2">Built for operational clarity, not decorative dashboards.</h2>
            <div className="pub-cap-grid">
              <article className="pub-cap-card">
                <h3>Inventory Reconciliation</h3>
                <p>
                  Enforces exact reconciliation to on-hand stock with physical cycle-count
                  verification and explicit discrepancy logging.
                </p>
              </article>
              <article className="pub-cap-card">
                <h3>Deterministic Shortage Detection</h3>
                <p>
                  Calculates days of cover from usable stock and observed consumption, handling zero
                  or missing consumption explicitly without dividing by zero.
                </p>
              </article>
              <article className="pub-cap-card">
                <h3>Geographic Supply Discovery</h3>
                <p>
                  Synchronised Leaflet map and accessible directory showing simulated Pune hospitals,
                  medical stores, and warehouses.
                </p>
              </article>
              <article className="pub-cap-card">
                <h3>Constrained Supply Matching</h3>
                <p>
                  Surfaces both eligible donors and explicitly explained excluded facilities so
                  coordinators see why reserved or low-buffer stock is protected.
                </p>
              </article>
              <article className="pub-cap-card">
                <h3>Non-Mutating Disruption Simulator</h3>
                <p>
                  Model demand spikes, supplier delays, and batch recalls over isolated snapshots
                  without ever altering live inventory or audit records.
                </p>
              </article>
              <article className="pub-cap-card">
                <h3>Auditable Transfer Lifecycle</h3>
                <p>
                  Row-locked reservations prevent double allocation, dispatch never silently credits
                  recipients, and every state change writes an atomic audit event.
                </p>
              </article>
            </div>
          </div>
        </section>

        <section id="governance" className="pub-section pub-section--forest">
          <div className="pub-container pub-governance-grid">
            <div>
              <div className="pub-eyebrow">04 · Human-Authorised Coordination</div>
              <h2 className="pub-h2">Recommendations inform decisions; authorised people act.</h2>
              <p className="pub-muted">
                Every stock calculation, shortage risk level, donor eligibility check, and transfer
                state transition in MEDNEXUS is deterministic backend code. No AI model allocates
                medicine, approves transfers, or alters inventory quantities. Facility-scoped RBAC
                ensures donor-side approval and recipient-side receipt confirmation remain strictly
                separated.
              </p>
            </div>
            <div>
              <div className="pub-photo-frame">
                <img
                  src={WAREHOUSE_PHOTO_URL}
                  alt="Healthcare pharmacy logistics shelves and clinical supply organisation"
                  loading="lazy"
                />
              </div>
            </div>
          </div>
        </section>

        <section className="pub-section">
          <div className="pub-container" style={{ textAlign: "center" }}>
            <div className="pub-eyebrow">Prototype Demonstration</div>
            <h2 className="pub-h2">Walk through the end-to-end Pune network demo.</h2>
            <p className="pub-muted" style={{ maxWidth: "56ch", margin: "0 auto 1.75rem" }}>
              Sign in with a simulated recipient pharmacist, donor procurement officer, or network
              coordinator account to inspect shortages, run scenarios, and complete an audited
              transfer.
            </p>
            <Link to="/login" className="pub-cta pub-cta--accent">
              <span>Access Demo Application</span>
              <ArrowRight size={16} aria-hidden="true" />
            </Link>
          </div>
        </section>
      </main>

      <footer className="pub-footer">
        <div className="pub-container">
          <strong>Simulated Data Disclaimer:</strong> MEDNEXUS is a prototype specification
          demonstrating healthcare supply coordination workflows using synthetic Pune facility,
          medicine, batch, consumption, and coordinate data. No real hospital systems or patient
          records are connected.
        </div>
      </footer>
    </div>
  );
}
