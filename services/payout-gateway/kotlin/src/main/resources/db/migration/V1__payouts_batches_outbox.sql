-- Payouts, the batches they travel in, and the outbox their events leave through.

create table payout_batches (
    id             text primary key,
    tenant_id      text not null,
    provider_id    text not null,
    rail           text not null,
    submit_by      timestamptz not null,
    effective_date date not null,
    state          text not null check (state in ('open', 'releasing', 'released', 'settled', 'canceled')),
    created_at     timestamptz not null default now(),
    updated_at     timestamptz not null default now()
);

-- At most one open batch per tenant, provider, rail and cutoff, however many schedulers race.
create unique index payout_batches_one_open on payout_batches (tenant_id, provider_id, rail, submit_by) where state = 'open';
create index payout_batches_due on payout_batches (submit_by) where state in ('open', 'releasing');

create table payouts (
    id                 text primary key,
    tenant_id          text not null,
    payee_id           text not null,
    destination_id     text not null,
    payee_kind         text not null check (payee_kind in ('individual', 'business')),
    amount_minor       bigint not null check (amount_minor > 0),
    currency           char(3) not null,
    rail               text not null,
    provider_id        text not null,
    remittance         jsonb not null,
    state              text not null check (state in ('scheduled', 'batched', 'submitted', 'in_transit', 'paid', 'returned', 'failed', 'canceled')),
    batch_id           text references payout_batches (id),
    sec_code           text check (sec_code in ('PPD', 'CCD', 'CTX')),
    addenda            jsonb not null default '[]',
    provider_payout_id text,
    return_code        text check (return_code ~ '^R[0-9]{2}$'),
    created_at         timestamptz not null default now(),
    updated_at         timestamptz not null default now()
);

create index payouts_batch on payouts (batch_id);
create index payouts_tenant_payee on payouts (tenant_id, payee_id);

create table outbox (
    id           bigserial primary key,
    event_id     uuid not null unique,
    tenant_id    text not null,
    aggregate_id text not null,
    event_type   text not null,
    payload      jsonb not null,
    created_at   timestamptz not null default now(),
    published_at timestamptz
);

create index outbox_unpublished on outbox (id) where published_at is null;
