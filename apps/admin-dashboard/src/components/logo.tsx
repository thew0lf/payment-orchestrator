export function Logo({ className = "h-7 w-7" }: { className?: string }) {
  return (
    <svg viewBox="0 0 48 56" className={className} aria-hidden="true">
      <path d="M24 2 L44 10 V28 C44 41 34 50 24 54 C14 50 4 41 4 28 V10 Z" fill="none" stroke="#1e3a6e" strokeWidth="3" strokeLinejoin="round" />
      <path d="M15 27 L22 34 L34 19" fill="none" stroke="#2f5ea8" strokeWidth="3.4" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}
