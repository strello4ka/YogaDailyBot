BEGIN;

ALTER TABLE subscription_promo_codes
    ADD COLUMN free_days INTEGER CHECK (free_days > 0),
    DROP CONSTRAINT subscription_promo_codes_benefit_check,
    ADD CONSTRAINT subscription_promo_codes_benefit_check CHECK (
        (discount_percent IS NOT NULL AND NOT free_promo_codes AND free_days IS NULL
            AND cardinality(free_promo_user_ids) = 0)
        OR (discount_percent IS NULL AND telegram_user_id IS NULL
            AND (free_promo_codes <> (free_days IS NOT NULL))
            AND cardinality(free_promo_user_ids) > 0
            AND array_position(free_promo_user_ids, NULL) IS NULL
            AND 0 < ALL(free_promo_user_ids))
    );

CREATE TABLE subscription_gift_promo_activations (
    promo_code TEXT NOT NULL REFERENCES subscription_promo_codes(code),
    user_id BIGINT NOT NULL REFERENCES subscription_accounts(user_id),
    activated_at TIMESTAMPTZ NOT NULL,
    PRIMARY KEY (promo_code, user_id)
);

COMMIT;
