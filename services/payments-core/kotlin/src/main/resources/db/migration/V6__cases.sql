-- Manual reviews and live detector fires, each closed by an analyst decision that becomes a label.
create table cases (
    id                text        primary key,
    tenant_id         text        not null,
    version           bigint      not null default 1,
    kind              text        not null check (kind in ('review', 'alert')),
    status            text        not null default 'open' check (status in ('open', 'closed')),
    subject_type      text        not null,
    subject_id        text        not null,
    rule_id           text,
    reasons           jsonb       not null default '[]',
    risk              jsonb,
    source_event_id   text,
    decision          text        check (decision in ('approve', 'decline', 'confirm_fraud', 'dismiss')),
    label             text        check (label in ('good', 'fraud')),
    label_reported_at timestamptz,
    label_claimed_at  timestamptz,
    note              text,
    decided_by        text,
    decided_at        timestamptz,
    opened_at         timestamptz not null default now()
);
-- One review case per payment and one alert case per rule.fired event in a tenant, however often they arrive.
create unique index cases_review_once on cases (tenant_id, subject_id) where kind = 'review';
create unique index cases_alert_once on cases (tenant_id, source_event_id) where kind = 'alert';
create index cases_open on cases (tenant_id, status, opened_at desc);
create index cases_label_pending on cases (decided_at) where label is not null and label_reported_at is null;
