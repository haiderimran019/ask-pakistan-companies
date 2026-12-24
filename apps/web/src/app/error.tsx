"use client";

export default function PageError({ reset }: { error: Error; reset: () => void }) {
  return (
    <>
      <h1>Ask Pakistan&rsquo;s Companies</h1>
      <div role="alert">
        <p>Something went wrong showing this page.</p>
        <button type="button" className="button-secondary" onClick={reset}>
          Retry
        </button>
      </div>
    </>
  );
}
