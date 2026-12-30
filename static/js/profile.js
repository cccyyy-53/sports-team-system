/* 个人中心 */
(function () {
  const alertBox = document.getElementById('profileAlert');

  function show(msg, type) {
    alertBox.className = 'alert alert-' + (type || 'info') + ' show';
    alertBox.textContent = msg;
  }

  async function loadMe() {
    const res = await App.get('/api/auth/me');
    const u = res.data;
    document.getElementById('pUsername').value = u['用户名'] || '';
    document.getElementById('pRole').value = u['角色'] || '';
    document.getElementById('pName').value = u['真实姓名'] || '';
    document.getElementById('pGender').value = u['性别'] || '保密';
    document.getElementById('pPhone').value = u['手机号'] || '';
    document.getElementById('pEmail').value = u['邮箱'] || '';
    document.getElementById('pCreated').value = u['注册时间'] || '';
  }

  function renderList(container, teams, withActions) {
    if (!teams.length) {
      container.innerHTML = '<p class="page-sub">还没有记录。</p>';
      return;
    }
    container.innerHTML = teams
      .map((t) => {
        const sub =
          App.escape(t['开始时间']) + ' · ' + App.escape(t['活动地点']) +
          ' · 人数 ' + t['已通过人数'] + '/' + t['需求人数'];
        const actions = withActions
          ? '<a class="btn btn-sm" href="/teams/' + t['组队ID'] + '/applies">名单</a>' +
            '<a class="btn btn-sm" href="/teams/' + t['组队ID'] + '/edit">修改</a>' +
            '<button class="btn btn-sm btn-danger" data-del="' + t['组队ID'] + '" ' +
            'data-title="' + App.escape(t['标题']) + '">删除</button>'
          : '<a class="btn btn-sm" href="/teams/' + t['组队ID'] + '/applies">查看</a>';
        return (
          '<div class="list-row">' +
          '<div class="l-main"><div class="l-title">' + App.escape(t['标题']) +
          ' ' + App.statusBadge(t['状态']) +
          (t['我的报名状态'] && !t['我发起的'] ? ' ' + App.applyBadge(t['我的报名状态']) : '') +
          '</div><div class="l-sub">' + sub + '</div></div>' +
          '<div class="l-actions">' + actions + '</div>' +
          '</div>'
        );
      })
      .join('');

    container.querySelectorAll('[data-del]').forEach((btn) => {
      btn.addEventListener('click', () => deleteTeam(btn.dataset.del, btn.dataset.title));
    });
  }

  async function deleteTeam(teamId, title) {
    const confirmed = await App.confirm({
      title: '删除组队',
      message: '确定要删除「' + title + '」吗？报名记录会由数据库级联删除，且不可恢复。',
      confirmText: '确认删除',
      danger: true,
    });
    if (!confirmed) return;
    try {
      const res = await App.del('/api/teams/' + teamId);
      App.toast(res.message, 'success');
      loadTeams();
    } catch (err) {
      show(err.message, 'error');
    }
  }

  async function loadTeams() {
    const res = await App.get('/api/my/teams');
    renderList(document.getElementById('createdList'), res.data['我发起的'] || [], true);
    renderList(document.getElementById('joinedList'), res.data['我报名的'] || [], false);
  }

  document.getElementById('profileForm').addEventListener('submit', async (e) => {
    e.preventDefault();
    const btn = document.getElementById('pSubmit');
    btn.disabled = true;
    btn.textContent = '保存中…';
    try {
      const res = await App.put('/api/auth/profile', {
        真实姓名: document.getElementById('pName').value.trim(),
        性别: document.getElementById('pGender').value,
        手机号: document.getElementById('pPhone').value.trim(),
        邮箱: document.getElementById('pEmail').value.trim(),
      });
      show(res.message, 'info');
      App.toast(res.message, 'success');
    } catch (err) {
      show(err.message, 'error');
    } finally {
      btn.disabled = false;
      btn.textContent = '保存资料';
    }
  });

  (async function init() {
    try {
      await loadMe();
      await loadTeams();
    } catch (e) {
      show(e.message, 'error');
    }
  })();
})();
