BEGIN;

ALTER TABLE subscription_promo_codes
    ADD COLUMN free_promo_codes BOOLEAN NOT NULL DEFAULT FALSE,
    ADD COLUMN free_promo_user_ids BIGINT[] NOT NULL DEFAULT '{}',
    ALTER COLUMN discount_percent DROP NOT NULL,
    ADD CONSTRAINT subscription_promo_codes_benefit_check CHECK (
        (free_promo_codes AND discount_percent IS NULL AND telegram_user_id IS NULL
            AND cardinality(free_promo_user_ids) > 0
            AND array_position(free_promo_user_ids, NULL) IS NULL
            AND 0 < ALL(free_promo_user_ids))
        OR (NOT free_promo_codes AND discount_percent IS NOT NULL
            AND cardinality(free_promo_user_ids) = 0)
    );

ALTER TABLE subscription_accounts
    ADD COLUMN free_promo_codes_activated_at TIMESTAMPTZ;

COMMIT;
