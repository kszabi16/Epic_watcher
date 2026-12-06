/*
    Orbital Clean UI — Responsive Live Epic HUF Dashboard Controller
*/

(function () {
  /* Scroll reveal */
  var revealEls = document.querySelectorAll('.reveal');
  if ('IntersectionObserver' in window) {
    var io = new IntersectionObserver(function (entries) {
      entries.forEach(function (entry) {
        if (entry.isIntersecting) {
          entry.target.classList.add('visible');
          io.unobserve(entry.target);
        }
      });
    }, { threshold: 0.08 });
    revealEls.forEach(function (el) { io.observe(el); });
  } else {
    revealEls.forEach(function (el) { el.classList.add('visible'); });
  }
  setTimeout(function () {
    revealEls.forEach(function (el) { el.classList.add('visible'); });
  }, 1500);

  /* Mobile menu (with X animation, Escape key & scroll lock) */
  var toggle = document.querySelector('.menu-toggle');
  var mobileMenu = document.querySelector('.mobile-menu');

  function setMenuOpen(open) {
    if (!toggle || !mobileMenu) return;
    mobileMenu.classList.toggle('open', open);
    document.body.classList.toggle('menu-open', open);
    toggle.setAttribute('aria-expanded', open ? 'true' : 'false');
  }

  if (toggle && mobileMenu) {
    toggle.addEventListener('click', function () {
      setMenuOpen(!mobileMenu.classList.contains('open'));
    });
    mobileMenu.querySelectorAll('a').forEach(function (link) {
      link.addEventListener('click', function () {
        setMenuOpen(false);
      });
    });
    window.addEventListener('keydown', function (e) {
      if (e.key === 'Escape' && mobileMenu.classList.contains('open')) {
        setMenuOpen(false);
      }
    });
    window.addEventListener('resize', function () {
      if (window.innerWidth > 860 && mobileMenu.classList.contains('open')) {
        setMenuOpen(false);
      }
    });
  }

  /* Live Epic Games Store HUF Dashboard Data */
  var cachedProducts = [];
  var currentFilter = 'all';

  function escapeHtml(str) {
    return String(str || '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function formatHuf(num) {
    return Math.round(Number(num) || 0).toLocaleString('hu-HU') + ' Ft';
  }

  function formatOfferType(t) {
    var map = {
      'BASE_GAME': 'JÁTÉK',
      'EDITION': 'KIADÁS',
      'BUNDLE': 'CSOMAG',
      'ADD_ON': 'DLC',
      'DLC': 'DLC',
      'VIRTUAL_CURRENCY': 'VALUTA'
    };
    return map[t] || t || '';
  }

  function renderProducts() {
    var tbody = document.getElementById('products-tbody');
    var searchInput = document.getElementById('search-input');
    if (!tbody) return;

    var query = searchInput ? searchInput.value.toLowerCase().trim() : '';

    var filtered = cachedProducts.filter(function (p) {
      var titleLower = (p.title || '').toLowerCase();
      if (query && !titleLower.includes(query)) return false;
      if (currentFilter === 'discounted') {
        return p.last_price < p.normal_price;
      }
      if (currentFilter === 'packs') {
        return (
          titleLower.includes('v-bucks') ||
          titleLower.includes('pack') ||
          titleLower.includes('bundle') ||
          titleLower.includes('pass') ||
          p.offer_type === 'VIRTUAL_CURRENCY' ||
          p.offer_type === 'BUNDLE'
        );
      }
      return true;
    });

    if (filtered.length === 0) {
      tbody.innerHTML = '<tr class="empty-row"><td colspan="5" class="td-mono empty-cell">Nincs a szűrésnek megfelelő HUF tétel.</td></tr>';
      return;
    }

    tbody.innerHTML = filtered.map(function (p) {
      var isDiscounted = p.last_price < p.normal_price && p.normal_price > 0;
      var pct = isDiscounted ? Math.round((1 - (p.last_price / p.normal_price)) * 100) : 0;
      var typeBadge = formatOfferType(p.offer_type);

      return (
        '<tr>' +
          '<td class="td-title">' +
            escapeHtml(p.title) +
            (typeBadge ? '<span class="td-type">' + escapeHtml(typeBadge) + '</span>' : '') +
          '</td>' +
          '<td class="td-mono td-normal">' + formatHuf(p.normal_price) + '</td>' +
          '<td class="td-price-active td-current ' + (isDiscounted ? 'td-price-discounted' : '') + '">' +
            formatHuf(p.last_price) +
            (pct > 0 ? '<span class="discount-chip">-' + pct + '%</span>' : '') +
          '</td>' +
          '<td class="td-time">' + escapeHtml(p.time_ago) + '</td>' +
          '<td class="align-right td-action">' +
            '<a href="' + escapeHtml(p.url) + '" target="_blank" rel="noopener noreferrer" class="store-link">' +
              'STORE &rarr;' +
            '</a>' +
          '</td>' +
        '</tr>'
      );
    }).join('');
  }

  function renderAlerts(alerts) {
    var container = document.getElementById('alerts-container');
    if (!container) return;

    if (!alerts || alerts.length === 0) {
      container.innerHTML =
        '<div class="alert-empty">' +
          '<div class="alert-empty-code">// STÁTUSZ: CSENDES</div>' +
          '<p>Még nem történt 90%+ árzuhanás vagy HUF baki-riasztás. A háttérfolyamat folyamatosan pásztázza a Store-t!</p>' +
        '</div>';
      return;
    }

    container.innerHTML = alerts.map(function (a) {
      var isBaki = (a.alert_type || 'BAKI') === 'BAKI';
      var pctText = a.drop_percent > 0 ? ' // -' + a.drop_percent + '%' : '';
      var badgeLabel = (isBaki ? 'BAKI / ÁRELÍRÁS' : 'ÁRZUHANÁS') + pctText;

      return (
        '<div class="alert-card ' + (isBaki ? 'alert-card--baki' : '') + '">' +
          '<div>' +
            '<div class="alert-meta-row">' +
              '<span class="alert-badge ' + (isBaki ? 'alert-badge--baki' : '') + '">' + escapeHtml(badgeLabel) + '</span>' +
              '<span class="alert-time" title="' + escapeHtml(a.exact_time) + '">' + escapeHtml(a.time_ago) + '</span>' +
            '</div>' +
            '<h3 class="alert-title">' + escapeHtml(a.name) + '</h3>' +
            '<div class="alert-prices">' +
              (a.previous_price > a.current_price
                ? '<span class="alert-old-price">' + formatHuf(a.previous_price) + '</span><span class="alert-arrow">&rarr;</span>'
                : '') +
              '<span class="alert-new-price">' + formatHuf(a.current_price) + '</span>' +
            '</div>' +
          '</div>' +
          '<a href="' + escapeHtml(a.url) + '" target="_blank" rel="noopener noreferrer" class="btn">' +
            'MEGNYITÁS AZ EPIC STORE-BAN' +
          '</a>' +
        '</div>'
      );
    }).join('');
  }

  async function fetchDashboardData() {
    try {
      var res = await fetch('/api/status');
      var data = await res.json();

      var badge = document.getElementById('status-badge');
      if (badge) {
        badge.classList.toggle('is-online', !!data.is_online);
        badge.classList.toggle('is-offline', !data.is_online);
        var labelSpan = badge.querySelector('.js-status-text');
        if (labelSpan) {
          var isSmallPhone = window.innerWidth <= 420;
          if (data.is_online) {
            labelSpan.textContent = isSmallPhone ? 'ÉLŐ' : 'ÉLŐ // AKTÍV';
          } else {
            labelSpan.textContent = isSmallPhone
              ? (data.last_heartbeat || 'OFFLINE').toUpperCase()
              : 'UTOLSÓ JEL: ' + (data.last_heartbeat || '-').toUpperCase();
          }
        }
      }

      var hb = document.getElementById('stat-heartbeat');
      var prod = document.getElementById('stat-products');
      var alrt = document.getElementById('stat-alerts');
      if (hb) hb.textContent = data.last_heartbeat || '-';
      if (prod) prod.textContent = Number(data.total_products || 0).toLocaleString('hu-HU');
      if (alrt) alrt.textContent = Number(data.total_alerts || 0).toLocaleString('hu-HU');

      renderAlerts(data.alerts || []);

      cachedProducts = data.products || [];
      renderProducts();
    } catch (err) {
      console.error('Hiba a dashboard frissítésekor:', err);
    }
  }

  var searchEl = document.getElementById('search-input');
  if (searchEl) {
    searchEl.addEventListener('input', renderProducts);
  }

  document.querySelectorAll('.filter-pill').forEach(function (btn) {
    btn.addEventListener('click', function () {
      currentFilter = btn.getAttribute('data-filter') || 'all';
      document.querySelectorAll('.filter-pill').forEach(function (b) {
        b.classList.toggle('is-active', b === btn);
      });
      renderProducts();
    });
  });

  fetchDashboardData();
  setInterval(fetchDashboardData, 15000);
})();
