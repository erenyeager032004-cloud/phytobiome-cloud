# db.py
import os
from sqlalchemy import create_engine, Column, Integer, Float, String, Table, MetaData
from sqlalchemy.orm import sessionmaker
from sqlalchemy.exc import OperationalError

DATABASE_URL = os.environ.get('DATABASE_URL', None)
if not DATABASE_URL:
    # Local fallback to sqlite for development
    DATABASE_URL = "sqlite:///sensor_data.db"

connect_args = {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}

engine = create_engine(DATABASE_URL, echo=False, connect_args=connect_args)
metadata = MetaData()

readings = Table('readings', metadata,
    Column('id', Integer, primary_key=True, autoincrement=True),
    Column('node_id', String(80)),
    Column('timestamp', Integer),
    Column('soil_moisture', Float),
    Column('pH', Float),
    Column('air_temp', Float),
    Column('air_humidity', Float),
    Column('soil_temp', Float),
    Column('npk', Float),
    Column('image_url', String(512), nullable=True)
)

try:
    metadata.create_all(engine)
except OperationalError as e:
    print("DB create_all error:", e)

Session = sessionmaker(bind=engine)
