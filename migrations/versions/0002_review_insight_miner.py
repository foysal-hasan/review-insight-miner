"""Review insight miner: review sets, reviews, aspects and mentions, each visible only to its organization."""

from alembic import op

revision = "review_insight_miner_01"
down_revision = "0001"

TABLES = ("review_miner_sets", "review_miner_reviews", "review_miner_aspects", "review_miner_mentions")


def upgrade() -> None:
    op.execute("""
    CREATE TABLE review_miner_sets (
        id uuid PRIMARY KEY DEFAULT uuidv7(),
        org_id uuid NOT NULL REFERENCES organizations ON DELETE CASCADE,
        name text NOT NULL,
        status text NOT NULL DEFAULT 'analysing'
            CHECK (status IN ('analysing', 'ready', 'reading', 'writing', 'failed')),
        run int NOT NULL DEFAULT 1,
        error text,
        review_count int NOT NULL,
        first_day date NOT NULL,
        last_day date NOT NULL,
        source text NOT NULL DEFAULT 'rules' CHECK (source IN ('rules', 'ai')),
        without_aspect int NOT NULL DEFAULT 0,
        rejected jsonb NOT NULL DEFAULT '[]',
        brief jsonb,
        ai_by text,
        read_count int NOT NULL DEFAULT 0,
        read_mentions jsonb NOT NULL DEFAULT '[]',
        read_rejected jsonb NOT NULL DEFAULT '[]',
        created_by text NOT NULL,
        created_at timestamptz NOT NULL DEFAULT now()
    );
    CREATE INDEX ON review_miner_sets (org_id, id DESC);
    CREATE TABLE review_miner_reviews (
        org_id uuid NOT NULL REFERENCES organizations ON DELETE CASCADE,
        set_id uuid NOT NULL REFERENCES review_miner_sets ON DELETE CASCADE,
        position int NOT NULL,
        id text NOT NULL,
        day date NOT NULL,
        rating double precision,
        body text NOT NULL,
        PRIMARY KEY (set_id, position),
        UNIQUE (set_id, id)
    );
    CREATE INDEX ON review_miner_reviews (org_id);
    CREATE TABLE review_miner_aspects (
        id uuid PRIMARY KEY DEFAULT uuidv7(),
        org_id uuid NOT NULL REFERENCES organizations ON DELETE CASCADE,
        set_id uuid NOT NULL REFERENCES review_miner_sets ON DELETE CASCADE,
        name text NOT NULL,
        reviews int NOT NULL,
        positive int NOT NULL,
        negative int NOT NULL,
        mixed int NOT NULL,
        neutral int NOT NULL,
        rating double precision,
        change jsonb,
        trend jsonb NOT NULL
    );
    CREATE INDEX ON review_miner_aspects (org_id);
    CREATE INDEX ON review_miner_aspects (set_id, id);
    CREATE TABLE review_miner_mentions (
        id uuid PRIMARY KEY DEFAULT uuidv7(),
        org_id uuid NOT NULL REFERENCES organizations ON DELETE CASCADE,
        set_id uuid NOT NULL,
        aspect_id uuid NOT NULL REFERENCES review_miner_aspects ON DELETE CASCADE,
        review_id text NOT NULL,
        sentiment text NOT NULL CHECK (sentiment IN ('positive', 'negative', 'neutral')),
        quote text NOT NULL,
        FOREIGN KEY (set_id, review_id) REFERENCES review_miner_reviews (set_id, id) ON DELETE CASCADE
    );
    CREATE INDEX ON review_miner_mentions (org_id);
    CREATE INDEX ON review_miner_mentions (set_id, review_id);
    CREATE INDEX ON review_miner_mentions (aspect_id, id DESC);
    CREATE INDEX ON review_miner_mentions (aspect_id, sentiment, id DESC);
    """)
    for table in TABLES:
        op.execute(f"""
        ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;
        CREATE POLICY own_organization ON {table} TO app
            USING (org_id = nullif(current_setting('app.org_id', true), '')::uuid)
            WITH CHECK (org_id = nullif(current_setting('app.org_id', true), '')::uuid);
        """)


def downgrade() -> None:
    op.execute(f"DROP TABLE {', '.join(reversed(TABLES))}")
