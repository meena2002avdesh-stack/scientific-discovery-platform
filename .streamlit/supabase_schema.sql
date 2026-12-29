-- Unified AI Scientific Discovery Platform — Supabase cloud workspace schema
-- Prepared 28 December 2026. Run once in Supabase Dashboard -> SQL Editor.
-- Safe to re-run: tables/indexes use IF NOT EXISTS and policies are dropped
-- and recreated. This does not touch the 100-problem register, the official
-- test log, or Failure Memory. Workspace tests are personal records only.
--
-- Security model: Row Level Security (RLS) on every table. A signed-in user
-- can select/insert/update/delete ONLY rows where auth.uid() = user_id.
-- The anon/public key is safe only because these policies exist. Never put
-- the service_role key or the database password in the app, GitHub or chat.

create extension if not exists pgcrypto;

-- ---------------------------------------------------------------- profiles
create table if not exists public.profiles (
    user_id      uuid primary key references auth.users (id) on delete cascade,
    display_name text,
    created_at   timestamptz not null default now(),
    updated_at   timestamptz not null default now()
);

-- ------------------------------------------------------- workspace_problems
create table if not exists public.workspace_problems (
    id          uuid primary key default gen_random_uuid(),
    user_id     uuid not null references auth.users (id) on delete cascade,
    local_id    text,
    title       text not null check (char_length(title) between 1 and 200),
    description text check (description is null or char_length(description) <= 2000),
    confidence  text not null default 'Hypothesis'
                check (confidence in ('Verified', 'Partial', 'Hypothesis', 'Unverified')),
    created_at  timestamptz not null default now(),
    updated_at  timestamptz not null default now(),
    unique (user_id, local_id)
);

-- ------------------------------------------------------- workspace_evidence
create table if not exists public.workspace_evidence (
    id           uuid primary key default gen_random_uuid(),
    user_id      uuid not null references auth.users (id) on delete cascade,
    local_id     text,
    problem_id   uuid references public.workspace_problems (id) on delete set null,
    title        text,
    file_name    text,
    sha256       text,
    summary      text,
    notes        jsonb not null default '[]'::jsonb,
    dois         jsonb not null default '[]'::jsonb,
    gap_signals  jsonb not null default '[]'::jsonb,
    left_out     text,
    confidence   text not null default 'Partial'
                 check (confidence in ('Verified', 'Partial', 'Hypothesis', 'Unverified')),
    storage_path text,
    created_at   timestamptz not null default now(),
    updated_at   timestamptz not null default now(),
    unique (user_id, local_id)
);

-- ---------------------------------------------------------- workspace_tests
create table if not exists public.workspace_tests (
    id                   uuid primary key default gen_random_uuid(),
    user_id              uuid not null references auth.users (id) on delete cascade,
    local_id             text,
    problem_id           uuid references public.workspace_problems (id) on delete set null,
    problem              text not null check (char_length(problem) between 1 and 200),
    hypothesis           text not null check (char_length(hypothesis) between 1 and 2000),
    locked_criteria      text not null check (char_length(locked_criteria) between 1 and 2000),
    criteria_fingerprint text,
    dataset_name         text,
    dataset_sha256       text,
    verdict              text not null
                         check (verdict in ('PASS', 'FAIL', 'INCONCLUSIVE')),
    result_summary       text,
    confidence           text not null default 'Partial'
                         check (confidence in ('Verified', 'Partial', 'Hypothesis', 'Unverified')),
    recorded_at          timestamptz not null default now(),
    created_at           timestamptz not null default now(),
    updated_at           timestamptz not null default now(),
    unique (user_id, local_id)
);

-- ------------------------------------------------------------------ indexes
create index if not exists idx_workspace_problems_user_created
    on public.workspace_problems (user_id, created_at desc);
create index if not exists idx_workspace_evidence_user_created
    on public.workspace_evidence (user_id, created_at desc);
create index if not exists idx_workspace_evidence_problem
    on public.workspace_evidence (problem_id);
create index if not exists idx_workspace_tests_user_recorded
    on public.workspace_tests (user_id, recorded_at desc);
create index if not exists idx_workspace_tests_problem
    on public.workspace_tests (problem_id);

-- ------------------------------------------------------------- updated_at
create or replace function public.set_updated_at()
returns trigger
language plpgsql
as $$
begin
    new.updated_at = now();
    return new;
end;
$$;

drop trigger if exists trg_profiles_updated_at on public.profiles;
create trigger trg_profiles_updated_at
    before update on public.profiles
    for each row execute function public.set_updated_at();

drop trigger if exists trg_workspace_problems_updated_at on public.workspace_problems;
create trigger trg_workspace_problems_updated_at
    before update on public.workspace_problems
    for each row execute function public.set_updated_at();

drop trigger if exists trg_workspace_evidence_updated_at on public.workspace_evidence;
create trigger trg_workspace_evidence_updated_at
    before update on public.workspace_evidence
    for each row execute function public.set_updated_at();

drop trigger if exists trg_workspace_tests_updated_at on public.workspace_tests;
create trigger trg_workspace_tests_updated_at
    before update on public.workspace_tests
    for each row execute function public.set_updated_at();

-- ------------------------------------------------------- Row Level Security
alter table public.profiles           enable row level security;
alter table public.workspace_problems enable row level security;
alter table public.workspace_evidence enable row level security;
alter table public.workspace_tests    enable row level security;

-- profiles: the row key itself is the user id.
drop policy if exists profiles_select_own on public.profiles;
create policy profiles_select_own on public.profiles
    for select to authenticated using (auth.uid() = user_id);
drop policy if exists profiles_insert_own on public.profiles;
create policy profiles_insert_own on public.profiles
    for insert to authenticated with check (auth.uid() = user_id);
drop policy if exists profiles_update_own on public.profiles;
create policy profiles_update_own on public.profiles
    for update to authenticated
    using (auth.uid() = user_id) with check (auth.uid() = user_id);
drop policy if exists profiles_delete_own on public.profiles;
create policy profiles_delete_own on public.profiles
    for delete to authenticated using (auth.uid() = user_id);

-- workspace_problems
drop policy if exists workspace_problems_select_own on public.workspace_problems;
create policy workspace_problems_select_own on public.workspace_problems
    for select to authenticated using (auth.uid() = user_id);
drop policy if exists workspace_problems_insert_own on public.workspace_problems;
create policy workspace_problems_insert_own on public.workspace_problems
    for insert to authenticated with check (auth.uid() = user_id);
drop policy if exists workspace_problems_update_own on public.workspace_problems;
create policy workspace_problems_update_own on public.workspace_problems
    for update to authenticated
    using (auth.uid() = user_id) with check (auth.uid() = user_id);
drop policy if exists workspace_problems_delete_own on public.workspace_problems;
create policy workspace_problems_delete_own on public.workspace_problems
    for delete to authenticated using (auth.uid() = user_id);

-- workspace_evidence
drop policy if exists workspace_evidence_select_own on public.workspace_evidence;
create policy workspace_evidence_select_own on public.workspace_evidence
    for select to authenticated using (auth.uid() = user_id);
drop policy if exists workspace_evidence_insert_own on public.workspace_evidence;
create policy workspace_evidence_insert_own on public.workspace_evidence
    for insert to authenticated with check (auth.uid() = user_id);
drop policy if exists workspace_evidence_update_own on public.workspace_evidence;
create policy workspace_evidence_update_own on public.workspace_evidence
    for update to authenticated
    using (auth.uid() = user_id) with check (auth.uid() = user_id);
drop policy if exists workspace_evidence_delete_own on public.workspace_evidence;
create policy workspace_evidence_delete_own on public.workspace_evidence
    for delete to authenticated using (auth.uid() = user_id);

-- workspace_tests
drop policy if exists workspace_tests_select_own on public.workspace_tests;
create policy workspace_tests_select_own on public.workspace_tests
    for select to authenticated using (auth.uid() = user_id);
drop policy if exists workspace_tests_insert_own on public.workspace_tests;
create policy workspace_tests_insert_own on public.workspace_tests
    for insert to authenticated with check (auth.uid() = user_id);
drop policy if exists workspace_tests_update_own on public.workspace_tests;
create policy workspace_tests_update_own on public.workspace_tests
    for update to authenticated
    using (auth.uid() = user_id) with check (auth.uid() = user_id);
drop policy if exists workspace_tests_delete_own on public.workspace_tests;
create policy workspace_tests_delete_own on public.workspace_tests
    for delete to authenticated using (auth.uid() = user_id);

-- ------------------------------------------------------------------- grants
-- RLS above is the real gate; grants only allow the authenticated role to
-- attempt operations. Anonymous access to workspace data is revoked.
revoke all on public.profiles           from anon;
revoke all on public.workspace_problems from anon;
revoke all on public.workspace_evidence from anon;
revoke all on public.workspace_tests    from anon;
grant select, insert, update, delete on public.profiles           to authenticated;
grant select, insert, update, delete on public.workspace_problems to authenticated;
grant select, insert, update, delete on public.workspace_evidence to authenticated;
grant select, insert, update, delete on public.workspace_tests    to authenticated;

-- Verification query (optional, run after the above):
-- select tablename, rowsecurity from pg_tables
-- where schemaname = 'public'
--   and tablename in ('profiles','workspace_problems',
--                     'workspace_evidence','workspace_tests');
-- Expected: rowsecurity = true for all four tables.
