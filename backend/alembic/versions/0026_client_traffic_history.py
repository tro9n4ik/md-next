"""Keep client traffic history separate from server interface traffic."""
from alembic import op
import sqlalchemy as sa
revision='0026_client_traffic_history'
down_revision='0025_node_hosting_url'
branch_labels=None
depends_on=None

def upgrade():
    op.create_table('client_traffic_samples',sa.Column('id',sa.Integer(),primary_key=True),
                    sa.Column('timestamp',sa.DateTime(timezone=True),nullable=False),
                    sa.Column('upload_bytes',sa.BigInteger(),nullable=False),sa.Column('download_bytes',sa.BigInteger(),nullable=False))
    op.create_index('ix_client_traffic_samples_timestamp','client_traffic_samples',['timestamp'])

def downgrade():
    op.drop_table('client_traffic_samples')
