// stub واحد Telegram WebApp برای همه‌ی هارنس‌های تست (jsdom و مرورگر).
// سطح آن برابر با متدهایی است که وب‌اپ واقعاً صدا می‌زند (فهرست‌شده از کد).
// تا وقتی یک متد در کد اضافه شود و اینجا نباشد، تست‌ها شکست می‌خورند — نه اینکه پنهان بمانند.
(function () {
  var noop = function () {};
  var mainLike = function () {
    return { isVisible: false, text: '', setText: noop, show: noop, hide: noop, setParams: noop,
      onClick: noop, offClick: noop, enable: noop, disable: noop, showProgress: noop, hideProgress: noop };
  };
  window.__alerts = window.__alerts || [];
  window.__confirms = window.__confirms || [];
  window.Telegram = { WebApp: {
    initData: 'query_id=AAA&user=%7B%22id%22%3A2088114041%7D&hash=x',
    initDataUnsafe: { user: { id: 2088114041, first_name: 'Mehdi', username: 'mehdi' } },
    version: '7.10', platform: 'android', colorScheme: 'dark', themeParams: {},
    isExpanded: true, viewportHeight: 800, viewportStableHeight: 800,
    ready: noop, expand: noop, close: noop, disableVerticalSwipes: noop, enableVerticalSwipes: noop,
    setHeaderColor: noop, setBackgroundColor: noop, setBottomBarColor: noop,
    openLink: noop, openTelegramLink: noop, sendData: noop, switchInlineQuery: noop,
    onEvent: noop, offEvent: noop, MainButton: mainLike(), SecondaryButton: mainLike(),
    BackButton: { isVisible: false, show: noop, hide: noop, onClick: noop, offClick: noop },
    HapticFeedback: { impactOccurred: noop, notificationOccurred: noop, selectionChanged: noop },
    showAlert: function (msg, cb) { window.__alerts.push(String(msg)); if (cb) cb(); },
    showConfirm: function (msg, cb) { window.__confirms.push(String(msg)); if (cb) cb(true); },
    showPopup: function (p, cb) { if (cb) cb(); }
  } };
})();
