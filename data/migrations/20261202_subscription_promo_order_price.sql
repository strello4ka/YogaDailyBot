BEGIN;

-- Replace the former price check, whose name differs between schemas.
DO $$
DECLARE
    old_check NAME;
BEGIN
    SELECT conname INTO STRICT old_check
    FROM pg_constraint
    WHERE conrelid = 'subscription_orders'::regclass
      AND contype = 'c'
      AND pg_get_constraintdef(oid) LIKE '%final_price = base_price%'
      AND pg_get_constraintdef(oid) LIKE '%special_offer_applied%'
      AND pg_get_constraintdef(oid) LIKE '%offer_ends_at_order%'
      AND pg_get_constraintdef(oid) NOT LIKE '%promo_code%';

    EXECUTE format('ALTER TABLE subscription_orders DROP CONSTRAINT %I', old_check);
END $$;

ALTER TABLE subscription_orders
    ADD CONSTRAINT subscription_orders_price_with_discount_check
    CHECK (
        (NOT special_offer_applied OR offer_ends_at_order IS NOT NULL)
        AND (
            (NOT special_offer_applied AND promo_code IS NULL AND final_price = base_price)
            OR ((special_offer_applied OR promo_code IS NOT NULL) AND final_price < base_price)
        )
    );

COMMIT;
