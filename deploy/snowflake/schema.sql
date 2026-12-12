-- Snowflake Data Warehouse DDL for Intelligent Vehicle Loan Advisor (Zero-PII Analytics)
-- Synced asynchronously from PostgreSQL transactional outbox via BullMQ (`snowflake.sync` topic).

CREATE WAREHOUSE IF NOT EXISTS VLA_ANALYTICS_WH
  WITH WAREHOUSE_SIZE = 'XSMALL'
  AUTO_SUSPEND = 60
  AUTO_RESUME = TRUE
  INITIALLY_SUSPENDED = TRUE;

CREATE DATABASE IF NOT EXISTS VLA_PROD;
CREATE SCHEMA IF NOT EXISTS VLA_PROD.PUBLIC;

USE WAREHOUSE VLA_ANALYTICS_WH;
USE DATABASE VLA_PROD;
USE SCHEMA PUBLIC;

CREATE TABLE IF NOT EXISTS VLA_DECISIONS (
  tenant_id           VARCHAR(64) NOT NULL,
  decision_id         VARCHAR(64) NOT NULL,
  outcome             VARCHAR(24) NOT NULL,
  model_probability   FLOAT,
  sanctioned_amount   NUMBER(18,2),
  currency            VARCHAR(8),
  ingested_at         TIMESTAMP_TZ DEFAULT CURRENT_TIMESTAMP()
);

CREATE TABLE IF NOT EXISTS VLA_B2C_SUBSCRIPTIONS (
  tenant_id           VARCHAR(64) NOT NULL,
  customer_hash       VARCHAR(64) NOT NULL,
  event_type          VARCHAR(64) NOT NULL,
  subscription_tier   VARCHAR(16) NOT NULL,
  subscription_status VARCHAR(24) NOT NULL,
  country_code        VARCHAR(8),
  currency            VARCHAR(8),
  ingested_at         TIMESTAMP_TZ DEFAULT CURRENT_TIMESTAMP()
);

CREATE TABLE IF NOT EXISTS VLA_AI_TRACES (
  tenant_id           VARCHAR(64) NOT NULL,
  customer_hash       VARCHAR(64) NOT NULL,
  decision            VARCHAR(32) NOT NULL,
  financing_mode      VARCHAR(32) NOT NULL,
  currency            VARCHAR(8)  NOT NULL,
  ml_probability      FLOAT,
  nodes_executed      INTEGER,
  ingested_at         TIMESTAMP_TZ DEFAULT CURRENT_TIMESTAMP()
);

CREATE OR REPLACE VIEW V_B2C_REVENUE_CONVERSION AS
SELECT
  DATE_TRUNC('day', ingested_at) AS day,
  country_code,
  subscription_tier,
  COUNT(DISTINCT customer_hash) AS active_customers
FROM VLA_B2C_SUBSCRIPTIONS
WHERE subscription_status = 'ACTIVE'
GROUP BY 1, 2, 3;
