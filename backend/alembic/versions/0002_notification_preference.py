"""Add the in-app notification preference."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = "0002_notification_preference"
down_revision = "0001_initial"
branch_labels = None
depends_on = None

def upgrade():
    columns = {column["name"] for column in inspect(op.get_bind()).get_columns("users")}
    if "notifications_enabled" not in columns:
        op.add_column("users", sa.Column("notifications_enabled", sa.Boolean(), nullable=False, server_default=sa.true()))

def downgrade():
    columns = {column["name"] for column in inspect(op.get_bind()).get_columns("users")}
    if "notifications_enabled" in columns:
        op.drop_column("users", "notifications_enabled")

