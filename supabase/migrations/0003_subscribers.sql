-- Residents who signed up for SMS alerts (by USSD or other channels).
-- Phone numbers are personal data: no public access at all, only the service role
-- (used by the Edge Functions and the alert dispatcher) can read or write.
create table if not exists subscribers (
  phone       text primary key,                 -- E.164, e.g. +2557XXXXXXXX
  zone_id     text not null references zones(id),
  area        text,
  channel     text not null default 'ussd',
  active      boolean not null default true,
  created_at  timestamptz not null default now(),
  updated_at  timestamptz not null default now()
);
create index if not exists subscribers_zone_idx on subscribers (zone_id) where active;
alter table subscribers enable row level security;
-- No policies: anon and authenticated roles get nothing.

-- Zone used by the alert thresholds (polygon matches config/alerts/thresholds.yaml).
insert into zones (id, name, geom) values (
  'msimbazi_lower', 'Msimbazi Chini (Jangwani, Mkwajuni, Kigogo)',
  ST_Multi(ST_GeomFromText('POLYGON((39.225 -6.800, 39.290 -6.800, 39.290 -6.818, 39.250 -6.840, 39.225 -6.858, 39.225 -6.800))', 4326))
) on conflict (id) do nothing;
