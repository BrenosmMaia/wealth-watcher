/**
 * Shimmer skeleton placeholders for initial loads and lazy tab transitions.
 */
export function PageSkeleton({ variant = 'dashboard' }) {
  if (variant === 'table') {
    return (
      <div className="skeleton-stack" aria-busy="true">
        <div className="card">
          <div className="skeleton-line" style={{ width: '32%', height: 18, marginBottom: 16 }} />
          <div className="skeleton-line" style={{ width: '100%', height: 38, marginBottom: 10 }} />
          <div className="skeleton-line" style={{ width: '100%', height: 32, marginBottom: 8 }} />
          <div className="skeleton-line" style={{ width: '100%', height: 32, marginBottom: 8 }} />
          <div className="skeleton-line" style={{ width: '88%', height: 32 }} />
        </div>
      </div>
    );
  }

  return (
    <div className="skeleton-stack" aria-busy="true">
      <div className="kpi-grid">
        {[0, 1, 2, 3].map((idx) => (
          <div key={idx} className="kpi-card">
            <div className="skeleton-line" style={{ width: '55%', height: 12, marginBottom: 12 }} />
            <div className="skeleton-line" style={{ width: '75%', height: 24, marginBottom: 10 }} />
            <div className="skeleton-line" style={{ width: '65%', height: 11 }} />
          </div>
        ))}
      </div>

      {variant === 'macro' ? (
        <div className="macro-two-col">
          <div className="card">
            <div className="skeleton-line" style={{ width: '48%', height: 16, marginBottom: 16 }} />
            <div
              className="skeleton-line"
              style={{ width: '100%', height: 12, marginBottom: 12 }}
            />
            <div className="skeleton-line" style={{ width: '90%', height: 12, marginBottom: 12 }} />
            <div className="skeleton-line" style={{ width: '70%', height: 12 }} />
          </div>
          <div className="card">
            <div className="skeleton-line" style={{ width: '48%', height: 16, marginBottom: 16 }} />
            <div
              className="skeleton-line"
              style={{ width: '100%', height: 12, marginBottom: 12 }}
            />
            <div className="skeleton-line" style={{ width: '85%', height: 12, marginBottom: 12 }} />
            <div className="skeleton-line" style={{ width: '60%', height: 12 }} />
          </div>
        </div>
      ) : null}

      <div className="card">
        <div className="skeleton-line" style={{ width: '40%', height: 18, marginBottom: 16 }} />
        <div className="skeleton-line" style={{ width: '100%', height: 210, borderRadius: 10 }} />
      </div>
    </div>
  );
}
