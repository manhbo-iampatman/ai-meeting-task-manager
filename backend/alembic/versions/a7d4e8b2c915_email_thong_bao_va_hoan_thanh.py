"""cong tac email thong bao (users) va thoi diem hoan thanh (tasks)

- users.email_notifications: công tắc "Nhận email thông báo" trong hồ sơ (F23–F25), mặc định bật.
- tasks.completed_at: lúc thẻ vào cột hoàn thành (F24, đếm "xong hôm nay" cho F25).
  Thẻ đang nằm ở cột hoàn thành được điền tạm bằng updated_at.

Revision ID: a7d4e8b2c915
Revises: f3c9a1d27b55
Create Date: 2026-12-02 17:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'a7d4e8b2c915'
down_revision: Union[str, Sequence[str], None] = 'f3c9a1d27b55'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column('users', sa.Column('email_notifications', sa.Boolean(), server_default='true', nullable=False))
    op.add_column('tasks', sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True))
    op.execute(
        "UPDATE tasks SET completed_at = tasks.updated_at FROM columns "
        "WHERE columns.id = tasks.column_id AND columns.is_done"
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('tasks', 'completed_at')
    op.drop_column('users', 'email_notifications')
