-- psycopg named parameters. Execute within one REPEATABLE READ READ ONLY transaction.
-- Only grouped figures leave the database. Historical costs use usage-time snapshots.
WITH settings AS (
    SELECT %(start)s::timestamptz AS start_at, %(end)s::timestamptz AS end_at,
           %(gift_from)s::timestamptz AS gift_from, %(gift_until)s::timestamptz AS gift_until,
           %(gift)s::numeric AS gift
),
recent AS MATERIALIZED (
    SELECT l.id, l.created_at, l.user_id, g.id AS group_id,
           CASE WHEN %(names)s::boolean THEN g.name END AS label,
           CASE WHEN u.id IS NULL OR u.role IS NULL THEN 'unknown'
                WHEN u.role='admin' THEN 'admin'
                WHEN l.billing_type=0 THEN 'wallet' ELSE 'other' END AS kind,
           COALESCE(l.actual_cost,0) AS charged,
           COALESCE(l.account_stats_cost,l.total_cost,0) * COALESCE(l.account_rate_multiplier,1) AS cost,
           l.account_rate_multiplier IS NULL AS missing_rate,
           l.actual_cost IS NULL OR COALESCE(l.account_stats_cost,l.total_cost) IS NULL AS missing_amount,
           CASE WHEN s.gift>0 AND u.created_at>=s.gift_from AND u.created_at<s.gift_until
                THEN s.gift ELSE 0 END AS allowance
      FROM public.usage_logs l
      CROSS JOIN settings s
      LEFT JOIN public.users u ON u.id=l.user_id
      LEFT JOIN public.groups g ON g.id=l.group_id AND g.deleted_at IS NULL
     WHERE l.created_at>=s.start_at AND l.created_at<s.end_at
),
-- Determine each person's remaining allowance once for the entire reporting window.
eligible AS MATERIALIZED (
    SELECT user_id, MAX(allowance) AS allowance, SUM(charged) AS net
      FROM recent WHERE kind='wallet' AND allowance>0 GROUP BY user_id
),
budget AS (
    SELECT e.user_id, LEAST(GREATEST(e.net,0),
           GREATEST(e.allowance - GREATEST(COALESCE(history.spent,0),0),0)) AS available
      FROM eligible e CROSS JOIN settings s
      LEFT JOIN LATERAL (
          SELECT SUM(h.actual_cost) AS spent FROM public.usage_logs h
           WHERE h.user_id=e.user_id AND h.billing_type=0 AND h.created_at<s.start_at
      ) history ON TRUE
),
allocation AS (
    SELECT r.id, LEAST(GREATEST(r.charged,0),
           GREATEST(b.available - COALESCE(SUM(GREATEST(r.charged,0)) OVER (
               PARTITION BY r.user_id ORDER BY r.created_at,r.id
               ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING),0),0)) AS credit
      FROM recent r JOIN budget b USING(user_id)
     WHERE r.kind='wallet'
),
book AS (
    SELECT r.*, COALESCE(a.credit,0) AS credit FROM recent r LEFT JOIN allocation a USING(id)
)
SELECT GROUPING(group_id) AS rollup, group_id, MAX(label) AS label,
       COUNT(*) AS requests,
       COALESCE(SUM(charged) FILTER (WHERE kind='wallet'),0) AS wallet,
       COALESCE(SUM(credit),0) AS gift,
       COALESCE(SUM(cost),0) AS cost,
       COALESCE(SUM(charged) FILTER (WHERE kind='admin'),0) AS admin_excluded,
       COALESCE(SUM(charged) FILTER (WHERE kind='other'),0) AS nonwallet_excluded,
       COALESCE(SUM(charged) FILTER (WHERE kind='unknown'),0) AS unknown_excluded,
       COALESCE(SUM(cost) FILTER (WHERE kind='admin'),0) AS admin_cost,
       COALESCE(SUM(cost) FILTER (WHERE kind='other'),0) AS nonwallet_cost,
       COALESCE(SUM(cost) FILTER (WHERE kind='unknown'),0) AS unknown_cost,
       COUNT(*) FILTER (WHERE kind='admin') AS admin_rows,
       COUNT(*) FILTER (WHERE kind='other') AS nonwallet_rows,
       COUNT(*) FILTER (WHERE kind='unknown') AS unknown_rows,
       COUNT(*) FILTER (WHERE group_id IS NULL) AS unassigned_rows,
       COUNT(*) FILTER (WHERE missing_rate) AS missing_rate_rows,
       COUNT(*) FILTER (WHERE missing_amount) AS missing_amount_rows,
       COUNT(*) FILTER (WHERE charged<0 OR cost<0) AS negative_rows
  FROM book
 GROUP BY GROUPING SETS ((group_id),())
 ORDER BY rollup DESC, group_id NULLS LAST;
