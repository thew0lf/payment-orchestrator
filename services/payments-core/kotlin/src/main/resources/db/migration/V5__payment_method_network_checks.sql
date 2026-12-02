-- AVS and CVV results from the method's most recent authorization, sent to risk on the next payment.
alter table payment_methods
    add column last_avs_result text,
    add column last_cvv_result text;
