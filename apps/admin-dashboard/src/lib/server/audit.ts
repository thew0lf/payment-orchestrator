/**
 * One audit record per console action, as its own JSON line on stdout so the log shipper reads the
 * fields and routes `console.audit` records to the audit log group. Fields follow PCI DSS 10.2.2:
 * who, what, when, where and the outcome. Never bodies, cookies or tokens.
 */
export type AuditFields = {
  actor: string;
  tenantId?: string;
  role?: string;
  action: string;
  resource?: string;
  status: number;
  source?: string;
};

const ID = /^[a-z]+_[A-Za-z0-9]+(:[a-z]+)?$/;

/** "payments/pay_7k2m:refund" becomes "payments/{id}:refund", so actions group cleanly. */
export function route(path: string[]): { route: string; resource?: string } {
  let resource: string | undefined;
  const parts = path.map((p) => {
    if (!ID.test(p)) return p;
    const [id, verb] = p.split(":");
    resource ??= id;
    return verb ? `{id}:${verb}` : "{id}";
  });
  return { route: parts.join("/"), resource };
}

export function outcome(status: number): "success" | "denied" | "failure" {
  if (status < 400) return "success";
  return status === 401 || status === 403 ? "denied" : "failure";
}

export function record(f: AuditFields, write: (line: string) => void = (l) => process.stdout.write(l + "\n")): void {
  write(
    JSON.stringify({
      event: "console.audit",
      time: new Date().toISOString(),
      actor: f.actor,
      actor_type: "operator",
      tenant_id: f.tenantId ?? null,
      role: f.role ?? null,
      action: f.action,
      resource: f.resource ?? null,
      outcome: outcome(f.status),
      status: f.status,
      source: f.source ?? null,
    }),
  );
}

export function sourceOf(headers: Headers): string | undefined {
  return headers.get("x-forwarded-for")?.split(",")[0]?.trim() || undefined;
}
