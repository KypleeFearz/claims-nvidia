import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, expect, test, vi } from 'vitest'
import HandlerDesk from './HandlerDesk'

afterEach(() => vi.unstubAllGlobals())

const row = (claim_id: string, status: string, more: object = {}) => ({
  claim_id,
  customer: 'Marco Bianchi',
  policy_number: 'HH-2024-0933',
  type: 'property',
  claimed_amount: 3200,
  status,
  outcome: 'handler_review',
  score: 0,
  reasons: ['Claimed amount CHF 3,200.00 is above the straight-through limit of CHF 2,000.'],
  opened_at: '2026-11-16T08:00:00Z',
  ...more,
})
const rows = [
  row('CL-open', 'open', { outcome: null, reasons: [] }),
  row('CL-review', 'in_review'),
  row('CL-done', 'validated', { outcome: 'straight_through', customer: 'Anna Keller' }),
  row('CL-siu', 'in_investigation', { outcome: 'investigation', score: 130, customer: 'Lukas Meier' }),
  row('CL-wait', 'waiting_customer'),
]
const full = (status: string, decisions: object[] = []) => ({
  id: 'CL-review',
  customer: { id: 'C-1002', name: 'Marco Bianchi' },
  policy: { number: 'HH-2024-0933', line_of_business: 'Household' },
  type: 'property',
  description: 'Water damage in the kitchen',
  incident_date: '2026-09-14',
  claimed_amount: 3200,
  cause: 'water',
  status,
  outcome: 'handler_review',
  score: 0,
  outcome_reasons: ['Claimed amount CHF 3,200.00 is above the straight-through limit of CHF 2,000.'],
  signals: [],
  documents: [
    {
      id: 'D-1',
      file: 'CL-review/D-1.pdf',
      document_type: 'repair_invoice',
      fields: [{ name: 'total', value: 3200, source: { page: 1, snippet: 'CHF 3,200.00' } }],
      file_metadata: { original_name: 'repair-invoice.pdf' },
    },
  ],
  fraud_report: null,
  notice: [
    { key: 'water_source', question: 'Where did the water come from: a pipe, an appliance, the roof?', why: 'A slow leak and water from outside can be excluded.', answer: 'A pipe under the sink.' },
    { key: 'water_noticed', question: 'When did you first see the damage?', why: 'A late notice can make the damage larger.', answer: null },
  ],
  proposal: {
    wording: 'General conditions Household, edition 2024',
    payable: 3000,
    needs_person: [],
    lines: [
      { label: 'Documented loss', amount: 3200, reason: 'Total of the repair invoice.', article: 'Art. 5.1: The insurer pays the cost of the repair.', sources: [{ document_id: 'D-1', page: 1, snippet: 'CHF 3,200.00' }] },
      { label: 'Deductible', amount: -200, reason: 'Deductible of the policy: 200.00.', article: 'Art. 8.1: The deductible.', sources: [] },
    ],
  },
  decisions,
})
const messages = [
  { role: 'agent', text: 'What happened?', time: '2026-11-16T08:00:01Z' },
  { role: 'customer', text: 'Water damage in the kitchen.', time: '2026-11-16T08:00:05Z' },
]

type Call = [string, RequestInit | undefined]
const stub = (decision: (body: { action: string }) => Response = () => Response.json(full('approved'))) => {
  let status = 'in_review'
  const fetchMock = vi.fn((url: string, init?: RequestInit) => {
    if (url === '/claims') return Promise.resolve(Response.json(rows))
    if (url === '/handlers') return Promise.resolve(Response.json(['Sofia Brunner', 'David Frei']))
    if (url === '/claims/CL-review/messages') return Promise.resolve(Response.json(messages))
    if (url === '/claims/CL-review/history')
      return Promise.resolve(
        Response.json({
          person: { name: 'Marco Bianchi', account: 'MOCK-ACCT-1002', phone: '+41 00 000 10 02', address: 'Via Nassa 18, 6900 Lugano' },
          earlier_claims: [{ id: 'H-2025-0618', date: '2025-02-11', line: 'Household', cause: 'breakage', amount: 380, result: 'paid', provider: 'Vetro Ticino SA' }],
          links: [
            {
              person: 'X-9001',
              name: 'Reto Vogel',
              shared: ['account', 'phone'],
              claims: [{ id: 'H-2025-1120', date: '2025-09-19', line: 'Travel', cause: 'cancellation', amount: 4100, result: 'fraud', provider: null }],
            },
          ],
        }),
      )
    if (url === '/claims/CL-review/decisions' && init?.method === 'POST') {
      const res = decision(JSON.parse(init.body as string) as { action: string })
      if (res.ok) status = 'approved'
      return Promise.resolve(res)
    }
    if (url === '/claims/CL-review') return Promise.resolve(Response.json(full(status)))
    return Promise.resolve(new Response('', { status: 404 }))
  })
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}
const open = async () => {
  fireEvent.click(await screen.findByRole('button', { name: /CL-review/ }))
  return screen.findByRole('region', { name: 'Case' })
}

test('the queue shows the claims that wait for a person, investigations first, and All shows every claim', async () => {
  stub()
  render(<HandlerDesk />)
  const queue = screen.getByRole('region', { name: 'Queue' })
  await within(queue).findByRole('button', { name: /CL-review/ })
  const ids = () => within(queue).getAllByRole('button', { name: /^CL-/ }).map((b) => b.querySelector('.mono')?.textContent)
  expect(ids()).toEqual(['CL-siu', 'CL-review', 'CL-wait'])
  expect(within(queue).getByRole('button', { name: /CL-siu/ })).toHaveTextContent('Lukas Meier')
  expect(within(queue).getByRole('button', { name: /CL-siu/ })).toHaveTextContent('in investigation')
  fireEvent.click(within(queue).getByRole('checkbox', { name: 'Show every claim' }))
  expect(ids()).toEqual(['CL-siu', 'CL-review', 'CL-wait', 'CL-open', 'CL-done'])
})

test('the case page shows the facts, why the claim is here, the fields with their source and the conversation', async () => {
  stub()
  render(<HandlerDesk />)
  const page = await open()
  expect(within(page).getByRole('heading', { level: 2 })).toHaveTextContent('CL-review')
  expect(page).toHaveTextContent('Marco Bianchi')
  expect(page).toHaveTextContent('HH-2024-0933')
  expect(page).toHaveTextContent('Water damage in the kitchen')
  expect(page).toHaveTextContent('2026-09-14')
  expect(page).toHaveTextContent('CHF 3,200.00')
  expect(within(page).getByLabelText('Outcome')).toHaveTextContent('above the straight-through limit')
  expect(within(page).getByLabelText('Extracted data')).toHaveTextContent('page 1 · “CHF 3,200.00”')
  expect(within(page).getByLabelText('Conversation')).toHaveTextContent('Water damage in the kitchen.')
  // the first notice: each question with why the insurer asks it, and the answer or its absence
  const notice = within(page).getByLabelText('First notice')
  expect(notice).toHaveTextContent('Where did the water come from: a pipe, an appliance, the roof? A slow leak and water from outside can be excluded.')
  expect(notice).toHaveTextContent('A pipe under the sink.')
  expect(within(notice).getByText('not answered')).toHaveClass('pill-warn')
  // the proposal: each line with its article and its source, and the amount ready in the form
  const proposal = within(page).getByLabelText('Settlement proposal')
  expect(proposal).toHaveTextContent('CHF 3,000.00')
  expect(proposal).toHaveTextContent('the contract alone')
  expect(within(proposal).getByRole('row', { name: /^Documented loss/ })).toHaveTextContent('repair-invoice.pdf · page 1')
  expect(within(proposal).getByRole('row', { name: /^Deductible/ })).toHaveTextContent('-200.00')
  expect(within(proposal).getByRole('row', { name: /^Deductible/ })).toHaveTextContent('Art. 8.1')
  expect(within(page).getByRole('spinbutton', { name: 'Amount to approve' })).toHaveValue(3000)
  // the handler never sends the case to itself: a claim in review cannot be cleared
  expect(within(page).queryByRole('button', { name: 'Conclude: not confirmed' })).toBeNull()
  expect(within(page).getByRole('button', { name: 'Send to investigation' })).toBeInTheDocument()
})

test('Approve sends the decision with the handler and the reason, then shows the new status and the history', async () => {
  const fetchMock = stub(() => Response.json(full('approved', [{ action: 'approve', by: 'David Frei', reason: 'Fits.', amount: 3000, time: '2026-11-16T09:00:00Z' }])))
  render(<HandlerDesk />)
  const page = await open()
  fireEvent.change(within(page).getByRole('combobox', { name: 'Handler' }), { target: { value: 'David Frei' } })
  fireEvent.change(within(page).getByRole('textbox', { name: 'Reason, or text for the customer' }), { target: { value: 'Fits.' } })
  fireEvent.click(within(page).getByRole('button', { name: 'Approve' }))
  await waitFor(() => expect(within(page).getByLabelText('Decisions')).toHaveTextContent('approve · CHF 3,000.00 · David Frei · Fits.'))
  const post = (fetchMock.mock.calls as Call[]).find(([u, i]) => u === '/claims/CL-review/decisions' && i?.method === 'POST')![1]!
  expect(JSON.parse(post.body as string)).toEqual({ action: 'approve', by: 'David Frei', reason: 'Fits.', amount: 3000 })
  expect(within(page).getByRole('heading', { level: 2 })).toHaveTextContent('approved')
  // decided: no action left
  expect(within(page).queryByRole('button', { name: 'Approve' })).toBeNull()
  expect(within(page).queryByRole('button', { name: 'Refuse' })).toBeNull()
})

test('a decision that the server does not take shows its reason and changes nothing', async () => {
  stub(() => Response.json({ detail: 'a written reason is required' }, { status: 422 }))
  render(<HandlerDesk />)
  const page = await open()
  fireEvent.click(within(page).getByRole('button', { name: 'Refuse' }))
  expect(await within(page).findByText('a written reason is required')).toBeInTheDocument()
  expect(within(page).getByRole('heading', { level: 2 })).toHaveTextContent('in review')
  expect(within(page).getByRole('button', { name: 'Refuse' })).toBeEnabled()
})

test('no claim picked: the case panel says what to do', async () => {
  stub()
  render(<HandlerDesk />)
  expect(await screen.findByText('Pick a claim in the queue.')).toBeInTheDocument()
})

test('the case page shows the earlier claims of the customer and the persons linked to him', async () => {
  stub()
  render(<HandlerDesk />)
  const page = await open()
  const section = await within(page).findByLabelText('History and links')
  expect(section).toHaveTextContent('Payout account MOCK-ACCT-1002')
  expect(within(section).getByLabelText('Earlier claims')).toHaveTextContent('H-2025-0618 · 2025-02-11 · Household, breakage · CHF 380.00')
  const link = within(section).getByLabelText('Link to Reto Vogel')
  expect(link).toHaveTextContent('same account, phone')
  expect(link).toHaveTextContent('H-2025-1120')
  expect(within(link).getByText('fraud')).toHaveClass('pill-bad')
})

test('a claim in investigation shows its plan: a task is ticked with a note, a note goes in the log, and the handler concludes', async () => {
  const task = (done: boolean) => ({ id: 'T1', text: 'Check who owns the payout account, before any payment.', codes: ['R008'], done, by: done ? 'Sofia Brunner' : null, note: done ? 'Joint account.' : '' })
  const siu = (done: boolean, notes: object[] = []) => ({ ...full('in_investigation'), investigation: { tasks: [task(done)], notes, conclusion: null } })
  const calls: Call[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string, init?: RequestInit) => {
      calls.push([url, init])
      if (url === '/claims') return Promise.resolve(Response.json(rows))
      if (url === '/handlers') return Promise.resolve(Response.json(['Sofia Brunner', 'David Frei']))
      if (url === '/claims/CL-review/investigation/tasks/T1') return Promise.resolve(Response.json(siu(true)))
      if (url === '/claims/CL-review/investigation/notes') return Promise.resolve(Response.json(siu(true, [{ by: 'Sofia Brunner', text: 'Bank letter in the file.', time: '2026-11-16T09:00:00Z' }])))
      if (url === '/claims/CL-review') return Promise.resolve(Response.json(siu(false)))
      if (url.endsWith('/history')) return Promise.resolve(new Response('', { status: 404 }))
      return Promise.resolve(Response.json([]))
    }),
  )
  render(<HandlerDesk />)
  const page = await open()
  const section = await within(page).findByLabelText('Investigation')
  expect(section).toHaveTextContent('1 of 1 tasks to do')
  // in investigation the investigator concludes: no approval, no refusal
  expect(within(page).queryByRole('button', { name: 'Approve' })).toBeNull()
  expect(within(page).queryByRole('button', { name: 'Refuse' })).toBeNull()
  expect(within(page).getByRole('button', { name: 'Conclude: not confirmed' })).toBeInTheDocument()
  expect(within(page).getByRole('button', { name: 'Conclude: fraud confirmed' })).toBeInTheDocument()

  fireEvent.change(within(section).getByRole('textbox', { name: 'Note for T1' }), { target: { value: 'Joint account.' } })
  fireEvent.click(within(section).getByRole('checkbox', { name: /^T1: Check who owns the payout account/ }))
  await waitFor(() => expect(section).toHaveTextContent('Every task is done'))
  expect(section).toHaveTextContent('Sofia Brunner: Joint account.')
  const sent = calls.find(([u]) => u === '/claims/CL-review/investigation/tasks/T1')![1]!
  expect(JSON.parse(sent.body as string)).toEqual({ by: 'Sofia Brunner', done: true, note: 'Joint account.' })

  fireEvent.change(within(section).getByRole('textbox', { name: 'New note' }), { target: { value: 'Bank letter in the file.' } })
  fireEvent.click(within(section).getByRole('button', { name: 'Add the note' }))
  expect(await within(section).findByLabelText('Evidence log')).toHaveTextContent('Sofia Brunner: Bank letter in the file.')
})

test('after the conclusion the case is read-only and says how the investigation ended', async () => {
  const done = {
    ...full('in_review'),
    investigation: {
      tasks: [{ id: 'T1', text: 'Check who owns the payout account, before any payment.', codes: ['R008'], done: true, by: 'David Frei', note: 'Joint account.' }],
      notes: [],
      conclusion: { result: 'not_confirmed', by: 'David Frei', text: 'A family link.', time: '2026-11-16T10:00:00Z' },
    },
  }
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string) =>
      Promise.resolve(url.endsWith('/history') ? new Response('', { status: 404 }) : Response.json(url === '/claims' ? rows : url === '/handlers' ? ['Sofia Brunner'] : url === '/claims/CL-review' ? done : [])),
    ),
  )
  render(<HandlerDesk />)
  const page = await open()
  const section = await within(page).findByLabelText('Investigation')
  expect(within(section).getByText('not confirmed')).toHaveClass('pill-ok')
  expect(section).toHaveTextContent('David Frei: A family link.')
  expect(within(section).getByRole('checkbox', { name: /^T1/ })).toBeDisabled()
  expect(within(section).queryByRole('textbox', { name: 'New note' })).toBeNull()
  // back with the handler: he decides
  expect(within(page).getByRole('button', { name: 'Approve' })).toBeInTheDocument()
})

test('a paid claim shows the reserve, the payment and the link to the exported record', async () => {
  const paid = { ...full('paid'), reserve: 0, payment: { amount: 3000, account: 'MOCK-ACCT-1002', reference: 'PAY-CL-review', time: '2026-11-16T09:00:00Z' } }
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string) =>
      Promise.resolve(url.endsWith('/history') ? new Response('', { status: 404 }) : Response.json(url === '/claims' ? rows : url === '/handlers' ? ['Sofia Brunner'] : url === '/claims/CL-review' ? paid : [])),
    ),
  )
  render(<HandlerDesk />)
  const page = await open()
  const section = await within(page).findByLabelText('Reserve and payment')
  expect(section).toHaveTextContent('CHF 0.00')
  expect(section).toHaveTextContent('CHF 3,000.00 · 2026-11-16 09:00')
  expect(section).toHaveTextContent('MOCK-ACCT-1002')
  expect(section).toHaveTextContent('PAY-CL-review')
  expect(within(section).getByRole('link', { name: 'Exported record (JSON)' })).toHaveAttribute('href', '/claims/CL-review/export')
  expect(within(page).getByRole('heading', { level: 2 })).toHaveTextContent('paid')
  expect(within(page).queryByRole('button', { name: 'Approve' })).toBeNull() // paid is the end
})

test('the handler asks an expert, the report comes back, and its amount goes into the decision form', async () => {
  const request = (report: object | null) => ({ id: 'E1', kind: 'loss adjuster', question: 'Is the cost right?', asked_by: 'Sofia Brunner', report })
  const withReport = { ...full('in_review'), experts: [request({ expert: 'Atelier Expertise', finding: 'Fair cost: CHF 2,700.', amount: 2700 })] }
  const calls: Call[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string, init?: RequestInit) => {
      calls.push([url, init])
      if (url === '/claims') return Promise.resolve(Response.json(rows))
      if (url === '/handlers') return Promise.resolve(Response.json(['Sofia Brunner']))
      if (url === '/claims/CL-review/experts') return Promise.resolve(Response.json({ ...full('in_review'), experts: [request(null)] }))
      if (url === '/claims/CL-review/experts/E1/report') return Promise.resolve(Response.json(withReport))
      if (url === '/claims/CL-review') return Promise.resolve(Response.json(full('in_review')))
      if (url.endsWith('/history')) return Promise.resolve(new Response('', { status: 404 }))
      return Promise.resolve(Response.json([]))
    }),
  )
  render(<HandlerDesk />)
  const page = await open()
  const section = await within(page).findByLabelText('Expert')
  fireEvent.change(within(section).getByRole('textbox', { name: 'Question for the expert' }), { target: { value: 'Is the cost right?' } })
  fireEvent.click(within(section).getByRole('button', { name: 'Ask an expert' }))
  const card = await within(section).findByLabelText('Request E1')
  expect(card).toHaveTextContent('waits for the report')
  expect(card).toHaveTextContent('loss adjuster · Sofia Brunner asked: Is the cost right?')
  expect(JSON.parse(calls.find(([u]) => u === '/claims/CL-review/experts')![1]!.body as string)).toEqual({ by: 'Sofia Brunner', question: 'Is the cost right?' })

  fireEvent.change(within(card).getByRole('textbox', { name: 'Name of the expert' }), { target: { value: 'Atelier Expertise' } })
  fireEvent.change(within(card).getByRole('textbox', { name: 'Finding of the expert' }), { target: { value: 'Fair cost: CHF 2,700.' } })
  fireEvent.change(within(card).getByRole('spinbutton', { name: 'Amount assessed' }), { target: { value: '2700' } })
  fireEvent.click(within(card).getByRole('button', { name: 'Save the report' }))
  await waitFor(() => expect(within(section).getByLabelText('Request E1')).toHaveTextContent('report received'))
  expect(JSON.parse(calls.find(([u]) => u === '/claims/CL-review/experts/E1/report')![1]!.body as string)).toEqual({
    by: 'Sofia Brunner',
    expert: 'Atelier Expertise',
    finding: 'Fair cost: CHF 2,700.',
    amount: 2700,
  })
  fireEvent.click(within(section).getByRole('button', { name: 'Use CHF 2,700.00 in the decision' }))
  expect(within(page).getByRole('spinbutton', { name: 'Amount to approve' })).toHaveValue(2700)
})

test('a recovery is opened with the liable party, then closed as recovered', async () => {
  const recovery = (status: string, more: object = {}) => ({ party: 'Neighbour, flat 3B', reason: 'His pipe.', opened_by: 'Sofia Brunner', status, amount: null, recovered: null, closed_by: null, close_reason: '', ...more })
  const paid = { ...full('paid'), payment: { amount: 3000, account: 'MOCK-ACCT-1002', reference: 'PAY-CL-review', time: '2026-11-16T09:00:00Z' } }
  const calls: Call[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string, init?: RequestInit) => {
      calls.push([url, init])
      if (url === '/claims') return Promise.resolve(Response.json(rows))
      if (url === '/handlers') return Promise.resolve(Response.json(['Sofia Brunner']))
      if (url === '/claims/CL-review/recovery') return Promise.resolve(Response.json({ ...paid, recovery: recovery('open', { amount: 3000 }) }))
      if (url === '/claims/CL-review/recovery/result') return Promise.resolve(Response.json({ ...paid, recovery: recovery('recovered', { amount: 3000, recovered: 2500, closed_by: 'Sofia Brunner' }) }))
      if (url === '/claims/CL-review') return Promise.resolve(Response.json(paid))
      if (url.endsWith('/history')) return Promise.resolve(new Response('', { status: 404 }))
      return Promise.resolve(Response.json([]))
    }),
  )
  render(<HandlerDesk />)
  const page = await open()
  const section = await within(page).findByLabelText('Recovery')
  fireEvent.change(within(section).getByRole('textbox', { name: 'Liable party' }), { target: { value: 'Neighbour, flat 3B' } })
  fireEvent.change(within(section).getByRole('textbox', { name: 'Why this party is liable' }), { target: { value: 'His pipe.' } })
  fireEvent.click(within(section).getByRole('button', { name: 'Open a recovery' }))
  await waitFor(() => expect(section).toHaveTextContent('To ask back: CHF 3,000.00'))
  expect(JSON.parse(calls.find(([u]) => u === '/claims/CL-review/recovery')![1]!.body as string)).toEqual({ by: 'Sofia Brunner', party: 'Neighbour, flat 3B', reason: 'His pipe.' })
  fireEvent.change(within(section).getByRole('spinbutton', { name: 'Amount recovered' }), { target: { value: '2500' } })
  fireEvent.click(within(section).getByRole('button', { name: 'Recovered' }))
  await waitFor(() => expect(section).toHaveTextContent('recovered: CHF 2,500.00'))
  expect(JSON.parse(calls.find(([u]) => u === '/claims/CL-review/recovery/result')![1]!.body as string)).toEqual({ by: 'Sofia Brunner', result: 'recovered', amount: 2500 })
  expect(within(section).queryByRole('button', { name: 'Recovered' })).toBeNull()
})

test('a claim that waits for a second approval says so, shows the limits and has two actions', async () => {
  const waits = { ...full('waiting_approval', [{ action: 'propose', by: 'David Frei', reason: 'above the limit', amount: 3000, time: '2026-11-16T09:00:00Z' }]) }
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string) => {
      if (url === '/claims') return Promise.resolve(Response.json([row('CL-review', 'waiting_approval'), row('CL-siu', 'in_investigation')]))
      if (url === '/handlers') return Promise.resolve(Response.json(['Sofia Brunner', 'David Frei']))
      if (url === '/handlers/authority') return Promise.resolve(Response.json({ 'Sofia Brunner': 20000, 'David Frei': 2500 }))
      if (url === '/claims/CL-review') return Promise.resolve(Response.json(waits))
      if (url.endsWith('/history')) return Promise.resolve(new Response('', { status: 404 }))
      return Promise.resolve(Response.json([]))
    }),
  )
  render(<HandlerDesk />)
  // a second approval comes first in the queue
  const queue = screen.getByRole('region', { name: 'Queue' })
  await within(queue).findByRole('button', { name: /CL-review/ })
  expect(within(queue).getAllByRole('button', { name: /^CL-/ }).map((b) => b.querySelector('.mono')?.textContent)).toEqual(['CL-review', 'CL-siu'])
  const page = await open()
  expect(await within(page).findByText('A second handler must approve CHF 3,000.00: it is above the limit of the first one.')).toBeInTheDocument()
  expect(await within(page).findByRole('option', { name: 'David Frei (approves alone up to CHF 2,500.00)' })).toBeInTheDocument()
  expect(within(page).getByRole('button', { name: 'Approve' })).toBeInTheDocument()
  expect(within(page).getByRole('button', { name: 'Return to review' })).toBeInTheDocument()
  expect(within(page).queryByRole('button', { name: 'Refuse' })).toBeNull()
  expect(within(page).queryByRole('button', { name: 'Ask the customer' })).toBeNull()
})

test('a refusal is sent with the reason for the customer, then a second handler confirms it', async () => {
  const proposed = full('waiting_approval', [
    { action: 'propose_refusal', by: 'David Frei', reason: 'Exclusion 4.2.', customer_reason: 'The policy does not cover this cause.', amount: null, time: '2026-11-17T09:00:00Z' },
  ])
  let state: object = full('in_review')
  const calls: Call[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string, init?: RequestInit) => {
      calls.push([url, init])
      if (url === '/claims') return Promise.resolve(Response.json(rows))
      if (url === '/handlers') return Promise.resolve(Response.json(['Sofia Brunner', 'David Frei']))
      if (url === '/claims/CL-review/decisions') {
        state = proposed
        return Promise.resolve(Response.json(proposed))
      }
      if (url === '/claims/CL-review') return Promise.resolve(Response.json(state))
      if (url.endsWith('/history')) return Promise.resolve(new Response('', { status: 404 }))
      return Promise.resolve(Response.json([]))
    }),
  )
  render(<HandlerDesk />)
  const page = await open()
  fireEvent.change(within(page).getByRole('textbox', { name: 'Reason, or text for the customer' }), { target: { value: 'Exclusion 4.2.' } })
  fireEvent.change(within(page).getByRole('textbox', { name: 'Reason for the customer' }), { target: { value: 'The policy does not cover this cause.' } })
  fireEvent.click(within(page).getByRole('button', { name: 'Refuse' }))
  expect(await within(page).findByText(/A second handler must confirm the refusal\. David Frei wrote: Exclusion 4\.2\./)).toBeInTheDocument()
  const sent = calls.find(([u]) => u === '/claims/CL-review/decisions')![1]!
  expect(JSON.parse(sent.body as string)).toEqual({ action: 'refuse', by: 'Sofia Brunner', reason: 'Exclusion 4.2.', customer_reason: 'The policy does not cover this cause.' })
  // the claim waits: the second handler confirms the refusal or returns it; he does not approve an amount
  expect(within(page).getByRole('button', { name: 'Confirm the refusal' })).toBeInTheDocument()
  expect(within(page).getByRole('button', { name: 'Return to review' })).toBeInTheDocument()
  expect(within(page).queryByRole('button', { name: 'Approve' })).toBeNull()
  expect(within(page).queryByRole('textbox', { name: 'Reason for the customer' })).toBeNull()
})

test('a decided claim still shows the report of the expert, with no button for a decision', async () => {
  const paid = {
    ...full('paid'),
    experts: [{ id: 'E1', kind: 'loss adjuster', question: 'Is the cost right?', asked_by: 'Sofia Brunner', report: { expert: 'Atelier Expertise', finding: 'Fair cost: CHF 2,700.', amount: 2700 } }],
  }
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string) =>
      Promise.resolve(url.endsWith('/history') ? new Response('', { status: 404 }) : Response.json(url === '/claims' ? rows : url === '/handlers' ? ['Sofia Brunner'] : url === '/claims/CL-review' ? paid : [])),
    ),
  )
  render(<HandlerDesk />)
  const page = await open()
  const card = await within(page).findByLabelText('Request E1')
  expect(card).toHaveTextContent('Atelier Expertise: Fair cost: CHF 2,700.')
  expect(within(page).queryByRole('button', { name: /Use CHF/ })).toBeNull()
  expect(within(page).queryByRole('button', { name: 'Ask an expert' })).toBeNull()
})

// The duplicate information (issue #30): the default stub answers 404 for it.
const src = (document_id: string, snippet: string) => ({ document_id, page: 1, snippet, box: null })
const field = (name: string, value: unknown, confidence: number, id: string, snippet: string) => ({ name, value, confidence, source: src(id, snippet) })
const finding = {
  level: 'potential',
  method: 'invoice',
  reason: "Same invoice number 'GR-26-3305' and same issuer, but another total.",
  differs: ['total'],
  earlier: { claim_id: 'REF-2026-0104', name: 'rechnung-praxis.pdf', same_customer: false, file_kept: false },
  fields: [field('invoice_number', 'GR-26-3305', 1.0, 'D-1', 'GR-26-3305'), field('total', 264.5, 1.0, 'D-1', 'CHF 264.50')],
  earlier_fields: [field('invoice_number', 'GR-26-3305', 0.9, 'RD-0104-1', 'Rechnung Nr. GR-26-3305'), field('total', 364.5, 0.5, 'RD-0104-1', 'CHF 364.50')],
}
const dupAnswer = (status: string, more: object = {}) => ({ status, notes: [], reference: 5, low_confidence: 0.8, documents: [], ...more })
const NO_FILE = '3 of 5 earlier documents have no file: only their fields were compared.'
// a checked answer: one document of the claim with these findings, and the note of the view on what it could not compare
const oneDocument = (findings: object[]) =>
  dupAnswer('checked', { notes: [NO_FILE], documents: [{ document_id: 'D-1', name: 'arztrechnung.pdf', document_type: 'medical_invoice', notes: [], findings }] })
const withDuplicates = (answer: object) => {
  const mock = stub()
  const other = mock.getMockImplementation()!
  mock.mockImplementation((url, init) => (url === '/claims/CL-review/duplicates' ? Promise.resolve(Response.json(answer)) : other(url, init)))
  return mock
}

test('duplicates: when the feature is off the page shows no section, and the desk does not ask again', async () => {
  const mock = withDuplicates(dupAnswer('off', { reference: 0 }))
  const asked = (path: string) => mock.mock.calls.filter(([url]) => url === path).length
  render(<HandlerDesk />)
  const page = await open()
  // the history and the duplicates are asked for together: when the history is on the page, the answer "off" is in too
  await within(page).findByLabelText('History and links')
  expect(asked('/claims/CL-review/duplicates')).toBe(1)
  expect(within(page).queryByLabelText('Documents seen in earlier claims')).toBeNull()
  // the answer was "off": the next case is opened (its history is asked for) with no request for duplicates
  fireEvent.click(screen.getByRole('button', { name: /CL-wait/ }))
  await waitFor(() => expect(asked('/claims/CL-wait/history')).toBe(1))
  expect(asked('/claims/CL-wait/duplicates')).toBe(0)
})

test('duplicates: a match shows what matches, what differs and what is uncertain, and says it is not a proof of fraud', async () => {
  withDuplicates(oneDocument([finding]))
  render(<HandlerDesk />)
  const page = await open()
  const section = await within(page).findByLabelText('Documents seen in earlier claims')
  expect(section).toHaveTextContent('not a proof of fraud')
  expect(section).not.toHaveTextContent('partly checked')
  // what the comparison covered: how many earlier documents, and what it could not compare
  expect(section).toHaveTextContent('Compared with 5 documents of the mock reference history.')
  expect(section).toHaveTextContent(NO_FILE)
  const card = within(section).getByLabelText('Matches of arztrechnung.pdf')
  for (const text of ['possible same invoice', 'REF-2026-0104', 'another customer', 'file not kept: fields only', finding.reason, 'differs: total'])
    expect(card).toHaveTextContent(text)
  expect(card).not.toHaveTextContent('No match')
  // each value under its own heading: this document first, the earlier document second
  expect(within(card).getAllByRole('columnheader').map((h) => h.textContent)).toEqual(['Field', 'This document', 'Earlier document'])
  const [, mine, earlier] = within(card).getByRole('cell', { name: 'total' }).closest('tr')!.children
  expect(mine).toHaveTextContent('264.5 · confidence 1 · page 1 · “CHF 264.50”')
  expect(earlier).toHaveTextContent('364.5 · confidence 0.5 · page 1 · “CHF 364.50”')
  expect(earlier).toHaveTextContent('uncertain')
  expect(within(card).getAllByText('uncertain')).toHaveLength(1)
  expect(within(card).getByText('possible same invoice')).toHaveClass('pill-attention')
  expect(within(card).getByText('possible same invoice')).not.toHaveClass('pill-bad')
})

test('duplicates: weak evidence and the same file each keep their own label, and nothing looks like a verdict', async () => {
  const weak = { ...finding, level: 'insufficient', differs: [], fields: finding.fields.slice(0, 1) } // no total was read in this document
  const sameFile = { ...finding, level: 'exact', method: 'file', reason: 'The two files are identical (SHA-256 0123456789ab).', differs: [], fields: [], earlier_fields: [] }
  sameFile.earlier = { ...finding.earlier, same_customer: true, file_kept: true }
  withDuplicates(oneDocument([weak, sameFile]))
  render(<HandlerDesk />)
  const section = await within(await open()).findByLabelText('Documents seen in earlier claims')
  // weak evidence is not shown as a possible match
  expect(within(section).getByText('same number, not enough evidence')).toHaveClass('pill-idle')
  expect(within(section).queryByText('possible same invoice')).toBeNull()
  const [, mine, earlier] = within(section).getByRole('cell', { name: 'total' }).closest('tr')!.children
  expect([mine.textContent, earlier.textContent?.slice(0, 5)]).toEqual(['not read', '364.5'])
  // the same file is a fact for a person: the same mark as a possible match, never the mark of a bad result
  const file = within(section).getByText('same file')
  expect(file).toHaveClass('pill-attention')
  expect(section.querySelector('.pill-bad')).toBeNull()
  expect(file.parentElement).toHaveTextContent('REF-2026-0104 · rechnung-praxis.pdf · the same customer')
  expect(file.parentElement).not.toHaveTextContent('file not kept')
  expect(section).toHaveTextContent('not a proof of fraud')
})

test('duplicates: a partial check says which comparison did not run, keeps its findings and never reads as no duplicate', async () => {
  const gap = 'The stored file could not be read: no file comparison.'
  const document = (name: string, notes: string[], findings: object[]) => ({ document_id: name, name, document_type: 'repair_invoice', notes, findings })
  withDuplicates(dupAnswer('partial', { documents: [document('gap.pdf', [gap], []), document('whole.pdf', [], []), document('gap-and-match.pdf', [gap], [finding])] }))
  render(<HandlerDesk />)
  const section = await within(await open()).findByLabelText('Documents seen in earlier claims')
  expect(within(section).getByText('partly checked')).toHaveClass('pill-warn')
  expect(section).toHaveTextContent('Some comparisons did not run')
  const [gapOnly, whole, both] = ['gap.pdf', 'whole.pdf', 'gap-and-match.pdf'].map((name) => within(section).getByLabelText(`Matches of ${name}`))
  expect(gapOnly).toHaveTextContent(`not fully compared${gap}No match in the comparisons that ran.`)
  expect(gapOnly).not.toHaveTextContent('reference history')
  // a document with no gap keeps the full sentence, and a finding stays next to a gap
  expect(whole).not.toHaveTextContent('not fully compared')
  expect(whole).toHaveTextContent('No match in the reference history. This is not a proof that the document is new.')
  expect(both).toHaveTextContent('not fully compared')
  expect(both).toHaveTextContent('possible same invoice')
  expect(both).not.toHaveTextContent('No match')
})

test('duplicates: an unavailable check says not checked, never no match', async () => {
  withDuplicates(dupAnswer('unavailable', { reference: 0, notes: ['The reference history could not be read.'] }))
  render(<HandlerDesk />)
  const section = await within(await open()).findByLabelText('Documents seen in earlier claims')
  expect(section).toHaveTextContent('not checked')
  expect(section).toHaveTextContent('The reference history could not be read.')
  expect(section).toHaveTextContent('This does not mean that there is no duplicate.')
  expect(section).not.toHaveTextContent('No match')
  expect(section).not.toHaveTextContent('Compared with')
})

test('duplicates: a failed request says that the information did not load, never no match', async () => {
  stub()
  render(<HandlerDesk />)
  const section = await within(await open()).findByLabelText('Documents seen in earlier claims')
  expect(section).toHaveTextContent('The duplicate information did not load.')
  expect(section).not.toHaveTextContent('No match')
})

test.each([{ documents: [] }, { status: 'checked' }, { status: 'clean', documents: [] }])('duplicates: an answer with an unknown shape is shown as not loaded: %j', async (answer) => {
  withDuplicates(answer)
  render(<HandlerDesk />)
  const section = await within(await open()).findByLabelText('Documents seen in earlier claims')
  expect(section).toHaveTextContent('The duplicate information did not load. This does not mean that there is no duplicate.')
  expect(section).not.toHaveTextContent('No match')
  expect(section).not.toHaveTextContent('Compared with')
})
