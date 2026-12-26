"""Watermark classification / replacement / enhancement (Track E).

Additive only: per-image classification (wm_*), original-replacement
state (replacement_*) and enhanced-copy state (enhance_*) columns on
property_images. Taught marks and the enhancement toggle live in
org_settings JSON (watermark.taught_marks / watermark.enhance), like
the old-logo template before them.
"""
from alembic import op
import sqlalchemy as sa

revision = "0004_track_e"
down_revision = "0003_old_logo"
branch_labels = None
depends_on = None

_COLUMNS = [
    ("wm_status", sa.String(20), "''"),
    ("wm_class", sa.String(20), "''"),
    ("wm_confidence", sa.Float(), "0"),
    ("wm_evidence", sa.JSON(), "'{}'"),
    ("wm_checked_at", sa.DateTime(timezone=True), None),
    ("replacement_status", sa.String(20), "''"),
    ("replacement_path", sa.String(500), None),
    ("replacement_thumb_path", sa.String(500), None),
    ("replacement_confidence", sa.Float(), "0"),
    ("replacement_source", sa.String(80), "''"),
    ("replacement_checked_at", sa.DateTime(timezone=True), None),
    ("enhanced_path", sa.String(500), None),
    ("enhanced_thumb_path", sa.String(500), None),
    ("enhance_applied", sa.JSON(), "'[]'"),
    ("enhance_base", sa.String(500), "''"),
    ("wm_user_set", sa.Boolean(), "0"),
    ("enhance_override", sa.Boolean(), None),
]


def _existing_columns(bind, table):
    insp = sa.inspect(bind)
    if table not in insp.get_table_names():
        return set()
    return {c["name"] for c in insp.get_columns(table)}


def upgrade():
    bind = op.get_bind()
    existing = _existing_columns(bind, "property_images")
    if not existing:
        return  # fresh DB: create_all already built the full schema
    for name, type_, default in _COLUMNS:
        if name not in existing:
            kwargs = {}
            if default is not None:
                kwargs["server_default"] = sa.text(default)
            op.add_column("property_images",
                          sa.Column(name, type_, nullable=True, **kwargs))


def downgrade():
    bind = op.get_bind()
    existing = _existing_columns(bind, "property_images")
    for name, _type, _default in reversed(_COLUMNS):
        if name in existing:
            op.drop_column("property_images", name)
