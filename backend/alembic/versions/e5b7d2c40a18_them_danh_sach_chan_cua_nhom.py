"""them danh sach chan (blocked_user_ids) vao bang workspaces

Người bị trưởng nhóm xóa khỏi nhóm không tự vào lại được bằng link mời / link phòng họp cũ.

Revision ID: e5b7d2c40a18
Revises: c8a4e2f91b30
Create Date: 2026-12-01 10:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'e5b7d2c40a18'
down_revision: Union[str, Sequence[str], None] = 'c8a4e2f91b30'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        'workspaces',
        sa.Column('blocked_user_ids', sa.ARRAY(sa.Integer()), server_default='{}', nullable=False),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('workspaces', 'blocked_user_ids')
