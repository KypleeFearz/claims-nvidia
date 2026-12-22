import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { useState } from 'react'
import { afterEach, expect, test, vi } from 'vitest'
import FieldReview from './FieldReview'
import type { Review } from './PipelineSections'

afterEach(() => vi.unstubAllGlobals())

const docs = [
  {
    id: 'D-1',
    file: 'CL-1/D-1.pdf',
    document_type: 'repair_invoice',
    pages: 2,
    file_metadata: { original_name: 'repair-invoice.pdf' },
    fields: [
      { name: 'total', value: 3200, confidence: 0.5, source: { page: 2, snippet: 'CHF 3,200.00' } },
      { name: 'invoice_date', value: '2026-09-22', confidence: 0.9, source: { page: 1, snippet: '2026-09-22' } },
      { name: 'repair_company', value: 'Blaubach AG', confidence: 1, source: { page: 1, snippet: 'Blaubach AG' } },
    ],
  },
  {
    id: 'D-2',
    file: 'CL-1/D-2.jpg',
    document_type: 'damage_photo',
    file_metadata: { original_name: 'photo.jpg' },
    fields: [{ name: 'damage_description', value: 'water stain', confidence: 1, source: { page: 1, snippet: null, box: [150, 370, 560, 570] } }],
  },
]
const review = (number: number, field: string, value: unknown, more: Partial<Review> = {}): Review => ({
  number,
  document_id: 'D-1',
  field,
  action: 'correct',
  value,
  reason: 'The invoice says another amount.',
  by: 'Sofia Brunner',
  time: '2026-12-18T10:00:00Z',
  ...more,
})
const claim = (field_reviews: Review[] = [], more: object = {}) => ({ id: 'CL-1', status: 'in_review', documents: docs, field_reviews, score: 0, outcome: 'handler_review', ...more })
const CAN_EDIT = { editable: true, why_not: '', open: [{ document_id: 'D-1', field: 'total' }] }

type Call = [string, RequestInit | undefined]
// the server: GET gives the review state, POST gives `saved` (a Response, or an error to throw)
const server = (state: object = CAN_EDIT, saved: () => Response = () => Response.json(claim())) => {
  // GET /claims/CL-1 (a reload): the claim has one correction that this page did not show
  const fetchMock = vi.fn((url: string, init?: RequestInit) => Promise.resolve(init?.method === 'POST' ? saved() : Response.json(url.endsWith('/review') ? state : claim([review(1, 'total', 3250.5)]))))
  vi.stubGlobal('fetch', fetchMock)
  return () => (fetchMock.mock.calls as Call[]).filter(([, init]) => init?.method === 'POST').map(([url, init]) => [url, JSON.parse(init!.body as string)])
}
// the case page keeps the claim: a saved review comes back as a new claim
function Page({ start }: { start: ReturnType<typeof claim> }) {
  const [c, setC] = useState(start)
  return <FieldReview claim={c} by="Sofia Brunner" onSaved={setC} />
}
const show = async (start = claim()) => {
  render(<Page start={start} />)
  await waitFor(() => expect(summary()).toHaveTextContent(/open/)) // the review state is loaded
}
const row = (field: string) => screen.getByRole('row', { name: new RegExp(`^${field}\\b`) })
const summary = () => screen.getByLabelText('Review summary')
const correct = (field: string, text: string, reason = 'The invoice says another amount.') => {
  fireEvent.click(within(row(field)).getByRole('button', { name: 'Correct' }))
  fireEvent.change(within(row(field)).getByLabelText(`Right value of ${field}`), { target: { value: text } })
  fireEvent.change(within(row(field)).getByLabelText(`Reason for ${field}`), { target: { value: reason } })
  fireEvent.click(within(row(field)).getByRole('button', { name: 'Save' }))
}

test('every field shows its value, its confidence and its source page and snippet', async () => {
  server()
  await show()
  expect(row('total')).toHaveTextContent('3200')
  expect(row('total')).toHaveTextContent('page 2 · “CHF 3,200.00”')
  expect(row('invoice_date')).toHaveTextContent('confidence 0.90')
  expect(row('damage_description')).toHaveTextContent('page 1 · box 150, 370, 560, 570')
})

test('the server says which fields need a person: the page holds no limit of its own', async () => {
  server({ ...CAN_EDIT, open: [{ document_id: 'D-1', field: 'invoice_date' }] })
  await show()
  expect(row('invoice_date')).toHaveTextContent('needs review') // 0.90, and the server lists it
  expect(row('total')).not.toHaveTextContent('needs review') // 0.50, and the server does not
  expect(summary()).toHaveTextContent('0 of 4 fields reviewed')
  expect(summary()).toHaveTextContent('1 field that needs review is still open')
})

test('a confirmation is saved on the server, and the page says that the checks ran again', async () => {
  const posts = server(CAN_EDIT, () => Response.json(claim([review(1, 'total', 3200, { action: 'confirm', reason: '' })], { score: 15 })))
  await show()
  fireEvent.click(within(row('total')).getByRole('button', { name: 'Confirm' }))
  expect(await within(row('total')).findByText('confirmed by Sofia Brunner')).toBeInTheDocument()
  expect(posts()).toEqual([['/claims/CL-1/review', { by: 'Sofia Brunner', document_id: 'D-1', field: 'total', action: 'confirm', value: null, reason: '', seen: 0 }]])
  expect(screen.getByRole('status')).toHaveTextContent('Saved. The checks and the routing ran again: score 15, handler_review.')
  expect(summary()).toHaveTextContent('1 of 4 fields reviewed: 1 confirmed, 0 corrected')
})

test('a correction is saved with its reason, and shows next to the value that was read', async () => {
  const posts = server(CAN_EDIT, () => Response.json(claim([review(1, 'total', 3250.5)])))
  await show()
  correct('total', "3'250.50")
  const total = row('total')
  expect(await within(total).findByLabelText('Value in force')).toHaveTextContent('3250.5')
  expect(posts()[0][1]).toEqual({ by: 'Sofia Brunner', document_id: 'D-1', field: 'total', action: 'correct', value: "3'250.50", reason: 'The invoice says another amount.', seen: 0 })
  expect(within(total).getByLabelText('Value read by the model')).toHaveTextContent('3200')
  expect(total).toHaveTextContent('read by the model · confidence 0.50')
  expect(total).toHaveTextContent('page 2 · “CHF 3,200.00”')
  // the correction is a human statement: it never carries the confidence of the reader
  expect(within(total).getByLabelText('Value in force')).toHaveTextContent('typed by Sofia Brunner · not read and not checked by the model')
  expect(within(total).getByLabelText('Value in force')).not.toHaveTextContent('confidence')
  expect(within(total).getByRole('list', { name: 'Reviews of total' })).toHaveTextContent('#1 · Sofia Brunner corrected to 3250.5 · 2026-12-18 10:00 · The invoice says another amount.')
  expect(within(summary()).getByRole('listitem')).toHaveTextContent('repair-invoice.pdf · total: read 3200, now 3250.5 (typed by Sofia Brunner)')
})

test('saved reviews show after a reload, the earlier ones too', async () => {
  const posts = server({ ...CAN_EDIT, open: [] })
  const confirmed = { action: 'confirm' as const, reason: '' }
  // Sofia confirms what David typed: the value in force is still his, and it is still a typed value
  const saved = [review(1, 'total', 3250.5), review(2, 'invoice_date', '2026-09-22', confirmed), review(3, 'total', 3300, { by: 'David Frei' }), review(4, 'total', 3300, confirmed)]
  const proposal = { wording: '', lines: [], payable: 3000, needs_person: ['The lines of an invoice do not add up to its total.'] }
  render(<Page start={claim(saved, { score: 45, proposal })} />)
  const history = await screen.findByRole('list', { name: 'Reviews of total' })
  expect(within(history).getAllByRole('listitem').map((li) => li.textContent)).toEqual([
    '#1 · Sofia Brunner corrected to 3250.5 · 2026-12-18 10:00 · The invoice says another amount.',
    '#3 · David Frei corrected to 3300 · 2026-12-18 10:00 · The invoice says another amount.',
    '#4 · Sofia Brunner confirmed 3300 · 2026-12-18 10:00',
  ])
  expect(within(row('total')).getByLabelText('Value in force')).toHaveTextContent('3300typed by David Frei')
  expect(row('total')).toHaveTextContent('confirmed by Sofia Brunner')
  expect(summary()).toHaveTextContent('The settlement proposal needs a person: The lines of an invoice do not add up to its total.')
  expect(row('invoice_date')).toHaveTextContent('confirmed by Sofia Brunner')
  expect(summary()).toHaveTextContent('2 of 4 fields reviewed: 1 confirmed, 1 corrected')
  expect(summary()).toHaveTextContent('score 45, handler_review')
  // the next review names the four reviews that this page shows: the server refuses an older page
  fireEvent.click(await within(row('repair_company')).findByRole('button', { name: 'Confirm' }))
  await waitFor(() => expect(posts()).toHaveLength(1))
  expect(posts()[0][1]).toMatchObject({ field: 'repair_company', seen: 4 })
})

test.each([
  [422, "type an amount as 3250.50 or 3'250.50", "type an amount as 3250.50 or 3'250.50"],
  [409, 'the claim has a newer review: load it again', 'the claim has a newer review: load it again'],
  [422, [{ msg: 'String should have at most 500 characters' }], 'The review was not saved.'],
])('a refusal of the server (%i) shows in the row, and the typed text stays', async (status, detail, shown) => {
  server(CAN_EDIT, () => Response.json({ detail }, { status }))
  await show()
  correct('total', '3.250,50')
  expect(await within(row('total')).findByRole('alert')).toHaveTextContent(shown)
  expect(within(row('total')).getByLabelText('Right value of total')).toHaveValue('3.250,50')
  expect(within(row('total')).queryByLabelText('Value in force')).toBeNull()
  expect(summary()).toHaveTextContent('0 of 4 fields reviewed')
  // an older page (409) gets one action: load the claim again, with the review that it did not show
  const again = within(row('total')).queryByRole('button', { name: 'Load the claim again' })
  expect(again !== null).toBe(status === 409)
  if (again) fireEvent.click(again)
  if (again) expect(await within(row('total')).findByLabelText('Value in force')).toHaveTextContent('3250.5')
})

test('no answer of the server: the page says so and saves nothing', async () => {
  server(CAN_EDIT, () => {
    throw new Error('network')
  })
  await show()
  fireEvent.click(within(row('total')).getByRole('button', { name: 'Confirm' }))
  expect(await within(row('total')).findByRole('alert')).toHaveTextContent('The server did not answer.')
  expect(summary()).toHaveTextContent('0 of 4 fields reviewed')
})

test('a claim that cannot be reviewed is read only, with the reason', async () => {
  server({ editable: false, why_not: 'the claim is decided: its fields cannot change', open: [] })
  render(<Page start={claim([review(1, 'total', 3250.5)], { status: 'paid' })} />)
  expect(await screen.findByText(/Read only: the claim is decided/)).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Confirm' })).toBeNull()
  expect(screen.queryByRole('button', { name: 'Correct' })).toBeNull()
  expect(within(row('total')).getByLabelText('Value in force')).toHaveTextContent('3250.5')
})

test('while a review is on its way, a second click sends nothing', async () => {
  let answer: (r: Response) => void = () => {}
  const fetchMock = vi.fn((_url: string, init?: RequestInit) => (init?.method === 'POST' ? new Promise<Response>((r) => (answer = r)) : Promise.resolve(Response.json(CAN_EDIT))))
  vi.stubGlobal('fetch', fetchMock)
  await show()
  fireEvent.click(within(row('total')).getByRole('button', { name: 'Confirm' }))
  await waitFor(() => expect(within(row('invoice_date')).getByRole('button', { name: 'Confirm' })).toBeDisabled())
  fireEvent.click(within(row('invoice_date')).getByRole('button', { name: 'Confirm' }))
  answer(Response.json(claim()))
  await waitFor(() => expect(within(row('invoice_date')).getByRole('button', { name: 'Confirm' })).toBeEnabled())
  expect(fetchMock.mock.calls.filter(([, init]) => init?.method === 'POST')).toHaveLength(1)
})

test('the preview shows the document: a PDF at the page of the picked field, a photo as an image', async () => {
  server()
  await show()
  const pdf = screen.getByTitle('repair-invoice.pdf, page 1')
  expect(pdf).toHaveAttribute('src', '/claims/CL-1/documents/D-1/file#page=1&navpanes=0')
  fireEvent.click(within(row('total')).getByRole('button', { name: 'Show page 2' }))
  expect(screen.getByTitle('repair-invoice.pdf, page 2')).toHaveAttribute('src', '/claims/CL-1/documents/D-1/file#page=2&navpanes=0')
  expect(screen.getByAltText('photo.jpg')).toHaveAttribute('src', '/claims/CL-1/documents/D-2/file')
})

test('a document of one page has no page button', async () => {
  server()
  render(<Page start={claim([], { documents: [{ ...docs[0], pages: 1 }] })} />)
  expect(await screen.findByTitle('repair-invoice.pdf, page 1')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: /Show page/ })).toBeNull()
})
