import { Logo } from "@/components/logo";
import { PERSONAS, personaLoginAllowed } from "@/lib/server/session";

export const dynamic = "force-dynamic";

const DESCRIPTIONS: Record<string, string> = {
  ops: "Payments, refunds, voids, webhooks",
  finance: "Payouts, settlement, reports",
  risk: "Risk decisions and routing history",
  viewer: "Read only",
};

export default function Login() {
  const demo = personaLoginAllowed();
  return (
    <main className="grid min-h-screen place-items-center px-4">
      <div className="w-full max-w-sm rounded-xl border border-line bg-white p-6 shadow-sm">
        <div className="mb-5 flex items-center gap-3">
          <Logo className="h-9 w-9" />
          <div>
            <h1 className="text-lg font-semibold text-navy">Payment Orchestrator</h1>
            <p className="text-xs text-muted">Sign in to the operator console</p>
          </div>
        </div>
        {!demo ? (
          <p className="rounded-md bg-wash px-3 py-3 text-sm text-ink">Single sign-on is not available in this build yet. Demo sign-in is off in production unless <code>DEMO=true</code> is set.</p>
        ) : (
          <form action="/api/session" method="post" className="space-y-2">
            <p className="mb-2 text-xs text-muted">Demo sign-in. Production refuses it unless DEMO=true is set.</p>
            {Object.entries(PERSONAS).map(([key, p]) => (
              <button key={key} name="persona" value={key} className="flex w-full items-center justify-between rounded-md border border-line px-3 py-2 text-left text-sm hover:bg-wash">
                <span>
                  <span className="font-medium text-ink">{p.name}</span>
                  <span className="block text-xs text-muted">{DESCRIPTIONS[key]}</span>
                </span>
                <span className="text-xs uppercase tracking-wide text-blue">{p.role}</span>
              </button>
            ))}
          </form>
        )}
      </div>
    </main>
  );
}
