"""Promo code validation, pricing and order reservation checks."""

from dataclasses import replace
from datetime import timedelta
import re

from app.subscription.tariff import TARIFFS, local_time, midnight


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
    code = normalize_promo(value)
    if not isinstance(tariff_code, str) or tariff_code not in TARIFFS:
        raise ValueError('Unknown tariff')
    price, _ = repository.checkout_price(user_id, tariff_code, now)
    percent = repository.promo_percent(user_id, code)
    return {'code': code, 'percent': percent, 'final_price': promo_price(price, percent).final_price}


def available_percent(cursor, user_id, code):
    cursor.execute("SELECT discount_percent FROM subscription_promo_codes "
                   "WHERE code=%s AND is_active AND discount_percent IS NOT NULL AND "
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


def activate_gift(cursor, user_id, code, now):
    cursor.execute(
        "SELECT free_days FROM subscription_promo_codes "
        "WHERE code=%s AND is_active AND free_days IS NOT NULL "
        "AND %s=ANY(free_promo_user_ids) FOR SHARE",
        (code, user_id),
    )
    promo = cursor.fetchone()
    if promo is None:
        return None

    # Lock the same account row as a confirmed payment before extending access.
    cursor.execute(
        "SELECT subscription_starts,subscription_ends,free_promo_codes_activated_at "
        "FROM subscription_accounts WHERE user_id=%s FOR UPDATE",
        (user_id,),
    )
    account = cursor.fetchone()
    if account is None:
        raise PromoUnavailable('Подписка недоступна')
    start, end, lifetime_activated_at = account
    if lifetime_activated_at is not None:
        raise PromoUnavailable('У тебя уже есть бессрочная подписка')

    cursor.execute(
        "INSERT INTO subscription_gift_promo_activations (promo_code,user_id,activated_at) "
        "VALUES (%s,%s,%s) ON CONFLICT (promo_code,user_id) DO NOTHING RETURNING promo_code",
        (code, user_id, now),
    )
    if cursor.fetchone() is None:
        if end is not None and end > now:
            return end
        raise PromoUnavailable('Этот промокод уже использован')

    if end is not None and end > now:
        new_end = local_time(end) + timedelta(days=promo[0])
    else:
        start = local_time(now)
        new_end = midnight(start.date() + timedelta(days=promo[0]))
    cursor.execute(
        "UPDATE subscription_accounts SET subscription_starts=%s,subscription_ends=%s,"
        "subscription_state=CASE WHEN %s <= %s THEN 'paid' ELSE subscription_state END,"
        "updated_at=%s WHERE user_id=%s",
        (start, new_end, start, now, now, user_id),
    )
    return new_end
