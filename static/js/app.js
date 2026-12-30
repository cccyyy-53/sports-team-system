/* 公共脚本：请求封装、Toast 提示、确认弹窗、小工具 */
(function (global) {
  'use strict';

  const App = {};

  /* ---------------- 请求 ----------------
     统一处理：非 2xx 或 ok:false 都抛异常，异常上带 code / payload，
     页面就能根据 code 做针对性提示（比如 TIME_PLACE_CONFLICT 显示冲突警告）。 */
  App.api = async function (method, url, payload) {
    const options = { method: method, credentials: 'same-origin', headers: {} };
    if (payload !== undefined) {
      options.headers['Content-Type'] = 'application/json';
      options.body = JSON.stringify(payload);
    }

    let response;
    try {
      response = await fetch(url, options);
    } catch (e) {
      const err = new Error('网络请求失败，请确认后端服务是否在运行');
      err.code = 'NETWORK';
      throw err;
    }

    let data = null;
    try {
      data = await response.json();
    } catch (e) {
      data = { ok: false, code: 'BAD_RESPONSE', message: '服务端返回的内容不是合法 JSON' };
    }

    if (data && data.code === 'UNAUTHORIZED') {
      window.location.href = '/login';
      throw Object.assign(new Error(data.message || '请先登录'), { code: 'UNAUTHORIZED', payload: data });
    }
    if (!response.ok || (data && data.ok === false)) {
      const err = new Error((data && data.message) || ('请求失败（HTTP ' + response.status + '）'));
      err.code = (data && data.code) || 'HTTP_' + response.status;
      err.payload = data;
      err.status = response.status;
      throw err;
    }
    return data;
  };

  App.get = (url) => App.api('GET', url);
  App.post = (url, body) => App.api('POST', url, body || {});
  App.put = (url, body) => App.api('PUT', url, body || {});
  App.del = (url) => App.api('DELETE', url);

  /* ---------------- Toast ---------------- */
  App.toast = function (message, type) {
    const wrap = document.getElementById('toastWrap');
    if (!wrap) return;
    const node = document.createElement('div');
    node.className = 'toast toast-' + (type || 'info');
    node.textContent = message;
    wrap.appendChild(node);

    requestAnimationFrame(() => node.classList.add('show'));
    setTimeout(() => {
      node.classList.remove('show');
      setTimeout(() => node.remove(), 220);
    }, type === 'error' ? 4200 : 2600);
  };

  /* ---------------- 确认弹窗 ---------------- */
  App.confirm = function (options) {
    const opts = Object.assign(
      { title: '确认操作', message: '', confirmText: '确定', cancelText: '取消', danger: false },
      options || {}
    );
    return new Promise((resolve) => {
      const mask = document.createElement('div');
      mask.className = 'modal-mask';
      mask.innerHTML =
        '<div class="modal" role="dialog" aria-modal="true">' +
        '  <div class="modal-head"><h3></h3></div>' +
        '  <div class="modal-body"><p class="m-msg"></p></div>' +
        '  <div class="modal-foot">' +
        '    <button class="btn" data-act="cancel"></button>' +
        '    <button class="btn" data-act="ok"></button>' +
        '  </div>' +
        '</div>';
      mask.querySelector('h3').textContent = opts.title;
      mask.querySelector('.m-msg').textContent = opts.message;
      const cancelBtn = mask.querySelector('[data-act="cancel"]');
      const okBtn = mask.querySelector('[data-act="ok"]');
      cancelBtn.textContent = opts.cancelText;
      okBtn.textContent = opts.confirmText;
      okBtn.className = 'btn ' + (opts.danger ? 'btn-danger' : 'btn-primary');

      const close = (result) => {
        mask.remove();
        document.removeEventListener('keydown', onKey);
        resolve(result);
      };
      const onKey = (e) => {
        if (e.key === 'Escape') close(false);
      };

      cancelBtn.addEventListener('click', () => close(false));
      okBtn.addEventListener('click', () => close(true));
      mask.addEventListener('click', (e) => {
        if (e.target === mask) close(false);
      });
      document.addEventListener('keydown', onKey);
      document.body.appendChild(mask);
      okBtn.focus();
    });
  };

  /* ---------------- 带输入框的弹窗（用于「审核备注」） ----------------
     返回 Promise：确定 → 输入框里的字符串（可能是 ''），取消 → null */
  App.prompt = function (options) {
    const opts = Object.assign(
      {
        title: '请输入',
        message: '',
        label: '',
        placeholder: '',
        value: '',
        maxlength: 200,
        confirmText: '确定',
        cancelText: '取消',
        danger: false,
      },
      options || {}
    );
    return new Promise((resolve) => {
      const mask = document.createElement('div');
      mask.className = 'modal-mask';
      mask.innerHTML =
        '<div class="modal" role="dialog" aria-modal="true">' +
        '  <div class="modal-head"><h3></h3></div>' +
        '  <div class="modal-body">' +
        '    <p class="m-msg"></p>' +
        '    <div class="field" style="margin-top:12px">' +
        '      <label class="p-label"></label>' +
        '      <textarea class="p-input"></textarea>' +
        '      <div class="hint">选填，会保存到「审核备注」里，最多 200 字</div>' +
        '    </div>' +
        '  </div>' +
        '  <div class="modal-foot">' +
        '    <button class="btn" data-act="cancel"></button>' +
        '    <button class="btn" data-act="ok"></button>' +
        '  </div>' +
        '</div>';
      mask.querySelector('h3').textContent = opts.title;
      mask.querySelector('.m-msg').textContent = opts.message;
      const labelEl = mask.querySelector('.p-label');
      labelEl.textContent = opts.label;
      if (!opts.label) labelEl.style.display = 'none';
      const input = mask.querySelector('.p-input');
      input.placeholder = opts.placeholder;
      input.value = opts.value || '';
      input.maxLength = opts.maxlength;

      const cancelBtn = mask.querySelector('[data-act="cancel"]');
      const okBtn = mask.querySelector('[data-act="ok"]');
      cancelBtn.textContent = opts.cancelText;
      okBtn.textContent = opts.confirmText;
      okBtn.className = 'btn ' + (opts.danger ? 'btn-danger' : 'btn-primary');

      const close = (result) => {
        mask.remove();
        document.removeEventListener('keydown', onKey);
        resolve(result);
      };
      const onKey = (e) => {
        if (e.key === 'Escape') close(null);
        if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) close(input.value.trim());
      };

      cancelBtn.addEventListener('click', () => close(null));
      okBtn.addEventListener('click', () => close(input.value.trim()));
      mask.addEventListener('click', (e) => {
        if (e.target === mask) close(null);
      });
      document.addEventListener('keydown', onKey);
      document.body.appendChild(mask);
      input.focus();
    });
  };

  /* ---------------- 工具 ---------------- */
  App.escape = function (value) {
    if (value === null || value === undefined) return '';
    return String(value)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  };

  App.statusBadge = function (status) {
    const map = { '招募中': 'badge-open', '已满': 'badge-full',
      '已截止': 'badge-ended', '已结束': 'badge-ended', '已取消': 'badge-ended' };
    return '<span class="badge ' + (map[status] || 'badge-soft') + '">' + App.escape(status) + '</span>';
  };

  App.applyBadge = function (status) {
    const map = { '待审核': 'badge-wait', '已通过': 'badge-pass', '已拒绝': 'badge-reject' };
    return '<span class="badge ' + (map[status] || 'badge-soft') + '">' + App.escape(status) + '</span>';
  };

  /* 把 '2026-12-05 14:00:00' 显示成 '12-05 14:00'，表格里更紧凑 */
  App.shortTime = function (text) {
    if (!text) return '—';
    return String(text).slice(0, 16).replace(/^\d{4}-/, '');
  };

  App.parseErrorAlert = function (box) {
    /* 给页面上的 alert 盒子用：把后端 message + hint 一起显示 */
    return function (err) {
      box.innerHTML =
        '<span class="alert-title">' + App.escape(err.message || '操作失败') + '</span>' +
        (err.payload && err.payload.hint ? '<span>' + App.escape(err.payload.hint) + '</span>' : '');
      box.className = 'alert alert-error show';
    };
  };

  /* 退出登录 */
  document.addEventListener('DOMContentLoaded', function () {
    const logoutBtn = document.getElementById('logoutBtn');
    if (!logoutBtn) return;
    logoutBtn.addEventListener('click', async function () {
      try {
        await App.post('/api/auth/logout');
      } catch (e) {
        /* 退出失败也照样回登录页 */
      }
      window.location.href = '/login';
    });
  });

  global.App = App;
})(window);
