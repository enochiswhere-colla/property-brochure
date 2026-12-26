"""Watermark auto-clean fields on property_images (workstream C).

Additive only: originals are never overwritten; cleaned copies live at
cleaned_path. Existing rows default to clean_status='none',
rights_status='unknown', auto_clean=True.
"""
from alembic import op
import sqlalchemy as sa

revision = "0002_watermark_clean"
down_revision = "0001_initial"
branch_labels = None
depends_on = None

_COLUMNS = [
    ("clean_status", sa.String(30), "'none'"),
    ("clean_confidence", sa.Float(), "0"),
    ("clean_method", sa.String(30), "''"),
    ("cleaned_path", sa.String(500), None),
    ("cleaned_thumb_path", sa.String(500), None),
    ("clean_progress", sa.Float(), "0"),
    ("clean_coverage", sa.Float(), "0"),
    ("clean_regions", sa.JSON(), None),
    ("clean_error", sa.Text(), "''"),
    ("clean_cached", sa.Boolean(), "0"),
    ("clean_updated_at", sa.DateTime(timezone=True), None),
    ("auto_clean", sa.Boolean(), "1"),
    ("rights_status", sa.String(30), "'unknown'"),
    ("rights_confirmed_at", sa.DateTime(timezone=True), None),
    ("rights_confirmed_by", sa.String(32), None),
    ("source_site", sa.String(300), "''"),
    ("content_hash", sa.String(64), "''"),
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
        return  # fresh DB: 0001 create_all already built the full schema
    for name, type_, default in _COLUMNS:
        if name in existing:
            continue
        kwargs = {"nullable": True}
        if default is not None:
            kwargs["server_default"] = sa.text(default)
        op.add_column("property_images", sa.Column(name, type_, **kwargs))
    op.create_index("ix_property_images_content_hash", "property_images",
                    ["content_hash"])


def downgrade():
    bind = op.get_bind()
    existing = _existing_columns(bind, "property_images")
    for name, _type, _default in reversed(_COLUMNS):
        if name in existing:
            op.drop_column("property_images", name)
