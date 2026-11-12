/** The shield with three sources converging through one route: the same mark as docs/assets/logo.svg. */
export function Logo({ className = "h-7 w-7" }: { className?: string }) {
  return (
    <svg viewBox="0 0 64 72" className={className} aria-hidden="true" fill="none">
      <path d="M32 3 L58 12 V34 C58 52 46 63.5 32 69 C18 63.5 6 52 6 34 V12 Z" stroke="#1e3a6e" strokeWidth="3.5" strokeLinejoin="round" />
      <path d="M16 24 C24 24 26 35 32 35 M16 35 H32 M16 46 C24 46 26 35 32 35 M32 35 H46 M41 30 L46 35 L41 40" stroke="#2f5ea8" strokeWidth="3.5" strokeLinecap="round" strokeLinejoin="round" />
      <circle cx="16" cy="24" r="3" fill="#2f5ea8" />
      <circle cx="16" cy="35" r="3" fill="#2f5ea8" />
      <circle cx="16" cy="46" r="3" fill="#2f5ea8" />
    </svg>
  );
}
