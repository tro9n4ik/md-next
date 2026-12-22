"""Статистика выходных узлов."""
from alembic import op
import sqlalchemy as sa

revision = '0027_node_metrics'
down_revision = '0026_client_traffic_history'


def upgrade():
    op.create_table('node_metrics',
        sa.Column('node_id', sa.Integer, primary_key=True),
        sa.Column('minute', sa.Integer, primary_key=True),
        sa.Column('up', sa.BigInteger), sa.Column('down', sa.BigInteger),
        sa.Column('seconds', sa.Integer, nullable=False),
        sa.Column('loss_pct', sa.Integer), sa.Column('load_pct', sa.Integer), sa.Column('warp', sa.Boolean))
    op.create_index('ix_node_metrics_minute', 'node_metrics', ['minute'])


def downgrade():
    op.drop_table('node_metrics')
