-- Adapter contract: create views over YOUR current Iceberg tables.
-- tn_catalog(payload varchar): a single JSON object with sectors, categories, metrics.
-- tn_instrument_snapshots(symbol varchar, snapshot_date date, payload varchar):
-- payload conforms to Instrument; one row per symbol/date; metrics keyed by registry ID.
-- tn_xbrl_facts(symbol varchar, tag varchar, filed_date date, period_end date, payload varchar):
-- payload conforms to Fact; taxonomy-qualified tags, normalized units and consolidated context.
-- Replace S3 location before execution (Athena engine v3).
CREATE TABLE IF NOT EXISTS financial_metric_discovery (
 id string, payload string, status string, request_count bigint,
 first_requested_at timestamp, last_requested_at timestamp
) LOCATION 's3://REPLACE/financial_metric_discovery/'
TBLPROPERTIES ('table_type'='ICEBERG','format'='parquet');
