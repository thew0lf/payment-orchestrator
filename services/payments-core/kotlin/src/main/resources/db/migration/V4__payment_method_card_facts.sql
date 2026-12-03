-- Card facts from the vault, read through the connector gateway: never the card number.
alter table payment_methods
    add column bin            text,
    add column last4          text,
    add column issuer_country text,
    add column funding        text;
