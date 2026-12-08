// 화면 공통 부품. 모양은 styles/ui.css (.btn, .input 같은 기본 클래스는 그대로 쓴다)
import React, { useEffect, useRef } from 'react';
import { CircleAlert, Inbox, LoaderCircle, RotateCw, Search, X } from 'lucide-react';

export function Badge({ tone = '', children, title }) {
  return <span className={'badge' + (tone ? ' ' + tone : '')} title={title}>{children}</span>;
}

export function Spinner({ size = 16 }) {
  return <LoaderCircle size={size} className="spin" aria-hidden="true" />;
}

export function PageHeader({ title, description, actions, children }) {
  return <header className="page-header">
    <div className="page-header-text">
      <h1>{title}</h1>
      {description && <p>{description}</p>}
    </div>
    {actions && <div className="page-header-actions">{actions}</div>}
    {children}
  </header>;
}

// 밑줄 탭 (count 가 있으면 숫자 배지)
export function Tabs({ items, value, onChange, label, size = '' }) {
  return <div className={'tabs ' + size} role="tablist" aria-label={label}>
    {items.map(item => <button key={item.key} type="button" role="tab" aria-selected={value === item.key}
      className="tab" onClick={() => onChange(item.key)} disabled={item.disabled}>
      {item.icon && <item.icon size={15} aria-hidden="true" />}{item.label}
      {item.count !== undefined && <span className="tab-count">{item.count}</span>}
    </button>)}
  </div>;
}

// 알약 모양 선택 (작은 필터)
export function Segmented({ items, value, onChange, label }) {
  return <div className="segmented" role="group" aria-label={label}>
    {items.map(item => <button key={item.key} type="button" aria-pressed={value === item.key} onClick={() => onChange(item.key)}>
      {item.label}{item.count !== undefined && <span>{item.count}</span>}
    </button>)}
  </div>;
}

export function Switch({ checked, onChange, disabled, label, busy }) {
  return <button type="button" role="switch" aria-checked={checked} aria-label={label} disabled={disabled}
    className={'switch' + (checked ? ' on' : '') + (busy ? ' busy' : '')} onClick={() => onChange(!checked)}>
    <span className="switch-thumb" />
  </button>;
}

export function SearchInput({ value, onChange, placeholder, label, autoFocus, className = '' }) {
  return <label className={'search-input ' + className}>
    <Search size={16} aria-hidden="true" />
    <input type="search" aria-label={label ?? placeholder} placeholder={placeholder} value={value} autoFocus={autoFocus}
      onChange={event => onChange(event.target.value)} />
    {value && <button type="button" className="search-clear" aria-label="검색어 지우기" onClick={() => onChange('')}><X size={14} /></button>}
  </label>;
}

export function Field({ label, hint, children, className = '', required }) {
  return <label className={'field ' + className}>
    <span className="field-label">{label}{required && <i aria-hidden="true"> *</i>}</span>
    {children}
    {hint && <span className="field-hint">{hint}</span>}
  </label>;
}

export function EmptyState({ icon: Icon = Inbox, title, description, action, compact }) {
  return <div className={'empty-state' + (compact ? ' compact' : '')}>
    <span className="empty-icon"><Icon size={compact ? 18 : 22} aria-hidden="true" /></span>
    <strong>{title}</strong>
    {description && <p>{description}</p>}
    {action}
  </div>;
}

export function Loading({ text = '불러오는 중입니다.', rows = 3 }) {
  return <div className="loading" role="status" aria-label={text}>
    {Array.from({ length: rows }, (_, index) => <span key={index} className="skeleton" style={{ width: `${92 - index * 14}%` }} />)}
    <span className="sr-only">{text}</span>
  </div>;
}

export function ErrorState({ message, onRetry }) {
  return <div className="error-state" role="alert">
    <CircleAlert size={18} aria-hidden="true" />
    <span>{message}</span>
    {onRetry && <button type="button" className="btn btn-sm" onClick={onRetry}><RotateCw size={14} />다시 불러오기</button>}
  </div>;
}

// 한 화면이 그리다 실패해도 메뉴·상단 막대는 남긴다 (페이지를 옮기면 key 가 바뀌어 다시 시도)
export class PageBoundary extends React.Component {
  state = { error: null };
  static getDerivedStateFromError(error) { return { error }; }
  componentDidCatch(error) { console.error(error); }
  render() {
    if (!this.state.error) return this.props.children;
    return <div className="page"><ErrorState message={'화면을 그리지 못했습니다. ' + (this.state.error.message || '')}
      onRetry={() => this.setState({ error: null })} /></div>;
  }
}

export function Notice({ tone = 'info', icon: Icon = CircleAlert, children, action }) {
  return <div className={'notice ' + tone} role={tone === 'error' ? 'alert' : 'status'}>
    <Icon size={16} aria-hidden="true" /><div className="notice-body">{children}</div>{action}
  </div>;
}

// 오른쪽에서 열리는 상세 창 (<dialog> 라서 포커스가 안에 갇히고 Esc 로 닫힌다)
export function Drawer({ title, subtitle, onClose, children, footer, width = 640, busy = false, label }) {
  const ref = useRef(null);
  useEffect(() => {
    const element = ref.current;
    element.showModal();
    return () => { if (element.open) element.close(); };
  }, []);
  return <dialog ref={ref} className="drawer" style={{ '--drawer-width': width + 'px' }} aria-label={label ?? title}
    onCancel={event => { event.preventDefault(); if (!busy) onClose(); }}
    onMouseDown={event => { if (event.target === ref.current && !busy) onClose(); }}>
    <div className="drawer-panel">
      <header className="drawer-header">
        <div className="drawer-title"><h2>{title}</h2>{subtitle && <p>{subtitle}</p>}</div>
        <button type="button" className="btn btn-icon btn-ghost" onClick={onClose} disabled={busy} aria-label="닫기"><X size={18} /></button>
      </header>
      <div className="drawer-body">{children}</div>
      {footer && <footer className="drawer-footer">{footer}</footer>}
    </div>
  </dialog>;
}

export function Modal({ title, onClose, children, footer, width = 440, busy = false }) {
  const ref = useRef(null);
  useEffect(() => {
    const element = ref.current;
    element.showModal();
    return () => { if (element.open) element.close(); };
  }, []);
  return <dialog ref={ref} className="modal" style={{ '--modal-width': width + 'px' }} aria-label={title}
    onCancel={event => { event.preventDefault(); if (!busy) onClose(); }}
    onMouseDown={event => { if (event.target === ref.current && !busy) onClose(); }}>
    <div className="modal-panel">
      <header className="modal-header"><h2>{title}</h2>
        <button type="button" className="btn btn-icon btn-ghost" onClick={onClose} disabled={busy} aria-label="닫기"><X size={18} /></button>
      </header>
      <div className="modal-body">{children}</div>
      {footer && <footer className="modal-footer">{footer}</footer>}
    </div>
  </dialog>;
}

// 표: 머리글 + 본문. 빈 목록은 한 줄 안내
export function DataTable({ columns, rows, empty = '표시할 항목이 없습니다.', label, className = '' }) {
  return <div className={'table-wrap ' + className}>
    <table className="table" aria-label={label}>
      <thead><tr>{columns.map(column => <th key={column.key} scope="col" style={{ width: column.width, textAlign: column.align }}>{column.title}</th>)}</tr></thead>
      <tbody>
        {rows.length ? rows : <tr><td colSpan={columns.length} className="table-empty">{empty}</td></tr>}
      </tbody>
    </table>
  </div>;
}

export function Stat({ icon: Icon, label, value, detail, tone = '' }) {
  return <article className={'stat ' + tone}>
    <div className="stat-label">{Icon && <span className="stat-icon"><Icon size={16} aria-hidden="true" /></span>}{label}</div>
    <strong className="stat-value" title={typeof value === 'string' ? value : undefined}>{value}</strong>
    {detail && <p className="stat-detail">{detail}</p>}
  </article>;
}
