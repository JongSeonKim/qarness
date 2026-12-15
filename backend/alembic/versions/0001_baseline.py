"""Initial controller schema."""

revision: str = '0001'
down_revision: str | None = None
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    """Install the controller schema."""


def downgrade() -> None:
    """Remove the controller schema."""
