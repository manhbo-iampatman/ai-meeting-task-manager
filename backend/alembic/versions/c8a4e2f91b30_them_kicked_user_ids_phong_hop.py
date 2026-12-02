"""them kicked_user_ids vao bang meeting_rooms

Revision ID: c8a4e2f91b30
Revises: b3f1c2a94e07
Create Date: 2026-11-25 13:20:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c8a4e2f91b30'
down_revision: Union[str, Sequence[str], None] = 'b3f1c2a94e07'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        'meeting_rooms',
        sa.Column('kicked_user_ids', sa.ARRAY(sa.Integer()), server_default='{}', nullable=False),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('meeting_rooms', 'kicked_user_ids')
