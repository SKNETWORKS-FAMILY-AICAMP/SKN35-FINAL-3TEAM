// 알림(토스트)과 확인 창. notify(text, tone) / await confirm({ title, body }) 로 쓴다.
import React, { createContext, useCallback, useContext, useMemo, useRef, useState } from 'react';
import { CircleAlert, CircleCheck, Info, X } from 'lucide-react';
import { Modal } from './index';

const ToastContext = createContext(() => {});
const ConfirmContext = createContext(async () => false);

const ICONS = { ok: CircleCheck, error: CircleAlert, info: Info };

export function FeedbackProvider({ children }) {
  const [toasts, setToasts] = useState([]);
  const [dialog, setDialog] = useState(null);
  const seq = useRef(0);

  const dismiss = useCallback(id => setToasts(list => list.filter(item => item.id !== id)), []);
  const notify = useCallback((text, tone = 'error') => {
    if (!text) return;
    const id = ++seq.current;
    setToasts(list => [...list.filter(item => item.text !== text).slice(-3), { id, text, tone }]);
    setTimeout(() => dismiss(id), tone === 'error' ? 7000 : 4000);
  }, [dismiss]);

  const confirm = useCallback(options => new Promise(resolve => {
    setDialog({ confirmLabel: '확인', ...options, resolve });
  }), []);

  function close(answer) {
    dialog?.resolve(answer);
    setDialog(null);
  }

  const value = useMemo(() => notify, [notify]);
  return <ToastContext.Provider value={value}>
    <ConfirmContext.Provider value={confirm}>
      {children}
      <div className="toast-stack" aria-live="polite">
        {toasts.map(toast => {
          const Icon = ICONS[toast.tone] ?? Info;
          return <div key={toast.id} className={'toast ' + toast.tone} role={toast.tone === 'error' ? 'alert' : 'status'}>
            <Icon size={17} aria-hidden="true" /><span>{toast.text}</span>
            <button type="button" aria-label="알림 닫기" onClick={() => dismiss(toast.id)}><X size={14} /></button>
          </div>;
        })}
      </div>
      {dialog && <Modal title={dialog.title} onClose={() => close(false)} footer={<>
        <button type="button" className="btn" onClick={() => close(false)}>취소</button>
        <button type="button" className={'btn ' + (dialog.danger ? 'btn-danger' : 'btn-primary')} autoFocus onClick={() => close(true)}>
          {dialog.confirmLabel}</button>
      </>}>
        {String(dialog.body ?? '').split('\n').map((line, index) => <p key={index} className="modal-text">{line}</p>)}
      </Modal>}
    </ConfirmContext.Provider>
  </ToastContext.Provider>;
}

export const useNotify = () => useContext(ToastContext);
export const useConfirm = () => useContext(ConfirmContext);
