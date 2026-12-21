import { useCallback, useEffect, useRef, useState } from 'react'
import { send } from './api'
import { ChecksSection, chf, ExtractedSection, FraudReportSection, OutcomeSection, ProposalSection } from './PipelineSections'
import type { PipelineClaim } from './PipelineSections'

// The handler desk (issue #84, package B3): the queue of the claims that wait for a person, and the
// case page with the decisions of a handler. The system never refuses a claim: a handler does, here.
type Row = {
  claim_id: string
  customer: string
  policy_number: string | null
  type: string | null
  claimed_amount: number | null
  status: string
  outcome: string | null
  score: number | null
  reasons: string[]
  opened_at: string | null
}
type Decision = { action: string; by: string; reason: string; amount: number | null; time: string; customer_reason?: string }
type Case = PipelineClaim & {
  id: string
  customer: { name: string }
  policy: { number: string; line_of_business: string } | null
  description: string | null
  incident_date: string | null
  claimed_amount: number | null
  cause: string | null
  status: string
  notice?: { key: string; question: string; why: string; answer: string | null }[]
  decisions: Decision[]
  investigation?: Investigation | null
  experts?: {
    id: string
    kind: string
    question: string
    asked_by: string
    report: { expert: string; finding: string; amount: number | null } | null
  }[]
  recovery?: {
    party: string
    reason: string
    opened_by: string
    status: string
    amount: number | null
    recovered: number | null
    closed_by: string | null
    close_reason: string
  } | null
  reserve?: number | null
  payment?: { amount: number; account: string; reference: string; time: string } | null
}
type Message = { role: string; text: string; time: string }
type Task = { id: string; text: string; codes: string[]; done: boolean; by: string | null; note: string }
type Investigation = {
  tasks: Task[]
  notes: { by: string; text: string; time: string }[]
  conclusion: { result: string; by: string; text: string; time: string } | null
}
type Earlier = { id: string; date: string; line: string; cause: string; amount: number; result: string; provider: string | null }
type History = {
  person: { name: string; account: string; phone: string; address: string } | null
  earlier_claims: Earlier[]
  links: { person: string; name: string; shared: string[]; claims: Earlier[] }[]
}

type DupField = { name: string; value: unknown; confidence: number; source: { page: number; snippet: string | null; box: number[] | null } }
type Finding = { level: string; reason: string; differs: string[]; earlier: { claim_id: string; name: string; same_customer: boolean; file_kept: boolean }; fields: DupField[]; earlier_fields: DupField[] }
type Duplicates = { status: string; notes: string[]; reference: number; low_confidence: number; documents: { document_id: string; name: string; document_type: string; notes: string[]; findings: Finding[] }[] }
const KIND: Record<string, [string, string]> = {
  exact: ['same file', 'pill-attention'],
  potential: ['possible same invoice', 'pill-attention'],
  insufficient: ['same number, not enough evidence', 'pill-idle'],
}
const notes = (list: string[]) => list.map((n) => <p className="muted" key={n}>{n}</p>)

// One cell of the comparison: the value, its confidence and its source; a doubtful value is marked.
function DupCell({ f, low }: { f?: DupField; low: number }) {
  if (!f) return <td className="muted">not read</td>
  const s = f.source
  const where = s.snippet ? `“${s.snippet}”` : `box ${s.box?.join(', ') ?? ''}`
  return (
    <td>
      {`${String(f.value)} · confidence ${f.confidence} · page ${s.page} · ${where}`} {f.confidence < low && <span className="pill pill-warn">uncertain</span>}
    </td>
  )
}

// Documents of the claim that look like documents of earlier claims (issue #30). Information for a handler, no points.
function DuplicatesSection({ dup }: { dup: Duplicates | 'failed' }) {
  const warn = 'This does not mean that there is no duplicate.'
  return (
    <div className="stack" aria-label="Documents seen in earlier claims">
      <h3>Documents seen in earlier claims</h3>
      <p className="muted">Information for a person. A match is not a proof of fraud: the same document can belong to two claims for a good reason. It gives no points and changes no outcome.</p>
      {dup === 'failed' && <p className="muted">{`The duplicate information did not load. ${warn}`}</p>}
      {dup !== 'failed' && dup.status === 'unavailable' && (
        <>
          <span className="pill pill-warn">not checked</span>
          {notes(dup.notes)}
          <p className="muted">{warn}</p>
        </>
      )}
      {dup !== 'failed' && dup.status !== 'unavailable' && (
        <>
          {dup.status === 'partial' && <span className="pill pill-warn">partly checked</span>}
          {dup.status === 'partial' && <p className="muted">Some comparisons did not run: the notes say which. Where a comparison did not run, no match is not a result.</p>}
          <p className="muted">{`Compared with ${dup.reference} documents of the mock reference history.`}</p>
          {notes(dup.notes)}
          {dup.documents.map((d) => (
            <div key={d.document_id} className="card desk-link" aria-label={`Matches of ${d.name}`}>
              <p>
                <span className="mono">{d.name}</span> <span className="pill pill-idle">{d.document_type}</span>
              </p>
              {d.notes.length > 0 && <span className="pill pill-warn">not fully compared</span>}
              {notes(d.notes)}
              {d.findings.length === 0 && (
                <p className="muted">{d.notes.length > 0 ? 'No match in the comparisons that ran.' : 'No match in the reference history. This is not a proof that the document is new.'}</p>
              )}
              {d.findings.map((f, i) => {
                const [kind, cls] = KIND[f.level] ?? [f.level, 'pill-idle']
                const names = [...f.fields.map((x) => x.name), ...f.earlier_fields.map((x) => x.name).filter((n) => !f.fields.some((x) => x.name === n))]
                return (
                  <div key={i}>
                    <p>
                      <span className={`pill ${cls}`}>{kind}</span>{' '}
                      {`${f.earlier.claim_id} · ${f.earlier.name} · ${f.earlier.same_customer ? 'the same customer' : 'another customer'}${f.earlier.file_kept ? '' : ' · file not kept: fields only'}`}
                    </p>
                    <p>{f.reason}</p>
                    {f.differs.length > 0 && <span className="pill pill-warn">{`differs: ${f.differs.join(', ')}`}</span>}
                    {names.length > 0 && (
                      <div className="table-scroll">
                        <table>
                          <thead>
                            <tr><th>Field</th><th>This document</th><th>Earlier document</th></tr>
                          </thead>
                          <tbody>
                            {names.map((n) => (
                              <tr key={n}>
                                <td>{n}</td>
                                <DupCell f={f.fields.find((x) => x.name === n)} low={dup.low_confidence} />
                                <DupCell f={f.earlier_fields.find((x) => x.name === n)} low={dup.low_confidence} />
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    )}
                  </div>
                )
              })}
            </div>
          ))}
        </>
      )}
    </div>
  )
}

const earlier = (c: Earlier) => `${c.id} · ${c.date} · ${c.line}, ${c.cause} · ${chf(c.amount)}`

// The history of the customer and the persons linked to him (issue #90). The signals R006 to R010 read the same data.
function HistorySection({ history }: { history: History }) {
  return (
    <div className="stack" aria-label="History and links">
      <h3>History and links</h3>
      {history.person && <p className="muted">{`Payout account ${history.person.account} · ${history.person.phone} · ${history.person.address}`}</p>}
      {history.earlier_claims.length === 0 ? (
        <p className="muted">No earlier claim of this customer.</p>
      ) : (
        <ul aria-label="Earlier claims">
          {history.earlier_claims.map((c) => (
            <li key={c.id}>
              {earlier(c)} <span className={`pill ${c.result === 'fraud' ? 'pill-bad' : 'pill-idle'}`}>{c.result}</span>
            </li>
          ))}
        </ul>
      )}
      {history.links.length === 0 ? (
        <p className="muted">No other person shares the account, the phone or the address.</p>
      ) : (
        history.links.map((l) => (
          <div key={l.person} className="card desk-link" aria-label={`Link to ${l.name}`}>
            <p>
              <span className="pill pill-bad">{`same ${l.shared.join(', ')}`}</span> {`${l.name} (${l.person})`}
            </p>
            <ul>
              {l.claims.map((c) => (
                <li key={c.id}>
                  {earlier(c)} <span className={`pill ${c.result === 'fraud' ? 'pill-bad' : 'pill-idle'}`}>{c.result}</span>
                </li>
              ))}
            </ul>
          </div>
        ))
      )}
    </div>
  )
}

// most urgent first; a status that is not here does not wait for a handler
const TO_DO = ['waiting_approval', 'in_investigation', 'in_review', 'waiting_customer']
const STATUS_PILL: Record<string, string> = {
  in_investigation: 'pill-bad',
  waiting_approval: 'pill-attention',
  in_review: 'pill-warn',
  waiting_customer: 'pill-attention',
  approved: 'pill-ok',
  paid: 'pill-ok',
  validated: 'pill-ok',
  refused: 'pill-idle',
  open: 'pill-idle',
}
const label = (status: string) => status.replace(/_/g, ' ')
const rank = (r: Row) => (TO_DO.includes(r.status) ? TO_DO.indexOf(r.status) : TO_DO.length)
const byUrgency = (a: Row, b: Row) => rank(a) - rank(b) || (a.opened_at ?? '').localeCompare(b.opened_at ?? '')

function age(opened: string | null) {
  if (!opened) return '—'
  const minutes = Math.max(0, Math.round((Date.now() - Date.parse(opened)) / 60000))
  if (minutes < 60) return `${minutes} min`
  return minutes < 2880 ? `${Math.round(minutes / 60)} h` : `${Math.round(minutes / 1440)} d`
}

// `pending`: what a claim in waiting_approval waits for: 'amount' (issue #105) or 'refusal' (issue #111)
const ACTIONS: { action: string; text: string; className?: string; when: (status: string, pending: string | null) => boolean }[] = [
  // the investigator reports first: no approval and no refusal while a claim is in investigation (issue #92).
  // A claim that waits for a second approval (issue #105) has two actions: approve the proposed amount, or return it.
  { action: 'approve', text: 'Approve', className: 'btn-primary', when: (s, p) => s !== 'in_investigation' && p !== 'refusal' },
  { action: 'refuse', text: 'Confirm the refusal', className: 'btn-danger', when: (_s, p) => p === 'refusal' },
  { action: 'return', text: 'Return to review', when: (s) => s === 'waiting_approval' },
  { action: 'request', text: 'Ask the customer', when: (s) => !['waiting_customer', 'waiting_approval'].includes(s) },
  { action: 'investigate', text: 'Send to investigation', when: (s) => !['in_investigation', 'waiting_approval'].includes(s) },
  { action: 'clear', text: 'Conclude: not confirmed', className: 'btn-primary', when: (s) => s === 'in_investigation' },
  { action: 'confirm', text: 'Conclude: fraud confirmed', className: 'btn-danger', when: (s) => s === 'in_investigation' },
  { action: 'refuse', text: 'Refuse', className: 'btn-danger', when: (s) => !['in_investigation', 'waiting_approval'].includes(s) },
]

// The case of an investigator (issue #92): the plan, the evidence log and the conclusion. `change` posts
// one change and gives the new claim back; the conclusion itself is a decision (the buttons above).
function InvestigationSection({ case_, open, change }: { case_: Investigation; open: boolean; change: (path: string, body: object) => Promise<unknown> }) {
  const [notes, setNotes] = useState<Record<string, string>>({})
  const [entry, setEntry] = useState('')
  const left = case_.tasks.filter((t) => !t.done).length
  return (
    <div className="stack" aria-label="Investigation">
      <h3>Investigation</h3>
      {case_.conclusion ? (
        <p>
          <span className={`pill ${case_.conclusion.result === 'confirmed' ? 'pill-bad' : 'pill-ok'}`}>{case_.conclusion.result === 'confirmed' ? 'fraud confirmed' : 'not confirmed'}</span>{' '}
          {`${case_.conclusion.by}: ${case_.conclusion.text}`}
        </p>
      ) : (
        <p className="muted">{left === 0 ? 'Every task is done: write the conclusion in the decision form above.' : `${left} of ${case_.tasks.length} tasks to do. The conclusion comes after the last one.`}</p>
      )}
      <ul className="desk-tasks" aria-label="Plan">
        {case_.tasks.map((t) => (
          <li key={t.id}>
            <label>
              <input
                type="checkbox"
                checked={t.done}
                disabled={!open}
                aria-label={`${t.id}: ${t.text}`}
                onChange={(e) => void change(`tasks/${t.id}`, { done: e.target.checked, note: notes[t.id] ?? '' })}
              />
              <span>
                {t.text} {t.codes.length > 0 && <span className="mono muted">{t.codes.join(', ')}</span>}
              </span>
            </label>
            {t.done || !open ? (
              <span className="muted">{[t.by, t.note].filter(Boolean).join(': ')}</span>
            ) : (
              <input aria-label={`Note for ${t.id}`} placeholder="What you found" value={notes[t.id] ?? ''} onChange={(e) => setNotes({ ...notes, [t.id]: e.target.value })} />
            )}
          </li>
        ))}
      </ul>
      <h4>Evidence log</h4>
      {case_.notes.length === 0 ? (
        <p className="muted">No note yet.</p>
      ) : (
        <ol className="desk-history" aria-label="Evidence log">
          {case_.notes.map((n) => (
            <li key={n.time}>
              <span className="mono muted">{n.time.slice(0, 16).replace('T', ' ')}</span> {`${n.by}: ${n.text}`}
            </li>
          ))}
        </ol>
      )}
      {open && (
        <form
          className="desk-actions"
          onSubmit={(e) => {
            e.preventDefault()
            if (entry.trim()) void change('notes', { text: entry }).then(() => setEntry(''))
          }}
        >
          <input aria-label="New note" placeholder="A fact for the file" value={entry} onChange={(e) => setEntry(e.target.value)} />
          <button type="submit">Add the note</button>
        </form>
      )}
    </div>
  )
}

type Post = (path: string, body: object) => Promise<unknown>

// An expert request and its report (issue #102). The report form is a mock: the expert is outside the company.
function ExpertSection({ claim, canAsk, post, onAmount }: { claim: Case; canAsk: boolean; post: Post; onAmount: (amount: number) => void }) {
  const [question, setQuestion] = useState('')
  const [report, setReport] = useState({ expert: '', finding: '', amount: '' })
  const experts = claim.experts ?? []
  if (experts.length === 0 && !canAsk) return null
  return (
    <div className="stack" aria-label="Expert">
      <h3>Expert</h3>
      {experts.map((e) => (
        <div key={e.id} className="card desk-link" aria-label={`Request ${e.id}`}>
          <p>
            <span className={`pill ${e.report ? 'pill-ok' : 'pill-attention'}`}>{e.report ? 'report received' : 'waits for the report'}</span>{' '}
            {`${e.kind} · ${e.asked_by} asked: ${e.question}`}
          </p>
          {e.report ? (
            <p>
              {`${e.report.expert}: ${e.report.finding}`}{' '}
              {canAsk && e.report.amount !== null && (
                <button type="button" onClick={() => onAmount(e.report!.amount!)}>
                  {`Use ${chf(e.report.amount)} in the decision`}
                </button>
              )}
            </p>
          ) : (
            <form
              className="desk-form"
              onSubmit={(ev) => {
                ev.preventDefault()
                void post(`experts/${e.id}/report`, { expert: report.expert, finding: report.finding, ...(report.amount.trim() ? { amount: Number(report.amount) } : {}) })
              }}
            >
              <span className="muted">Mock: type the report that the expert sends back.</span>
              <input aria-label="Name of the expert" placeholder="Name of the expert" value={report.expert} onChange={(ev) => setReport({ ...report, expert: ev.target.value })} />
              <input aria-label="Finding of the expert" placeholder="What the expert found" value={report.finding} onChange={(ev) => setReport({ ...report, finding: ev.target.value })} />
              <input aria-label="Amount assessed" type="number" min="0" step="0.05" placeholder="Amount assessed, CHF" value={report.amount} onChange={(ev) => setReport({ ...report, amount: ev.target.value })} />
              <button type="submit">Save the report</button>
            </form>
          )}
        </div>
      ))}
      {canAsk && (
        <form
          className="desk-actions"
          onSubmit={(ev) => {
            ev.preventDefault()
            if (question.trim()) void post('experts', { question }).then(() => setQuestion(''))
          }}
        >
          <input aria-label="Question for the expert" placeholder="One question for the expert" value={question} onChange={(ev) => setQuestion(ev.target.value)} />
          <button type="submit">Ask an expert</button>
        </form>
      )}
    </div>
  )
}

// A recovery (issue #102): another person is liable; the insurer asks this person to pay back what it paid.
function RecoverySection({ claim, post }: { claim: Case; post: Post }) {
  const [party, setParty] = useState('')
  const [reason, setReason] = useState('')
  const [amount, setAmount] = useState('')
  const r = claim.recovery
  if (!r && ['open', 'refused'].includes(claim.status)) return null
  const pill: Record<string, string> = { planned: 'pill-idle', open: 'pill-attention', recovered: 'pill-ok', abandoned: 'pill-idle' }
  return (
    <div className="stack" aria-label="Recovery">
      <h3>Recovery</h3>
      {!r ? (
        <form
          className="desk-form"
          onSubmit={(ev) => {
            ev.preventDefault()
            void post('recovery', { party, reason })
          }}
        >
          <span className="muted">Is another person liable for the loss? See the first notice. The insurer pays its customer, then asks this person to pay back.</span>
          <input aria-label="Liable party" placeholder="Who is liable" value={party} onChange={(ev) => setParty(ev.target.value)} />
          <input aria-label="Why this party is liable" placeholder="Why" value={reason} onChange={(ev) => setReason(ev.target.value)} />
          <button type="submit">Open a recovery</button>
        </form>
      ) : (
        <>
          <p>
            <span className={`pill ${pill[r.status] ?? 'pill-idle'}`}>{r.status === 'planned' ? 'planned: starts at the payment' : r.status}</span>{' '}
            {`${r.party} · ${r.reason} · ${r.opened_by}`}
          </p>
          <p className="mono">
            {r.amount === null ? 'Nothing paid yet.' : `To ask back: ${chf(r.amount)}`}
            {r.recovered !== null && ` · recovered: ${chf(r.recovered)}`}
            {r.close_reason && ` · ${r.close_reason}`}
          </p>
          {r.status === 'open' && (
            <form className="desk-actions" onSubmit={(ev) => ev.preventDefault()}>
              <input aria-label="Amount recovered" type="number" min="0" step="0.05" placeholder="Amount recovered, CHF" value={amount} onChange={(ev) => setAmount(ev.target.value)} />
              <button type="button" onClick={() => void post('recovery/result', { result: 'recovered', ...(amount.trim() ? { amount: Number(amount) } : {}) })}>
                Recovered
              </button>
              <input aria-label="Reason to abandon" placeholder="Reason to abandon" value={reason} onChange={(ev) => setReason(ev.target.value)} />
              <button type="button" onClick={() => void post('recovery/result', { result: 'abandoned', reason })}>
                Abandon
              </button>
            </form>
          )}
        </>
      )}
    </div>
  )
}

export default function HandlerDesk() {
  const [rows, setRows] = useState<Row[]>([])
  const [all, setAll] = useState(false)
  const [picked, setPicked] = useState<string | null>(null)
  const [error, setError] = useState('')
  const duplicatesOff = useRef(false) // the server said that the feature is off: the desk does not ask again

  const load = useCallback(
    () =>
      send<Row[]>('/claims')
        .then((r) => {
          setRows(Array.isArray(r) ? r : [])
          setError('')
        })
        .catch(() => setError('The server did not answer.')),
    [],
  )
  useEffect(() => {
    void load()
    // ponytail: the queue asks again every 5 s; an event stream of all claims if the desk grows
    const timer = setInterval(() => void load(), 5000)
    return () => clearInterval(timer)
  }, [load])

  const shown = rows.filter((r) => all || TO_DO.includes(r.status)).sort(byUrgency)
  return (
    <>
      <header className="page-head">
        <div className="title">
          <span className="eyebrow">Handler</span>
          <h1>Handler desk</h1>
          <p>The claims that wait for a person. The system routes a claim; a handler decides.</p>
        </div>
      </header>
      <div className="panels">
        <section className="card panel panel-customer" aria-label="Queue">
          <header className="panel-head">
            <span className="eyebrow">{`Queue · ${rows.filter((r) => TO_DO.includes(r.status)).length} to do`}</span>
            <label className="desk-all">
              <input type="checkbox" checked={all} onChange={(e) => setAll(e.target.checked)} aria-label="Show every claim" />
              All
            </label>
          </header>
          <div className="panel-body">
            {error && <p className="pill pill-bad">{error}</p>}
            {shown.length === 0 && !error && <p className="muted">No claim waits for a handler.</p>}
            {shown.map((r) => (
              <button key={r.claim_id} type="button" className="desk-row" aria-current={r.claim_id === picked ? 'true' : undefined} onClick={() => setPicked(r.claim_id)}>
                <span className="desk-row-top">
                  <span className="mono">{r.claim_id}</span>
                  <span className={`pill ${STATUS_PILL[r.status] ?? 'pill-idle'}`}>{label(r.status)}</span>
                </span>
                <span>{`${r.customer} · ${r.type ?? 'no policy yet'} · ${chf(r.claimed_amount)}`}</span>
                <span className="muted">{`${age(r.opened_at)}${r.score === null ? '' : ` · score ${r.score}`}${r.reasons[0] ? ` · ${r.reasons[0]}` : ''}`}</span>
              </button>
            ))}
          </div>
        </section>
        <section className="card panel panel-pipeline" aria-label="Case">
          {picked ? (
            <CasePage key={picked} claimId={picked} onDecided={load} duplicatesOff={duplicatesOff} />
          ) : (
            <div className="panel-body">
              <p className="muted">Pick a claim in the queue.</p>
            </div>
          )}
        </section>
      </div>
    </>
  )
}

function CasePage({ claimId, onDecided, duplicatesOff }: { claimId: string; onDecided: () => unknown; duplicatesOff: { current: boolean } }) {
  const [claim, setClaim] = useState<Case | null>(null)
  const [messages, setMessages] = useState<Message[]>([])
  const [handlers, setHandlers] = useState<string[]>([])
  const [authority, setAuthority] = useState<Record<string, number>>({}) // what each handler approves alone, CHF
  const [history, setHistory] = useState<History | null>(null)
  const [dup, setDup] = useState<Duplicates | 'failed' | null>(null) // null: not loaded yet
  const [by, setBy] = useState('')
  const [reason, setReason] = useState('')
  const [said, setSaid] = useState('') // for a refusal: the reason that the customer reads
  const [amount, setAmount] = useState('') // CHF to approve: the proposal, until the handler types another amount
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => {
    const fail = () => setError('The server did not answer.')
    send<Case>(`/claims/${claimId}`)
      .then((c) => {
        setClaim(c)
        setAmount(c.proposal?.payable == null ? '' : String(c.proposal.payable))
      })
      .catch(fail)
    send<Message[]>(`/claims/${claimId}/messages`).then(setMessages).catch(fail)
    send<Record<string, number>>('/handlers/authority')
      .then((a) => setAuthority(a && typeof a === 'object' && !Array.isArray(a) ? a : {}))
      .catch(() => setAuthority({}))
    send<History>(`/claims/${claimId}/history`)
      .then(setHistory)
      .catch(() => setHistory(null)) // the case page works without it
    if (!duplicatesOff.current)
      send<Duplicates>(`/claims/${claimId}/duplicates`)
        .then((d) => {
          const known = d && typeof d === 'object' && ['off', 'unavailable', 'partial', 'checked'].includes(d.status) && Array.isArray(d.documents)
          if (known && d.status === 'off') duplicatesOff.current = true
          setDup(known ? d : 'failed')
        })
        .catch(() => setDup('failed')) // a failed load is never shown as "no duplicate"
    send<string[]>('/handlers')
      .then((h) => {
        setHandlers(h)
        setBy((b) => b || h[0] || '')
      })
      .catch(fail)
  }, [claimId, duplicatesOff])

  const decide = async (action: string) => {
    setBusy(true)
    setError('')
    try {
      const res = await fetch(`/claims/${claimId}/decisions`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          action,
          by,
          reason,
          ...(action === 'approve' && amount.trim() !== '' ? { amount: Number(amount) } : {}),
          ...(action === 'refuse' && said.trim() !== '' ? { customer_reason: said } : {}),
        }),
      })
      const body = (await res.json()) as Case & { detail?: string }
      if (!res.ok) {
        setError(typeof body.detail === 'string' ? body.detail : 'The decision was not saved.')
        return
      }
      setClaim(body)
      setReason('')
      setSaid('')
      setMessages(await send<Message[]>(`/claims/${claimId}/messages`))
      onDecided()
    } catch {
      setError('The server did not answer.')
    } finally {
      setBusy(false)
    }
  }

  // one change of the case that is not a decision (a task, a note, an expert, a recovery), signed by the
  // handler picked in the decision form
  const change = async (path: string, body: object) => {
    setError('')
    try {
      const res = await fetch(`/claims/${claimId}/${path}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ by, ...body }),
      })
      const answer = (await res.json()) as Case & { detail?: string }
      if (res.ok) setClaim(answer)
      else setError(typeof answer.detail === 'string' ? answer.detail : 'The change was not saved.')
    } catch {
      setError('The server did not answer.')
    }
  }

  if (!claim) return <div className="panel-body">{error ? <p className="pill pill-bad">{error}</p> : <p className="muted">Loading…</p>}</div>
  const canDecide = TO_DO.includes(claim.status)
  const proposal = claim.status === 'waiting_approval' ? claim.decisions.filter((d) => d.action.startsWith('propose')).at(-1) : undefined
  const pending = proposal ? (proposal.action === 'propose_refusal' ? 'refusal' : 'amount') : null
  return (
    <>
      <header className="panel-head">
        <h2 className="desk-title">
          <span className="mono">{claim.id}</span> <span className={`pill ${STATUS_PILL[claim.status] ?? 'pill-idle'}`}>{label(claim.status)}</span>
        </h2>
      </header>
      <div className="panel-body">
        <dl className="desk-facts" aria-label="Summary">
          <dt>Customer</dt>
          <dd>{claim.customer.name}</dd>
          <dt>Policy</dt>
          <dd className="mono">{claim.policy ? `${claim.policy.number} · ${claim.policy.line_of_business}` : '—'}</dd>
          <dt>What happened</dt>
          <dd>{claim.description ?? '—'}</dd>
          <dt>Cause</dt>
          <dd>{claim.cause ?? '—'}</dd>
          <dt>Date</dt>
          <dd className="mono">{claim.incident_date ?? '—'}</dd>
          <dt>Claimed</dt>
          <dd className="mono">{chf(claim.claimed_amount)}</dd>
        </dl>

        {canDecide && (
          <div className="stack" aria-label="Decision">
            <h3>Decision</h3>
            <label className="desk-field">
              <span>Handler</span>
              <select aria-label="Handler" value={by} disabled={busy} onChange={(e) => setBy(e.target.value)}>
                {handlers.map((h) => (
                  <option key={h} value={h}>
                    {authority[h] ? `${h} (approves alone up to ${chf(authority[h])})` : h}
                  </option>
                ))}
              </select>
            </label>
            <label className="desk-field">
              <span>Amount to approve, in CHF (the proposal, or another amount with a reason)</span>
              <input aria-label="Amount to approve" type="number" min="0" step="0.05" value={amount} disabled={busy} onChange={(e) => setAmount(e.target.value)} />
            </label>
            <label className="desk-field">
              <span>Reason, or text for the customer</span>
              <textarea aria-label="Reason, or text for the customer" rows={2} value={reason} disabled={busy} onChange={(e) => setReason(e.target.value)} />
            </label>
            {pending === 'amount' && (
              <p className="pill pill-attention">{`A second handler must approve ${chf(proposal?.amount ?? null)}: it is above the limit of the first one.`}</p>
            )}
            {pending === 'refusal' && (
              <p className="pill pill-attention">{`A second handler must confirm the refusal. ${proposal?.by} wrote: ${proposal?.reason} For the customer: ${proposal?.customer_reason}`}</p>
            )}
            {!pending && claim.status !== 'in_investigation' && (
              <label className="desk-field">
                <span>For a refusal: the reason that the customer will read</span>
                <textarea aria-label="Reason for the customer" rows={2} value={said} disabled={busy} onChange={(e) => setSaid(e.target.value)} />
              </label>
            )}
            <p className="muted">
              A reason is required to refuse, to send to investigation and to clear. The customer never reads it. A refusal needs a second handler. “Ask the customer” sends this text to the customer: write it in neutral
              words.
            </p>
            <div className="desk-actions">
              {ACTIONS.filter((a) => a.when(claim.status, pending)).map((a) => (
                <button key={a.action} type="button" className={a.className} disabled={busy} onClick={() => void decide(a.action)}>
                  {a.text}
                </button>
              ))}
            </div>
          </div>
        )}
        {error && <p className="pill pill-bad">{error}</p>}

        {claim.notice && claim.notice.length > 0 && (
          <div className="stack" aria-label="First notice">
            <h3>First notice</h3>
            <dl className="desk-notice">
              {claim.notice.map((n) => (
                <div key={n.key}>
                  <dt>
                    {n.question} <span className="muted">{n.why}</span>
                  </dt>
                  <dd>{n.answer ?? <span className="pill pill-warn">not answered</span>}</dd>
                </div>
              ))}
            </dl>
          </div>
        )}

        {(claim.reserve != null || claim.payment) && (
          <div className="stack" aria-label="Reserve and payment">
            <h3>Reserve and payment</h3>
            <dl className="desk-facts">
              <dt>Reserve</dt>
              <dd className="mono">{claim.reserve == null ? '—' : chf(claim.reserve)}</dd>
              {claim.payment && (
                <>
                  <dt>Paid</dt>
                  <dd className="mono">{`${chf(claim.payment.amount)} · ${claim.payment.time.slice(0, 16).replace('T', ' ')}`}</dd>
                  <dt>To the account</dt>
                  <dd className="mono">{claim.payment.account}</dd>
                  <dt>Reference</dt>
                  <dd className="mono">{claim.payment.reference}</dd>
                  <dt>Claims system</dt>
                  <dd>
                    <a href={`/claims/${claim.id}/export`} target="_blank" rel="noreferrer">
                      Exported record (JSON)
                    </a>
                  </dd>
                </>
              )}
            </dl>
          </div>
        )}

        {claim.decisions.length > 0 && (
          <div className="stack" aria-label="Decisions">
            <h3>Decisions</h3>
            <ol className="desk-history">
              {claim.decisions.map((d) => (
                <li key={d.time}>
                  <span className="mono muted">{d.time.slice(0, 16).replace('T', ' ')}</span> {[d.action, d.amount == null ? '' : chf(d.amount), d.by, d.reason].filter(Boolean).join(' · ')}
                </li>
              ))}
            </ol>
          </div>
        )}

        {claim.investigation && <InvestigationSection case_={claim.investigation} open={claim.status === 'in_investigation' && !claim.investigation.conclusion} change={(path, body) => change(`investigation/${path}`, body)} />}
        <ExpertSection claim={claim} canAsk={canDecide} post={change} onAmount={(a) => setAmount(String(a))} />
        <RecoverySection claim={claim} post={change} />
        {claim.fraud_report && <FraudReportSection report={claim.fraud_report} />}
        <ProposalSection claim={claim} />
        <OutcomeSection claim={claim} />
        <ChecksSection claim={claim} ran={claim.outcome !== null} />
        {history && <HistorySection history={history} />}
        {dup && (dup === 'failed' || dup.status !== 'off') && <DuplicatesSection dup={dup} />}
        <ExtractedSection docs={claim.documents} claimId={claim.id} />
        {/* issue #28 (the intern): confirm or correct a field goes here, next to its source page */}

        <div className="stack" aria-label="Conversation">
          <h3>Conversation</h3>
          {messages.map((m, i) => (
            <p key={i} className={`bubble bubble-${m.role}`}>
              {m.text}
            </p>
          ))}
        </div>
      </div>
    </>
  )
}
