/* 登录 / 注册页 */
(function () {
  const alertBox = document.getElementById('authAlert');
  const loginForm = document.getElementById('loginForm');
  const registerForm = document.getElementById('registerForm');
  const tabs = document.querySelectorAll('.tabs button');
  const authTitle = document.getElementById('authTitle');
  const authSub = document.getElementById('authSub');

  function showAlert(message, type) {
    alertBox.className = 'alert alert-' + (type || 'error') + ' show';
    alertBox.textContent = message;
  }
  function clearAlert() {
    alertBox.className = 'alert';
    alertBox.textContent = '';
  }

  tabs.forEach((btn) => {
    btn.addEventListener('click', () => {
      const tab = btn.dataset.tab;
      tabs.forEach((b) => b.classList.toggle('active', b === btn));
      loginForm.style.display = tab === 'login' ? '' : 'none';
      registerForm.style.display = tab === 'register' ? '' : 'none';
      authTitle.textContent = tab === 'login' ? '登录' : '注册新账号';
      authSub.textContent =
        tab === 'login' ? '用演示账号进入系统，密码统一是 123456' : '注册后即可发布组队、报名参加别人的活动';
      clearAlert();
    });
  });

  document.querySelectorAll('.chip').forEach((chip) => {
    chip.addEventListener('click', () => {
      document.getElementById('loginUsername').value = chip.dataset.user;
      document.getElementById('loginPassword').value = '123456';
      clearAlert();
    });
  });

  loginForm.addEventListener('submit', async (e) => {
    e.preventDefault();
    clearAlert();
    const btn = document.getElementById('loginSubmit');
    btn.disabled = true;
    btn.textContent = '登录中…';
    try {
      await App.post('/api/auth/login', {
        username: document.getElementById('loginUsername').value.trim(),
        用户名: document.getElementById('loginUsername').value.trim(),
        密码: document.getElementById('loginPassword').value,
      });
      window.location.href = '/teams';
    } catch (err) {
      showAlert(err.message || '登录失败');
      btn.disabled = false;
      btn.textContent = '登录';
    }
  });

  registerForm.addEventListener('submit', async (e) => {
    e.preventDefault();
    clearAlert();
    const btn = document.getElementById('regSubmit');
    btn.disabled = true;
    btn.textContent = '提交中…';
    try {
      await App.post('/api/auth/register', {
        用户名: document.getElementById('regUsername').value.trim(),
        密码: document.getElementById('regPassword').value,
        真实姓名: document.getElementById('regName').value.trim(),
        性别: document.getElementById('regGender').value,
        手机号: document.getElementById('regPhone').value.trim(),
        邮箱: document.getElementById('regEmail').value.trim(),
      });
      showAlert('注册成功，正在切换到登录…', 'info');
      setTimeout(() => {
        document.querySelector('.tabs button[data-tab="login"]').click();
        document.getElementById('loginUsername').value = document.getElementById('regUsername').value.trim();
        document.getElementById('loginPassword').value = '';
        document.getElementById('loginPassword').focus();
      }, 700);
    } catch (err) {
      showAlert(err.message || '注册失败');
    } finally {
      btn.disabled = false;
      btn.textContent = '注册';
    }
  });
})();
