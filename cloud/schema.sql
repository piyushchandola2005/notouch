-- NoTouch cloud link. Run once in the Supabase SQL editor.
-- The PC (NoTouch desktop app) and the web panel both sign in as the same Supabase user.
-- Row Level Security: every row belongs to a user and only that user can see or change it.

create table if not exists public.devices (
  id          uuid primary key default gen_random_uuid(),
  user_id     uuid not null default auth.uid() references auth.users on delete cascade,
  name        text not null,
  state       jsonb not null default '{}'::jsonb,   -- live snapshot pushed by the PC
  last_seen   timestamptz not null default now(),
  created_at  timestamptz not null default now()
);

create table if not exists public.commands (            -- panel -> PC
  id          bigint generated always as identity primary key,
  user_id     uuid not null default auth.uid() references auth.users on delete cascade,
  device_id   uuid not null references public.devices on delete cascade,
  kind        text not null,
  args        jsonb not null default '{}'::jsonb,
  status      text not null default 'new',            -- new | running | done | error
  result      jsonb,
  created_at  timestamptz not null default now(),
  done_at     timestamptz
);
create index if not exists commands_pending on public.commands (device_id, status, id);

create table if not exists public.events (              -- PC -> panel: chat, feed, alerts
  id          bigint generated always as identity primary key,
  user_id     uuid not null default auth.uid() references auth.users on delete cascade,
  device_id   uuid not null references public.devices on delete cascade,
  kind        text not null,                           -- chat | feed | alert | inbox | session | progress
  title       text not null default '',
  body        text not null default '',
  data        jsonb not null default '{}'::jsonb,
  created_at  timestamptz not null default now()
);
create index if not exists events_recent on public.events (device_id, id desc);

create table if not exists public.screens (             -- latest screenshot, on request
  device_id   uuid primary key references public.devices on delete cascade,
  user_id     uuid not null default auth.uid() references auth.users on delete cascade,
  image       text not null,                           -- data:image/jpeg;base64,...
  title       text not null default '',
  taken_at    timestamptz not null default now()
);

alter table public.devices  enable row level security;
alter table public.commands enable row level security;
alter table public.events   enable row level security;
alter table public.screens  enable row level security;

do $$
declare t text;
begin
  foreach t in array array['devices','commands','events','screens'] loop
    execute format('drop policy if exists "own rows" on public.%I', t);
    execute format('create policy "own rows" on public.%I for all to authenticated
                    using (user_id = (select auth.uid())) with check (user_id = (select auth.uid()))', t);
  end loop;
end $$;

-- Keep the tables small: drop old events/commands after 7 days (called by the PC once an hour).
create or replace function public.notouch_cleanup() returns void
language sql security invoker set search_path = public as $$
  delete from public.events   where user_id = auth.uid() and created_at < now() - interval '7 days';
  delete from public.commands where user_id = auth.uid() and created_at < now() - interval '7 days';
$$;

-- Live updates for the panel.
do $$
begin
  begin alter publication supabase_realtime add table public.devices;  exception when duplicate_object then null; end;
  begin alter publication supabase_realtime add table public.events;   exception when duplicate_object then null; end;
  begin alter publication supabase_realtime add table public.commands; exception when duplicate_object then null; end;
  begin alter publication supabase_realtime add table public.screens;  exception when duplicate_object then null; end;
end $$;
