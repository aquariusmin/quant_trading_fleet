import React, { useState, useEffect } from 'react';

interface Setting {
  id: number;
  key: string;
  value: string;
  description: string;
}

const Settings: React.FC = () => {
  const [settings, setSettings] = useState<Setting[]>([]);
  const [loading, setLoading] = useState(true);
  const [saveStatus, setSaveStatus] = useState<Record<string, { state: 'idle' | 'saving' | 'saved' | 'error'; message?: string }>>({});
  const [testStatus, setTestStatus] = useState<'idle' | 'sending' | 'sent' | 'error'>('idle');

  const sendDiscordTest = async () => {
    setTestStatus('sending');
    try {
      const res = await fetch('/api/settings/discord/test', { method: 'POST' });
      if (res.ok) {
        setTestStatus('sent');
        setTimeout(() => setTestStatus('idle'), 3000);
      } else {
        setTestStatus('error');
        setTimeout(() => setTestStatus('idle'), 4000);
      }
    } catch (error) {
      console.error('Error sending Discord test:', error);
      setTestStatus('error');
      setTimeout(() => setTestStatus('idle'), 4000);
    }
  };

  const fetchSettings = async () => {
    try {
      const res = await fetch('/api/settings/');
      const data = await res.json();
      setSettings(data);
    } catch (error) {
      console.error('Error fetching settings:', error);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    fetchSettings();
  }, []);

  const updateSetting = async (key: string, value: string) => {
    const trimmedVal = value.trim();
    let isValid = true;
    let errorMsg = '';

    // Frontend Input Validation
    if (key === 'SHORT_TERM_K') {
      const kVal = parseFloat(trimmedVal);
      if (isNaN(kVal) || kVal < 0 || kVal > 1) {
        isValid = false;
        errorMsg = 'Must be a number between 0 and 1';
      }
    } else if (key.startsWith('INVESTMENT_')) {
      const investVal = parseFloat(trimmedVal);
      if (isNaN(investVal) || investVal < 0) {
        isValid = false;
        errorMsg = 'Must be a positive number';
      }
    } else if (key === 'LONG_TERM_LOOKBACK_DAYS') {
      const lookback = parseInt(trimmedVal, 10);
      if (isNaN(lookback) || lookback <= 0) {
        isValid = false;
        errorMsg = 'Must be a positive integer';
      }
    }

    if (!isValid) {
      setSaveStatus(prev => ({ ...prev, [key]: { state: 'error', message: errorMsg } }));
      return;
    }

    // Set saving status
    setSaveStatus(prev => ({ ...prev, [key]: { state: 'saving' } }));
    try {
      const res = await fetch(`/api/settings/${key}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ value: trimmedVal })
      });
      
      if (res.ok) {
        setSaveStatus(prev => ({ ...prev, [key]: { state: 'saved' } }));
        // Reset saved status to idle after 3 seconds
        setTimeout(() => {
          setSaveStatus(prev => {
            if (prev[key]?.state === 'saved') {
              return { ...prev, [key]: { state: 'idle' } };
            }
            return prev;
          });
        }, 3000);
      } else {
        setSaveStatus(prev => ({ ...prev, [key]: { state: 'error', message: 'Failed to update' } }));
      }
    } catch (error) {
      console.error('Error updating setting:', error);
      setSaveStatus(prev => ({ ...prev, [key]: { state: 'error', message: 'Network error' } }));
    }
  };

  if (loading) return <div className="loading">Loading settings...</div>;

  return (
    <div className="card">
      <div className="settings-header">
        <h2 className="card-title">
          <span className="icon">⚙️</span> Strategy & API Settings
        </h2>
        <button
          className="discord-test-btn"
          onClick={sendDiscordTest}
          disabled={testStatus === 'sending'}
        >
          {testStatus === 'sending' && 'Sending…'}
          {testStatus === 'sent' && '✓ Alert Sent'}
          {testStatus === 'error' && '✗ Check Webhook'}
          {testStatus === 'idle' && '🔔 Send Test Discord Alert'}
        </button>
      </div>
      <div className="settings-list">
        {settings.map(s => {
          const status = saveStatus[s.key] || { state: 'idle' };
          return (
            <div key={s.id} className="setting-item">
              <div className="setting-info">
                <label><strong>{s.key}</strong></label>
                <p className="setting-desc">{s.description}</p>
              </div>
              <div className="setting-input-wrapper">
                <div className="setting-input">
                  <input 
                    type="text" 
                    defaultValue={s.value} 
                    onBlur={(e) => updateSetting(s.key, e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter') {
                        updateSetting(s.key, e.currentTarget.value);
                        e.currentTarget.blur();
                      }
                    }}
                  />
                </div>
                <div className="setting-status">
                  {status.state === 'saving' && <span className="status-saving">Saving...</span>}
                  {status.state === 'saved' && <span className="status-saved">✓ Saved</span>}
                  {status.state === 'error' && (
                    <span className="status-error" title={status.message}>
                      ✗ {status.message || 'Error'}
                    </span>
                  )}
                </div>
              </div>
            </div>
          );
        })}
      </div>
      <style>{`
        .settings-header {
          display: flex; justify-content: space-between; align-items: center;
          flex-wrap: wrap; gap: 1rem; margin-bottom: 1.25rem;
        }
        .discord-test-btn {
          background: rgba(88, 101, 242, 0.15);
          border: 1px solid rgba(88, 101, 242, 0.5);
          color: #aab3ff;
          font-weight: 600; font-size: 0.82rem;
          padding: 0.6rem 1.1rem; border-radius: var(--border-radius);
          cursor: pointer; transition: background-color 0.25s, border-color 0.25s;
          white-space: nowrap;
        }
        .discord-test-btn:hover:not(:disabled) {
          background: rgba(88, 101, 242, 0.28);
          border-color: rgba(88, 101, 242, 0.8);
        }
        .discord-test-btn:disabled { opacity: 0.6; cursor: default; }
        .settings-list { display: flex; flex-direction: column; gap: 0.95rem; }
        .setting-item {
          display: flex; justify-content: space-between; align-items: center; gap: 2rem;
          background: rgba(255, 255, 255, 0.015); border: 1px solid var(--glass-border);
          border-radius: var(--border-radius); padding: 1.35rem 1.5rem; transition: border-color 0.3s, background-color 0.3s;
        }
        .setting-item:hover { 
          border-color: var(--glass-border-hover); 
          background: rgba(255, 255, 255, 0.025); 
        }
        .setting-info { flex: 1; }
        .setting-info label strong { font-family: var(--mono); font-size: 0.95rem; color: var(--text-main); }
        .setting-desc { font-size: 0.82rem; color: var(--text-muted); margin-top: 0.4rem; }
        
        .setting-input-wrapper { display: flex; flex-direction: column; align-items: flex-end; gap: 0.45rem; }
        .setting-input input { 
          width: 220px; 
          text-align: right; 
          font-family: var(--mono);
          font-weight: 500;
        }
        
        .setting-status { 
          font-size: 0.72rem; 
          font-weight: 700; 
          min-height: 1.1rem;
          text-transform: uppercase;
          letter-spacing: 0.04em;
        }
        .status-saving { color: var(--text-muted); }
        .status-saved { color: var(--success-color); animation: fadeIn 0.25s ease-out; }
        .status-error { color: var(--danger-color); animation: shake 0.35s ease-in-out; }
        
        @keyframes fadeIn { 
          from { opacity: 0; transform: translateY(-3px); } 
          to { opacity: 1; transform: translateY(0); } 
        }
        @keyframes shake {
          0%, 100% { transform: translateX(0); }
          20%, 60% { transform: translateX(-4px); }
          40%, 80% { transform: translateX(4px); }
        }
      `}</style>
    </div>
  );
};

export default Settings;
