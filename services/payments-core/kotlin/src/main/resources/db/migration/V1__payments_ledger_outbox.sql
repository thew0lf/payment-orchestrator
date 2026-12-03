-- The store of record: every balance and state transition lives here (ADR 7).

create table payment_methods (
    id                text primary key,
    tenant_id         text        not null,
    customer_id       text        not null,
    type              text        not null,
    credential_ref    text        not null,
    credential_source text        not null,
    brand             text,
    fingerprint       text,
    created_at        timestamptz not null default now()
);

create table payments (
    id                       text primary key,
    tenant_id                text        not null,
    version                  bigint      not null default 1,
    state                    text        not null,
    amount_minor             bigint      not null check (amount_minor > 0),
    currency                 char(3)     not null,
    captured_minor           bigint      not null default 0,
    refunded_minor           bigint      not null default 0,
    customer_id              text        not null,
    payment_method_id        text        not null references payment_methods (id),
    capture                  boolean     not null,
    reference                text,
    merchant_account_id      text,
    processor_id             text,
    processor_transaction_id text,
    decline                  jsonb,
    risk                     jsonb,
    created_at               timestamptz not null default now(),
    updated_at               timestamptz not null default now(),
    check (captured_minor <= amount_minor),
    check (refunded_minor <= captured_minor)
);
create index payments_tenant_created on payments (tenant_id, created_at desc, id desc);
create index payments_unknown on payments (updated_at) where state = 'unknown';

create table attempts (
    payment_id          text        not null references payments (id),
    attempt_number      int         not null,
    cascade_hop         int         not null,
    merchant_account_id text        not null,
    processor_id        text        not null,
    outcome             text        not null,
    decline             jsonb,
    routing_decision_id text        not null,
    config_snapshot     jsonb,
    latency_ms          int,
    idempotency_key     text        not null unique,
    created_at          timestamptz not null default now(),
    primary key (payment_id, attempt_number)
);

create table refunds (
    id                       text primary key,
    payment_id               text        not null references payments (id),
    tenant_id                text        not null,
    amount_minor             bigint      not null check (amount_minor > 0),
    currency                 char(3)     not null,
    state                    text        not null,
    processor_transaction_id text,
    created_at               timestamptz not null default now()
);

-- requestId receipts: a replay returns the stored response; a different body is a 422.
create table receipts (
    tenant_id   text        not null,
    request_id  uuid        not null,
    principal   text        not null,
    operation   text        not null,
    body_hash   text        not null,
    state       text        not null check (state in ('in_progress', 'done')),
    resource_id text,
    status      int,
    response    text,
    created_at  timestamptz not null default now(),
    primary key (tenant_id, request_id)
);

-- Double-entry ledger. A deferred constraint trigger refuses any entry whose lines do not
-- balance per currency, so an unbalanced journal cannot commit.
create table journal_entries (
    id         bigserial primary key,
    tenant_id  text        not null,
    payment_id text        not null references payments (id),
    kind       text        not null,
    created_at timestamptz not null default now()
);

create table journal_lines (
    entry_id     bigint  not null references journal_entries (id),
    account      text    not null,
    currency     char(3) not null,
    debit_minor  bigint  not null default 0 check (debit_minor >= 0),
    credit_minor bigint  not null default 0 check (credit_minor >= 0),
    check ((debit_minor = 0) <> (credit_minor = 0))
);
create index journal_lines_entry on journal_lines (entry_id);

create function journal_balanced() returns trigger language plpgsql as $$
begin
    if exists (
        select 1 from journal_lines where entry_id = new.entry_id
        group by currency having sum(debit_minor) <> sum(credit_minor)
    ) then
        raise exception 'journal entry % does not balance', new.entry_id;
    end if;
    return null;
end $$;

create constraint trigger journal_lines_balance
    after insert or update on journal_lines
    deferrable initially deferred
    for each row execute function journal_balanced();

-- Transactional outbox: an event exists if and only if its state change committed. Debezium
-- publishes it to Kafka.
create table outbox (
    id             bigserial primary key,
    event_id       uuid        not null unique,
    tenant_id      text        not null,
    aggregate_type text        not null,
    aggregate_id   text        not null,
    event_type     text        not null,
    payload        jsonb       not null,
    created_at     timestamptz not null default now()
);
