-- Official stand renumbering and frozen dispatch versions.
-- 谱架正式换号后，旧发布仍按原编号保留当时依据；派工以“派工版本”为单位冻结，
-- 已签收维修单永不改派，备料未签收的版本可被新比票版本取代后再显式选定。

CREATE TABLE stand_renumber_maps (
    id uuid PRIMARY KEY,
    name text NOT NULL UNIQUE,
    mappings jsonb NOT NULL CHECK (jsonb_typeof(mappings) = 'object'),
    created_by uuid REFERENCES users(id),
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE dispatch_versions (
    id uuid PRIMARY KEY,
    run_id uuid NOT NULL REFERENCES runs(id),
    dataset_id uuid NOT NULL REFERENCES datasets(id),
    capacity integer NOT NULL CHECK (capacity BETWEEN 0 AND 500),
    version_no integer NOT NULL CHECK (version_no >= 1),
    lineage_key text NOT NULL DEFAULT 'default',
    status text NOT NULL DEFAULT 'open'
        CHECK (status IN ('open', 'prepared', 'active', 'superseded')),
    renumber_map_id uuid REFERENCES stand_renumber_maps(id),
    gate jsonb NOT NULL,
    plan jsonb NOT NULL,
    created_by uuid REFERENCES users(id),
    created_at timestamptz NOT NULL DEFAULT now(),
    prepared_at timestamptz,
    activated_at timestamptz,
    activated_by uuid REFERENCES users(id),
    UNIQUE (run_id, capacity),
    UNIQUE (lineage_key, version_no)
);

CREATE TABLE repair_orders (
    id uuid PRIMARY KEY,
    version_id uuid NOT NULL REFERENCES dispatch_versions(id) ON DELETE CASCADE,
    run_id uuid NOT NULL REFERENCES runs(id),
    position integer NOT NULL CHECK (position >= 1),
    stand_id text NOT NULL,
    canonical_key text NOT NULL,
    section text NOT NULL,
    rehearsal_hours numeric(10, 2) NOT NULL,
    priority_probability double precision NOT NULL,
    status text NOT NULL DEFAULT 'planned'
        CHECK (status IN ('planned', 'prepared', 'signed')),
    material_ready_at timestamptz,
    signed_at timestamptz,
    signed_by uuid REFERENCES users(id),
    sign_note text,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (version_id, stand_id),
    UNIQUE (version_id, position)
);

CREATE INDEX repair_orders_canonical_idx ON repair_orders (canonical_key);
CREATE INDEX repair_orders_version_idx ON repair_orders (version_id);
CREATE INDEX dispatch_versions_lineage_idx ON dispatch_versions (lineage_key, version_no DESC);
CREATE INDEX dispatch_versions_run_idx ON dispatch_versions (run_id);

-- Explicitly chosen dispatch version per scheduling lineage.
-- No row / NULL active_version_id means “按哪一版派工还不定”.
CREATE TABLE dispatch_lineages (
    lineage_key text PRIMARY KEY,
    active_version_id uuid REFERENCES dispatch_versions(id),
    updated_at timestamptz NOT NULL DEFAULT now(),
    updated_by uuid REFERENCES users(id)
);

-- Stands covered by an already signed slip that were carried into a newer
-- version as a reference instead of being listed as a duplicate rack.
CREATE TABLE dispatch_carried_orders (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    version_id uuid NOT NULL REFERENCES dispatch_versions(id) ON DELETE CASCADE,
    order_id uuid NOT NULL REFERENCES repair_orders(id),
    canonical_key text NOT NULL,
    stand_id text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (version_id, canonical_key)
);
