-- PostgreSQL holds the truth. Everything else can be rebuilt from these tables.
CREATE EXTENSION IF NOT EXISTS pg_trgm;       -- finds names that are spelled nearly the same
CREATE TABLE IF NOT EXISTS batches(
  id serial PRIMARY KEY, name text NOT NULL, nf_type text, vendor text,
  as_of date NOT NULL, uploaded_by text NOT NULL,
  status text NOT NULL DEFAULT 'queued',      -- queued running done failed
  stage text NOT NULL DEFAULT 'Waiting', error text,
  stats jsonb NOT NULL DEFAULT '{}', created_at timestamptz NOT NULL DEFAULT now(),
  started_at timestamptz, finished_at timestamptz, heartbeat timestamptz);
CREATE TABLE IF NOT EXISTS documents(
  id serial PRIMARY KEY, batch_id int NOT NULL REFERENCES batches(id) ON DELETE CASCADE,
  filename text NOT NULL, sha256 text NOT NULL, quarantine_path text,
  status text NOT NULL DEFAULT 'received',    -- received parsed duplicate failed
  masked int NOT NULL DEFAULT 0, note text);
CREATE TABLE IF NOT EXISTS sections(
  id serial PRIMARY KEY, document_id int NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
  ord int NOT NULL, locator text NOT NULL, text text NOT NULL, sha256 text NOT NULL,
  kind text NOT NULL,                         -- prose table
  extracted boolean NOT NULL DEFAULT false, ontology_version int,
  tsv tsvector GENERATED ALWAYS AS (to_tsvector('english', text)) STORED,
  UNIQUE(document_id, ord));
CREATE INDEX IF NOT EXISTS sections_tsv ON sections USING gin(tsv);
CREATE INDEX IF NOT EXISTS sections_sha ON sections(sha256);
CREATE TABLE IF NOT EXISTS source_tables(
  id serial PRIMARY KEY, document_id int NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
  path text NOT NULL, parent text, fingerprint text NOT NULL, columns jsonb NOT NULL,
  rows jsonb NOT NULL, done boolean NOT NULL DEFAULT false, UNIQUE(document_id, path));
CREATE TABLE IF NOT EXISTS releases(
  id serial PRIMARY KEY, batch_id int REFERENCES batches(id) ON DELETE SET NULL,
  ontology_version int NOT NULL, facts int NOT NULL, created_by text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS entities(
  id serial PRIMARY KEY, class text NOT NULL, name text NOT NULL, norm text NOT NULL,
  term_id text, UNIQUE(class, norm));
CREATE TABLE IF NOT EXISTS entity_aliases(
  class text NOT NULL, norm text NOT NULL, alias text NOT NULL,
  entity_id int NOT NULL REFERENCES entities(id) ON DELETE CASCADE, PRIMARY KEY(class, norm));
CREATE TABLE IF NOT EXISTS review_items(
  id serial PRIMARY KEY, batch_id int REFERENCES batches(id) ON DELETE SET NULL,
  kind text NOT NULL,                         -- mapping facts conflict same_entity new_term ontology
  question text NOT NULL, payload jsonb NOT NULL, group_key text NOT NULL,
  level text NOT NULL DEFAULT 'L1', status text NOT NULL DEFAULT 'open',
  l1_by text, decided_by text, decided_at timestamptz, note text,
  created_at timestamptz NOT NULL DEFAULT now());
CREATE UNIQUE INDEX IF NOT EXISTS review_open ON review_items(group_key) WHERE status='open';
CREATE TABLE IF NOT EXISTS mappings(
  fingerprint text PRIMARY KEY, source text NOT NULL, mapping jsonb NOT NULL,
  status text NOT NULL DEFAULT 'pending');    -- pending approved rejected
CREATE TABLE IF NOT EXISTS claims(
  id serial PRIMARY KEY, batch_id int REFERENCES batches(id) ON DELETE SET NULL,
  kind text NOT NULL CHECK(kind IN('attribute','relation')),
  subject_id int NOT NULL REFERENCES entities(id), predicate text NOT NULL,
  object_id int REFERENCES entities(id), value_text text, value_num double precision, unit text,
  status text NOT NULL,                       -- accepted pending rejected
  reason text, method text NOT NULL, mapping_fp text,
  valid_from date NOT NULL, valid_to date,
  release_id int REFERENCES releases(id), created_at timestamptz NOT NULL DEFAULT now());
CREATE INDEX IF NOT EXISTS claims_subject ON claims(subject_id, predicate);
CREATE INDEX IF NOT EXISTS claims_object ON claims(object_id);
CREATE TABLE IF NOT EXISTS evidence(
  claim_id int NOT NULL REFERENCES claims(id) ON DELETE CASCADE,
  section_id int NOT NULL REFERENCES sections(id) ON DELETE CASCADE,
  locator text NOT NULL, quote text NOT NULL, PRIMARY KEY(claim_id, section_id, locator));
CREATE TABLE IF NOT EXISTS candidates(
  id serial PRIMARY KEY, kind text NOT NULL, name text NOT NULL, norm text NOT NULL UNIQUE,
  definition text, status text NOT NULL DEFAULT 'parked'); -- parked proposed accepted rejected
CREATE TABLE IF NOT EXISTS candidate_evidence(
  candidate_id int NOT NULL REFERENCES candidates(id) ON DELETE CASCADE,
  section_id int NOT NULL REFERENCES sections(id) ON DELETE CASCADE, quote text NOT NULL,
  PRIMARY KEY(candidate_id, section_id));
CREATE TABLE IF NOT EXISTS ontology_versions(
  version serial PRIMARY KEY, body jsonb NOT NULL, change text NOT NULL,
  created_by text NOT NULL, created_at timestamptz NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS taxonomy_terms(
  id text PRIMARY KEY, label text NOT NULL, parent text REFERENCES taxonomy_terms(id),
  aliases jsonb NOT NULL DEFAULT '[]');
CREATE TABLE IF NOT EXISTS audit_log(
  id bigserial PRIMARY KEY, at timestamptz NOT NULL DEFAULT now(), actor text NOT NULL,
  action text NOT NULL, detail jsonb NOT NULL DEFAULT '{}');
CREATE TABLE IF NOT EXISTS model_settings(
  role text PRIMARY KEY CHECK(role IN('extractor','verifier','reasoner')),
  url text NOT NULL, name text NOT NULL, context int NOT NULL, key_enc text,
  no_thinking boolean NOT NULL DEFAULT false, parallel int NOT NULL DEFAULT 4,
  updated_by text NOT NULL, updated_at timestamptz NOT NULL DEFAULT now());
ALTER TABLE mappings ADD COLUMN IF NOT EXISTS ontology_version int;   -- which ontology the model knew when it read the layout
-- Batches from before this column existed keep their results; people can ask CGS to learn from them.
ALTER TABLE batches ADD COLUMN IF NOT EXISTS learned boolean NOT NULL DEFAULT true;
ALTER TABLE batches ALTER COLUMN learned SET DEFAULT false;
ALTER TABLE batches ADD COLUMN IF NOT EXISTS refresh boolean NOT NULL DEFAULT false;
CREATE TABLE IF NOT EXISTS declined(key text PRIMARY KEY, name text NOT NULL, by_user text NOT NULL, at timestamptz NOT NULL DEFAULT now());
ALTER TABLE model_settings DROP CONSTRAINT IF EXISTS model_settings_role_check;
ALTER TABLE documents ADD COLUMN IF NOT EXISTS reader int NOT NULL DEFAULT 1;      -- 2: pictures were read too
CREATE TABLE IF NOT EXISTS pictures(
  section_id int PRIMARY KEY REFERENCES sections(id) ON DELETE CASCADE,
  sha256 text NOT NULL, mime text NOT NULL, image bytea NOT NULL,
  described boolean NOT NULL DEFAULT false, summary text);
CREATE INDEX IF NOT EXISTS pictures_sha ON pictures(sha256);
CREATE TABLE IF NOT EXISTS section_vectors(
  section_id int NOT NULL REFERENCES sections(id) ON DELETE CASCADE, part int NOT NULL,
  start int NOT NULL, stop int NOT NULL, model text NOT NULL, vec bytea NOT NULL,
  PRIMARY KEY(section_id, part));
ALTER TABLE sections ADD COLUMN IF NOT EXISTS forced boolean NOT NULL DEFAULT false;     -- read again even if the same text was read elsewhere
CREATE TABLE IF NOT EXISTS notes(
  id serial PRIMARY KEY, item_id int REFERENCES review_items(id) ON DELETE SET NULL,
  text text NOT NULL, about text NOT NULL DEFAULT '', by_user text NOT NULL, at timestamptz NOT NULL DEFAULT now(),
  used boolean NOT NULL DEFAULT false,         -- given to the models as context
  fingerprint text, batch_id int REFERENCES batches(id) ON DELETE SET NULL, keys jsonb NOT NULL DEFAULT '[]');
