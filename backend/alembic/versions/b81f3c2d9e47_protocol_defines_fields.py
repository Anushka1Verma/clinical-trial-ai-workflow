"""protocol defines the fields; templates optional

Each field now records where it was found (protocol, template or both) and where the
protocol states it. A field the templates do not ask for has no source template.

Revision ID: b81f3c2d9e47
Revises: 7da4250885e6
Create Date: 2026-12-09 14:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'b81f3c2d9e47'
down_revision: Union[str, Sequence[str], None] = '7da4250885e6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table('field_definitions', schema=None) as batch_op:
        # Fields made before this change were found in the templates.
        batch_op.add_column(
            sa.Column('found_in', sa.String(length=32), server_default='template', nullable=False)
        )
        batch_op.add_column(
            sa.Column('protocol_location', sa.Text(), server_default='', nullable=False)
        )
        batch_op.alter_column('source_template', existing_type=sa.String(length=32), nullable=True)
    # New rows default to "protocol" (set by the application).
    with op.batch_alter_table('field_definitions', schema=None) as batch_op:
        batch_op.alter_column(
            'found_in', existing_type=sa.String(length=32), server_default='protocol'
        )


def downgrade() -> None:
    """Downgrade schema."""
    op.execute("UPDATE field_definitions SET source_template = 'crf' WHERE source_template IS NULL")
    with op.batch_alter_table('field_definitions', schema=None) as batch_op:
        batch_op.alter_column('source_template', existing_type=sa.String(length=32), nullable=False)
        batch_op.drop_column('protocol_location')
        batch_op.drop_column('found_in')
