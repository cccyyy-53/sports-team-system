/* 组队广场：查询（分页/排序）、展开详情、报名、取消/恢复、删除 */
(function () {
  const els = {
    rows: document.getElementById('teamRows'),
    empty: document.getElementById('teamEmpty'),
    alert: document.getElementById('pageAlert'),
    keyword: document.getElementById('fKeyword'),
    sport: document.getElementById('fSport'),
    status: document.getElementById('fStatus'),
    mine: document.getElementById('fMine'),
    size: document.getElementById('fSize'),
    statTotal: document.getElementById('statTotal'),
    statOpen: document.getElementById('statOpen'),
    statFull: document.getElementById('statFull'),
    statMine: document.getElementById('statMine'),
    pagerInfo: document.getElementById('pagerInfo'),
    pagerNow: document.getElementById('pagerNow'),
    btnPrev: document.getElementById('btnPrev'),
    btnNext: document.getElementById('btnNext'),
  };

  let teams = [];
  let page = 1;
  let size = 20;
  let pages = 0;
  let total = 0;
  let counts = {};
  let listRequest = 0;
  const expanded = {}; // 组队ID -> true/false，记录哪几行展开了详情

  function showPageAlert(message, type) {
    els.alert.className = 'alert alert-' + (type || 'error') + ' show';
    els.alert.innerHTML = '<span class="alert-title">' + App.escape(message) + '</span>';
    window.scrollTo({ top: 0, behavior: 'smooth' });
  }

  function clearPageAlert() {
    els.alert.className = 'alert';
    els.alert.innerHTML = '';
  }

  async function loadSports() {
    try {
      const res = await App.get('/api/sports');
      (res.data || []).forEach((s) => {
        const opt = document.createElement('option');
        opt.value = s['项目ID'];
        opt.textContent = s['运动名称'];
        els.sport.appendChild(opt);
      });
    } catch (e) {
      App.toast(e.message, 'error');
    }
  }

  function buildQuery() {
    const params = new URLSearchParams();
    if (els.keyword.value.trim()) params.set('keyword', els.keyword.value.trim());
    if (els.sport.value) params.set('项目ID', els.sport.value);
    if (els.status.value) params.set('状态', els.status.value);
    if (els.mine.value) params.set('mine', els.mine.value);
    params.set('page', page);
    params.set('size', size);
    return '/api/teams?' + params.toString();
  }

  async function loadTeams() {
    const requestId = ++listRequest;
    els.rows.innerHTML = '<tr><td colspan="8" class="empty">加载中…</td></tr>';
    try {
      const res = await App.get(buildQuery());
      if (requestId !== listRequest) return;
      teams = res.data || [];
      total = res.total || 0;
      counts = res.counts || {};
      pages = res.pages || 0;
      // 删到本页为空时自动回退一页
      if (!teams.length && page > 1 && total > 0) {
        page -= 1;
        return loadTeams();
      }
      els.empty.querySelector('h4').textContent = '没有符合条件的组队';
      els.empty.querySelector('p').textContent = '换个关键字试试，或者自己发一条。';
      render();
      renderPager();
    } catch (e) {
      if (requestId !== listRequest) return;
      els.rows.innerHTML = '';
      els.empty.style.display = '';
      els.empty.querySelector('h4').textContent = '列表加载失败';
      els.empty.querySelector('p').textContent = e.message;
    }
  }

  function renderPager() {
    els.pagerInfo.textContent = total
      ? '共 ' + total + ' 条，第 ' + page + ' / ' + (pages || 1) + ' 页（每页 ' + size + ' 条）'
      : '没有匹配的数据';
    els.pagerNow.textContent = page + ' / ' + (pages || 1);
    els.btnPrev.disabled = page <= 1;
    els.btnNext.disabled = page >= pages;
  }

  function actionHtml(t) {
    const parts = [];
    if (t['我发起的']) {
      parts.push(
        '<a class="btn btn-sm" href="/teams/' + t['组队ID'] + '/applies">名单' +
          (t['待审核数'] ? ' <span class="badge badge-wait">' + t['待审核数'] + '</span>' : '') +
          '</a>'
      );
      parts.push('<a class="btn btn-sm" href="/teams/' + t['组队ID'] + '/edit">修改</a>');
      if (t['可取消']) {
        parts.push('<button class="btn btn-sm" data-cancel="' + t['组队ID'] + '">取消</button>');
      }
      if (t['可恢复']) {
        parts.push('<button class="btn btn-sm btn-primary" data-reopen="' + t['组队ID'] + '">恢复</button>');
      }
      parts.push('<button class="btn btn-sm btn-danger" data-del="' + t['组队ID'] + '">删除</button>');
      return parts.join('');
    }

    // 已经报过名（待审核 / 已通过）——要排在「名额已满」前面，
    // 否则已通过的人看到的是「不可报名」或「名额已满」，看不懂自己到底报没报上。
    // 「已拒绝」不在这里拦，它要走下面的「重新报名」分支。
    if (t['我的报名状态'] && t['我的报名状态'] !== '已拒绝') {
      const cls = t['我的报名状态'] === '已通过' ? 'badge-pass' : 'badge-wait';
      parts.push('<a class="btn btn-sm" href="/teams/' + t['组队ID'] + '/applies">名单</a>');
      // 报名者可以撤销自己的报名（待审核 / 已通过都行）
      if (t['可取消报名']) {
        parts.push(
          '<button class="btn btn-sm btn-danger" data-cancel-apply="' + t['组队ID'] + '">取消报名</button>'
        );
      }
      // 直接显示状态词即可：「已通过」「待审核」本身已经包含"报过名"的意思，
      // 再拼一个「已报名 · 」是废话（原来是「已报名 · 已通过」）。
      parts.push('<span class="badge ' + cls + '">' + App.escape(t['我的报名状态']) + '</span>');
      return parts.join('');
    }

    if (t['可报名']) {
      parts.push('<a class="btn btn-sm" href="/teams/' + t['组队ID'] + '/applies">名单</a>');
      parts.push(
        '<button class="btn btn-sm btn-primary" data-apply="' + t['组队ID'] + '">' +
          (t['可重新报名'] ? '重新报名' : '报名') +
          '</button>'
      );
      return parts.join('');
    }

    if (t['状态'] === '已满') {
      // 满员仍然允许点开报名框：提交时后端会再校验一次并返回「名额已满」，演示用
      parts.push('<a class="btn btn-sm" href="/teams/' + t['组队ID'] + '/applies">名单</a>');
      parts.push('<button class="btn btn-sm" data-apply="' + t['组队ID'] + '">名额已满</button>');
      return parts.join('');
    }

    // 已截止 / 已结束 / 已取消：左边「状态」列已经写着了，操作列不再重复同一个词，只留「名单」
    if (t['状态'] === '已截止' || t['状态'] === '已结束' || t['状态'] === '已取消') {
      parts.push('<a class="btn btn-sm" href="/teams/' + t['组队ID'] + '/applies">名单</a>');
      return parts.join('');
    }

    // 剩下的情况：还在招募中，但这个人报不了（报名截止已过 / 有待审核的报名）
    const why = t['报名截止已过']
      ? '报名已截止'
      : t['我的报名状态'] === '待审核'
        ? '待审核'
        : '不可报名';
    parts.push('<a class="btn btn-sm" href="/teams/' + t['组队ID'] + '/applies">名单</a>');
    parts.push('<span class="badge badge-soft">' + App.escape(why) + '</span>');
    return parts.join('');
  }

  function detailRowHtml(t) {
    let html = '<td colspan="8">';
    if (t['详细说明']) {
      html += '<div class="detail-label">详细说明</div><div class="team-desc">' +
        App.escape(t['详细说明']) + '</div>';
    }
    if (t['公告内容']) {
      html += '<div class="detail-label">发起人公告</div><div class="notice-box">' +
        App.escape(t['公告内容']) + '</div>';
    }
    if (!t['详细说明'] && !t['公告内容']) {
      html += '<span class="page-sub">发起人没有填写详细说明和公告。</span>';
    }
    // 发布时间列表里不占列了，放在展开区里，想看的人点开就能看到
    html += '<div class="cell-sub" style="margin-top:10px">发布于 ' +
      App.escape(t['创建时间'] || '—') + '</div>';
    html += '</td>';
    return html;
  }

  function render() {
    els.rows.innerHTML = '';
    els.empty.style.display = teams.length ? 'none' : '';

    els.statTotal.textContent = total;
    els.statOpen.textContent = counts.open_count || 0;
    els.statFull.textContent = counts.full_count || 0;
    els.statMine.textContent = counts.participating_count || 0;

    teams.forEach((t) => {
      const tr = document.createElement('tr');
      const pct = Math.min(100, Math.round((t['已通过人数'] / Math.max(t['需求人数'], 1)) * 100));
      const isFull = t['已通过人数'] >= t['需求人数'];
      if (t['状态'] === '已取消') tr.className = 'row-cancelled';

      const unread = t['我发起的'] && t['未读报名数'] > 0
        ? '<span class="badge badge-unread">新 ' + t['未读报名数'] + '</span>'
        : '';
      const hasDetail = !!(t['创建时间'] || t['详细说明'] || t['公告内容']);

      tr.innerHTML =
        '<td>' +
        '  <div class="cell-title">' +
        (hasDetail
          ? '<button class="btn btn-xs" data-toggle="' + t['组队ID'] + '" aria-label="活动详情" ' +
            'aria-expanded="' + Boolean(expanded[t['组队ID']]) + '" ' +
            'style="margin-right:6px;padding:0 6px;height:20px;line-height:18px">' +
            (expanded[t['组队ID']] ? '−' : '＋') + '</button>'
          : '') +
        App.escape(t['标题']) +
        (t['我发起的'] ? '<span class="badge badge-soft">我发起</span>' : '') +
        unread +
        '</div>' +
        '  <div class="cell-sub">' + App.escape(t['运动名称']) + ' · 发起人 ' + App.escape(t['发起人']) + '</div>' +
        '</td>' +
        '<td class="num">' + App.shortTime(t['开始时间']) +
        '<div class="cell-sub">至 ' + App.shortTime(t['结束时间']) + '</div></td>' +
        '<td>' + App.escape(t['活动地点']) + '</td>' +
        '<td>' +
        '  <div class="num"><strong>' + t['已通过人数'] + '</strong> / ' + t['需求人数'] + ' 人</div>' +
        '  <div class="cell-sub">' +
        (t['待审核数'] ? '待审核 ' + t['待审核数'] + ' 条 · ' : '') +
        (isFull ? '已满员' : '还差 ' + t['剩余名额'] + ' 人') +
        '</div>' +
        '  <div class="progress' + (isFull ? ' is-full' : '') + '"><i style="width:' + pct + '%"></i></div>' +
        '</td>' +
        '<td class="num">' +
        (t['报名截止时间'] ? App.shortTime(t['报名截止时间']) : '<span class="page-sub">不限</span>') +
        '</td>' +
        '<td>' + App.escape(t['运动水平'] || '不限') +
        '<div class="cell-sub">' + App.escape(t['审核方式']) + '</div></td>' +
        '<td>' + App.statusBadge(t['状态']) + '</td>' +
        '<td><div class="cell-actions">' + actionHtml(t) + '</div></td>';
      els.rows.appendChild(tr);

      if (expanded[t['组队ID']] && hasDetail) {
        const detail = document.createElement('tr');
        detail.className = 'detail-row';
        detail.innerHTML = detailRowHtml(t);
        els.rows.appendChild(detail);
      }
    });

    bindRowEvents();
  }

  function bindRowEvents() {
    els.rows.querySelectorAll('[data-apply]').forEach((btn) => {
      btn.addEventListener('click', () => openApplyModal(Number(btn.dataset.apply)));
    });
    els.rows.querySelectorAll('[data-del]').forEach((btn) => {
      btn.addEventListener('click', () => deleteTeam(Number(btn.dataset.del)));
    });
    els.rows.querySelectorAll('[data-cancel]').forEach((btn) => {
      btn.addEventListener('click', () => cancelTeam(Number(btn.dataset.cancel)));
    });
    els.rows.querySelectorAll('[data-reopen]').forEach((btn) => {
      btn.addEventListener('click', () => reopenTeam(Number(btn.dataset.reopen)));
    });
    els.rows.querySelectorAll('[data-toggle]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const id = Number(btn.dataset.toggle);
        expanded[id] = !expanded[id];
        render();
      });
    });
    els.rows.querySelectorAll('[data-cancel-apply]').forEach((btn) => {
      btn.addEventListener('click', () => cancelMyApply(Number(btn.dataset.cancelApply)));
    });
  }

  /* 撤销自己的报名 */
  async function cancelMyApply(teamId) {
    const team = teams.find((t) => t['组队ID'] === teamId);
    const title = team ? team['标题'] : '这条组队';
    const confirmed = await App.confirm({
      title: '取消报名',
      message:
        '确定不参加「' + title + '」了吗？取消后你的报名记录会被删除' +
        (team && team['我的报名状态'] === '已通过' ? '，已通过人数也会减 1。' : '。'),
      confirmText: '确认取消报名',
      danger: true,
    });
    if (!confirmed) return;
    clearPageAlert();
    try {
      const res = await App.del('/api/teams/' + teamId + '/apply');
      App.toast(res.message, 'success');
      loadTeams();
    } catch (err) {
      showPageAlert(err.message, 'error');
      loadTeams();
    }
  }

  function openApplyModal(teamId) {
    const team = teams.find((t) => t['组队ID'] === teamId);
    if (!team) return;
    const reapply = !!team['可重新报名'];

    const mask = document.createElement('div');
    mask.className = 'modal-mask';
    mask.innerHTML =
      '<div class="modal">' +
      '  <div class="modal-head"><h3>' + (reapply ? '重新报名「' : '报名「') +
      App.escape(team['标题']) + '」</h3>' +
      '    <p class="page-sub" style="margin-top:6px">' +
      '      ' + App.escape(team['开始时间']) + ' · ' + App.escape(team['活动地点']) + '<br>' +
      '      名额 ' + team['已通过人数'] + ' / ' + team['需求人数'] + '，剩余 ' + team['剩余名额'] + ' 个 · ' +
      App.escape(team['审核方式']) +
      (team['详细说明'] ? '<br>详细说明：' + App.escape(team['详细说明']) : '') +
      (team['公告内容'] ? '<br>发起人公告：' + App.escape(team['公告内容']) : '') +
      '    </p>' +
      '  </div>' +
      '  <div class="modal-body">' +
      '    <div class="alert" data-role="alert"></div>' +
      '    <div class="field">' +
      '      <label for="applyNote">给发起人的留言（选填）</label>' +
      '      <textarea id="applyNote" maxlength="200" placeholder="例如：我可以打前锋，自带球"></textarea>' +
      '      <div class="hint">报名时间由数据库自动记录（精确到秒），不需要填写</div>' +
      '    </div>' +
      '  </div>' +
      '  <div class="modal-foot">' +
      '    <button class="btn" data-act="cancel">取消</button>' +
      '    <button class="btn btn-primary" data-act="ok">' + (reapply ? '确认重新报名' : '确认报名') + '</button>' +
      '  </div>' +
      '</div>';

    const alertBox = mask.querySelector('[data-role="alert"]');
    const okBtn = mask.querySelector('[data-act="ok"]');
    const close = () => {
      mask.remove();
      document.removeEventListener('keydown', onKey);
    };
    const onKey = (e) => {
      if (e.key === 'Escape') close();
    };
    document.addEventListener('keydown', onKey);

    mask.querySelector('[data-act="cancel"]').addEventListener('click', close);
    mask.addEventListener('click', (e) => {
      if (e.target === mask) close();
    });

    okBtn.addEventListener('click', async () => {
      okBtn.disabled = true;
      okBtn.textContent = '提交中…';
      alertBox.className = 'alert';
      try {
        const res = await App.post('/api/teams/' + teamId + '/apply', {
          报名留言: mask.querySelector('#applyNote').value.trim(),
        });
        close();
        if (res.data && res.data['冲突提示']) {
          // approve 档：报名放行了，但他同一时段还报了别的，必须明确告知
          App.toast(res.data['冲突提示'], 'warn', 6000);
        } else {
          App.toast(
            res.message + '（报名时间：' + (res.data['报名时间'] || '已记录') + '）',
            'success'
          );
        }
        loadTeams();
      } catch (err) {
        // 名额已满 / 时间冲突 / 重复报名 / 已截止，都在弹窗里友好提示
        alertBox.className = 'alert alert-warn show';
        alertBox.innerHTML =
          '<span class="alert-title">' + App.escape(err.message) + '</span>' +
          (err.payload && err.payload.hint ? '<span>' + App.escape(err.payload.hint) + '</span>' : '');
        okBtn.disabled = false;
        okBtn.textContent = reapply ? '确认重新报名' : '确认报名';
        if (['TEAM_FULL', 'ALREADY_APPLIED', 'PERSONAL_TIME_CONFLICT', 'APPLY_CLOSED', 'TEAM_ENDED', 'TEAM_CLOSED'].includes(err.code)) {
          loadTeams(); // 刷新列表，让状态与后端一致
        }
      }
    });

    document.body.appendChild(mask);
    if (team['剩余名额'] <= 0) {
      alertBox.className = 'alert alert-warn show';
      alertBox.innerHTML =
        '<span class="alert-title">这个组队名额已满</span>' +
        '需要 ' + team['需求人数'] + ' 人，已通过 ' + team['已通过人数'] +
        ' 人，现在提交会被系统拒绝。';
    }
    mask.querySelector('#applyNote').focus();
  }

  async function deleteTeam(teamId) {
    const team = teams.find((t) => t['组队ID'] === teamId);
    if (!team) return;
    const confirmed = await App.confirm({
      title: '删除组队',
      message: '确定要删除「' + team['标题'] + '」吗？这条组队下的报名记录会由数据库级联删除，且不可恢复。',
      confirmText: '确认删除',
      danger: true,
    });
    if (!confirmed) return;

    clearPageAlert();
    try {
      const res = await App.del('/api/teams/' + teamId);
      App.toast(res.message, 'success');
      loadTeams();
    } catch (err) {
      showPageAlert(err.message, 'error');
    }
  }

  async function cancelTeam(teamId) {
    const team = teams.find((t) => t['组队ID'] === teamId);
    if (!team) return;
    const confirmed = await App.confirm({
      title: '取消组队',
      message:
        '确定取消「' + team['标题'] + '」吗？取消后这条组队不再占用场地（同一时间地点可以发布新的组队），' +
        '已通过的报名会保留，之后可以再「恢复」。',
      confirmText: '确认取消',
    });
    if (!confirmed) return;

    clearPageAlert();
    try {
      const res = await App.post('/api/teams/' + teamId + '/cancel', {});
      App.toast(res.message, 'success');
      loadTeams();
    } catch (err) {
      showPageAlert(err.message, 'error');
    }
  }

  async function reopenTeam(teamId) {
    const team = teams.find((t) => t['组队ID'] === teamId);
    if (!team) return;
    clearPageAlert();
    try {
      const res = await App.post('/api/teams/' + teamId + '/reopen', {});
      App.toast(res.message, 'success');
      loadTeams();
    } catch (err) {
      const members = err.payload?.['冲突成员'] || [];
      const names = members.map((member) => member['姓名']).join('、');
      showPageAlert(names ? err.message + ' 涉及成员：' + names + '。' : err.message, 'error');
    }
  }

  document.getElementById('btnSearch').addEventListener('click', () => {
    page = 1;
    loadTeams();
  });
  document.getElementById('btnReset').addEventListener('click', () => {
    els.keyword.value = '';
    els.sport.value = '';
    els.status.value = '';
    els.mine.value = '';
    page = 1;
    loadTeams();
  });
  els.keyword.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') {
      page = 1;
      loadTeams();
    }
  });
  [els.sport, els.status, els.mine].forEach((el) => {
    el.addEventListener('change', () => {
      page = 1;
      loadTeams();
    });
  });
  els.size.addEventListener('change', () => {
    size = Number(els.size.value) || 20;
    page = 1;
    loadTeams();
  });
  els.btnPrev.addEventListener('click', () => {
    if (page > 1) {
      page -= 1;
      loadTeams();
    }
  });
  els.btnNext.addEventListener('click', () => {
    if (page < pages) {
      page += 1;
      loadTeams();
    }
  });

  loadSports().then(loadTeams);
})();
