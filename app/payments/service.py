"""Server-side order values and verification of freshly fetched payments."""

from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal, InvalidOperation
import logging
import re
from typing import Optional
from uuid import UUID

from app.subscription.promo import normalize_promo, resolve_promo
from app.subscription.tariff import TARIFFS, local_time

logger = logging.getLogger(__name__)
CREATION_WINDOW_HOURS = 23


@dataclass(frozen=True)
class Order:
    order_id: str
    user_id: int
    tariff_code: str
    duration_days: int
    base_price: int
    final_price: int
    special_offer_applied: bool
    offer_ends_at_order: Optional[datetime]
    email: str
    created_at: datetime
    provider_payment_id: Optional[str] = None
    status: str = 'created'
    promo_code: Optional[str] = None
    promo_percent: Optional[int] = None

    @property
    def amount(self):
        return '{}.{:02d}'.format(*divmod(self.final_price, 100))


def normalize_email(value):
    if not isinstance(value, str):
        raise ValueError('Введите e-mail')
    value = value.strip()
    if len(value) > 254 or not re.fullmatch(r'[^\s@<>]+@[^\s@<>]+\.[^\s@<>]+', value):
        raise ValueError('Проверь адрес e-mail')
    return value


class PriceChanged(ValueError):
    pass


class SavedCheckoutMismatch(ValueError):
    def __init__(self, order):
        super().__init__('Параметры сохранённого заказа отличаются')
        self.order = order


def new_order(order_id, user_id, tariff_code, email, now, *, price=None,
              offer_ends_at_order=None, promo_code=None, promo_percent=None):
    """Amounts and duration never come from browser input."""
    tariff = TARIFFS[tariff_code]
    base_price = tariff.base_price if price is None else price.base_price
    final_price = tariff.base_price if price is None else price.final_price
    special = False if price is None else price.special_offer_applied
    return Order(str(order_id), user_id, tariff.code, tariff.days,
                 base_price, final_price, special, offer_ends_at_order,
                 normalize_email(email), local_time(now),
                 promo_code=promo_code, promo_percent=promo_percent)


def verify_payment(order, payment, *, expected_test=True):
    """Only pass a response fetched from the authenticated provider API here.

    Browser redirects and webhook bodies are not payment confirmations.
    Unknown states fail closed. Pending authorization never grants access.
    """
    if payment.get('test') is not expected_test:
        raise ValueError('Payment came from a store in the wrong mode')
    if not order.provider_payment_id or payment.get('id') != order.provider_payment_id:
        raise ValueError('Payment does not belong to this order')
    if payment.get('metadata', {}).get('order_id') != order.order_id:
        raise ValueError('Wrong payment metadata')
    amount = payment.get('amount', {})
    try:
        value = Decimal(str(amount.get('value')))
    except InvalidOperation:
        raise ValueError('Invalid payment amount') from None
    if (not value.is_finite() or value != Decimal(order.amount)
            or amount.get('currency') != 'RUB'):
        raise ValueError('Wrong payment amount or currency')
    status = payment.get('status')
    if status not in ('pending', 'waiting_for_capture', 'succeeded', 'canceled'):
        raise ValueError('Unknown payment status')
    if status == 'succeeded' and payment.get('paid') is not True:
        raise ValueError('Successful payment is not paid')
    return status


class PaymentService:
    def __init__(self, repository, provider):
        if not isinstance(getattr(provider, 'expected_test', None), bool):
            raise ValueError('Payment provider must declare test or live mode')
        self.repository = repository
        self.provider = provider

    def _verify(self, order, payment):
        return verify_payment(order, payment,
                              expected_test=self.provider.expected_test)

    def checkout(self, order_id, user_id, tariff_code, email, return_url, now,
                 expected_final_price=None, promo_code=None):
        """Serialize different browser tabs and return an unfinished order first."""
        with self.repository.payment_creation_lock(user_id):
            self.repository.expire_created_orders(user_id, now)
            existing_id = self.repository.open_order_id(user_id)
            if existing_id and existing_id != str(order_id):
                return existing_id, None
            return str(order_id), self.create(order_id, user_id, tariff_code, email, return_url, now,
                                              expected_final_price=expected_final_price,
                                              promo_code=promo_code)

    def create(self, order_id, user_id, tariff_code, email, return_url, now,
               expected_final_price=None, promo_code=None):
        """A retry must reuse its UUID, including after an HTTP timeout."""
        order_id = str(UUID(str(order_id)))
        order = self.repository.get_order(order_id, user_id)
        if order is not None and order.status == 'expired':
            raise LookupError('Checkout expired')
        if order is None:
            price, offer_ends = self.repository.checkout_price(user_id, tariff_code, now)
            price, promo_code, percent = resolve_promo(self.repository, user_id, promo_code, price)
            if expected_final_price is not None and int(expected_final_price) != price.final_price:
                raise PriceChanged('Цена изменилась. Проверь актуальные тарифы.')
            requested = new_order(order_id, user_id, tariff_code, email, now, price=price,
                                  offer_ends_at_order=offer_ends, promo_code=promo_code,
                                  promo_percent=percent)
            self.repository.save_order(requested)
            order = requested
        elif (order.tariff_code, order.email) != (tariff_code, normalize_email(email)):
            raise ValueError('An existing order cannot be changed; use a new order ID')
        elif expected_final_price is not None or promo_code is not None:
            requested_code = normalize_promo(promo_code) if promo_code is not None else None
            if (requested_code != order.promo_code or
                    (expected_final_price is not None and int(expected_final_price) != order.final_price)):
                raise SavedCheckoutMismatch(order)
        if order.provider_payment_id:
            payment = self.provider.get_payment(order.provider_payment_id)
        else:
            payment = self.provider.create_payment(order, return_url, now)
            payment_id = str(UUID(payment['id']))
            order = replace(order, provider_payment_id=payment_id)
            self._verify(order, payment)
            self.repository.attach_payment(order, payment_id, now)
        self._verify(order, payment)
        return payment

    def refresh(self, order_id, user_id, now):
        return self.refresh_details(order_id, user_id, now)['status']

    def refresh_details(self, order_id, user_id, now, return_url=None):
        order = self.repository.get_order(order_id, user_id)
        if order is None or order.status == 'expired':
            raise LookupError('Order not found')
        if order.provider_payment_id is None:
            if return_url:
                # Recover a creation response lost in transit with the same key.
                with self.repository.payment_creation_lock(user_id):
                    self.repository.expire_created_orders(user_id, now)
                    self.create(order.order_id, user_id, order.tariff_code, order.email, return_url, now)
                order = self.repository.get_order(order_id, user_id)
            if order.provider_payment_id is None:
                return {'status': 'created', 'confirmation_url': None}
        payment = self.provider.get_payment(order.provider_payment_id)
        status = self._verify(order, payment)
        if status == 'succeeded':
            # The repository serializes grants and ignores duplicate confirmations.
            self.repository.grant_order(order, now)
        elif status == 'canceled':
            details = payment.get('cancellation_details')
            reason = details.get('reason') if isinstance(details, dict) else None
            # An abandoned checkout expiring is normal user inactivity, not a
            # failed payment attempt worth a separate Telegram notification.
            self.repository.cancel_order(
                order, now, notify=reason != 'expired_on_confirmation')
        if status in ('succeeded', 'canceled'):
            try:
                # One wakeup per verified terminal result, regardless of source.
                # Repeated checks can retry delivery; grants and notices remain
                # idempotent, and the delivery worker never re-polls the provider.
                self.repository.signal_payment(user_id)
            except Exception:
                logger.warning('Payment wakeup failed; periodic delivery will retry')
        confirmation = payment.get('confirmation') or {}
        return {'status': status, 'confirmation_url': confirmation.get('confirmation_url')
                if status == 'pending' else None}
