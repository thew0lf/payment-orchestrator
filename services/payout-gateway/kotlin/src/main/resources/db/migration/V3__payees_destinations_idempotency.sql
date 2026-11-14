-- Payees, their tokenized destinations, and idempotency keys for the internal API.

create table payees (
    id           text primary key,
    tenant_id    text not null,
    kind         text not null check (kind in ('individual', 'business')),
    display_name text not null,
    country      char(2) not null,
    external_id  text,
    status       text not null default 'active' check (status in ('active', 'blocked')),
    created_at   timestamptz not null default now()
);

create unique index payees_external on payees (tenant_id, external_id) where external_id is not null;

create table destinations (
    id         text primary key,
    tenant_id  text not null,
    payee_id   text not null references payees (id),
    kind       text not null check (kind in ('bank_account', 'card')),
    token      text not null,
    currency   char(3) not null,
    last4      text check (last4 ~ '^[0-9]{4}$'),
    status     text not null default 'active' check (status in ('active', 'disabled')),
    is_default boolean not null default false,
    created_at timestamptz not null default now()
);

create unique index destinations_one_default on destinations (payee_id) where is_default;

-- The same key from the same tenant names the same result.
create table idempotency (
    tenant_id   text not null,
    key         text not null,
    operation   text not null,
    resource_id text not null,
    created_at  timestamptz not null default now(),
    primary key (tenant_id, key)
);
