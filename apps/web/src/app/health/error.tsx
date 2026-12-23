"use client";

export default function HealthError({ reset }: { error: Error; reset: () => void }) {
  return (
    <>
      <h1>System health</h1>
      <div role="alert">
        <p>The health figures couldn&rsquo;t be loaded. The API may be down or returned an error.</p>
        <button type="button" className="button-secondary" onClick={reset}>
          Retry
        </button>
      </div>
    </>
  );
}
