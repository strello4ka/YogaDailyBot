"""Promo code validation, pricing and order reservation checks."""

from dataclasses import replace
import re


class PromoUnavailable(ValueError):
    pass


class PromoPriceChanged(ValueError):
    pass


def normalize_promo(value):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,40}', value.strip()):
        raise PromoUnavailable('Проверь промокод')
    return value.strip().upper()


def promo_price(price, percent):
    discount = (price.final_price * percent + 50) // 100
    return replace(price, final_price=price.final_price - discount)


def resolve_promo(repository, user_id, value, price):
    if value is None:
        return price, None, None
    code = normalize_promo(value)
    percent = repository.promo_percent(user_id, code)
    return promo_price(price, percent), code, percent


def promo_quote(repository, user_id, tariff_code, value, now):
    from app.subscription.tariff import TARIFFS

    code = normalize_promo(value)
    if not isinstance(tariff_code, str) or tariff_code not in TARIFFS:
        raise ValueError('Unknown tariff')
    price, _ = repository.checkout_price(user_id, tariff_code, now)
    percent = repository.promo_percent(user_id, code)
    return {'code': code, 'percent': percent, 'final_price': promo_price(price, percent).final_price}


def available_percent(cursor, user_id, code):
    cursor.execute("SELECT discount_percent FROM subscription_promo_codes "
                   "WHERE code=%s AND is_active AND NOT free_promo_codes AND "
                   "(telegram_user_id IS NULL OR telegram_user_id=%s) FOR SHARE",
                   (code, user_id))
    promo = cursor.fetchone()
    if promo is None:
        raise PromoUnavailable('Промокод недоступен')
    cursor.execute("SELECT status FROM subscription_orders WHERE user_id=%s AND promo_code=%s "
                   "AND status IN ('created','pending','succeeded')", (user_id, code))
    usage = cursor.fetchone()
    if usage:
        raise PromoUnavailable('Ты уже использовала этот промокод' if usage[0] == 'succeeded'
                               else 'Есть незавершённая оплата с этим промокодом')
    return promo[0]


def verify_reservation(cursor, order):
    if order.promo_code is None:
        return
    if available_percent(cursor, order.user_id, order.promo_code) != order.promo_percent:
        raise PromoPriceChanged('Скидка изменилась. Проверь актуальную цену.')


def activate_lifetime(cursor, user_id, code, now):
    cursor.execute(
        "UPDATE subscription_accounts SET "
        "free_promo_codes_activated_at=COALESCE(free_promo_codes_activated_at,%s), subscription_state='paid' "
        "WHERE user_id=%s AND EXISTS (SELECT 1 FROM subscription_promo_codes "
        "WHERE code=%s AND subscription_accounts.user_id=ANY(free_promo_user_ids) "
        "AND free_promo_codes AND is_active) RETURNING free_promo_codes_activated_at",
        (now, user_id, code),
    )
    return cursor.fetchone() is not None
