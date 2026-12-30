import sqlalchemy as sa
from alembic import op

revision = "0017_birthday_notifications"
down_revision = "0016_web_account_features"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column("notification_jobs", "event_id", existing_type=sa.Integer(), nullable=True)
    op.create_check_constraint(
        "notification_jobs_require_event",
        "notification_jobs",
        "event_id IS NOT NULL OR notification_type = 'birthday'",
    )


def downgrade() -> None:
    op.execute("DELETE FROM notification_jobs WHERE event_id IS NULL")
    op.drop_constraint("notification_jobs_require_event", "notification_jobs", type_="check")
    op.alter_column("notification_jobs", "event_id", existing_type=sa.Integer(), nullable=False)
