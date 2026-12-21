-- Databases of the medallion example, created before the pipeline runs (see ../run.py).
-- No LOCATION: managed tables go to s3a://lakehouse/warehouse/<database>.db/. run.py refuses
-- anything in this file other than CREATE DATABASE IF NOT EXISTS <name> [COMMENT '...'].
CREATE DATABASE IF NOT EXISTS medallion_bronze COMMENT 'Medallion example: raw data as delivered';
CREATE DATABASE IF NOT EXISTS medallion_silver COMMENT 'Medallion example: cleaned and conformed data';
CREATE DATABASE IF NOT EXISTS medallion_gold COMMENT 'Medallion example: business aggregates';
