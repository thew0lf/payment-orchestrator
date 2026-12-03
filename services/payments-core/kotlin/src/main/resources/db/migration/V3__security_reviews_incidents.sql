-- Security review and incident records (SOC 2 CC7.2 to CC7.4, ISO 27001 A.5.25 to A.5.28, PCI DSS
-- 10.4.1 and 12.10). Reviews and incident entries are append-only: the database refuses to change or
-- delete them, so the record an auditor reads is the record that was written.

create table security_reviews (
    id                text primary key,
    review_date       date not null,
    reviewer          text not null,
    findings_reviewed integer not null check (findings_reviewed >= 0),
    alerts_reviewed   integer not null check (alerts_reviewed >= 0),
    notes             text not null default '',
    exceptions        jsonb not null default '[]',
    created_at        timestamptz not null default now(),
    unique (review_date, reviewer)
);

create table incidents (
    id         text primary key,
    title      text not null,
    severity   text not null check (severity in ('low', 'medium', 'high', 'critical')),
    state      text not null check (state in ('open', 'contained', 'resolved', 'closed')),
    opened_by  text not null,
    opened_at  timestamptz not null default now(),
    closed_at  timestamptz
);

create table incident_entries (
    id          bigserial primary key,
    incident_id text not null references incidents (id),
    kind        text not null check (kind in ('finding', 'action', 'evidence', 'note', 'state')),
    actor       text not null,
    body        jsonb not null,
    created_at  timestamptz not null default now()
);

create index incident_entries_incident on incident_entries (incident_id, id);

create function refuse_change() returns trigger language plpgsql as $$
begin
    raise exception '% is append-only', tg_table_name using errcode = 'insufficient_privilege';
end $$;

create trigger security_reviews_append_only before update or delete on security_reviews
    for each row execute function refuse_change();
create trigger incident_entries_append_only before update or delete on incident_entries
    for each row execute function refuse_change();
