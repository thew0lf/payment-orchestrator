import { Logo } from "@/components/logo";
import { oidcConfigured, PERSONAS, personaLoginAllowed } from "@/lib/server/session";

export const dynamic = "force-dynamic";

// Fixed messages only: the error code comes from the URL, so nothing from it is shown as text.
const FAILURES: Record<string, string> = {
  expired: "The sign-in took too long. Start again.",
  provider: "The identity provider did not complete the sign-in.",
  state: "The sign-in could not be matched to this browser. Start again.",
  token: "The identity provider's answer could not be verified.",
  claims: "Your account has no console role or tenant. Ask an administrator.",
};

const DESCRIPTIONS: Record<string, string> = {
  ops: "Payments, refunds, voids, webhooks",
  finance: "Payouts, settlement, reports",
  risk: "Risk decisions and routing history",
  viewer: "Read only",
};

export default async function Login({ searchParams }: { searchParams: Promise<{ error?: string }> }) {
  const demo = personaLoginAllowed();
  const sso = oidcConfigured();
  const { error } = await searchParams;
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
        {error && FAILURES[error] ? <p role="alert" className="mb-3 rounded-md bg-red-50 px-3 py-2 text-sm text-red-800">{FAILURES[error]}</p> : null}
        {sso ? (
          <a href="/api/session/oidc" className="block w-full rounded-md bg-navy px-3 py-2 text-center text-sm font-medium text-white hover:opacity-90">
            Sign in with single sign-on
          </a>
        ) : !demo ? (
          <p className="rounded-md bg-wash px-3 py-3 text-sm text-ink">No sign-in method is configured. Set <code>OIDC_ISSUER</code> for single sign-on, or <code>DEMO=true</code> for demo personas.</p>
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
