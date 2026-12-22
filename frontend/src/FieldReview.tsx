import { useEffect, useState } from 'react'
import { json, send } from './api'
import { typedOf } from './PipelineSections'
import type { Doc, Proposal, Review } from './PipelineSections'

// Issue #28: a handler confirms or corrects each field next to its source page. The backend saves
// each review and runs the checks and the routing again (backend/app/field_review.py). The value that
// the reader gave, its confidence and its source always stay on the page.

type Reviewed = { id: string; status: string; documents: Doc[]; field_reviews?: Review[]; score: number | null; outcome: string | null; proposal?: Proposal | null }
// GET /claims/{id}/review: can a handler review now, and which fields still need a person. The
// backend decides both: this page holds no confidence limit and no status rule.
type State = { editable: boolean; why_not: string; open: { document_id: string; field: string }[] }

const docName = (d: Doc) => d.file_metadata.original_name || d.file

export default function FieldReview<C extends Reviewed>({ claim, by, onSaved }: { claim: C; by: string; onSaved: (claim: C) => void }) {
  const reviews = claim.field_reviews ?? []
  const [state, setState] = useState<State | null>(null)
  const [pages, setPages] = useState<Record<string, number>>({}) // the page that the preview of a document shows
  const [draft, setDraft] = useState<{ key: string; text: string; reason: string } | null>(null) // the correction in work
  const [busy, setBusy] = useState(false)
  const [failed, setFailed] = useState<{ key: string; text: string; stale?: boolean } | null>(null)
  const [saved, setSaved] = useState('')

  useEffect(() => {
    // an answer that is not a review state gives a page that is read only, as no answer does
    const none: State = { editable: false, why_not: 'the server gave no review state', open: [] }
    send<State>(`/claims/${claim.id}/review`)
      .then((s) => setState(Array.isArray(s.open) ? s : none))
      .catch(() => setState(none))
  }, [claim.id, claim.status, reviews.length])

  if (claim.documents.length === 0) return null
  const of = (key: string) => reviews.filter((r) => `${r.document_id}/${r.field}` === key)
  const fields = claim.documents.flatMap((d) => d.fields.map((f) => ({ d, f, last: of(`${d.id}/${f.name}`).at(-1), typed: typedOf(reviews, d.id, f) })))
  const corrected = fields.filter((x) => x.typed) // a typed value is in force, also after another handler confirms it
  const reviewed = fields.filter((x) => x.last).length
  const open = new Set(state?.open.map((o) => `${o.document_id}/${o.field}`))

  const save = async (key: string, body: object) => {
    setBusy(true)
    setFailed(null)
    setSaved('')
    try {
      // `seen`: the backend refuses the request when the claim has a review that this page did not show
      const res = await fetch(`/claims/${claim.id}/review`, json('POST', { by, ...body, seen: reviews.length }))
      const answer = (await res.json()) as C & { detail?: unknown }
      if (!res.ok) {
        // 409: the claim changed after this page loaded it
        setFailed({ key, text: typeof answer.detail === 'string' ? answer.detail : 'The review was not saved.', stale: res.status === 409 })
        return
      }
      setDraft(null)
      setSaved(
        `Saved. The checks and the routing ran again: score ${answer.score}, ${answer.outcome}.` +
          (answer.status === claim.status ? '' : ` The claim is now ${answer.status.replace(/_/g, ' ')}.`),
      )
      onSaved(answer)
    } catch {
      setFailed({ key, text: 'The server did not answer.' })
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="stack" aria-label="Extracted data">
      <h3>Extracted data</h3>
      <div className="card" aria-label="Review summary">
        {!state ? (
          <p className="muted">Loading…</p>
        ) : (
          <p>
            {`${reviewed} of ${fields.length} fields reviewed: ${reviewed - corrected.length} confirmed, ${corrected.length} corrected. `}
            <span className={`pill ${open.size ? 'pill-warn' : 'pill-ok'}`}>
              {open.size ? `${open.size} ${open.size === 1 ? 'field that needs review is' : 'fields that need review are'} still open` : 'no field that needs review is open'}
            </span>
          </p>
        )}
        {corrected.length > 0 && (
          <ul>
            {corrected.map(({ d, f, typed }) => (
              <li key={`${d.id}/${f.name}`}>{`${docName(d)} · ${f.name}: read ${String(f.value)}, now ${String(typed?.value)} (typed by ${typed?.by})`}</li>
            ))}
          </ul>
        )}
        {saved && (
          <p role="status" className="pill pill-ok">
            {saved}
          </p>
        )}
        {reviews.length > 0 && (
          <p className="muted">{`The checks, the routing and the settlement proposal follow the reviewed values: score ${claim.score}, ${claim.outcome}. A review pays nothing and decides nothing.`}</p>
        )}
        {reviews.length > 0 &&
          claim.proposal?.needs_person.map((why) => (
            <p key={why} className="pill pill-warn">{`The settlement proposal needs a person: ${why}`}</p>
          ))}
        {state && !state.editable && <p className="muted">{`Read only: ${state.why_not}.`}</p>}
      </div>
      {claim.documents.map((d) => {
        const url = `/claims/${claim.id}/documents/${d.id}/file`
        const image = /\.(jpe?g|png)$/.test(d.file)
        const page = pages[d.id] ?? 1
        return (
          <div className="card" key={d.id}>
            <p>
              <span className="mono">{docName(d)}</span> <span className="pill pill-idle">{d.document_type}</span>
            </p>
            <div className="review-doc">
              {image ? (
                <img className="review-preview" src={url} alt={docName(d)} />
              ) : (
                // the key makes a new frame for each page: a change of `#page` alone does not move a PDF viewer.
                // `navpanes=0`: no thumbnail column, so the page has the full width
                <iframe className="review-preview" key={page} src={`${url}#page=${page}&navpanes=0`} title={`${docName(d)}, page ${page}`} />
              )}
              {d.fields.length === 0 ? (
                <p className="muted">No field read.</p>
              ) : (
                <div className="table-scroll">
                  <table>
                    <thead>
                      <tr>
                        <th>Field</th>
                        <th>Value</th>
                        <th>Source</th>
                        <th>Review</th>
                      </tr>
                    </thead>
                    <tbody>
                      {d.fields.map((f) => {
                        const key = `${d.id}/${f.name}`
                        const history = of(key)
                        const last = history.at(-1)
                        const typed = typedOf(reviews, d.id, f)
                        return (
                          <tr key={f.name}>
                            <td>{f.name}</td>
                            <td>
                              <div className={`mono ${typed ? 'muted' : ''}`} aria-label="Value read by the model">
                                {String(f.value)}
                              </div>
                              <div className="muted">{`read by the model · ${f.confidence === undefined ? 'no confidence' : `confidence ${f.confidence.toFixed(2)}`}`}</div>
                              {typed && (
                                <div className="review-correction" aria-label="Value in force">
                                  <div className="mono">{String(typed.value)}</div>
                                  <div className="muted">{`typed by ${typed.by} · not read and not checked by the model`}</div>
                                </div>
                              )}
                              {history.length > 0 && (
                                <ol className="review-history muted" aria-label={`Reviews of ${f.name}`}>
                                  {history.map((r) => (
                                    <li key={r.number}>
                                      {[`#${r.number}`, `${r.by} ${r.action === 'confirm' ? 'confirmed' : 'corrected to'} ${String(r.value)}`, r.time.slice(0, 16).replace('T', ' '), r.reason].filter(Boolean).join(' · ')}
                                    </li>
                                  ))}
                                </ol>
                              )}
                            </td>
                            <td className="muted">
                              {f.source.snippet ? `page ${f.source.page} · “${f.source.snippet}”` : `page ${f.source.page} · box ${f.source.box?.join(', ') ?? ''}`}
                              {!image && (d.pages ?? 1) > 1 && (
                                <div>
                                  <button type="button" onClick={() => setPages({ ...pages, [d.id]: f.source.page })}>{`Show page ${f.source.page}`}</button>
                                </div>
                              )}
                            </td>
                            <td>
                              {last ? (
                                <span className={`pill ${last.action === 'correct' ? 'pill-attention' : 'pill-ok'}`}>{`${last.action === 'confirm' ? 'confirmed' : 'corrected'} by ${last.by}`}</span>
                              ) : (
                                <span className={`pill ${open.has(key) ? 'pill-warn' : 'pill-idle'}`}>{open.has(key) ? 'needs review' : 'not reviewed'}</span>
                              )}
                              {state?.editable &&
                                (draft?.key === key ? (
                                  <form
                                    className="desk-form"
                                    onSubmit={(e) => {
                                      e.preventDefault()
                                      void save(key, { document_id: d.id, field: f.name, action: 'correct', value: draft.text, reason: draft.reason })
                                    }}
                                  >
                                    <input aria-label={`Right value of ${f.name}`} placeholder="What the document shows" value={draft.text} disabled={busy} onChange={(e) => setDraft({ ...draft, text: e.target.value })} />
                                    <input aria-label={`Reason for ${f.name}`} placeholder="Why (required)" value={draft.reason} disabled={busy} onChange={(e) => setDraft({ ...draft, reason: e.target.value })} />
                                    <div className="desk-actions">
                                      <button type="submit" disabled={busy}>
                                        Save
                                      </button>
                                      <button type="button" disabled={busy} onClick={() => setDraft(null)}>
                                        Cancel
                                      </button>
                                    </div>
                                  </form>
                                ) : (
                                  <div className="desk-actions">
                                    <button type="button" disabled={busy} onClick={() => void save(key, { document_id: d.id, field: f.name, action: 'confirm', value: null, reason: '' })}>
                                      Confirm
                                    </button>
                                    <button type="button" disabled={busy} onClick={() => setDraft({ key, text: '', reason: '' })}>
                                      Correct
                                    </button>
                                  </div>
                                ))}
                              {failed?.key === key && (
                                <span role="alert" className="pill pill-bad">
                                  {failed.text}
                                </span>
                              )}
                              {failed?.key === key && failed.stale && (
                                <button type="button" onClick={() => void send<C>(`/claims/${claim.id}`).then((c) => { setFailed(null); onSaved(c) })}>
                                  Load the claim again
                                </button>
                              )}
                            </td>
                          </tr>
                        )
                      })}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          </div>
        )
      })}
    </div>
  )
}
