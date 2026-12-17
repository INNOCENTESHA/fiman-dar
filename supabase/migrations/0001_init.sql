-- FIMAN cloud database (Supabase / PostgreSQL + PostGIS).
create extension if not exists postgis;

create table if not exists zones (
  id          text primary key,
  name        text not null,
  geom        geometry(MultiPolygon, 4326) not null
);

create table if not exists sensors (
  id          text primary key,              -- e.g. 'msimbazi-jangwani-wl1'
  kind        text not null check (kind in ('water_level', 'rain_gauge')),
  zone_id     text references zones(id),
  location    geometry(Point, 4326) not null,
  installed   date,
  active      boolean not null default true
);

-- Readings are pushed by GSM/LoRaWAN gateways straight to the Supabase REST API.
create table if not exists readings (
  sensor_id   text not null references sensors(id),
  observed_at timestamptz not null,
  value       double precision not null,   -- metres (water level) or mm (rain)
  battery_v   double precision,
  primary key (sensor_id, observed_at)
);
create index if not exists readings_time_idx on readings (observed_at desc);

create table if not exists flood_maps (
  id               bigserial primary key,
  aoi              text not null,
  event_start      date not null,
  event_end        date not null,
  flooded_area_km2 double precision,
  exposed_population integer,
  raster_url       text,
  vector_url       text,
  created_at       timestamptz not null default now()
);

create table if not exists community_reports (
  id          bigserial primary key,
  channel     text not null check (channel in ('whatsapp', 'ussd', 'sms', 'telegram', 'web')),
  reported_at timestamptz not null default now(),
  location    geometry(Point, 4326),
  depth_cm    integer,
  note        text,
  verified    boolean not null default false
);

create table if not exists alerts (
  id          bigserial primary key,
  zone_id     text references zones(id),
  level       text not null check (level in ('watch', 'warning', 'evacuate')),
  status      text not null default 'Exercise' check (status in ('Actual', 'Exercise', 'Test', 'Draft')),
  cap_xml     text not null,
  issued_at   timestamptz not null default now(),
  approved_by text            -- a person at the issuing authority must approve 'Actual' alerts
);

-- Public read access for open data; writes only with the service role key.
alter table zones enable row level security;
alter table sensors enable row level security;
alter table readings enable row level security;
alter table flood_maps enable row level security;
alter table community_reports enable row level security;
alter table alerts enable row level security;
create policy "public read" on zones for select using (true);
create policy "public read" on sensors for select using (true);
create policy "public read" on readings for select using (true);
create policy "public read" on flood_maps for select using (true);
create policy "public read" on alerts for select using (status = 'Actual');
-- Residents can submit reports; they are reviewed before use.
create policy "public insert" on community_reports for insert with check (verified = false);
