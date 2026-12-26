create schema interview;

create table interview.questions (
  id text primary key,
  position integer not null unique,
  topic text not null check (topic in ('Python', 'SQL', 'APIs', 'Systems')),
  difficulty text not null check (difficulty in ('Foundational', 'Intermediate', 'Advanced')),
  title text not null,
  prompt text not null,
  rubric_version integer not null,
  concepts jsonb not null
);

create table interview.attempts (
  id uuid primary key,
  owner_id uuid not null references auth.users(id) on delete cascade,
  submission_key uuid not null,
  submission_fingerprint bytea not null,
  question_id text not null references interview.questions(id),
  parent_id uuid references interview.attempts(id) on delete set null,
  source_follow_up integer,
  snapshot jsonb not null,
  state text not null check (state in (
    'uploading', 'transcribing', 'transcription_failed', 'transcript_ready',
    'evaluating', 'evaluation_failed', 'complete'
  )),
  transcript text,
  transcript_revision integer not null default 0,
  transcription_model text,
  transcription_seconds double precision,
  audio_key text unique,
  audio_type text,
  audio_seconds double precision not null,
  audio_expires_at timestamptz,
  error_code text,
  retry_at timestamptz,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique (owner_id, submission_key)
);

create index attempts_owner_created on interview.attempts (owner_id, created_at desc, id desc);
create index attempts_question on interview.attempts (question_id);
create index attempts_parent on interview.attempts (parent_id) where parent_id is not null;
create index attempts_audio_expiry on interview.attempts (audio_expires_at) where audio_key is not null;

create table interview.evaluations (
  attempt_id uuid not null references interview.attempts(id) on delete cascade,
  transcript_revision integer not null,
  transcript text not null,
  feedback jsonb not null,
  overall_score numeric(4, 2) not null check (overall_score between 1 and 5),
  scoring_version integer not null,
  rubric_version integer not null,
  model text not null,
  processing_seconds double precision not null,
  created_at timestamptz not null default now(),
  primary key (attempt_id, transcript_revision)
);

create table interview.jobs (
  id bigint generated always as identity primary key,
  attempt_id uuid not null references interview.attempts(id) on delete cascade,
  stage text not null check (stage in ('transcription', 'evaluation')),
  revision integer not null,
  available_at timestamptz not null default now(),
  lease_until timestamptz,
  claim_token uuid,
  claims integer not null default 0,
  enqueued_at timestamptz not null default now(),
  unique (attempt_id, stage, revision)
);
create index jobs_available on interview.jobs (available_at, id);

create table interview.usage_events (
  owner_id uuid,
  kind text not null,
  units integer not null default 0,
  created_at timestamptz not null default now()
);
create index usage_events_window on interview.usage_events (kind, owner_id, created_at);
create index usage_events_cleanup on interview.usage_events (created_at);

create table interview.provider_pauses (
  stage text primary key,
  code text not null,
  until_at timestamptz not null
);

create table interview.audio_cleanup (
  audio_key text primary key,
  available_at timestamptz not null default now()
);

create function interview.enqueue_audio_cleanup() returns trigger
language plpgsql security definer set search_path = ''
as $$
begin
  if old.audio_key is not null then
    insert into interview.audio_cleanup (audio_key) values (old.audio_key)
    on conflict (audio_key) do nothing;
  end if;
  return old;
end;
$$;

create trigger attempts_cleanup_after_delete after delete on interview.attempts
  for each row execute function interview.enqueue_audio_cleanup();

revoke all on schema interview from public, anon, authenticated;
revoke all on all tables in schema interview from public, anon, authenticated;
revoke all on function interview.enqueue_audio_cleanup() from public, anon, authenticated;
grant usage on schema interview to authenticated;
grant select on interview.attempts, interview.evaluations to authenticated;

alter table interview.attempts enable row level security;
alter table interview.evaluations enable row level security;
create policy read_own_attempts on interview.attempts for select to authenticated
  using (owner_id = (select auth.uid()));
create policy read_own_evaluations on interview.evaluations for select to authenticated
  using (exists (select 1 from interview.attempts a where a.id = attempt_id
    and a.owner_id = (select auth.uid())));

insert into storage.buckets (id, name, public, file_size_limit)
  values ('practice-audio', 'practice-audio', false, 10000000)
  on conflict (id) do update set public = false, file_size_limit = excluded.file_size_limit;
