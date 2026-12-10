"""Telegram authentication tests with a deliberately fake bot token."""
import hashlib
import hmac
import json
import unittest
from io import BytesIO
from datetime import datetime
from unittest.mock import Mock, patch
from uuid import uuid4
from urllib.parse import urlencode

from app.miniapp.auth import authenticate
from app.miniapp.server import MiniApp, create_hosted_test_app, create_test_app
from app.onboarding.messages import PRIVACY_URL
from app.subscription.tariff import MOSCOW
from app.subscription.old_users.repository import CheckoutProfile
from app.subscription.old_users.rules import launch_offer


class MiniAppAuthTest(unittest.TestCase):
    token = '123:fake-test-token'
    now = 1791892800

    def signed(self, **changes):
        fields = {'auth_date': str(self.now), 'user': json.dumps({'id': 10}), 'query_id': 'abc'}
        fields.update(changes)
        text = '\n'.join('{}={}'.format(k, v) for k, v in sorted(fields.items()))
        key = hmac.new(b'WebAppData', self.token.encode(), hashlib.sha256).digest()
        fields['hash'] = hmac.new(key, text.encode(), hashlib.sha256).hexdigest()
        return urlencode(fields)

    def test_signed_allowlisted_user(self):
        self.assertEqual(authenticate(self.signed(), self.token, self.now, {10}), 10)
        self.assertEqual(authenticate(self.signed(), self.token, self.now, None), 10)

    def test_tampered_user_and_wrong_bot(self):
        for data, token in ((self.signed().replace('abc', 'changed'), self.token),
                            (self.signed(), '999:another-bot')):
            with self.assertRaises(ValueError):
                authenticate(data, token, self.now, {10})

    def test_expired_future_duplicate_and_nonallowed(self):
        cases = [self.signed(auth_date=str(self.now - 3601)),
                 self.signed(auth_date=str(self.now + 31)),
                 self.signed() + '&auth_date=1', self.signed(user=json.dumps({'id': 11})),
                 self.signed(user=json.dumps({'id': True})), '', 'hash=x', 'broken']
        for data in cases:
            with self.subTest(data=data), self.assertRaises(ValueError):
                authenticate(data, self.token, self.now, {10})


class MiniAppHTTPTest(unittest.TestCase):
    def setUp(self):
        self.repo, self.payments = Mock(), Mock()
        self.repo.checkout_profile.return_value = CheckoutProfile('user@example.org', None, None, None)
        self.repo.open_order_id.return_value = None
        self.repo.activate_lifetime_promo.return_value = False
        self.repo.activate_gift_promo.return_value = None
        self.auth = MiniAppAuthTest()
        self.app = MiniApp(repository=self.repo, payments=self.payments,
                           bot_token=self.auth.token, allowed_users={10},
                           clock=lambda: datetime.fromtimestamp(self.auth.now, MOSCOW))

    def request(self, path, data=None, *, app=None, method='POST', content_type='application/json'):
        body = json.dumps(data if data is not None else {'init_data': self.auth.signed()}).encode()
        env = {'PATH_INFO': path, 'REQUEST_METHOD': method, 'CONTENT_TYPE': content_type,
               'CONTENT_LENGTH': str(len(body)), 'wsgi.input': BytesIO(body)}
        response = []
        payload = b''.join((app or self.app)(env, lambda status, headers: response.append((status, headers))))
        return response[0][0], payload

    def test_preview_shows_prices_but_cannot_create_payments(self):
        preview = MiniApp(preview=True)
        status, body = self.request('/api/session', {}, app=preview)
        self.assertEqual(status, '200 OK')
        self.assertEqual([x['final_price'] for x in json.loads(body)['tariffs']],
                         [35000,80000,140000,250000])
        status, _ = self.request('/api/payments', {}, app=preview)
        self.assertTrue(status.startswith('403'))

    def test_old_user_preview_shows_special_prices_but_cannot_pay(self):
        offer = launch_offer(datetime.fromtimestamp(self.auth.now, MOSCOW))
        preview = MiniApp(preview=True, preview_offer=offer,
                          clock=lambda: datetime.fromtimestamp(self.auth.now, MOSCOW))
        status, body = self.request('/api/session', {}, app=preview)
        data = json.loads(body)
        self.assertEqual(status, '200 OK')
        self.assertEqual([x['final_price'] for x in data['tariffs']],
                         [25000, 60000, 100000, 180000])
        self.assertIsNotNone(data['offer_ends_on'])
        status, _ = self.request('/api/payments', {}, app=preview)
        self.assertEqual(status, '403 Forbidden')

    def test_forged_user_never_reaches_database(self):
        status, _ = self.request('/api/session', {'init_data': 'hash=forged'})
        self.assertTrue(status.startswith('401'))
        self.repo.checkout_profile.assert_not_called()

    def test_static_paths_do_not_expose_repository_files(self):
        for path in ('/../.env', '/static/../../.env', '/server.py'):
            status, _ = self.request(path, method='GET')
            self.assertTrue(status.startswith('404'))
        status, body = self.request('/', method='GET')
        self.assertEqual(status, '200 OK')
        self.assertIn('<label for="email">Email<span'.encode(), body)
        self.assertNotIn('Email для чека'.encode(), body)
        self.assertIn('Email нужен для отправки чека.'.encode(), body)
        self.assertIn('Политике конфиденциальности'.encode(), body)

    def test_session_exposes_privacy_policy_next_to_email(self):
        status, body = self.request('/api/session')
        data = json.loads(body)
        self.assertEqual(status, '200 OK')
        self.assertEqual(data['privacy_url'], PRIVACY_URL)

        _, script = self.request('/app.js', method='GET')
        self.assertIn("$('privacy').href = data.privacy_url", script.decode())

    def test_checkout_section_labels_share_one_typographic_level(self):
        _, stylesheet = self.request('/styles.css', method='GET')
        css = stylesheet.decode()
        self.assertIn('.field label { font-weight: 650; font-size: 16px;', css)
        self.assertIn('.promo-field summary { display: flex;', css)
        self.assertIn('color: var(--accent); font-size: 16px; font-weight: 650;', css)
        self.assertIn('.note { margin: 0 0 10px;', css)
        self.assertIn('.offer-ends { margin: 0 0 10px;', css)

    def test_checkout_ui_places_information_above_tariffs(self):
        _, html = self.request('/', method='GET')
        _, script = self.request('/app.js', method='GET')
        page = html.decode()
        client = script.decode()
        self.assertNotIn('id="early-user-note"', page)
        self.assertNotIn('Скидки только для самых первых пользователей', page)
        self.assertLess(page.index('id="period-note"'), page.index('id="tariffs"'))
        self.assertLess(page.index('id="offer-ends"'), page.index('id="tariffs"'))
        self.assertLess(page.index('id="tariffs"'), page.index('id="email-field"'))
        self.assertLess(page.index('id="email-field"'), page.index('class="promo-field"'))
        self.assertLess(page.index('class="promo-field"'), page.index('class="paybar"'))
        self.assertNotIn('id="resume" class="secondary" target="_blank"', page)
        self.assertIn('window.location.assign(target)', client)
        self.assertIn('tg.openLink(target)', client)
        self.assertIn('if (orderId) poll = setTimeout(checkPayment, 5000)', client)
        self.assertIn("'Ожидаем оплату… Вернись в YogaDailyBot.'", client)
        self.assertIn('window.stop();', client)
        self.assertNotIn('id="back"', page)
        self.assertNotIn('replace_open_order', client)
        self.assertIn("status('Ожидаем оплату', savedCheckoutNote)", client)
        self.assertIn("status('❌ Оплата не прошла', 'Попробуй ещё раз')", client)
        self.assertIn("loader.className = 'button-loader'", client)
        self.assertIn("showButtonLoader(element, 'Загрузка')", client)
        self.assertNotIn("restoreResumeButton('Упс… что-то пошло не так')", client)
        self.assertIn('setTimeout(timeoutCallback, PAYMENT_CREATION_TIMEOUT_MS)', client)
        self.assertIn("class=\"screen-state-title\">Загружаем…", page)
        self.assertIn('const PAYMENT_CREATION_TIMEOUT_MS = 30000;', client)
        self.assertIn("error('Упс… что-то пошло не так')", client)
        self.assertNotIn("$('check')", client)
        self.assertNotIn("status('Пока не удалось проверить оплату'", client)
        self.assertNotIn("launchParams.get('tgWebAppStartParam')", client)
        self.assertNotIn("launchParams.get('checkout_order')", client)
        self.assertNotIn("status('Оплата отменена'", client)
        self.assertIn("data.status === 'canceled'", client)
        self.assertIn("$('tariffs-button').hidden = false", client)
        self.assertIn('Скидки для своих действуют до ${date} включительно\\n'
                      'только на первую покупку', client)
        self.assertIn("basePrice.className = 'tariff-base-price'", client)
        self.assertIn("rows.push(['tariff-monthly', monthly || '\\u00a0'])", client)
        self.assertIn("$('loading-title').textContent = 'Ожидаем оплату… Вернись в YogaDailyBot.'", client)
        self.assertIn('if (browserPaymentReturn) {', client)
        self.assertNotIn('Не удалось загрузить данные.', client)
        self.assertNotIn('Попробовать снова', client)
        self.assertIn("$('loading-title').textContent = 'Не удалось открыть тарифы'", client)
        self.assertNotIn('Результат придёт сообщением в бот.', client)
        self.assertIn('Меню → Подписка → Посмотреть тарифы', client)
        self.assertIn("basePrice.className = 'pay-base-price'", client)
        self.assertNotIn("promo-field", client)
        self.assertIn("if (months === 1) return '';", client)

    def test_session_has_server_tariffs_and_saved_email(self):
        status, body = self.request('/api/session')
        data = json.loads(body)
        self.assertEqual(status, '200 OK')
        self.assertEqual(data['email'], 'user@example.org')
        self.assertEqual(data['tariffs'][0]['days'], 30)
        self.repo.checkout_profile.assert_called_once_with(10)

    def test_old_user_session_shows_special_prices_and_offer_end(self):
        offer = launch_offer(datetime.fromtimestamp(self.auth.now, MOSCOW))
        self.repo.checkout_profile.return_value = CheckoutProfile(
            'user@example.org', None, None, offer)
        status, body = self.request('/api/session')
        data = json.loads(body)
        self.assertEqual(status, '200 OK')
        self.assertEqual([(item['base_price'], item['final_price']) for item in data['tariffs']],
                         [(35000,25000), (80000,60000), (140000,100000), (250000,180000)])
        self.assertIsNotNone(data['offer_ends_on'])

    def test_success_is_returned_after_service_grant(self):
        order_id = str(uuid4())
        end = datetime(2026, 11, 12, tzinfo=MOSCOW)
        self.repo.checkout_profile.return_value = CheckoutProfile('user@example.org', None, end, None)
        self.payments.refresh_details.return_value = {'status': 'succeeded'}
        status, body = self.request('/api/payments/' + order_id)
        self.assertEqual(status, '200 OK')
        self.assertEqual(json.loads(body)['ends_on'], '2026-11-11')
        self.assertEqual(self.payments.refresh_details.call_args.args[1], 10)

    def test_promo_quote_uses_authenticated_user(self):
        from app.subscription.old_users.prices import checkout_price

        self.repo.checkout_price.return_value = (checkout_price('month', None, None), None)
        self.repo.promo_percent.return_value = 13
        status, body = self.request('/api/promo', {
            'init_data': self.auth.signed(), 'tariff_code': 'month',
            'promo_code': ' yoga13 ', 'user_id': 999,
        })
        self.assertEqual(status, '200 OK')
        self.assertEqual(json.loads(body), {'code': 'YOGA13', 'percent': 13, 'final_price': 30450})
        self.repo.promo_percent.assert_called_once_with(10, 'YOGA13')

    def test_lifetime_promo_activates_for_authenticated_user_without_payment(self):
        from app.subscription.promo import activate_lifetime

        cursor = Mock()
        cursor.fetchone.return_value = (self.app.clock(),)
        self.repo.activate_lifetime_promo.side_effect = lambda *args: activate_lifetime(cursor, *args)
        status, body = self.request('/api/promo', {
            'init_data': self.auth.signed(), 'tariff_code': 'month',
            'promo_code': ' family ', 'user_id': 999,
        })
        self.assertEqual(status, '200 OK')
        self.assertEqual(json.loads(body), {'lifetime': True})
        self.repo.activate_lifetime_promo.assert_called_once_with(10, 'FAMILY', self.app.clock())
        cursor.execute.assert_called_once()
        self.repo.promo_percent.assert_not_called()
        self.payments.checkout.assert_not_called()

    def test_lifetime_session_and_checkout_do_not_offer_another_purchase(self):
        self.repo.checkout_profile.return_value = CheckoutProfile(None, None, None, None, True)
        status, body = self.request('/api/session')
        self.assertEqual(status, '200 OK')
        self.assertEqual(json.loads(body), {'lifetime': True})
        status, _ = self.request('/api/payments')
        self.assertEqual(status, '409 Conflict')
        self.payments.checkout.assert_not_called()

    def test_gift_promo_returns_subscription_end_without_payment(self):
        self.repo.activate_gift_promo.return_value = datetime(2026, 12, 31, tzinfo=MOSCOW)
        status, body = self.request('/api/promo', {
            'init_data': self.auth.signed(), 'promo_code': ' champion ', 'user_id': 999,
        })
        self.assertEqual(status, '200 OK')
        self.assertEqual(json.loads(body), {'ends_on': '2026-12-30'})
        self.repo.activate_gift_promo.assert_called_once_with(10, 'CHAMPION', self.app.clock())
        self.repo.promo_percent.assert_not_called()
        self.payments.checkout.assert_not_called()

    def test_used_gift_promo_returns_inline_error_instead_of_success(self):
        from app.subscription.promo import activate_gift

        cursor = Mock()
        cursor.fetchone.side_effect = [(90,), (
            self.app.clock(), datetime(2026, 12, 31, tzinfo=MOSCOW), None,
        ), None]
        self.repo.activate_gift_promo.side_effect = lambda *args: activate_gift(cursor, *args)
        status, body = self.request('/api/promo', {
            'init_data': self.auth.signed(), 'promo_code': 'CHAMPION',
        })
        self.assertEqual(status, '422 Unprocessable Entity')
        self.assertEqual(json.loads(body), {'error': 'Ты уже использовала этот промокод'})
        self.assertEqual(cursor.execute.call_count, 3)
        self.payments.checkout.assert_not_called()

    def test_client_amount_is_never_forwarded(self):
        order_id = str(uuid4())
        self.payments.checkout.return_value = (order_id, {'confirmation': {'confirmation_url':'https://example.org'}})
        status, _ = self.request('/api/payments', {'init_data': self.auth.signed(), 'order_id':order_id,
            'tariff_code':'month', 'email':'user@example.org', 'amount':1,
            'final_price':35000, 'user_id':999})
        self.assertEqual(status, '200 OK')
        args = self.payments.checkout.call_args.args
        self.assertEqual(args[1:4], (10, 'month', 'user@example.org'))
        self.assertEqual(self.payments.checkout.call_args.kwargs['expected_final_price'], 35000)

    def test_changed_promo_returns_saved_checkout_details(self):
        from app.payments.service import SavedCheckoutMismatch, new_order

        order_id = str(uuid4())
        saved = new_order(order_id, 10, 'month', 'user@example.org', self.app.clock(),
                          promo_code='YOGA20', promo_percent=20)
        self.payments.checkout.side_effect = SavedCheckoutMismatch(saved)
        status, body = self.request('/api/payments', {
            'init_data': self.auth.signed(), 'order_id': order_id,
            'tariff_code': 'month', 'email': saved.email, 'final_price': 35000,
        })
        self.assertEqual(status, '409 Conflict')
        self.assertEqual(json.loads(body)['saved_checkout'], {
            'order_id': order_id, 'final_price': saved.final_price, 'promo_code': 'YOGA20',
        })

    def test_provider_error_does_not_leak_details(self):
        self.repo.checkout_profile.side_effect = RuntimeError('SECRET DATABASE DETAIL')
        status, body = self.request('/api/session')
        self.assertTrue(status.startswith('503'))
        self.assertNotIn(b'SECRET', body)


class TestServerSetupTest(unittest.TestCase):
    def settings(self):
        return dict(SUBSCRIPTION_TEST_ENABLED='true', ENV_FILE='test/.env.test',
                    BOT_TOKEN='123:fake',
                    SUBSCRIPTION_TEST_USERS='10', SUBSCRIPTION_TEST_DATABASE='yogadaily_test',
                    SUBSCRIPTION_MINIAPP_URL='https://example.org/pay',
                    SUBSCRIPTION_PAYMENT_RETURN_URL='https://example.org/pay?source=fixture',
                    SUBSCRIPTION_YOOKASSA_TEST_SHOP_ID='123',
                    SUBSCRIPTION_YOOKASSA_TEST_SECRET_KEY='fake')

    def test_missing_or_wrong_environment_never_opens_database(self):
        factory, provider = Mock(), Mock()
        for values in ({}, dict(self.settings(), ENV_FILE='.env'),
                       dict(self.settings(), SUBSCRIPTION_TEST_DATABASE='production'),
                       dict(self.settings(), SUBSCRIPTION_YOOKASSA_TEST_SECRET_KEY='')):
            with self.subTest(values=values), self.assertRaises(ValueError):
                create_test_app(values, factory, provider=provider)
        factory.assert_not_called()
        provider.verify_test_store.assert_not_called()

    def test_test_database_and_shop_checked_before_serving(self):
        factory, provider = Mock(), Mock(expected_test=True)
        with patch('data.subscription_repository.SubscriptionRepository') as repository_class:
            app = create_test_app(self.settings(), factory, provider=provider)
            repository_class.return_value.verify_database.assert_called_once_with('yogadaily_test')
            provider.verify_test_store.assert_called_once()
            self.assertEqual(app.allowed_users, {10})
            self.assertEqual(app.return_url, 'https://example.org/pay?source=fixture')
            self.assertFalse(app.preview)

    def test_return_url_must_be_the_same_miniapp_host(self):
        factory, provider = Mock(), Mock(expected_test=True)
        provider.verify_test_store.return_value = None
        for return_url in ('http://example.org/pay',
                           'https://evil.example/return',
                           'https://t.me/TestYogaBot?startapp=payment'):
            with self.subTest(return_url=return_url), self.assertRaises(ValueError):
                create_test_app(dict(self.settings(), SUBSCRIPTION_PAYMENT_RETURN_URL=return_url),
                                factory, provider=provider)

    def test_hosted_runtime_requires_separate_explicit_switch(self):
        with patch.dict('os.environ', {}, clear=True), self.assertRaises(ValueError):
            create_hosted_test_app()
        with patch.dict('os.environ', {'SUBSCRIPTION_HOSTED_TEST_ENABLED': 'true'}, clear=True), \
                patch('app.miniapp.server.create_test_app', return_value='app') as create:
            self.assertEqual(create_hosted_test_app(), 'app')
            self.assertEqual(create.call_args.args[0]['SUBSCRIPTION_HOSTED_TEST_ENABLED'], 'true')
