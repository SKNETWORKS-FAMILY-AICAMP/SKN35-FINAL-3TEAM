import React, { useState } from 'react';
import { MembersPage } from './members';
import { PagePermissions } from './page-permissions';
import { t } from './i18n';

const tabs = [
  { id: 'profile', title: '구성원 정보 변경' },
  { id: 'page', title: '페이지 기능 권한 설정' },
];

export function AdminManagement({ pages, membersRequest, permissionsRequest, loadDepartments }) {
  const [current, setCurrent] = useState(tabs[0].id);

  function moveFocus(event, index) {
    const next = {
      ArrowRight: (index + 1) % tabs.length,
      ArrowLeft: (index + tabs.length - 1) % tabs.length,
      Home: 0,
      End: tabs.length - 1,
    }[event.key];
    if (next === undefined) return;
    event.preventDefault();
    setCurrent(tabs[next].id);
    event.currentTarget.parentElement.children[next].focus();
  }

  return <div className="admin-management-section">
    <div className="admin-management-tabs" role="tablist" aria-label={t('관리 항목')}>
      {tabs.map(({ id, title }, index) => <button type="button" key={id} id={`management-tab-${id}`}
        role="tab" aria-selected={current === id} aria-controls="management-panel"
        tabIndex={current === id ? 0 : -1} onClick={() => setCurrent(id)} onKeyDown={event => moveFocus(event, index)}>
        {t(title)}
      </button>)}
    </div>
    <section id="management-panel" role="tabpanel" aria-labelledby={`management-tab-${current}`}>
      {current === 'page'
        ? <div className="panel permission-section"><PagePermissions pages={pages} request={permissionsRequest} /></div>
        : <MembersPage key={current} mode={current} pages={pages} request={membersRequest} loadDepartments={loadDepartments} />}
    </section>
  </div>;
}
