alter table outbox add column published_at timestamptz;
create index outbox_unpublished on outbox (id) where published_at is null;
