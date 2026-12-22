-- Sub2API v0.2.32. Run with the same read-only role as the application.
-- Check column access without returning any traffic, account or user rows.
-- psql -X -v ON_ERROR_STOP=1 -f preflight.sql
BEGIN TRANSACTION READ ONLY;
SET LOCAL lock_timeout = '3s';
SET LOCAL statement_timeout = '10s';

SELECT id, created_at, user_id, group_id, billing_type, actual_cost, total_cost,
       account_stats_cost, account_rate_multiplier
  FROM public.usage_logs WHERE false;

SELECT id, role, created_at
  FROM public.users WHERE false;

SELECT id, name, deleted_at
  FROM public.groups WHERE false;

SELECT 'READY' AS column_access;
ROLLBACK;
