import React, { useEffect, useRef, useState } from 'react';
import { t, tf } from './i18n';

const requestFeatures = [
  ['sent', '보낸 요청 확인'],
  ['received', '받은 요청 확인'],
  ['approve', '요청 승인'],
  ['reject', '요청 반려'],
];

const featuresByPage = {
  inbox: [...requestFeatures, ['alerts', '업무 알림 조회'], ['delete', '업무 알림 삭제']],
  shares: requestFeatures,
  chat: [['send', '메시지 보내기'], ['attach', '파일 첨부'], ['history_delete', '최근 대화 삭제']],
  create: [['draft', '초안 생성'], ['save', '에이전트 저장']],
  agents: [['run', '이 에이전트로 작업'], ['edit', '변경사항 저장'], ['share', '공유 요청'],
    ['unshare', '공유 해제'], ['disable', '비활성화'], ['enable', '활성화'], ['delete', '삭제']],
  documents: [['download', '문서 다운로드'], ['delete', '문서 삭제']],
  templates: [['use', '템플릿 사용']],
  tools: [['search', '도구 검색'], ['detail', '도구 설명 자세히 보기']],
};

const overrideModes = [
  ['inherit', '등급 기본값 따르기'],
  ['allow', '개별 허용'],
  ['deny', '개별 차단'],
];

export function MemberPermissionPanel({ member, pages, request, onClose }) {
  const dialog = useRef(null);
  const [data, setData] = useState(null);
  const [page, setPage] = useState(pages[0].id);
  const [feature, setFeature] = useState('');
  const [mode, setMode] = useState(null);
  const [feedback, setFeedback] = useState(null);
  const [saving, setSaving] = useState(false);
  const path = `/${encodeURIComponent(member.user_id)}/permissions`;
  const key = feature ? `${page}.${feature}` : page;
  const current = data?.permissions[key];
  const features = [['', '페이지 보기'], ...(featuresByPage[page] ?? [])];

  useEffect(() => {
    const element = dialog.current;
    element.showModal();
    return () => { if (element.open) element.close(); };
  }, []);

  useEffect(() => {
    let active = true;
    request(path).then(result => { if (active) setData(result); })
      .catch(error => { if (active) setFeedback({ text: error.message, tone: 'error' }); });
    return () => { active = false; };
  }, [path, request]);

  function select(nextPage, nextFeature = '') {
    setPage(nextPage);
    setFeature(nextFeature);
    setMode(null);
    setFeedback(null);
  }

  async function save(event) {
    event.preventDefault();
    if (saving || mode === null || mode === current.mode) return;
    setSaving(true);
    setFeedback(null);
    try {
      setData(await request(`${path}/${key}`, { method: 'PUT', body: { mode } }));
      setMode(null);
      setFeedback({ text: t('개별 권한을 저장했습니다.'), tone: 'ok' });
    } catch (error) {
      setFeedback({ text: error.message, tone: 'error' });
    } finally {
      setSaving(false);
    }
  }

  const source = !data?.editable ? t('관리자 역할') : current?.mode === 'inherit' ? t('등급 기본값') : t('개별 예외');
  return <dialog ref={dialog} className="member-permission-drawer" aria-labelledby="member-permission-title"
    onCancel={event => { event.preventDefault(); if (!saving) onClose(); }}>
    <header className="member-permission-header">
      <div><h2 id="member-permission-title">{t('개별 권한')}</h2>
        <p className="muted">{member.name} · {member.dept_name} · {tf('{n}등급', { n: data?.security_grade ?? member.security_grade })}</p></div>
      <button type="button" className="quiet" onClick={onClose} disabled={saving}>{t('닫기')}</button>
    </header>
    {!data && !feedback && <p role="status">{t('권한을 불러오는 중입니다.')}</p>}
    {current && <form className="member-permission-fields" onSubmit={save}>
      <div className="member-permission-pickers">
        <label>{t('페이지')} <select value={page} disabled={saving} onChange={event => select(event.target.value)}>
          {pages.map(item => <option key={item.id} value={item.id}>{t(item.name)}</option>)}</select></label>
        <label>{t('기능')} <select value={feature} disabled={saving} onChange={event => select(page, event.target.value)}>
          {features.map(([id, name]) => <option key={id} value={id}>{t(name)}</option>)}</select></label>
      </div>
      <dl className="member-permission-summary">
        <div><dt>{t('등급 기본값')}</dt><dd>{current.default_allowed ? t('허용') : t('차단')}</dd></div>
        <div><dt>{t('현재 적용 권한')}</dt><dd>{current.allowed ? t('허용') : t('차단')} · {source}</dd></div>
      </dl>
      {feature && !data.permissions[page].allowed && <p className="muted">{t('페이지 보기 권한을 먼저 허용해야 이 기능을 사용할 수 있습니다.')}</p>}
      {(feature === 'approve' || feature === 'reject') && !data.permissions[`${page}.received`].allowed &&
        <p className="muted">{t('이 기능을 사용하려면 받은 요청 확인 권한도 필요합니다.')}</p>}
      {data.editable ? <>
        <fieldset disabled={saving}><legend>{t('개별 예외')}</legend>
          {overrideModes.map(([value, label]) => <label key={value}>
            <input type="radio" name="override-mode" value={value} checked={(mode ?? current.mode) === value}
              onChange={() => setMode(value)} />{t(label)}
          </label>)}
        </fieldset>
        <button className="primary" disabled={saving || mode === null || mode === current.mode}>{saving ? t('저장 중…') : t('저장')}</button>
      </> : <p className="muted">{t('관리자 계정은 역할에 지정된 권한을 사용합니다.')}</p>}
    </form>}
    {feedback && <p role="status" className={`notice ${feedback.tone}`}>{feedback.text}</p>}
  </dialog>;
}

export function PagePermissions({ pages, request }) {
  const [rules, setRules] = useState(null);
  const [page, setPage] = useState(pages[0].id);
  const [feature, setFeature] = useState('');
  const [grades, setGrades] = useState([]);
  const [feedback, setFeedback] = useState('');
  const [saving, setSaving] = useState(false);
  const selectedKey = feature ? `${page}.${feature}` : page;
  const features = [['', '페이지 보기'], ...(featuresByPage[page] ?? [])];

  useEffect(() => {
    let current = true;
    request().then(data => { if (current) { setRules(data); setGrades(data[pages[0].id]); } })
      .catch(error => { if (current) setFeedback(error.message); });
    return () => { current = false; };
  }, [request, pages]);

  function select(nextPage, nextFeature = '') {
    setPage(nextPage);
    setFeature(nextFeature);
    setGrades(rules[nextFeature ? `${nextPage}.${nextFeature}` : nextPage]);
    setFeedback('');
  }

  async function save(event) {
    event.preventDefault();
    setSaving(true);
    setFeedback('');
    try {
      const saved = await request('/' + selectedKey, { method: 'PUT', body: { grades } });
      setRules(previous => ({ ...previous, [selectedKey]: saved }));
      setGrades(saved);
      setFeedback(t('권한 설정을 저장했습니다.'));
    } catch (error) {
      setFeedback(error.message);
    } finally {
      setSaving(false);
    }
  }

  if (!rules) return <p role="status">{feedback || t('권한 설정을 불러오는 중입니다.')}</p>;

  return <div className="permission-layout">
    <nav className="panel permission-menu" aria-label={t('사용자 페이지')}>
      {pages.map(({ id, name, icon: Icon }) => <button type="button" key={id} disabled={saving}
        aria-current={id === page ? 'true' : undefined} onClick={() => select(id)}><Icon size={16} />{t(name)}</button>)}
    </nav>
    <nav className="panel permission-menu" aria-label={t('페이지 기능')}>
      {features.map(([id, name]) => <button type="button" key={id} disabled={saving}
        aria-current={id === feature ? 'true' : undefined} onClick={() => select(page, id)}>{t(name)}</button>)}
    </nav>
    <form className="panel permission-editor" onSubmit={save}>
      <h2>{t(features.find(([id]) => id === feature)[1])}</h2>
      <fieldset disabled={saving}>
        <legend>{t('허용할 권한 등급')}</legend>
        {[1, 2, 3, 4, 5].map(grade => <label key={grade}>
          <input type="checkbox" checked={grades.includes(grade)} onChange={event =>
            setGrades(event.target.checked ? [...grades, grade] : grades.filter(value => value !== grade))} />
          {tf('{n}등급', { n: grade })}
        </label>)}
      </fieldset>
      <p className="muted">{t('모든 등급을 해제하면 이 항목이 사용자에게 숨겨집니다.')}</p>
      <button className="primary" disabled={saving}>{saving ? t('저장 중…') : t('저장')}</button>
      {feedback && <p role="status">{feedback}</p>}
    </form>
  </div>;
}
