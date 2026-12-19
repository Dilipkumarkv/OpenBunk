import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { useToast } from '../components/toastContext'
import { useAuth } from '../components/authContext'
import { ApiAuthError, ApiOfflineError, getJson, request } from '../lib/api'
import { STATION } from '../config/station'

interface ApiEmployee {
  id: string
  code: string
  name: string
  role: string
}

export default function Settings() {
  const toast = useToast()
  const { session, online, logout, recheckConnection } = useAuth()
  const [exportPin, setExportPin] = useState('')
  const [exporting, setExporting] = useState(false)

  const [employees, setEmployees] = useState<ApiEmployee[] | null>(null)
  const [employeesError, setEmployeesError] = useState<string | null>(null)
  const [pinTarget, setPinTarget] = useState('')
  const [newPin, setNewPin] = useState('')
  const [ownPin, setOwnPin] = useState('')
  const [resettingPin, setResettingPin] = useState(false)

  const isOwner = session?.employee.role === 'owner'

  useEffect(() => {
    if (!session || session.employee.role !== 'owner') return
    let cancelled = false
    ;(async () => {
      try {
        const list = await getJson<ApiEmployee[]>('/api/v1/employees')
        if (!cancelled) {
          setEmployees(list)
          setEmployeesError(null)
        }
      } catch (error) {
        if (!cancelled) {
          setEmployeesError(
            error instanceof ApiOfflineError
              ? 'Backend not reachable — staff list unavailable.'
              : 'Could not load the staff list.',
          )
        }
      }
    })()
    return () => {
      cancelled = true
    }
  }, [session])

  const resetEmployeePin = async () => {
    if (!pinTarget) {
      toast('Choose a staff member first.')
      return
    }
    if (newPin.length < 6 || !/^\d+$/.test(newPin)) {
      toast('The new PIN must be 6+ digits (digits only).')
      return
    }
    if (ownPin.length < 6) {
      toast('Enter your own 6+ digit PIN to authorize the reset.')
      return
    }
    setResettingPin(true)
    try {
      // Re-auth request: never refresh the session on 401 (that means a wrong PIN).
      const response = await request(
        `/api/v1/employees/${pinTarget}/pin`,
        {
          method: 'POST',
          headers: { 'X-Reauth-Pin': ownPin },
          body: JSON.stringify({ pin: newPin }),
        },
        { retryAuth: false },
      )
      if (response.status === 204) {
        const self = pinTarget === session?.employee.id
        toast(
          self
            ? 'PIN changed. All your sessions were signed out — sign in again with the new PIN.'
            : 'PIN reset. That staff member was signed out everywhere and any lockout was cleared.',
        )
        setNewPin('')
        setOwnPin('')
        if (self) await logout()
        return
      }
      if (response.status === 401) toast('PIN rejected or re-auth locked. Nothing was changed.')
      else if (response.status === 403) toast('Only an owner can reset PINs.')
      else if (response.status === 400) toast('The new PIN must differ from the current one.')
      else if (response.status === 409) toast('That employee is offboarded.')
      else if (response.status === 422) toast('The new PIN must be 6+ digits (digits only).')
      else if (response.status === 429) toast('Too many attempts. Wait and try again.')
      else toast(`PIN reset failed (${response.status}).`)
    } catch (error) {
      if (error instanceof ApiAuthError) toast('Session expired — sign in again.')
      else if (error instanceof ApiOfflineError)
        toast('Backend not reachable — nothing was changed.')
      else toast('PIN reset failed — nothing was changed.')
    } finally {
      setResettingPin(false)
    }
  }

  const downloadExport = async () => {
    if (!session) {
      toast('Sign in as owner to export station data.')
      return
    }
    setExporting(true)
    try {
      const response = await request('/api/v1/export', {
        headers: { 'X-Reauth-Pin': exportPin },
      })
      if (response.status === 403) {
        toast('Export requires the owner role.')
        return
      }
      if (response.status === 401) {
        toast('PIN rejected — export aborted.')
        return
      }
      if (!response.ok) {
        toast(`Export failed (${response.status}).`)
        return
      }
      const blob = await response.blob()
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = 'deepbnk-export.json'
      a.click()
      URL.revokeObjectURL(url)
      toast('Station export downloaded (deepbnk-export.json).')
    } catch {
      toast('Backend not reachable — export not possible.')
    } finally {
      setExporting(false)
    }
  }

  return (
    <>
      <div className="heading">
        <div>
          <h1>Station settings</h1>
          <div className="sub">Configure this single station.</div>
        </div>
      </div>

      <div className="card">
        <div className="cardhead">
          <h3>Connection</h3>
          <span className={session ? 'pill green' : online ? 'pill blue' : 'pill amber'}>
            {session ? 'Connected' : online ? 'API online' : 'Offline'}
          </span>
        </div>
        <div className="kpirow">
          <div className="kpi">
            <span>Backend</span>
            <b>{online ? 'Reachable' : 'Not reachable'}</b>
          </div>
          <div className="kpi">
            <span>Signed in</span>
            <b>
              {session
                ? `${session.employee.name} (${session.employee.role})`
                : 'No — not signed in'}
            </b>
          </div>
          <div className="kpi">
            <span>Station</span>
            <b>
              {session
                ? `${session.station.code} · ${session.station.name}`
                : `${STATION.code} · ${STATION.name}`}
            </b>
          </div>
        </div>
        <div className="formactions" style={{ marginTop: 14 }}>
          <button className="btn" onClick={() => void recheckConnection()}>
            Re-check connection
          </button>
          {session ? (
            <button className="btn" onClick={() => void logout()}>
              Sign out
            </button>
          ) : (
            <Link to="/login" className="btn primary">
              Sign in
            </Link>
          )}
        </div>
      </div>

      <div className="card" style={{ marginTop: 16 }}>
        <div className="cardhead">
          <h3>Station profile</h3>
          <span className="pill blue">Single station</span>
        </div>
        <div className="formgrid">
          <div className="field">
            <label htmlFor="station-name">Station name</label>
            <input id="station-name" defaultValue={session?.station.name ?? STATION.name} />
          </div>
          <div className="field">
            <label htmlFor="station-code">Station code</label>
            <input id="station-code" defaultValue={session?.station.code ?? STATION.code} />
          </div>
          <div className="field">
            <label htmlFor="address">Address</label>
            <input id="address" defaultValue={STATION.address} />
          </div>
          <div className="field">
            <label htmlFor="timezone">Timezone</label>
            <select id="timezone" defaultValue="ist">
              <option value="ist">Asia/Kolkata (IST)</option>
            </select>
          </div>
          <div className="field">
            <label htmlFor="currency">Currency</label>
            <select id="currency" defaultValue="inr">
              <option value="inr">INR — Indian Rupee</option>
            </select>
          </div>
          <div className="field">
            <label htmlFor="business-day">Business day starts</label>
            <select id="business-day" defaultValue="0600">
              <option value="0600">06:00 AM</option>
              <option value="0000">12:00 AM</option>
            </select>
          </div>
        </div>
        <div className="formactions">
          <button
            className="btn primary"
            onClick={() => toast('Station profile editing is not available yet.')}
          >
            Save settings
          </button>
        </div>
      </div>

      <div className="card" style={{ marginTop: 16 }}>
        <div className="cardhead">
          <h3>Data & backup</h3>
          <span className="small">Owner-only action</span>
        </div>
        <p className="small">
          Download a complete JSON export of this station (no credentials included). Requires the
          owner role and your PIN to re-authenticate.
        </p>
        <div className="formactions" style={{ alignItems: 'center' }}>
          <input
            aria-label="PIN to confirm export"
            type="password"
            placeholder="PIN"
            value={exportPin}
            onChange={(event) => setExportPin(event.target.value)}
            style={{ maxWidth: 140, border: '1px solid #dce4ef', borderRadius: 8, padding: 10 }}
          />
          <button
            className="btn"
            onClick={() => void downloadExport()}
            disabled={exporting || exportPin.length < 6}
          >
            {exporting ? 'Exporting…' : '⇩ Download station export'}
          </button>
        </div>
      </div>

      {isOwner && (
        <div className="card" style={{ marginTop: 16 }}>
          <div className="cardhead">
            <h3>Team access</h3>
            <span className="pill blue">Owner only</span>
          </div>
          <p className="small">
            Reset a staff member&apos;s PIN (account recovery). Their sessions are signed out
            immediately and any login lockout is cleared. Resetting your own PIN signs you out
            everywhere.
          </p>
          {employeesError && <div className="field-error">{employeesError}</div>}
          <div className="formgrid">
            <div className="field">
              <label htmlFor="pin-target">Staff member</label>
              <select
                id="pin-target"
                value={pinTarget}
                onChange={(event) => setPinTarget(event.target.value)}
              >
                <option value="">Select…</option>
                {(employees ?? []).map((staff) => (
                  <option key={staff.id} value={staff.id}>
                    {staff.code} · {staff.name} ({staff.role})
                  </option>
                ))}
              </select>
            </div>
            <div className="field">
              <label htmlFor="pin-new">New PIN (6+ digits)</label>
              <input
                id="pin-new"
                type="password"
                inputMode="numeric"
                autoComplete="new-password"
                value={newPin}
                onChange={(event) => setNewPin(event.target.value)}
              />
            </div>
            <div className="field">
              <label htmlFor="pin-own">Your PIN (to authorize)</label>
              <input
                id="pin-own"
                type="password"
                inputMode="numeric"
                autoComplete="current-password"
                value={ownPin}
                onChange={(event) => setOwnPin(event.target.value)}
              />
            </div>
          </div>
          <div className="formactions">
            <button className="btn" onClick={() => void resetEmployeePin()} disabled={resettingPin}>
              {resettingPin ? 'Resetting…' : 'Reset PIN'}
            </button>
          </div>
        </div>
      )}

      <div className="card" style={{ marginTop: 16 }}>
        <div className="cardhead">
          <h3>System & data</h3>
        </div>
        <div className="kpirow">
          <div className="kpi">
            <span>Version</span>
            <b>0.7 · Station operations</b>
          </div>
          <div className="kpi">
            <span>Environment</span>
            <b>{online ? 'Backend reachable' : 'Offline'}</b>
          </div>
          <div className="kpi">
            <span>Persistence</span>
            <b>{session ? 'Connected' : 'Not connected'}</b>
          </div>
        </div>
        <p className="small" style={{ marginTop: 14 }}>
          Still required before real data: staging restore drill, HTTPS/WAF, Android and
          screen-reader checks, operator UAT and owner approval. See docs/security-checklist.md —
          not yet cleared for real data.
        </p>
      </div>
    </>
  )
}
