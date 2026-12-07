import { useEffect, useState, type FormEvent } from "react";
import type {
  BatchInventoryItem,
  FacilitySummary,
  Medicine,
  SimulationRequest,
  SimulationResponse,
  SimulationScenarioType,
} from "@contracts/api";
import { AlertCircle, FlaskConical, Info, RotateCcw } from "lucide-react";
import { apiClient, ApiClientError } from "../api/client";
import { StatusBadge } from "../components/StatusBadge";

export function SimulatorPage({ token }: { token: string }) {
  const [facilities, setFacilities] = useState<FacilitySummary[]>([]);
  const [medicines, setMedicines] = useState<Medicine[]>([]);
  const [batches, setBatches] = useState<BatchInventoryItem[]>([]);

  const [scenarioType, setScenarioType] = useState<SimulationScenarioType>("supplier_delay");
  const [facilityId, setFacilityId] = useState("");
  const [medicineId, setMedicineId] = useState("");
  const [demandMultiplier, setDemandMultiplier] = useState("2.0");
  const [supplierDelayDays, setSupplierDelayDays] = useState("5");
  const [recalledBatchId, setRecalledBatchId] = useState("");

  const [result, setResult] = useState<SimulationResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    Promise.all([
      apiClient.getFacilities(token),
      apiClient.getMedicines(token),
      apiClient.getInventory(token, 100),
    ])
      .then(([facRes, medRes, invRes]) => {
        if (!active) return;
        setFacilities(facRes.items);
        setMedicines(medRes.items);
        setBatches(invRes.items);
        const usableBatch = invRes.items.find((b) => b.buckets.usable > 0);
        if (usableBatch) {
          setRecalledBatchId(usableBatch.id);
        }
      })
      .catch(() => {
        // Non-blocking
      });

    return () => {
      active = false;
    };
  }, [token]);

  async function handleRunSimulation(event: FormEvent) {
    event.preventDefault();
    setError(null);

    const payload: SimulationRequest = {
      scenario_type: scenarioType,
      facility_id: facilityId || null,
      medicine_id: medicineId || null,
    };

    if (scenarioType === "demand_spike") {
      const mult = Number(demandMultiplier);
      if (!Number.isFinite(mult) || mult <= 1.0 || mult > 10.0) {
        setError("Demand multiplier must be greater than 1.0 and at most 10.0.");
        return;
      }
      payload.demand_multiplier = mult;
    } else if (scenarioType === "supplier_delay") {
      const days = Number(supplierDelayDays);
      if (!Number.isInteger(days) || days < 1 || days > 90) {
        setError("Supplier delay must be a whole number between 1 and 90 days.");
        return;
      }
      payload.supplier_delay_days = days;
    } else if (scenarioType === "batch_recall") {
      if (!recalledBatchId) {
        setError("Select a batch to simulate recalling.");
        return;
      }
      payload.recalled_batch_id = recalledBatchId;
    }

    setLoading(true);
    try {
      const res = await apiClient.runSimulation(token, payload);
      setResult(res);
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Failed to run simulation.");
      setResult(null);
    } finally {
      setLoading(false);
    }
  }

  const handleReset = () => {
    setResult(null);
    setError(null);
    setFacilityId("");
    setMedicineId("");
    setDemandMultiplier("2.0");
    setSupplierDelayDays("5");
  };

  return (
    <div className="app-content">
      <div className="sim-banner" role="note">
        <Info size={16} aria-hidden="true" />
        <span>
          Hypothetical Disruption Simulator (Non-Mutating) — projections run over an isolated
          snapshot and never modify live inventory, reservations, transfers, or audit logs.
        </span>
      </div>

      <form
        className="filter-bar"
        onSubmit={handleRunSimulation}
        aria-label="Disruption simulation parameters"
      >
        <div className="filter-field">
          <label htmlFor="sim-scenario">Scenario</label>
          <select
            id="sim-scenario"
            value={scenarioType}
            onChange={(e) => {
              setScenarioType(e.target.value as SimulationScenarioType);
              setResult(null);
              setError(null);
            }}
          >
            <option value="demand_spike">Demand Spike</option>
            <option value="supplier_delay">Supplier Delay</option>
            <option value="batch_recall">Batch Recall</option>
          </select>
        </div>

        {scenarioType === "demand_spike" && (
          <div className="filter-field">
            <label htmlFor="sim-multiplier">Demand multiplier (1.1–10.0x)</label>
            <input
              id="sim-multiplier"
              type="number"
              step="0.1"
              min="1.1"
              max="10"
              value={demandMultiplier}
              onChange={(e) => setDemandMultiplier(e.target.value)}
            />
          </div>
        )}

        {scenarioType === "supplier_delay" && (
          <div className="filter-field">
            <label htmlFor="sim-delay">Supplier delay (days, 1–90)</label>
            <input
              id="sim-delay"
              type="number"
              min={1}
              max={90}
              value={supplierDelayDays}
              onChange={(e) => setSupplierDelayDays(e.target.value)}
            />
          </div>
        )}

        {scenarioType === "batch_recall" && (
          <div className="filter-field" style={{ flex: "2 1 260px" }}>
            <label htmlFor="sim-batch">Batch to simulate recalling</label>
            <select
              id="sim-batch"
              value={recalledBatchId}
              onChange={(e) => setRecalledBatchId(e.target.value)}
            >
              <option value="">Select batch...</option>
              {batches.map((b) => (
                <option key={b.id} value={b.id}>
                  {b.batch_no} — {b.medicine_name} @ {b.facility_name} (usable: {b.buckets.usable})
                </option>
              ))}
            </select>
          </div>
        )}

        {scenarioType !== "batch_recall" && (
          <>
            <div className="filter-field">
              <label htmlFor="sim-facility">Scope facility (optional)</label>
              <select
                id="sim-facility"
                value={facilityId}
                onChange={(e) => setFacilityId(e.target.value)}
              >
                <option value="">All authorised facilities</option>
                {facilities.map((f) => (
                  <option key={f.id} value={f.id}>
                    {f.name}
                  </option>
                ))}
              </select>
            </div>

            <div className="filter-field">
              <label htmlFor="sim-medicine">Scope medicine (optional)</label>
              <select
                id="sim-medicine"
                value={medicineId}
                onChange={(e) => setMedicineId(e.target.value)}
              >
                <option value="">All medicines</option>
                {medicines.map((m) => (
                  <option key={m.id} value={m.id}>
                    {m.canonical_name}
                  </option>
                ))}
              </select>
            </div>
          </>
        )}

        <button type="submit" className="btn btn--primary" disabled={loading}>
          <FlaskConical size={15} aria-hidden="true" />
          <span>{loading ? "Simulating..." : "Run Simulation"}</span>
        </button>

        <button type="button" className="btn" onClick={handleReset}>
          <RotateCcw size={15} aria-hidden="true" />
          <span>Reset</span>
        </button>
      </form>

      {error && (
        <div className="panel-card state-box state-box--error" role="alert">
          <AlertCircle size={20} aria-hidden="true" />
          <span>{error}</span>
        </div>
      )}

      {result && !loading && (
        <>
          {result.excluded_due_to_scenario.length > 0 && (
            <section className="panel-card" aria-label="Simulation assumptions and exclusions">
              <div className="panel-header">
                <h2 className="panel-title">Hypothetical Assumptions & Exclusions</h2>
              </div>
              <ul style={{ margin: 0, padding: "0.75rem 1.5rem", fontSize: "0.84rem" }}>
                {result.excluded_due_to_scenario.map((note) => (
                  <li key={note}>{note}</li>
                ))}
              </ul>
            </section>
          )}

          <section className="panel-card" aria-label="Baseline versus projected shortages">
            <div className="panel-header">
              <h2 className="panel-title">
                Baseline vs. Projected Impact ({result.affected_deltas.length} affected)
              </h2>
              <span className="facility-meta">
                Live stock mutated: {result.mutates_live_stock ? "Yes" : "No (Read-only)"}
              </span>
            </div>

            {result.affected_deltas.length === 0 ? (
              <div className="state-box">No facility-medicine pairs changed under this scenario.</div>
            ) : (
              <div style={{ overflowX: "auto" }}>
                <table style={{ width: "100%", borderCollapse: "collapse", fontSize: "0.84rem" }}>
                  <thead>
                    <tr style={{ background: "var(--app-surface-subtle)", textAlign: "left" }}>
                      <th style={{ padding: "0.6rem 0.75rem" }}>Facility / Medicine</th>
                      <th style={{ padding: "0.6rem 0.75rem" }}>Usable (Before → After)</th>
                      <th style={{ padding: "0.6rem 0.75rem" }}>Days of Cover</th>
                      <th style={{ padding: "0.6rem 0.75rem" }}>Gap Units</th>
                      <th style={{ padding: "0.6rem 0.75rem" }}>Risk Transition</th>
                    </tr>
                  </thead>
                  <tbody>
                    {result.affected_deltas.map((d) => (
                      <tr
                        key={`${d.facility_id}-${d.medicine_id}`}
                        style={{ borderTop: "1px solid var(--app-border)" }}
                      >
                        <td style={{ padding: "0.6rem 0.75rem" }}>
                          <div className="facility-name">{d.facility_name}</div>
                          <div className="facility-meta">{d.medicine_name}</div>
                        </td>
                        <td style={{ padding: "0.6rem 0.75rem" }}>
                          {d.before.usable_stock} → <strong>{d.after.usable_stock}</strong>
                        </td>
                        <td style={{ padding: "0.6rem 0.75rem" }}>
                          {d.before.days_of_cover ?? "N/A"}d →{" "}
                          <strong>{d.after.days_of_cover ?? "N/A"}d</strong>
                        </td>
                        <td style={{ padding: "0.6rem 0.75rem" }}>
                          {d.before.projected_gap_units} →{" "}
                          <strong>{d.after.projected_gap_units}</strong>
                        </td>
                        <td style={{ padding: "0.6rem 0.75rem" }}>
                          <StatusBadge level={d.before.risk_level} /> →{" "}
                          <StatusBadge level={d.after.risk_level} />
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>

          <section className="panel-card" aria-label="Hypothetical recovery recommendations">
            <div className="panel-header">
              <h2 className="panel-title">
                Hypothetical Recovery Recommendations ({result.recovery_recommendations.length})
              </h2>
            </div>
            <div className="drawer-body" tabIndex={0}>
              {result.recovery_recommendations.length === 0 ? (
                <div className="state-box">No hypothetical transfer recommendations generated.</div>
              ) : (
                result.recovery_recommendations.map((rec) => (
                  <article
                    key={`${rec.destination_facility_id}-${rec.source_facility_id}-${rec.medicine_id}`}
                    className="med-card"
                  >
                    <div className="facility-name">
                      {rec.source_facility_name} → {rec.destination_facility_name} ({rec.medicine_name})
                    </div>
                    <div className="facility-meta">{rec.rationale}</div>
                  </article>
                ))
              )}
            </div>
          </section>
        </>
      )}
    </div>
  );
}
