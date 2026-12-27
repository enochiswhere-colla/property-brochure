"""Agent B PHOTOS: room labels, cover/blur scores, screenshot bbox.

Mirror of the lightweight create_all migration in app/db.py for
databases managed by alembic. Existing rows default to room_label
'other' (never a guessed room) and manual_photo_order off.
"""
from alembic import op
import sqlalchemy as sa

revision = "0006_photo_arranging"
down_revision = "0005_templates_v25"
branch_labels = None
depends_on = None

_IMAGE_COLS = [
    ("room_label", sa.String(20), "'other'"),
    ("room_label_confidence", sa.Float(), "0"),
    ("room_label_user_set", sa.Boolean(), "0"),
    ("blur_score", sa.Float(), "0"),
    ("cover_score", sa.Float(), "0"),
    ("is_main_user_set", sa.Boolean(), "0"),
    ("source_bbox", sa.JSON(), None),
    ("detection_confidence", sa.Float(), "0"),
]


def upgrade():
    bind = op.get_bind()
    tables = sa.inspect(bind).get_table_names()
    if "properties" in tables:
        cols = {c["name"] for c in sa.inspect(bind).get_columns("properties")}
        if "manual_photo_order" not in cols:
            op.add_column("properties", sa.Column(
                "manual_photo_order", sa.Boolean(),
                server_default=sa.text("0")))
    if "property_images" in tables:
        cols = {c["name"]
                for c in sa.inspect(bind).get_columns("property_images")}
        for name, type_, default in _IMAGE_COLS:
            if name not in cols:
                op.add_column("property_images", sa.Column(
                    name, type_,
                    server_default=sa.text(default) if default else None))


def downgrade():
    bind = op.get_bind()
    tables = sa.inspect(bind).get_table_names()
    if "property_images" in tables:
        cols = {c["name"]
                for c in sa.inspect(bind).get_columns("property_images")}
        for name, _, _ in _IMAGE_COLS:
            if name in cols:
                op.drop_column("property_images", name)
    if "properties" in tables:
        cols = {c["name"] for c in sa.inspect(bind).get_columns("properties")}
        if "manual_photo_order" in cols:
            op.drop_column("properties", "manual_photo_order")
