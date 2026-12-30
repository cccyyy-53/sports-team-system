/* 报名名单：查看、审核（通过 / 拒绝，可填审核备注）、未读标记 */
(function () {
  const root = document.getElementById('appliesRoot');
  const teamId = root.dataset.teamId;
  const COLUMNS = 8;
  const memberAnchor = /^#application-\d+$/.test(location.hash) ? location.hash.slice(1) : '';
  let focusMember = Boolean(memberAnchor);

  async function load() {
    root.innerHTML = '<div class="card card-pad"><p class="page-sub">加载中…</p></div>';
    let res;
    try {
      res = await App.get('/api/teams/' + teamId + '/applies');
    } catch (e) {
      root.innerHTML =
        '<div class="alert alert-error show"><span class="alert-title">名单加载失败</span>' +
        App.escape(e.message) + '</div>';
      return;
    }

    const d = res.data;
    const list = d['名单'] || [];
    const pending = list.filter((x) => x['报名状态'] === '待审核').length;
    const passed = list.filter((x) => x['报名状态'] === '已通过').length;
    const rejected = list.filter((x) => x['报名状态'] === '已拒绝').length;
    const unread = list.filter((x) => !x['是否已读'] && x['报名状态'] === '待审核').length;
    const remaining = Math.max(d['需求人数'] - d['已通过人数'], 0);

    let rows = '';
    if (list.length === 0) {
      rows =
        '<tr><td colspan="' + COLUMNS + '" class="empty">' +
        '<h4>还没有人报名</h4><p>把这条组队分享给同学，等第一个队友。</p></td></tr>';
    } else {
      list.forEach((r, i) => {
        const active = d.is_owner && !['已结束', '已取消'].includes(d['状态']);
        const canReview = active && r['报名状态'] === '待审核';
        const canRevoke = active && r['报名状态'] === '已通过';
        let ops;
        if (canReview) {
          ops =
            '<button class="btn btn-sm btn-primary" data-pass="' + r['用户ID'] + '">通过</button>' +
            '<button class="btn btn-sm btn-danger" data-reject="' + r['用户ID'] + '">拒绝</button>';
        } else if (canRevoke) {
          // 误点「通过」可以撤销，退回待审核并把人头减回去
          ops = '<button class="btn btn-sm" data-revoke="' + r['用户ID'] + '">撤销通过</button>';
        } else {
          ops = '<span class="page-sub">' + (active ? '已处理' : '—') + '</span>';
        }
        const isUnread = d.is_owner && !r['是否已读'] && r['报名状态'] === '待审核';
        rows +=
          '<tr id="application-' + Number(r['用户ID']) + '" tabindex="-1">' +
          '<td class="num">' + (i + 1) + '</td>' +
          '<td><div class="cell-title">' +
          (isUnread ? '<span class="unread-dot" title="未读"></span>' : '') +
          App.escape(r['姓名']) +
          (r['用户ID'] === Number(window.CURRENT_USER_ID) ? '<span class="badge badge-soft">我</span>' : '') +
          '</div><div class="cell-sub">' + App.escape(r['用户名']) + '</div></td>' +
          '<td>' + App.escape(r['性别'] || '—') +
          '<div class="cell-sub">' + App.escape(r['手机号'] || '—') + '</div></td>' +
          '<td class="num">' + App.escape(r['报名时间'] || '—') +
          '<div class="cell-sub">报名时间戳（秒级，数据库生成）</div></td>' +
          '<td>' + (r['报名留言'] ? App.escape(r['报名留言']) : '<span class="page-sub">—</span>') + '</td>' +
          '<td>' + App.applyBadge(r['报名状态']) + '</td>' +
          '<td class="num">' + App.escape(r['审核时间'] || '—') +
          (r['审核备注'] ? '<div class="cell-sub">' + App.escape(r['审核备注']) + '</div>' : '') + '</td>' +
          '<td><div class="cell-actions">' + ops + '</div></td>' +
          '</tr>';
      });
    }

    root.innerHTML =
      '<div class="card card-pad">' +
      '  <div class="team-head">' +
      '    <div>' +
      '      <h1>' + App.escape(d['标题']) + '</h1>' +
      '      <div class="team-meta">' +
      '        <span>状态 ' + App.statusBadge(d['状态']) + '</span>' +
      '        <span>审核方式 <b>' + App.escape(d['审核方式']) + '</b></span>' +
      '        <span>当前身份 <b>' + (d.is_owner ? '发起人' : '报名者/访客') + '</b></span>' +
      (unread ? '<span class="badge badge-unread">未读 ' + unread + '</span>' : '') +
      '      </div>' +
      '    </div>' +
      '    <div class="cell-actions">' +
      (d.is_owner ? '<a class="btn" href="/teams/' + teamId + '/edit">修改组队</a>' : '') +
      '      <a class="btn" href="/teams">返回广场</a>' +
      '    </div>' +
      '  </div>' +
      '  <div class="summary-grid">' +
      '    <div class="summary-item"><span>需求人数</span><b>' + d['需求人数'] + '</b></div>' +
      '    <div class="summary-item"><span>已通过</span><b>' + d['已通过人数'] + '</b></div>' +
      '    <div class="summary-item"><span>待审核</span><b>' + pending + '</b></div>' +
      '    <div class="summary-item"><span>剩余名额</span><b>' + remaining + '</b></div>' +
      '  </div>' +
      (d.is_owner
        ? '<div class="alert alert-info show" style="margin-top:14px">' +
          '<span class="alert-title">审核规则</span>' +
          '通过一条报名：已通过人数 +1，若达到需求人数，组队状态自动改为「已满」；满员后再点通过会被拒绝。' +
          '需求人数不含发起人本人。' +
          '</div>'
        : '') +
      '</div>' +
      '<div class="card" style="margin-top:16px">' +
      '  <div class="table-wrap"><table class="data">' +
      '    <thead><tr><th style="width:48px">#</th><th>报名人</th><th>性别 / 手机号</th>' +
      '      <th>报名时间</th><th>留言</th><th>报名状态</th><th>审核时间 / 备注</th>' +
      '      <th style="text-align:right">操作</th></tr></thead>' +
      '    <tbody>' + rows + '</tbody>' +
      '  </table></div>' +
      '</div>' +
      '<p class="page-sub" style="margin-top:10px">共 ' + list.length + ' 条记录：已通过 ' + passed +
      ' · 待审核 ' + pending + ' · 已拒绝 ' + rejected + '</p>';

    if (focusMember) {
      focusMember = false;
      const row = document.getElementById(memberAnchor);
      if (row) {
        row.scrollIntoView({ block: 'center' });
        row.focus({ preventScroll: true });
      }
    }

    root.querySelectorAll('[data-pass]').forEach((btn) => {
      btn.addEventListener('click', () => review(btn.dataset.pass, '已通过'));
    });
    root.querySelectorAll('[data-reject]').forEach((btn) => {
      btn.addEventListener('click', () => review(btn.dataset.reject, '已拒绝'));
    });
    root.querySelectorAll('[data-revoke]').forEach((btn) => {
      btn.addEventListener('click', () => revoke(btn.dataset.revoke));
    });

    // 发起人看过之后把报名标记为已读（显式的 PUT，不在 GET 里偷偷写库）。
    // 当前这一屏保留红点，方便老师看清楚「哪几条是新来的」。
    if (d.is_owner && unread > 0) {
      App.put('/api/teams/' + teamId + '/applies/read', {}).catch(() => {});
    }
  }

  async function review(userId, action) {
    const isPass = action === '已通过';
    const remark = await App.prompt({
      title: isPass ? '通过这条报名' : '拒绝这条报名',
      message: isPass
        ? '通过后已通过人数 +1；如果达到需求人数，组队状态会自动变成「已满」。'
        : '拒绝后该同学将不能参加这次活动，报名记录会保留在名单里；他之后可以重新报名。',
      label: '审核备注（会显示在名单里）',
      placeholder: isPass ? '例如：欢迎，准时到场' : '例如：名额或时间不合适',
      maxlength: 200,
      confirmText: isPass ? '确认通过' : '确认拒绝',
      danger: !isPass,
    });
    if (remark === null) return; // 用户取消

    try {
      const res = await App.put('/api/teams/' + teamId + '/applies/' + userId, {
        报名状态: action,
        审核备注: remark,
      });
      App.toast(res.message, 'success');
      load();
    } catch (err) {
      App.toast(err.message, 'error');
      load();
    }
  }

  /* 撤销「已通过」：退回待审核，已通过人数 -1 */
  async function revoke(userId) {
    const confirmed = await App.confirm({
      title: '撤销通过',
      message:
        '撤销后这名同学会退回「待审核」，已通过人数减 1；如果队组因此不满，状态会从「已满」回到「招募中」。',
      confirmText: '确认撤销',
    });
    if (!confirmed) return;
    try {
      const res = await App.post(
        '/api/teams/' + teamId + '/applies/' + userId + '/revoke',
        {}
      );
      App.toast(res.message, 'success');
      load();
    } catch (err) {
      App.toast(err.message, 'error');
      load();
    }
  }

  load();
})();
