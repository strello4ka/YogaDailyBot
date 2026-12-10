"use strict";
const $ = id => document.getElementById(id);
const tg = window.Telegram?.WebApp;
const launchParams = new URLSearchParams(window.location.search);
const browserPaymentReturn = launchParams.get('payment_return') === '1';
function clearSavedOrder() {
  savedCheckoutNote = '';
  sessionStorage.removeItem('yoga-order');
  const url = new URL(window.location.href);
  url.searchParams.delete('payment_return');
  window.history.replaceState(null, '', url.href);
}
const money = (value, digits = 2) =>
  new Intl.NumberFormat('ru-RU', {maximumFractionDigits: digits}).format(value / 100) + ' ₽';
const tariffMonths = {month: 1, quarter: 3, half_year: 6, year: 12};
const PAYMENT_CREATION_TIMEOUT_MS = 30000;
function monthlyPrice(tariff) {
  const months = tariffMonths[tariff.code];
  if (months === 1) return '';
  return `${money(tariff.final_price / months, 0)} в месяц`;
}
let catalog = [], preview = false, orderId = null, poll = null, checking = false;
let confirmationUrl = '', paymentCreationStartedAt = null;
let savedCheckoutNote = '';
let resumeLoaderTimeout = null;
let resumeRequested = false;
let initData = tg?.initData || sessionStorage.getItem('yoga-init-data') || '';
if (tg?.initData) sessionStorage.setItem('yoga-init-data', tg.initData);
tg?.ready();
tg?.expand();

async function api(path, body = {}) {
  const response = await fetch(path, {method:'POST', headers:{'Content-Type':'application/json'},
    body:JSON.stringify({...body, init_data:initData}), signal:AbortSignal.timeout(12000)});
  const data = await response.json();
  if (!response.ok) {
    const error = new Error(data.error || 'Не удалось выполнить запрос. Попробуй ещё раз.');
    error.status = response.status;
    error.savedCheckout = data.saved_checkout;
    throw error;
  }
  return data;
}
function error(message) { $('error').textContent = message; $('error').hidden = !message; }
const emailInput = $('email');
const emailField = $('email-field');
const emailError = $('email-error');
const emailPattern = /^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/u;
let emailTouched = false;
function validateEmail(showError = false) {
  const value = emailInput.value.trim();
  const valid = emailInput.checkValidity() && emailPattern.test(value);
  const invalid = showError && !valid;
  emailField.classList.toggle('invalid', invalid);
  emailInput.setAttribute('aria-invalid', String(invalid));
  emailError.textContent = invalid
    ? (value ? 'Проверь адрес e-mail, например name@example.com' : 'Укажи e-mail для чека') : '';
  emailError.hidden = !invalid;
  return valid;
}
emailInput.addEventListener('focus', () => {
  document.body.classList.add('editing-email');
  $('email-done').hidden = false;
});
emailInput.addEventListener('blur', () => {
  emailInput.value = emailInput.value.trim();
  document.body.classList.remove('editing-email');
  $('email-done').hidden = true;
  emailTouched = true;
  validateEmail(true);
});
emailInput.addEventListener('input', () => { if (emailTouched) validateEmail(true); });
emailInput.addEventListener('keydown', event => {
  if (event.key === 'Enter') { event.preventDefault(); emailInput.blur(); }
});
$('email-done').addEventListener('pointerdown', event => {
  event.preventDefault();
  emailInput.blur();
});
$('email-done').addEventListener('click', () => emailInput.blur());
document.addEventListener('pointerdown', event => {
  if (document.activeElement === emailInput && !emailField.contains(event.target)) emailInput.blur();
});
function selected() { return document.querySelector('input[name="tariff"]:checked')?.value; }

function createPromo({api, selected, updatePrice, isPreview, isPaying}) {
  const input = document.getElementById('promo');
  const note = document.getElementById('promo-note');
  const button = document.getElementById('apply-promo');
  const row = input.closest('.promo-row');
  const viewport = window.visualViewport;
  let applied = null, revision = 0;

  function revealPromoRow() {
    if (document.activeElement !== input) return;
    if (!viewport) {
      row.scrollIntoView({block: 'nearest'});
      return;
    }
    const keyboardSpace = Math.max(0, document.documentElement.clientHeight - viewport.height);
    document.body.style.setProperty('--promo-keyboard-space', `${keyboardSpace}px`);
    const bounds = row.getBoundingClientRect();
    const top = viewport.offsetTop + 12;
    const bottom = viewport.offsetTop + viewport.height - 12;
    if (bounds.bottom > bottom) window.scrollBy(0, bounds.bottom - bottom);
    else if (bounds.top < top) window.scrollBy(0, bounds.top - top);
  }

  function setNote(message, invalid = false) {
    note.textContent = message;
    input.setAttribute('aria-invalid', String(invalid));
    note.classList.toggle('is-error', invalid);
  }

  function clear() {
    revision++;
    applied = null;
    setNote('');
  }

  function reset() {
    clear();
    if (!isPaying()) updatePrice();
  }

  input.addEventListener('input', reset);
  input.addEventListener('focus', () => {
    document.body.classList.add('editing-promo');
    viewport?.addEventListener('resize', revealPromoRow);
    requestAnimationFrame(revealPromoRow);
  });
  input.addEventListener('blur', () => {
    viewport?.removeEventListener('resize', revealPromoRow);
    document.body.classList.remove('editing-promo');
    document.body.style.removeProperty('--promo-keyboard-space');
  });
  input.addEventListener('keydown', event => {
    if (event.key !== 'Enter') return;
    event.preventDefault();
    button.click();
  });
  button.addEventListener('pointerdown', event => {
    if (document.activeElement === input) event.preventDefault();
  });
  button.addEventListener('click', async () => {
    if (isPreview() || isPaying()) return;
    const tariffCode = selected();
    const code = input.value.trim();
    if (!tariffCode || !code) return;
    input.blur();
    reset();
    const requestRevision = revision;
    setNote('Проверяем промокод…');
    try {
      const quote = await api('/api/promo', {tariff_code: tariffCode, promo_code: code});
      if (quote.lifetime || quote.ends_on) {
        showActiveSubscription(quote.ends_on, 'Промокод применён 🧡');
        return;
      }
      if (requestRevision !== revision) return;
      applied = quote;
      setNote(`Промокод применён · скидка ${quote.percent}%`);
      updatePrice();
    } catch (error) {
      if (requestRevision === revision) setNote(error.message, true);
    }
  });

  return {
    reset,
    updateButton(tariff) {
      button.classList.toggle('is-applied', Boolean(applied));
      button.setAttribute('aria-label', applied ? 'Промокод применён' : 'Применить промокод');
      button.disabled = Boolean(applied) || isPreview() || !tariff || !input.value.trim();
    },
    canCheckout() {
      if (!input.value.trim() || applied) return true;
      if (input.getAttribute('aria-invalid') !== 'true') {
        setNote('Примени промокод или очисти поле', true);
      }
      input.focus();
      return false;
    },
    prices(tariff) {
      return applied
        ? {finalPrice: applied.final_price, previousPrice: tariff.final_price}
        : {finalPrice: tariff.final_price, previousPrice: tariff.base_price};
    },
    checkoutFields(tariff) {
      return applied
        ? {final_price: applied.final_price, promo_code: applied.code}
        : {final_price: tariff.final_price};
    },
    handleError(error) {
      if (error.status !== 422) return false;
      clear();
      setNote(error.message, true);
      return true;
    },
  };
}

const promo = createPromo({api, selected, updatePrice, isPreview: () => preview,
  isPaying: () => paymentCreationStartedAt !== null});

function updatePrice() {
  const tariff = catalog.find(t => t.code === selected());
  const pay = $('pay');
  pay.classList.remove('is-busy');
  pay.removeAttribute('aria-disabled');
  pay.replaceChildren();
  if (!tariff) {
    pay.textContent = 'Выбери период';
  } else {
    const {finalPrice, previousPrice} = promo.prices(tariff);
    pay.append(document.createTextNode(`Оплатить · ${money(finalPrice)}`));
    if (finalPrice < previousPrice) {
      const basePrice = document.createElement('span');
      basePrice.className = 'pay-base-price';
      basePrice.textContent = money(previousPrice);
      pay.append(basePrice);
    }
  }
  $('pay').disabled = preview || !tariff;
  promo.updateButton(tariff);
  $('pay').removeAttribute('aria-label');
}
function showButtonLoader(element, ariaLabel = 'Загрузка') {
  const loader = document.createElement('span');
  loader.className = 'button-loader';
  loader.setAttribute('aria-hidden', 'true');
  element.replaceChildren(loader);
  element.setAttribute('aria-label', ariaLabel);
  element.classList.add('is-busy');
  element.setAttribute('aria-disabled', 'true');
  if ('disabled' in element) element.disabled = true;
}
function showPayLoader() {
  const pay = $('pay');
  showButtonLoader(pay, 'Переходим к оплате');
  pay.disabled = true;
}
function creationWaitExpired() {
  return paymentCreationStartedAt !== null &&
    Date.now() - paymentCreationStartedAt >= PAYMENT_CREATION_TIMEOUT_MS;
}
function stopCreationWait() {
  clearTimeout(poll); poll = null; paymentCreationStartedAt = null;
  $('loading').hidden = true;
  $('payment-status').hidden = true;
  $('checkout').hidden = false;
  error('Упс… что-то пошло не так');
  updatePrice();
}
function status(title, text) {
  if (title !== 'Ожидаем оплату') restoreResumeButton();
  $('loading').hidden = true;
  $('checkout').hidden = true; $('payment-status').hidden = false;
  $('payment-status').classList.toggle('waiting', title === 'Ожидаем оплату');
  $('status-title').textContent = title;
  $('status-text').textContent = text || '';
  $('status-text').hidden = !text;
  $('resume').hidden = true;
  $('tariffs-button').hidden = true;
  $('close').hidden = true;
}
function showActiveSubscription(endsOn, title = 'Подписка активна') {
  const date = endsOn?.split('-').reverse().join('.');
  status(title, date ? `Подписка действует по ${date} включительно.` : '');
  $('close').hidden = !tg?.initData;
}
function rememberConfirmation(value) {
  confirmationUrl = '';
  $('resume').hidden = true;
  $('resume').removeAttribute('href');
  if (!value) return false;
  try {
    const url = new URL(value);
    if (url.protocol !== 'https:') return false;
    confirmationUrl = url.href;
    $('resume').href = confirmationUrl;
    $('resume').hidden = false;
    return true;
  } catch (_) { return false; }
}
function restoreResumeButton() {
  clearTimeout(resumeLoaderTimeout); resumeLoaderTimeout = null;
  resumeRequested = false;
  const resume = $('resume');
  resume.textContent = 'Вернуться к оплате';
  resume.classList.remove('is-busy');
  resume.removeAttribute('aria-disabled');
}
function waitingForPayment() {
  status('Ожидаем оплату', savedCheckoutNote);
  // The same button can re-fetch the existing checkout URL after a failed
  // status request. A background poll must not reset its 30-second loader.
  $('resume').hidden = false;
  if (!$('resume').classList.contains('is-busy')) restoreResumeButton();
}
function openConfirmation(value) {
  if (!rememberConfirmation(value)) throw new Error('invalid-payment-url');
  const target = confirmationUrl;
  // The bank deep links used by SBP cannot reliably leave Telegram's WebView.
  // Open YooKassa in the system browser and keep this Mini App alive so that
  // the user can return to the authenticated payment status in Telegram.
  if (tg?.openLink) {
    clearTimeout(poll);
    if (orderId) poll = setTimeout(checkPayment, 5000);
    tg.openLink(target);
    return;
  }
  // Browser fallback for local preview and clients without the Mini App API.
  clearTimeout(poll);
  poll = setTimeout(() => {
    if (confirmationUrl === target) {
      window.stop();
      stopCreationWait();
    }
  }, PAYMENT_CREATION_TIMEOUT_MS);
  window.location.assign(target);
}
function pressedTransition(element, callback, timeoutCallback = null) {
  if (element.classList.contains('is-busy')) return;
  showButtonLoader(element, 'Загрузка');
  tg?.HapticFeedback?.impactOccurred?.('light');
  if (timeoutCallback) {
    clearTimeout(resumeLoaderTimeout);
    resumeLoaderTimeout = setTimeout(timeoutCallback, PAYMENT_CREATION_TIMEOUT_MS);
  }
  window.setTimeout(callback, 110);
}
async function checkPayment() {
  if (checking || !orderId) return;
  checking = true; clearTimeout(poll);
  try {
    const data = await api(`/api/payments/${encodeURIComponent(orderId)}`);
    if (data.status === 'succeeded') {
      paymentCreationStartedAt = null;
      $('resume').hidden = true;
      const date = data.ends_on?.split('-').reverse().join('.') || '';
      status('Оплата принята 🧡', `Подписка действует по ${date} включительно.`);
      $('close').hidden = !tg?.initData;
      clearSavedOrder();
    } else if (data.status === 'canceled') {
      paymentCreationStartedAt = null;
      clearTimeout(poll); poll = null; clearSavedOrder(); orderId = null;
      confirmationUrl = '';
      status('❌ Оплата не прошла', 'Попробуй ещё раз');
      $('tariffs-button').hidden = false;
    } else if (data.status === 'created') {
      if (paymentCreationStartedAt === null) paymentCreationStartedAt = Date.now();
      if (creationWaitExpired()) { stopCreationWait(); return; }
      if (savedCheckoutNote) {
        waitingForPayment();
      } else {
        $('loading').hidden = true;
        $('payment-status').hidden = true;
        $('checkout').hidden = false;
        showPayLoader();
      }
      poll = setTimeout(checkPayment, 2000);
    } else {
      const canResume = rememberConfirmation(data.confirmation_url);
      paymentCreationStartedAt = null;
      waitingForPayment();
      if (canResume && resumeRequested) {
        resumeRequested = false;
        openConfirmation(confirmationUrl);
        return;
      }
      poll = setTimeout(checkPayment, 5000);
    }
  } catch (e) {
    if (e.status === 404) {
      restoreResumeButton();
      clearSavedOrder(); orderId = null;
      confirmationUrl = '';
      $('payment-status').hidden = true;
      $('checkout').hidden = false;
      updatePrice();
    } else {
      waitingForPayment();
      poll = setTimeout(checkPayment, 5000);
    }
  } finally { checking = false; }
}
$('payment-form').addEventListener('submit', async event => {
  event.preventDefault(); error('');
  emailTouched = true;
  if (!validateEmail(true)) { emailInput.focus(); return; }
  if (preview) return;
  if (!promo.canCheckout()) return;
  paymentCreationStartedAt = Date.now();
  showPayLoader();
  try {
    // Reuse after an unknown network outcome rather than create a new charge.
    orderId = orderId || crypto.randomUUID();
    sessionStorage.setItem('yoga-order', orderId);
    const tariff = catalog.find(t => t.code === selected());
    const data = await api('/api/payments', {order_id:orderId, tariff_code:selected(),
      ...promo.checkoutFields(tariff), email:$('email').value.trim()});
    orderId = data.order_id; sessionStorage.setItem('yoga-order', orderId);
    if (data.confirmation_url) {
      openConfirmation(data.confirmation_url);
    } else {
      await checkPayment();
    }
  } catch (e) {
    if (e.savedCheckout) {
      const saved = e.savedCheckout;
      orderId = saved.order_id;
      sessionStorage.setItem('yoga-order', orderId);
      const code = saved.promo_code ? ` · промокод ${saved.promo_code}` : ' · без промокода';
      savedCheckoutNote = `Сохранённый заказ: ${money(saved.final_price)}${code}`;
      confirmationUrl = '';
      resumeRequested = false;
      waitingForPayment();
      await checkPayment();
      return;
    }
    if (e.status === 409) { clearSavedOrder(); window.location.reload(); return; }
    paymentCreationStartedAt = null;
    if (e.status === 404) {
      clearSavedOrder(); orderId = null; confirmationUrl = '';
      error('Время ожидания истекло. Попробуй оплатить ещё раз.');
    } else if (!promo.handleError(e)) {
      error(e.message);
    }
    updatePrice();
  }
});
$('resume').addEventListener('click', event => {
  event.preventDefault();
  if (event.currentTarget.classList.contains('is-busy')) return;
  resumeRequested = true;
  pressedTransition(event.currentTarget, () => {
    if (!resumeRequested) return; // A terminal result may arrive during the press animation.
    if (confirmationUrl) {
      resumeRequested = false;
      openConfirmation(confirmationUrl);
    } else {
      checkPayment();
    }
  }, () => {
    restoreResumeButton();
  });
});
$('tariffs-button').addEventListener('click', () => {
  $('payment-status').hidden = true;
  $('checkout').hidden = false;
  updatePrice();
});
$('reload').addEventListener('click', () => {
  if ($('reload').dataset.action === 'close') tg?.close();
  else pressedTransition($('reload'), () => window.location.reload());
});
$('close').addEventListener('click', () => tg?.close());
async function load() {
  // The YooKassa return opens in an ordinary browser without Telegram auth.
  // It has one deliberately static state and must not call any API.
  if (browserPaymentReturn) {
    $('loading-title').textContent = 'Ожидаем оплату… Вернись в YogaDailyBot.';
    $('loading-title').classList.add('screen-state-title');
    $('loading-text').hidden = true;
    $('reload').hidden = true;
    return;
  }
  try {
    const data = await api('/api/session');
    if (data.lifetime) { showActiveSubscription(); return; }
    catalog = data.tariffs; preview = data.preview;
    emailInput.value = data.email;
    $('period-note').textContent = data.note; $('period-note').hidden = !data.note;
    if (data.offer_ends_on) {
      const date = data.offer_ends_on.split('-').reverse().join('.');
      $('offer-ends').textContent = `Скидки для своих действуют до ${date} включительно\nтолько на первую покупку`;
      $('offer-ends').hidden = false;
    }
    $('offer').href = data.offer_url;
    $('privacy').href = data.privacy_url;
    for (const [index, tariff] of catalog.entries()) {
      const label = document.createElement('label'); label.className = 'tariff';
      const input = document.createElement('input'); input.type = 'radio'; input.name = 'tariff';
      input.value = tariff.code; input.checked = index === 0; input.addEventListener('change', promo.reset);
      label.append(input);
      const rows = [['tariff-title', tariff.title], ['tariff-price', money(tariff.final_price)]];
      const monthly = monthlyPrice(tariff);
      // Keep every price on the same baseline even when a tariff has no
      // secondary "per month" caption.
      rows.push(['tariff-monthly', monthly || '\u00a0']);
      for (const [className, text] of rows) {
        const span = document.createElement('span'); span.className = className; span.textContent = text;
        if (className === 'tariff-price' && tariff.final_price < tariff.base_price) {
          const basePrice = document.createElement('span');
          basePrice.className = 'tariff-base-price';
          basePrice.textContent = money(tariff.base_price);
          span.append(basePrice);
        }
        label.append(span);
      }
      $('tariffs').append(label);
    }
    updatePrice();
    orderId = data.order_id || sessionStorage.getItem('yoga-order');
    if (orderId && !preview) {
      await checkPayment();
    } else {
      $('loading').hidden = true;
      $('checkout').hidden = false;
    }
  } catch (e) {
    // Do not introduce a separate technical-error screen. If the checkout
    // cannot be initialized, use the single agreed unavailable-session state.
    $('loading-title').textContent = 'Не удалось открыть тарифы';
    $('loading-title').classList.remove('screen-state-title');
    $('loading-text').textContent =
      'Открой тарифы заново через Меню → Подписка → Посмотреть тарифы.';
    $('reload').textContent = 'Закрыть';
    $('reload').dataset.action = 'close';
    $('loading-text').hidden = false;
    $('reload').hidden = false;
  }
}
load();
