-- AVS and CVV results from the method's most recent authorization, and when they arrived. Risk
-- receives them on the method's later payments while they are within the configured age.
alter table payment_methods
    add column last_avs_result text,
    add column last_cvv_result text,
    add column last_checks_at  timestamptz;
