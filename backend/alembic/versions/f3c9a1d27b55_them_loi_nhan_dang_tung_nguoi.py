"""them stt_error vao bang meeting_tracks

Online Meeting: nhận dạng ghi âm của một người bị lỗi thì ghi lại lỗi để trang cuộc họp cảnh báo
"bản ghi thiếu lời của …" kèm nút thử lại (trước đây lỗi bị bỏ qua im lặng).

Revision ID: f3c9a1d27b55
Revises: e5b7d2c40a18
Create Date: 2026-12-02 09:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'f3c9a1d27b55'
down_revision: Union[str, Sequence[str], None] = 'e5b7d2c40a18'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column('meeting_tracks', sa.Column('stt_error', sa.Text(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('meeting_tracks', 'stt_error')
