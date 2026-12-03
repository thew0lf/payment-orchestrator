"""Writes PP-02.body.html: the figures for PP-01, drawn as SVG from small descriptions.

docs/tooling/build.py runs this script. Sequence diagrams are built from a list of messages so they
stay easy to change; the other figures are boxes and arrows placed on a grid.
"""
from __future__ import annotations

import html
import pathlib

NAVY, BLUE, INK, MUTED, TINT, RED, GREEN = "#1e3a6e", "#2f5ea8", "#1c2738", "#6b7789", "#eef2f9", "#a23a3a", "#2f7d4f"
OUT = pathlib.Path(__file__).with_name("PP-02.body.html")
_fig = 0


def e(s: str) -> str:
    return html.escape(s, quote=True)


def marker(mid: str, color: str = NAVY) -> str:
    return f'<marker id="{mid}" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0 0 L10 5 L0 10 z" fill="{color}"/></marker>'


def figure(svg: str, caption: str) -> str:
    global _fig
    _fig += 1
    return f'<figure class="keep">{svg}<figcaption>Figure {_fig} · {caption}</figcaption></figure>'


def box(x, y, w, h, title, sub="", fill="#fff", em=False, color=INK, dash=False):
    cls = ' class="em"' if em else ""
    d = ' stroke-dasharray="4 3"' if dash else ""
    t = f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="4" fill="{fill}"{cls}{d}/>'
    if sub:
        t += f'<text x="{x + w / 2}" y="{y + h / 2 - 3}" text-anchor="middle" font-weight="600" fill="{color}">{e(title)}</text>'
        t += f'<text x="{x + w / 2}" y="{y + h / 2 + 10}" text-anchor="middle" fill="{MUTED}" font-size="8.5">{e(sub)}</text>'
    else:
        t += f'<text x="{x + w / 2}" y="{y + h / 2 + 3.5}" text-anchor="middle" font-weight="600" fill="{color}">{e(title)}</text>'
    return t


def zone(x, y, w, h, label, color=NAVY, fill="none"):
    return (f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="6" fill="{fill}" stroke="{color}" stroke-dasharray="5 3"/>'
            f'<text x="{x + 10}" y="{y + 15}" font-weight="600" font-size="8.5" fill="{color}" letter-spacing="1">{e(label)}</text>')


def arrow(x1, y1, x2, y2, label="", color=NAVY, mid="a", dash=False, lx=None, ly=None, anchor="middle"):
    d = ' stroke-dasharray="4 3"' if dash else ""
    t = f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="{color}" stroke-width="1.2"{d} marker-end="url(#{mid})"/>'
    if label:
        lx = (x1 + x2) / 2 if lx is None else lx
        ly = (y1 + y2) / 2 - 4 if ly is None else ly
        t += f'<text x="{lx}" y="{ly}" text-anchor="{anchor}" fill="{color}" font-size="8.5">{e(label)}</text>'
    return t


def svg(w, h, body, mid="a"):
    return (f'<svg viewBox="0 0 {w} {h}" xmlns="http://www.w3.org/2000/svg" font-size="9.5"><defs>{marker(mid)}{marker(mid + "b", BLUE)}'
            f'{marker(mid + "r", RED)}{marker(mid + "g", GREEN)}</defs>{body}</svg>')


def sequence(parts: list[tuple[str, str]], msgs: list[tuple], mid: str, width=720, note_color=MUTED):
    """parts: (name, subtitle). msgs: (from, to, label, kind) where kind is call, reply, self, note or gap."""
    n = len(parts)
    gap = (width - 40) / n
    xs = {p[0]: 20 + gap * i + gap / 2 for i, p in enumerate(parts)}
    y0, step = 54, 22
    rows = sum(1 if m[3] != "gap" else 0.5 for m in msgs)
    height = int(y0 + 18 + rows * step + 14)
    out = []
    for name, sub in parts:
        x = xs[name]
        out.append(box(x - gap / 2 + 6, 10, gap - 12, 34, name, sub, fill=TINT))
        out.append(f'<line x1="{x}" y1="44" x2="{x}" y2="{height - 6}" stroke="{MUTED}" stroke-width="0.8" stroke-dasharray="2 3"/>')
    y = y0 + 12
    for m in msgs:
        a, b, label, kind = m[0], m[1], m[2], m[3]
        color = {"call": NAVY, "reply": BLUE, "bad": RED, "good": GREEN}.get(m[4] if len(m) > 4 else kind, NAVY)
        if kind == "gap":
            out.append(f'<text x="{width / 2}" y="{y}" text-anchor="middle" fill="{MUTED}" font-size="8.5" font-style="italic">{e(label)}</text>')
            y += step / 2
            continue
        if kind == "note":
            x = xs[a]
            out.append(f'<rect x="{x - 4}" y="{y - 11}" width="{len(label) * 4.7 + 12}" height="15" rx="3" fill="#fff7e6" stroke="#d8b46a" stroke-width="0.8"/>')
            out.append(f'<text x="{x + 2}" y="{y}" fill="{INK}" font-size="8.5">{e(label)}</text>')
        elif kind == "self":
            x = xs[a]
            out.append(f'<path d="M{x} {y - 6} h18 v10 h-16" fill="none" stroke="{color}" stroke-width="1.1" marker-end="url(#{mid})"/>')
            out.append(f'<text x="{x + 24}" y="{y + 2}" fill="{color}" font-size="8.5">{e(label)}</text>')
        else:
            x1, x2 = xs[a], xs[b]
            m_id = mid + {"call": "", "reply": "b"}.get(kind, "") if len(m) <= 4 else mid + {"bad": "r", "good": "g"}.get(m[4], "")
            dash = ' stroke-dasharray="4 3"' if kind == "reply" else ""
            out.append(f'<line x1="{x1}" y1="{y}" x2="{x2 - 3 if x2 > x1 else x2 + 3}" y2="{y}" stroke="{color}" stroke-width="1.1"{dash} marker-end="url(#{m_id})"/>')
            out.append(f'<text x="{(x1 + x2) / 2}" y="{y - 4}" text-anchor="middle" fill="{color}" font-size="8.5">{e(label)}</text>')
        y += step
    return svg(width, height, "".join(out), mid)


# ---------------------------------------------------------------- figures

def context():
    b = []
    b.append(zone(200, 20, 320, 250, "PAYMENT ORCHESTRATOR"))
    b.append(box(220, 44, 280, 34, "Public API · AIP profile", "requestId · If-Match · RFC 9457 problems", fill=TINT))
    b.append(box(220, 88, 135, 40, "Payments core", "Kotlin · Spring Boot", em=True))
    b.append(box(365, 88, 135, 40, "Risk scoring", "Python · rules + model"))
    b.append(box(220, 138, 135, 40, "Router", "Go · caps · cascade"))
    b.append(box(365, 138, 135, 40, "Payout gateway", "Kotlin · rails"))
    b.append(zone(212, 186, 296, 76, "CARDHOLDER DATA ENVIRONMENT", color=RED, fill="#fbf3f3"))
    b.append(box(220, 206, 135, 46, "Connector gateway", "Go · processors"))
    b.append(box(365, 206, 135, 46, "Token vault", "Rust · Forward"))
    for i, (t, s) in enumerate([("Customers", "cards · wallets · bank"), ("Tenant systems", "SDKs · webhooks in"), ("Tenant operators", "console · SSO")]):
        b.append(box(20, 40 + i * 74, 150, 44, t, s, fill=TINT))
    b.append(arrow(170, 62, 218, 62, mid="c1"))
    b.append(arrow(170, 136, 218, 70, mid="c1"))
    b.append(arrow(170, 210, 218, 76, mid="c1"))
    for i, (t, s) in enumerate([("Processors and acquirers", "cards · wallets · ACH"), ("Payout providers", "ACH · RTP · FedNow · wire"), ("Card networks", "network tokens · updater")]):
        b.append(box(560, 40 + i * 74, 150, 44, t, s, fill=TINT))
    b.append(arrow(500, 222, 558, 72, mid="c1"))
    b.append(f'<text x="635" y="97" text-anchor="middle" fill="{NAVY}" font-size="8.5">Forward over TLS, from the vault</text>')
    b.append(arrow(500, 158, 558, 136, mid="c1"))
    b.append(arrow(500, 236, 558, 210, mid="c1"))
    b.append(box(200, 284, 320, 30, "Ledger + outbox → Kafka → detectors · cases · archive", fill=TINT))
    return figure(svg(730, 324, "".join(b), "c1"), "System context. Tenants, their customers and tenant operators are on the left; the institutions that move money are on the right. Only the connector gateway and the token vault, inside the cardholder data environment, ever see a card.")


def charge():
    parts = [("Tenant", "API client"), ("Core", "Kotlin"), ("Risk", "Python"), ("Router", "Go"), ("Connector", "Go"), ("Vault", "Rust"), ("Processor A", "acq_north"), ("Processor B", "acq_west")]
    m = [
        ("Tenant", "Core", "POST /payments  requestId", "call"),
        ("Core", "Core", "receipt reserved · payment created", "self"),
        ("Core", "Risk", "Score", "call"),
        ("Risk", "Core", "approve 0.21 · model risk-2026.12.1", "reply"),
        ("Core", "Router", "Route", "call"),
        ("Router", "Core", "A, cascade [B] · config default v4", "reply"),
        ("Core", "Core", "commit authorizing · hop 0", "self"),
        ("Core", "Connector", "Authorize  key pay_1/1", "call"),
        ("Connector", "Vault", "Forward template", "call"),
        ("Vault", "Processor A", "card inside TLS", "call"),
        ("Processor A", "Vault", "91 issuer unavailable", "reply", "bad"),
        ("Connector", "Core", "DECLINED · soft · advice cascade", "reply", "bad"),
        ("Core", "Router", "RecordOutcome hop 0", "call"),
        ("Core", "Connector", "Authorize  key pay_1/2", "call"),
        ("Connector", "Vault", "Forward template", "call"),
        ("Vault", "Processor B", "card inside TLS", "call"),
        ("Processor B", "Vault", "approved", "reply", "good"),
        ("Connector", "Core", "APPROVED · ptx BEA_7", "reply", "good"),
        ("Core", "Router", "RecordOutcome hop 1 · caps +", "call"),
        ("Core", "Core", "ledger entry + outbox, one commit", "self"),
        ("Core", "Tenant", "201 payment captured", "reply"),
    ]
    return figure(sequence(parts, m, "s1", width=740), "A charge with a soft-decline cascade from Processor A to Processor B. Each hop has its own idempotency key, the core reports every outcome to the router, and the ledger entry and its event commit together.")


def unknown():
    parts = [("Core", "Kotlin"), ("Workflow", "Temporal"), ("Connector", "Go"), ("Processor", ""), ("Reconciler", "scheduled, 30 s")]
    m = [
        ("Core", "Connector", "Authorize  key pay_2/1", "call"),
        ("Connector", "Processor", "authorize", "call"),
        ("Processor", "Processor", "charge recorded", "self"),
        ("Processor", "Connector", "answer lost (timeout)", "reply", "bad"),
        ("Connector", "Core", "UNKNOWN", "reply", "bad"),
        ("Core", "Core", "commit state unknown · no retry", "self"),
        ("", "", "every 30 s until found, failed after 30 min", "gap"),
        ("Reconciler", "Connector", "GetStatus  payment pay_2", "call"),
        ("Connector", "Processor", "lookup by merchant reference", "call"),
        ("Processor", "Connector", "captured · ptx ATL_8", "reply", "good"),
        ("Connector", "Reconciler", "found · CAPTURED", "reply", "good"),
        ("Reconciler", "Core", "resolve: captured", "call"),
        ("Core", "Core", "state captured + ledger + event", "self"),
        ("", "", "not found after 30 min: failed, with nothing charged", "gap"),
    ]
    return figure(sequence(parts, m, "s2", width=720), "A lost answer. The processor records the charge but its answer never arrives; the payment waits in UNKNOWN until the reconciler asks the processor, and nothing charges it again. A replay of the same key also returns the processor's true answer.")


def ach_timeline():
    b = []
    days = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun", "Mon"]
    x0, w = 96, 76
    for i, d in enumerate(days):
        x = x0 + i * w
        weekend = d in ("Sat", "Sun")
        b.append(f'<rect x="{x}" y="20" width="{w - 4}" height="18" rx="3" fill="{"#f1f1f1" if weekend else TINT}" stroke="none"/><text x="{x + w / 2 - 2}" y="33" text-anchor="middle" font-weight="600" fill="{MUTED if weekend else INK}">{d}</text>')
        if weekend:
            b.append(f'<rect x="{x}" y="42" width="{w - 4}" height="178" fill="#f6f6f6" style="stroke:none"/>')
        b.append(f'<line x1="{x - 2}" y1="40" x2="{x - 2}" y2="220" stroke="#d3d9e2" stroke-width="0.8"/>')
    b.append(f'<text x="{x0 + 6 * w - 2}" y="56" text-anchor="middle" fill="{MUTED}" font-size="8">not a banking day</text>')
    lanes = [("ACH debit", 62), ("Same-day ACH", 106), ("RTP / FedNow", 150), ("Payout batch", 194)]
    for name, y in lanes:
        b.append(f'<text x="10" y="{y + 4}" font-weight="600" fill="{INK}">{name}</text>')

    def bar(d0, d1, y, label, color, outside=False):
        x, width = x0 + d0 * w, (d1 - d0) * w
        t = f'<rect x="{x}" y="{y - 9}" width="{width}" height="18" rx="3" fill="{color}" style="stroke:none" opacity="0.9"/>'
        if label and not outside:
            t += f'<text x="{x + 6}" y="{y + 3.5}" fill="#fff" font-size="8.5" font-weight="600">{e(label)}</text>'
        elif label:
            t += f'<text x="{x + width + 6}" y="{y + 3.5}" fill="{INK}" font-size="8.5">{e(label)}</text>'
        return t

    b.append(bar(0.0, 1.0, 62, "cutoff", NAVY))
    b.append(bar(1.0, 2.0, 62, "settles T+1", BLUE))
    b.append(bar(2.0, 4.0, 62, "return window (R01, R09 ...)", "#c27c2c"))
    b.append(bar(0.0, 0.45, 106, "", NAVY))
    b.append(bar(0.45, 0.8, 106, "submit by a same-day window, settles that day", BLUE, outside=True))
    b.append(bar(0.3, 0.38, 150, "seconds, final on credit, any time and any day, weekends included", GREEN, outside=True))
    b.append(bar(5.3, 5.38, 150, "", GREEN))
    b.append(bar(0.0, 0.85, 194, "batch open", MUTED))
    b.append(bar(0.85, 1.0, 194, "", NAVY))
    b.append(bar(1.0, 2.0, 194, "released · settles", BLUE))
    b.append(f'<text x="{x0 + 0.86 * w - 2}" y="180" fill="{NAVY}" font-size="8">release at cutoff</text>')
    b.append(bar(4.0, 5.0, 228, "", NAVY))
    b.append(f'<text x="10" y="232" font-weight="600" fill="{INK}">Friday ACH</text><text x="{x0 + 5 * w + 6}" y="232" fill="{INK}" font-size="8.5">submitted Friday, settles Monday</text>')
    b.append(bar(7.0, 7.6, 228, "", BLUE))
    return figure(svg(720, 244, "".join(b), "t1"), "Settlement against the banking calendar for ACH debits, same-day ACH, RTP and FedNow, and payout batches. Cutoffs, settlement days, weekends, holidays and return windows come from one service; payments and payouts never compute a date themselves. Windows are illustrative.")


def deployment():
    b = []
    b.append(zone(14, 14, 420, 300, "AWS · PRIMARY REGION"))
    b.append(zone(28, 36, 190, 128, "EKS general pool"))
    for i, t in enumerate(["Payments core", "Router", "Risk", "Payout gateway", "Console", "Assistant"]):
        b.append(box(38 + (i % 2) * 88, 56 + (i // 2) * 34, 82, 26, t))
    b.append(zone(232, 36, 190, 128, "EKS PCI pool · tainted", color=RED, fill="#fbf3f3"))
    b.append(box(244, 60, 82, 40, "Connector", "gateway"))
    b.append(box(332, 60, 82, 40, "Token", "vault"))
    b.append(box(244, 112, 170, 40, "Egress firewall", "domain allow list · 443"))
    for i, (t, s) in enumerate([("Aurora PostgreSQL", "ledger · outbox"), ("MSK", "events from the outbox relay"), ("ElastiCache", "Valkey · router")]):
        b.append(box(28 + i * 134, 180, 126, 40, t, s, fill=TINT))
    for i, (t, s) in enumerate([("KMS + CloudHSM opt.", "vault KEK · vault role only"), ("S3 Object Lock", "audit · evidence"), ("Vault Aurora", "PCI subnets")]):
        b.append(box(28 + i * 134, 232, 126, 40, t, s, fill=TINT))
    b.append(f'<text x="28" y="300" fill="{MUTED}" font-size="8.5">Three availability zones · WAF on the public load balancer · EMR Serverless data jobs · Bedrock for the assistant</text>')
    b.append(zone(470, 14, 236, 196, "GCP · LIVE EDGE", color=BLUE))
    b.append(box(484, 40, 208, 34, "Cloud Armor · global LB", fill=TINT))
    b.append(box(484, 84, 100, 40, "Webhook", "ingester"))
    b.append(box(592, 84, 100, 40, "Connector", "gateway"))
    b.append(box(484, 134, 100, 40, "Risk", "scoring"))
    b.append(box(592, 134, 100, 40, "Router"))
    b.append(arrow(434, 200, 482, 154, "events", mid="d1", lx=452, ly=170))
    b.append(arrow(468, 104, 436, 104, "verified webhooks", mid="d1", lx=452, ly=96))
    return figure(svg(720, 324, "".join(b), "d1"), "Deployment across two clouds. The ledger is written only in AWS; the GCP edge module runs the connector gateway, router, webhook ingester and risk service on GKE Autopilot. Section 06 maps the Azure equivalents.")


def network():
    b = []
    tiers = [("public", "10.40.0.0/20 · 3 AZ", "load balancers · NAT"), ("app", "10.40.48.0/20 · 3 AZ", "EKS general pool"),
             ("data", "10.40.96.0/20 · 3 AZ", "Aurora · Valkey · MSK"), ("pci", "10.40.144.0/20 · 3 AZ", "EKS PCI pool"),
             ("firewall", "10.40.192.0/20 · 3 AZ", "Network Firewall endpoints")]
    for i, (t, c, s) in enumerate(tiers):
        y = 22 + i * 52
        red = t == "pci"
        b.append(box(20, y, 200, 40, f"{t} subnets", c, fill="#fbf3f3" if red else TINT, color=RED if red else INK))
        b.append(f'<text x="232" y="{y + 24}" fill="{MUTED}" font-size="8.5">{e(s)}</text>')
    flows = [
        ("internet → public", "443 only, through WAF", "ok"),
        ("public → app", "ingress controller to console, API and ingester", "ok"),
        ("app → data", "5432 · 6379 · 9098, per service in NetworkPolicy", "ok"),
        ("app → pci", "core and ingester to connector gateway 50063", "ok"),
        ("pci → pci", "connector gateway to vault 50061", "ok"),
        ("pci → data (vault)", "vault to its own Aurora 5432 in the PCI subnets", "ok"),
        ("pci → firewall → internet", "processor domains on the allow list, 443", "ok"),
        ("pci → app data", "denied: the CDE reaches no store outside itself", "deny"),
        ("anything else", "denied by default in every direction", "deny"),
    ]
    b.append(f'<text x="400" y="30" font-weight="600" fill="{INK}">Allowed flows</text>')
    for i, (a, d, k) in enumerate(flows):
        y = 50 + i * 30
        col = GREEN if k == "ok" else RED
        b.append(f'<circle cx="406" cy="{y - 3}" r="4" fill="{col}"/><text x="418" y="{y}" font-weight="600" fill="{INK}">{e(a)}</text><text x="418" y="{y + 12}" fill="{MUTED}" font-size="8.5">{e(d)}</text>')
    return figure(svg(720, 290, "".join(b), "n1"), "Network zones in the primary VPC (<code>aws-network</code> module, default 10.40.0.0/16) and the flows allowed between them. Network ACLs, security groups, security groups for the connector gateway and token vault pods, Kubernetes NetworkPolicy, and Istio AuthorizationPolicy over STRICT mTLS enforce the list; AWS Network Firewall enforces the domain allow list.")


def scopes():
    b = []
    b.append(box(290, 16, 140, 34, "Platform", "platform staff", fill=TINT))
    b.append(box(130, 82, 140, 34, "Tenant: Acme", fill=TINT))
    b.append(box(450, 82, 140, 34, "Tenant: Birch", fill=TINT))
    b.append(box(40, 148, 120, 34, "Brand: Acme Pro"))
    b.append(box(180, 148, 120, 34, "Brand: Acme Go"))
    b.append(box(450, 148, 140, 34, "Brand: Birch"))
    for i, t in enumerate(["ma_atlas_1", "ma_beacon_1", "ma_cobalt_r"]):
        b.append(box(20 + i * 96, 214, 88, 28, t))
    b.append(box(450, 214, 140, 28, "ma_birch_1"))
    for (x1, y1, x2, y2) in [(360, 50, 200, 80), (360, 50, 520, 80), (200, 116, 100, 146), (200, 116, 240, 146), (520, 116, 520, 146), (100, 182, 64, 212), (100, 182, 160, 212), (240, 182, 256, 212), (520, 182, 520, 212)]:
        b.append(f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="{MUTED}" stroke-width="1"/>')
    notes = [
        "Effective permissions at a scope = roles here + ALLOW − DENY + the parent's effective set",
        "A DENY wins over an inherited wildcard and is carried down",
        "Ceiling rule: no one grants what they do not hold, or for longer than they hold it",
        "Every tenant, brand or account id in a request must be the caller's scope or below it",
        "API keys: one tenant, optional brand, a closed scope list, never a wildcard",
    ]
    for i, n in enumerate(notes):
        b.append(f'<text x="20" y="{270 + i * 15}" fill="{INK}" font-size="8.8">· {e(n)}</text>')
    b.append(f'<rect x="306" y="140" width="0" height="0"/><text x="306" y="138" fill="{RED}" font-size="8.5">DENY payments:refund</text>')
    return figure(svg(720, 350, "".join(b), "p1"), "The authorization model of ADR 3: the scope hierarchy from platform to tenant, brand and merchant account, with the rules for effective permissions. The core enforces permission codes per role and per API key from <code>x-required-permissions</code>.")


def events():
    b = []
    b.append(box(20, 60, 130, 50, "Payments core", "state + ledger + outbox", em=True))
    b.append(box(190, 60, 110, 50, "Outbox relay", "in the core"))
    b.append(box(340, 60, 120, 50, "Kafka", "partitioned by aggregate", fill=TINT))
    consumers = [("Cases", "rule.fired → alert cases"), ("Risk detectors", "streaming · shadow first"), ("Velocity features", "risk-scoring stream"), ("Event archive", "S3 · read by data jobs")]
    for i, (t, s) in enumerate(consumers):
        y = 10 + i * 46
        b.append(box(530, y, 170, 38, t, s))
        b.append(arrow(460, 85, 528, y + 19, mid="e1"))
    b.append(arrow(150, 85, 188, 85, mid="e1"))
    b.append(arrow(300, 85, 338, 85, mid="e1"))
    b.append(box(190, 150, 270, 52, "Webhook ingester", "processor webhooks, verified and deduplicated", fill=TINT))
    b.append(arrow(400, 150, 400, 112, mid="e1"))
    b.append(f'<text x="20" y="232" fill="{INK}" font-size="8.8">· An event exists if and only if its state change committed: the outbox row is in the same transaction.</text>')
    b.append(f'<text x="20" y="247" fill="{INK}" font-size="8.8">· Events are keyed by aggregate id, so events of one aggregate share a partition.</text>')
    b.append(f'<text x="20" y="262" fill="{INK}" font-size="8.8">· Every event body is validated against its schema in contracts/events by the catalog consistency check.</text>')
    return figure(svg(720, 272, "".join(b), "e1"), "Event flow from the payments core through the outbox relay and Kafka to its consumers. One outbox, one stream, several consumers; batch jobs read the archive, never the transactional tables.")


AZURE = [
    ("Kubernetes", "EKS", "GKE", "AKS"),
    ("Relational, store of record", "Aurora PostgreSQL", "none", "Azure Database for PostgreSQL Flexible Server"),
    ("Event stream", "MSK", "none", "Event Hubs (Kafka API) or HDInsight Kafka"),
    ("Hot state", "ElastiCache (Valkey)", "none", "Azure Cache for Redis"),
    ("Keys", "KMS, optional CloudHSM", "Cloud KMS", "Key Vault, Managed HSM"),
    ("Edge protection", "WAF, Shield", "Cloud Armor", "Front Door WAF, DDoS Protection"),
    ("Egress control", "Network Firewall", "Cloud NGFW", "Azure Firewall"),
    ("Immutable storage", "S3 Object Lock", "locked log bucket", "Blob immutable storage"),
    ("Audit", "CloudTrail, Config, Security Hub", "Cloud Audit Logs, SCC", "Activity Log, Policy, Defender for Cloud"),
    ("Batch jobs", "EMR Serverless over the S3 archive", "none", "Synapse or Fabric"),
]


def body() -> str:
    az = "".join(f"<tr><td class='lab'>{a}</td><td>{b}</td><td>{c}</td><td>{d}</td></tr>" for a, b, c, d in AZURE)
    return f"""<section class="first">
  <div class="eyebrow">SECTION 01</div>
  <h2>System context</h2>
  <p class="lede">This document holds the figures behind PP-01. Each figure answers one question a reviewer asks first: who talks to the platform, what happens on a charge, what happens when a processor goes quiet, when money moves, where the services run, which network paths exist, who may do what, and where events go.</p>
  {context()}
</section>
<section class="pb">
  <div class="eyebrow">SECTION 02</div>
  <h2>A charge, end to end</h2>
  {charge()}
  <p><code>deploy/local/smoke.sh</code> drives the router and the connector gateway's processor simulator the way the core does. The simulator answers in place of the token vault and the processors, including the issuer outage that cascades from <code>acq_north</code> to <code>acq_west</code>.</p>
</section>
<section class="pb">
  <div class="eyebrow">SECTION 03</div>
  <h2>When the answer never arrives</h2>
  {unknown()}
</section>
<section>
  <div class="eyebrow">SECTION 04</div>
  <h2>When money moves</h2>
  {ach_timeline()}
</section>
<section class="pb">
  <div class="eyebrow">SECTION 05</div>
  <h2>Where it runs</h2>
  {deployment()}
  {network()}
</section>
<section class="pb">
  <div class="eyebrow">SECTION 06</div>
  <h2>The Azure mapping</h2>
  <p>Azure is mapped, not deployed. Each primary service has a named Azure equivalent, so a move or a third cloud starts from a plan rather than a blank page. Terraform modules are written per cloud with the same control tags, so a new provider adds modules without changing the existing ones.</p>
  <table><thead><tr><th style="width:22%">Capability</th><th>AWS (primary)</th><th>GCP (live)</th><th>Azure (mapped)</th></tr></thead><tbody>{az}</tbody></table>
</section>
<section class="pb">
  <div class="eyebrow">SECTION 07</div>
  <h2>Who may do what</h2>
  {scopes()}
</section>
<section class="pb">
  <div class="eyebrow">SECTION 08</div>
  <h2>Where events go</h2>
  {events()}
</section>
"""


if __name__ == "__main__":
    OUT.write_text(body())
    print("wrote", OUT)
