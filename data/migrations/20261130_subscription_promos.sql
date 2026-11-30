BEGIN;

CREATE TABLE subscription_promo_codes (
    code TEXT PRIMARY KEY CHECK (code ~ '^[A-Z0-9_-]{1,40}$'),
    discount_percent SMALLINT NOT NULL CHECK (discount_percent BETWEEN 1 AND 99),
    telegram_user_id BIGINT CHECK (telegram_user_id > 0),
    is_active BOOLEAN NOT NULL DEFAULT TRUE
);

ALTER TABLE subscription_orders ADD COLUMN promo_code TEXT
    REFERENCES subscription_promo_codes(code);
ALTER TABLE subscription_orders ADD COLUMN promo_percent SMALLINT
    CHECK (promo_percent BETWEEN 1 AND 99);
ALTER TABLE subscription_orders ADD CHECK ((promo_code IS NULL) = (promo_percent IS NULL));

CREATE UNIQUE INDEX subscription_orders_promo_use_idx
    ON subscription_orders (user_id, promo_code)
    WHERE promo_code IS NOT NULL AND status IN ('created', 'pending', 'succeeded');

COMMIT;
