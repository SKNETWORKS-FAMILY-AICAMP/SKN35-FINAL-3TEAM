// 앱 틀: 왼쪽 묶음 메뉴 + 위쪽 경로·계정 줄. 메뉴는 접어서 아이콘만 남길 수 있다 (이 브라우저에만 기억).
import React, { useState } from 'react';
import { Bell, ChevronRight, ChevronsUpDown, LogOut, Moon, PanelLeftClose, PanelLeftOpen, Sun } from 'lucide-react';
import { roleText } from '../lib/format';
import { PageBoundary } from '../ui';

const NAV_KEY = 'argus-v2.nav-collapsed';

function readCollapsed() {
  try { return localStorage.getItem(NAV_KEY) === '1'; } catch { return false; }
}

function Account({ me, session, user, users, setUser, busy }) {
  const name = me?.attributes?.name ?? user;
  const detail = me ? [roleText(me.roles), me.attributes?.position, me.attributes?.dept_id !== undefined && `부서 ${me.attributes.dept_id}`]
    .filter(Boolean).join(' · ') : user;
  if (session) return <div className="account">
    <span className="avatar" aria-hidden="true">{name.charAt(0)}</span>
    <span className="account-text"><strong>{name}</strong><small>{detail}</small></span>
    <button type="button" className="btn btn-icon btn-ghost btn-sm" disabled={busy} onClick={session.logout} aria-label="로그아웃" title="로그아웃"><LogOut size={16} /></button>
  </div>;
  // 개발 모드: 서버의 dev 사용자 중에서 고른다 (AUTH_MODE=dev)
  return <label className="account switcher" title="개발용 사용자 바꾸기">
    <span className="avatar" aria-hidden="true">{name.charAt(0)}</span>
    <span className="account-text"><strong>{name}<span className="dev-tag">DEV</span></strong><small>{detail}</small></span>
    <ChevronsUpDown size={15} className="account-chev" aria-hidden="true" />
    <select aria-label="개발용 사용자" disabled={busy} value={user} onChange={event => setUser(event.target.value)}>
      {(users.length ? users : [{ user_id: user, roles: [] }]).map(item => <option key={item.user_id} value={item.user_id}>
        {item.attributes?.name ? `${item.attributes.name} (${item.user_id})` : item.user_id} · {roleText(item.roles)}{item.attributes?.dept_id !== undefined ? ` · 부서 ${item.attributes.dept_id}` : ''}
      </option>)}
    </select>
  </label>;
}

const COUNT_LABEL = { inbox: '안 읽은 알림', shares: '처리할 공유 요청', 'admin-shares': '처리할 공유 요청' };

export default function Shell({ groups, route, page, isAdmin, unread, shareTodo = 0, showInbox, theme, setTheme, me, session, user, users, setUser, busy, extra, children, contentClass = '' }) {
  const [collapsed, setCollapsed] = useState(readCollapsed);
  function toggle() {
    setCollapsed(previous => {
      try { localStorage.setItem(NAV_KEY, previous ? '0' : '1'); } catch { /* 저장 못 해도 화면은 바뀜 */ }
      return !previous;
    });
  }
  const dark = theme === 'dark';
  // 메뉴 옆 숫자: 안 읽은 알림, 내가 처리할 공유 요청
  const counts = { inbox: showInbox ? unread : 0, shares: shareTodo, 'admin-shares': shareTodo };

  return <div className={'app' + (collapsed ? ' nav-collapsed' : '')}>
    <aside className="sidebar">
      <div className="sidebar-brand">
        <a href={isAdmin ? '#admin-home' : '#chat'} className="brand" aria-label="Agent Argus 처음 화면">
          <span className="brand-text"><strong>Agent Argus</strong><small>{isAdmin ? '관리자 콘솔' : '사내 업무 에이전트'}</small></span>
        </a>
        <button type="button" className="btn btn-icon btn-ghost btn-sm sidebar-toggle" onClick={toggle} aria-expanded={!collapsed}
          aria-label={collapsed ? '메뉴 펼치기' : '메뉴 접기'} title={collapsed ? '메뉴 펼치기' : '메뉴 접기'}>
          {collapsed ? <PanelLeftOpen size={17} /> : <PanelLeftClose size={17} />}
        </button>
      </div>
      <nav className="sidebar-nav" aria-label={isAdmin ? '관리자 메뉴' : '사용자 메뉴'}>
        {groups.map(group => <div key={group.title} className="nav-group">
          <p className="nav-group-title">{group.title}</p>
          {group.items.map(({ id, name, icon: Icon }) => <a key={id} href={'#' + id} className="nav-item"
            aria-current={page === id ? 'page' : undefined} title={collapsed ? name : undefined}>
            <Icon size={18} aria-hidden="true" /><span className="nav-label">{name}</span>
            {(counts[id] ?? 0) > 0 && <span className="nav-count" aria-label={`${COUNT_LABEL[id]} ${counts[id]}개`}>{counts[id] > 99 ? '99+' : counts[id]}</span>}
          </a>)}
        </div>)}
      </nav>
      {extra}
      <div className="sidebar-foot">
        <Account me={me} session={session} user={user} users={users} setUser={setUser} busy={busy} />
      </div>
    </aside>
    <div className="main">
      <header className="topbar">
        <nav className="crumbs" aria-label="현재 위치">
          {route ? <><span>{route.group}</span><ChevronRight size={14} aria-hidden="true" /><strong>{route.name}</strong></> : <strong>Agent Argus</strong>}
        </nav>
        <div className="topbar-actions">
          {showInbox && <a href="#inbox" className="btn btn-icon btn-ghost topbar-bell" aria-label={unread ? `알림함, 안 읽은 알림 ${unread}개` : '알림함'} title="알림함">
            <Bell size={18} />{unread > 0 && <span className="bell-dot" aria-hidden="true" />}
          </a>}
          <button type="button" className="btn btn-icon btn-ghost" onClick={() => setTheme(dark ? 'light' : 'dark')}
            aria-label={dark ? '라이트 모드로' : '다크 모드로'} title={dark ? '라이트 모드로' : '다크 모드로'}>
            {dark ? <Sun size={18} /> : <Moon size={18} />}
          </button>
          {me && <span className="topbar-user"><span className="avatar sm" aria-hidden="true">{(me.attributes?.name ?? me.user_id).charAt(0)}</span>
            <span>{me.attributes?.name ?? me.user_id}<small>{roleText(me.roles)}</small></span></span>}
        </div>
      </header>
      <main className={'content ' + contentClass} id="main"><PageBoundary key={page}>{children}</PageBoundary></main>
    </div>
  </div>;
}
