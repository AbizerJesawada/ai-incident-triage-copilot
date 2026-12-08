"""Normalize legacy change-event values.

Revision ID: 0003_change_event_types
Revises: 0002_workflow_search

The demo seeder previously wrote ``configuration`` for a configuration change,
which is not one of the accepted ``ChangeEventType`` values. That row made the
correlation-timeline and related-change-events endpoints fail response
validation. Store the canonical value instead.
"""

from alembic import op

revision = "0003_change_event_types"
down_revision = "0002_workflow_search"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.get_bind().exec_driver_sql(
        "UPDATE change_events SET event_type = 'configuration_change' "
        "WHERE event_type = 'configuration'"
    )


def downgrade() -> None:
    # ``configuration`` was never a valid value; keep the canonical one.
    pass
