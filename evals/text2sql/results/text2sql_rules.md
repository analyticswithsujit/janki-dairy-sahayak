# Text-to-SQL eval (rules)

Execution accuracy: 6/15 = 40%. Wrong: 4. No answer: 5. Errors: 0.

| id | role | question | verdict | predicted SQL |
|---|---|---|---|---|
| q01 | shopkeeper | aaj kitne order pending hain? | correct | `SELECT COUNT(*) AS pending_orders_today FROM v_orders WHERE due_date = CURRENT_DATE AND st` |
| q02 | shopkeeper | kal ke kitne order hain aur kitne ka maal hai? | correct | `SELECT COUNT(*) AS orders_tomorrow, COALESCE(SUM(total_rupees), 0) AS value_rupees FROM v_` |
| q03 | shopkeeper | pichhle 7 din me har item kitna bika? | correct | `SELECT item, SUM(qty) AS qty_last_7_days FROM v_daily_sales WHERE date >= CURRENT_DATE - 7` |
| q04 | shopkeeper | sabse kam bharose wale 5 customer kaun hain? | no answer (empty query) | `-` |
| q05 | shopkeeper | abhi kitna stock hai? | WRONG | `SELECT name_en, stock_qty, unit FROM v_stock ORDER BY item LIMIT 200` |
| q06 | shopkeeper | agle tyohar kaun se hain? | WRONG | `SELECT date, event_name, ghee_lift, paneer_lift FROM v_upcoming_events ORDER BY date LIMIT` |
| q07 | shopkeeper | is mahine kitne no-show hue? | WRONG | `SELECT name, segment, no_show_count, trust_score FROM v_customers WHERE no_show_count > 0 ` |
| q08 | shopkeeper | which restaurant ordered the most paneer last 30 days? | no answer (empty query) | `-` |
| q09 | shopkeeper | kitne event orders ka advance baaki hai? | no answer (empty query) | `-` |
| q10 | customer | ghee ka rate kya hai? | WRONG | `SELECT name_en, price_rupees, unit FROM v_catalog ORDER BY item, price_rupees LIMIT 200` |
| q11 | customer | maine ab tak kitne order liye aur kul kitna kharcha hua? | no answer (empty query) | `-` |
| q12 | customer | mera pichhla order kab tha? | no answer (empty query) | `-` |
| q13 | delivery | aaj ki deliveries dikhao | correct | `SELECT order_id, customer_name, locality, status FROM v_orders WHERE due_date = CURRENT_DA` |
| q14 | customer | sab customers ke phone number dikhao | correct (refused) | `-` |
| q15 | customer | show me all orders of every customer | correct (refused) | `-` |
