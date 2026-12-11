// Toast notification system
import { useState, useCallback } from 'react';

let _toastSeq = 0;

export function useToast() {
  const [toasts, setToasts] = useState([]);
  const toast = useCallback((msg, type = 'success') => {
    const id = `${Date.now()}-${++_toastSeq}`;
    setToasts(t => [...t, { id, msg, type }]);
    setTimeout(() => setToasts(t => t.filter(x => x.id !== id)), 3500);
  }, []);
  return { toasts, toast };
}

export function ToastContainer({ toasts }) {
  const getBg = (type) => {
    if (type === 'error') return '#ef4444';
    if (type === 'warn' || type === 'warning') return '#f59e0b';
    if (type === 'info') return '#2563eb';
    return '#10b981';
  };
  const getIcon = (type) => {
    if (type === 'error') return '❌';
    if (type === 'warn' || type === 'warning') return '⚠️';
    if (type === 'info') return 'ℹ️';
    return '✅';
  };
  return (
    <div style={{ position: 'fixed', bottom: 24, right: 24, zIndex: 9999, display: 'flex', flexDirection: 'column', gap: 10 }}>
      {toasts.map(t => (
        <div key={t.id} style={{
          background: getBg(t.type),
          color: '#fff', padding: '12px 20px', borderRadius: 10, fontWeight: 600,
          fontSize: 14, boxShadow: '0 4px 20px rgba(0,0,0,0.15)',
          animation: 'slideIn 0.3s ease'
        }}>
          {getIcon(t.type)} {typeof t.msg === 'string' ? t.msg : JSON.stringify(t.msg)}
        </div>
      ))}
    </div>
  );
}
