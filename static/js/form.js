/* 发布 / 修改组队 */
(function () {
  const form = document.getElementById('teamForm');
  const mode = form.dataset.mode;
  const teamId = form.dataset.teamId;
  const alertBox = document.getElementById('formAlert');
  const submitBtn = document.getElementById('submitBtn');

  const els = {
    title: document.getElementById('fTitle'),
    sport: document.getElementById('fSport'),
    level: document.getElementById('fLevel'),
    start: document.getElementById('fStart'),
    end: document.getElementById('fEnd'),
    venue: document.getElementById('fVenue'),
    court: document.getElementById('fCourt'),
    place: document.getElementById('fPlace'),
    placeHint: document.getElementById('placeHint'),
    deadline: document.getElementById('fDeadline'),
    need: document.getElementById('fNeed'),
    audit: document.getElementById('fAudit'),
    detail: document.getElementById('fDetail'),
    notice: document.getElementById('fNotice'),
  };

  function showAlert(title, detail, type) {
    alertBox.className = 'alert alert-' + (type || 'error') + ' show';
    alertBox.innerHTML =
      '<span class="alert-title">' + App.escape(title) + '</span>' +
      (detail ? '<span>' + App.escape(detail) + '</span>' : '');
    alertBox.scrollIntoView({ behavior: 'smooth', block: 'center' });
  }
  function clearAlert() {
    alertBox.className = 'alert';
    alertBox.innerHTML = '';
  }

  function showMemberClashes(error) {
    showAlert(error.message, '改期未保存。与成员确认后，可在本活动名单中撤销该成员的通过，再回来重新保存。');
    const list = document.createElement('ul');
    list.className = 'member-conflict-list';
    for (const member of error.payload['冲突成员']) {
      const item = document.createElement('li');
      const link = document.createElement('a');
      link.href = '/teams/' + teamId + '/applies#application-' + Number(member['用户ID']);
      link.target = '_blank';
      link.rel = 'noopener';
      link.textContent = member['姓名'] === member['用户名']
        ? member['姓名'] : member['姓名'] + '（' + member['用户名'] + '）';
      item.append(link);
      for (const activity of member['冲突活动']) {
        const details = document.createElement('div');
        details.textContent = '「' + activity['标题'] + '」 ' +
          activity['开始时间'] + ' 至 ' + activity['结束时间'];
        item.append(details);
      }
      list.append(item);
    }
    alertBox.append(list);
    const note = document.createElement('div');
    note.textContent = '点成员姓名可在新标签页定位其报名，当前表单保留已填写的时间。';
    alertBox.append(note);
  }

  function toLocalInput(value) {
    // 后端返回 '2026-12-05 14:00'，datetime-local 需要 '2026-12-05T14:00'
    if (!value) return '';
    return String(value).replace(' ', 'T').slice(0, 16);
  }

  function defaultTimes() {
    const d = new Date();
    d.setDate(d.getDate() + 2);
    d.setHours(19, 0, 0, 0);
    const start = new Date(d);
    const end = new Date(d.getTime() + 90 * 60 * 1000);
    const pad = (n) => String(n).padStart(2, '0');
    const fmt = (x) =>
      x.getFullYear() + '-' + pad(x.getMonth() + 1) + '-' + pad(x.getDate()) +
      'T' + pad(x.getHours()) + ':' + pad(x.getMinutes());
    els.start.value = fmt(start);
    els.end.value = fmt(end);
  }

  async function loadSports() {
    const res = await App.get('/api/sports');
    (res.data || []).forEach((s) => {
      const opt = document.createElement('option');
      opt.value = s['项目ID'];
      opt.textContent = s['运动名称'];
      els.sport.appendChild(opt);
    });
  }

  /* ---------------- 场馆 → 场地（两级联动） ----------------
     目录来自服务端 /api/venues（按运动项目给），
     最终拼成 "场馆·场地"（无场地时只有场馆）写进隐藏的 活动地点。 */
  let venueList = [];
  const PLACE_SEP = '·';

  function fillCourtSelect(venueName) {
    const v = venueList.find((x) => x.name === venueName);
    els.court.innerHTML = '';
    const courts = (v && v.courts) || [];

    if (!courts.length) {
      // 该场馆不分场地（操场 / 绿道 / 健身房 / 足球场）
      els.court.appendChild(new Option('（该场馆不分场地）', ''));
      els.court.disabled = true;
      return;
    }

    if (courts.length === 1) {
      // 只有一个固定区域（游泳馆·浅水区）：自动选中，不用用户再点
      els.court.appendChild(new Option(courts[0], courts[0]));
      els.court.disabled = false;
      els.court.value = courts[0];
      return;
    }

    els.court.appendChild(new Option('请选择场地', ''));
    courts.forEach((c) => els.court.appendChild(new Option(c, c)));
    els.court.disabled = false;
  }

  els.court.addEventListener('change', () => {
    if (els.court.value) els.court.classList.remove('is-invalid');
  });

  function syncPlace() {
    const venue = els.venue.value || '';
    const court = els.court.value || '';
    const place = venue && court ? venue + PLACE_SEP + court : venue;
    els.place.value = place;
    els.placeHint.textContent = place
      ? '最终地点：' + place + '（冲突检测按「地点 + 时间区间」判断）'
      : '先选场馆，再选场地；最终地点 = 场馆·场地';
  }

  function restorePlace(place) {
    if (!place) return;
    const idx = place.indexOf(PLACE_SEP);
    const venueName = idx >= 0 ? place.slice(0, idx) : place;
    const courtName = idx >= 0 ? place.slice(idx + 1) : '';
    const v = venueList.find((x) => x.name === venueName);
    if (!v) {
      els.placeHint.textContent =
        '原地点「' + place + '」不在场馆列表里，请重新选择场馆和场地';
      return;
    }
    els.venue.value = venueName;
    fillCourtSelect(venueName);
    if (courtName && v.courts && v.courts.indexOf(courtName) >= 0) {
      els.court.value = courtName;
    }
  }

  async function loadVenues(sportId, keepPlace) {
    venueList = [];
    els.venue.innerHTML = '';
    els.court.innerHTML = '';
    els.court.disabled = true;
    els.place.value = '';

    if (!sportId) {
      els.venue.appendChild(new Option('请先选择运动项目', ''));
      syncPlace();
      return;
    }

    try {
      const res = await App.get('/api/venues?项目ID=' + encodeURIComponent(sportId));
      venueList = (res.data && res.data['场馆']) || [];
    } catch (e) {
      venueList = [];
      showAlert('场馆列表加载失败', e.message, 'error');
    }

    els.venue.appendChild(new Option(venueList.length ? '请选择场馆' : '（暂无场馆）', ''));
    venueList.forEach((v) => els.venue.appendChild(new Option(v.name, v.name)));
    fillCourtSelect('');
    if (keepPlace) restorePlace(keepPlace);
    syncPlace();
  }

  async function loadTeam() {
    try {
      const res = await App.get('/api/teams/' + teamId);
      const t = res.data;
      if (!t['我发起的']) {
        showAlert('只能修改自己发起的组队', '你可以在组队广场查看这条活动的详情。', 'warn');
        submitBtn.disabled = true;
        return;
      }
      els.title.value = t['标题'] || '';
      els.sport.value = String(t['项目ID']);
      els.level.value = t['运动水平'] || '';
      els.start.value = toLocalInput(t['开始时间']);
      els.end.value = toLocalInput(t['结束时间']);
      els.place.value = t['活动地点'] || '';
      els.deadline.value = toLocalInput(t['报名截止时间']);
      els.need.value = t['需求人数'];
      els.audit.value = t['审核方式'];
      els.detail.value = t['详细说明'] || '';
      els.notice.value = t['公告内容'] || '';
      if (t['已通过人数'] > 0) {
        els.need.min = t['已通过人数'];
        els.need.closest('.field').querySelector('.hint').textContent =
          '当前已有 ' + t['已通过人数'] + ' 人通过审核，需求人数不能小于这个数';
      }
      if (t['原始状态'] === '已取消' || t['状态'] === '已取消') {
        showAlert(
          '这条组队当前是「已取消」状态',
          '修改不会自动恢复它。要重新开放报名，请到列表页点「恢复」（恢复时会重新做一次地点冲突检测）。',
          'warn'
        );
      }
    } catch (e) {
      showAlert('加载失败', e.message, 'error');
    }
  }

  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    clearAlert();

    if (els.end.value && els.start.value && els.end.value <= els.start.value) {
      showAlert('结束时间必须晚于开始时间');
      els.end.focus();
      return;
    }
    if (els.deadline.value && els.start.value && els.deadline.value >= els.start.value) {
      showAlert('报名截止时间必须早于活动开始时间');
      els.deadline.focus();
      return;
    }

    // 活动地点由「场馆 + 场地」两个下拉拼出来，这里先同步再校验
    syncPlace();
    const place = els.place.value;
    if (!place) {
      showAlert('请选择活动地点（先选场馆，再选场地）');
      els.venue.focus();
      return;
    }
    // 场馆分了多片场地时必须选到具体场地，不能停在「请选择场地」
    const pickedVenue = venueList.find((x) => x.name === els.venue.value);
    const needCourt = pickedVenue && pickedVenue.courts && pickedVenue.courts.length > 1;
    if (needCourt && !els.court.value) {
      showAlert(
        '请选择具体场地',
        '「' + els.venue.value + '」有 ' + pickedVenue.courts.length +
          ' 片场地，不选到具体哪一片，冲突检测就没法判断是否撞场地。'
      );
      els.court.classList.add('is-invalid');
      els.court.focus();
      return;
    }
    els.court.classList.remove('is-invalid');

    const payload = {
      标题: els.title.value.trim(),
      项目ID: els.sport.value,
      运动水平: els.level.value,
      开始时间: els.start.value,
      结束时间: els.end.value,
      活动地点: place,
      报名截止时间: els.deadline.value,
      需求人数: els.need.value,
      审核方式: els.audit.value,
      详细说明: els.detail.value.trim(),
      公告内容: els.notice.value.trim(),
    };

    submitBtn.disabled = true;
    submitBtn.textContent = mode === 'new' ? '发布中…' : '保存中…';
    try {
      const res = mode === 'new'
        ? await App.post('/api/teams', payload)
        : await App.put('/api/teams/' + teamId, payload);
      sessionStorage.setItem('flash', JSON.stringify({ type: 'success', message: res.message }));
      window.location.href = '/teams';
    } catch (err) {
      submitBtn.disabled = false;
      submitBtn.textContent = mode === 'new' ? '发布' : '保存修改';

      if (err.code === 'TIME_PLACE_CONFLICT') {
        // 数据库触发器拦下来的冲突，前端给一条看得懂的提示
        showAlert(
          '这个时间这个地点已经有别的组队在活动了',
          (err.payload && err.payload.detail ? '数据库返回：' + err.payload.detail + '。' : '') +
            '可以把开始时间往后挪 2 小时，或者换一个场地。'
        );
        els.start.focus();
      } else if (err.code === 'PERSONAL_TIME_CONFLICT' && err.payload?.['冲突成员']?.length) {
        showMemberClashes(err);
      } else if (err.code === 'VALIDATION') {
        showAlert(err.message);
      } else {
        showAlert(err.message || '提交失败', err.payload && err.payload.hint ? err.payload.hint : '');
      }
    }
  });

  /* ---------------- 原生日期控件的中文占位 ----------------
     浏览器自带的 datetime-local 在空值时显示 "yyyy/mm/日 --:--"（英文占位，
     由浏览器语言和系统区域格式决定，CSS/属性都改不了）。
     这里包一层，空值时把输入框文字隐藏、盖上中文占位；有值或聚焦时还原。
     原生日历面板和键鼠输入都保留。 */
  const dtSyncers = [];

  function decorateDateInputs() {
    const placeholder = '年/月/日 时:分';
    [els.start, els.end, els.deadline].forEach((input) => {
      if (!input || input.dataset.dtReady === '1') return;
      input.dataset.dtReady = '1';

      const wrap = document.createElement('div');
      wrap.className = 'dt-wrap';
      input.parentNode.insertBefore(wrap, input);
      wrap.appendChild(input);

      const ph = document.createElement('span');
      ph.className = 'dt-ph';
      ph.textContent = placeholder;
      wrap.appendChild(ph);

      // 中文占位在"空值"时一直显示，只有用户真的开始输入（input 事件）才让开。
      // 这样点进输入框（聚焦）时看到的仍然是「年/月/日 时:分」，而不是浏览器的 yyyy/mm/日。
      let typing = false;
      const sync = () => {
        wrap.classList.toggle('is-empty', !input.value);
        wrap.classList.toggle('is-typing', typing && !input.value);
      };
      input.addEventListener('input', () => {
        typing = true;
        setTimeout(sync, 0);
      });
      input.addEventListener('change', () => {
        typing = false;
        setTimeout(sync, 0);
      });
      input.addEventListener('blur', () => {
        typing = false;
        setTimeout(sync, 0);
      });
      input.addEventListener('focus', () => setTimeout(sync, 0));
      dtSyncers.push(sync);
      sync();
    });
  }

  function syncDateInputs() {
    dtSyncers.forEach((fn) => fn());
  }

  /* 运动项目 / 场馆 / 场地的联动 */
  els.sport.addEventListener('change', () => {
    loadVenues(els.sport.value, '');
  });
  els.venue.addEventListener('change', () => {
    fillCourtSelect(els.venue.value);
    syncPlace();
  });
  els.court.addEventListener('change', syncPlace);

  (async function init() {
    decorateDateInputs();
    try {
      await loadSports();
    } catch (e) {
      showAlert('运动项目加载失败', e.message);
      return;
    }
    if (mode === 'edit') {
      await loadTeam();
      // 修改时把已存的地点（"羽毛球馆·场地三"）回填到两个下拉里
      await loadVenues(els.sport.value, els.place.value);
    } else {
      defaultTimes();
      await loadVenues('');
    }
    // loadTeam / defaultTimes 是直接改 input.value，不会触发 input/change，
    // 所以要手动同步一次，否则填了值还显示中文占位
    syncDateInputs();
  })();
})();
