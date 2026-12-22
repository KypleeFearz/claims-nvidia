import logging
import os
import threading
import uuid
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import AsyncExitStack, asynccontextmanager, contextmanager
from io import BytesIO
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, Header, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, PlainTextResponse, StreamingResponse
from pydantic import BaseModel, Field
from pypdf import PdfReader
from starlette.types import Receive, Scope, Send

from app.agent import Agent, get_agent
from app.agent.handover import hand_over_on_request
from app.agent.phrases import TO_A_SPECIALIST, wants_person
from app.agent.sandbox_panel import SandboxView, clean, policy_view
from app.bench import router as bench_router
from app.checks.history import profile
from app.demo import router as demo_router
from app.docintel.reader import get_reader
from app.field_review import BadReview, ReviewView, Unknown, review_field
from app.field_review import view as review_view
from app.handler import AUTHORITY, HANDLERS, BadDecision, decide
from app.investigation import NotAllowed, add_note, set_task
from app.lifecycle import IllegalMove
from app.metrics import router as metrics_router
from app.models import Claim, ClaimStatus, Customer, Document, Message, Policy
from app.numbers import router as numbers_router
from app.payment import ExportRecord, export_record
from app.store import Store
from app.stream import event_stream
from app.third_parties import (
    ask_expert,
    close_recovery,
    expert_report,
    open_recovery,
)
from app.tools import build_gateway
from app.tools.gateway import Gateway
from app.views import ClaimRow, CustomerView, claim_row, customer_view

MAX_UPLOAD = 10 * 1024 * 1024
# magic bytes -> extension; the client file name and content type are never trusted
MAGIC = {b"%PDF-": ".pdf", b"\x89PNG\r\n\x1a\n": ".png", b"\xff\xd8\xff": ".jpg"}
MEDIA_TYPES = {".pdf": "application/pdf", ".png": "image/png", ".jpg": "image/jpeg"}


class NewClaim(BaseModel):
    customer_id: str


class NewMessage(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


class ClaimPolicy(BaseModel):
    policy_number: str


class TaskChange(BaseModel):
    by: str
    done: bool
    note: str = Field(default="", max_length=2000)


class NewNote(BaseModel):
    by: str
    text: str = Field(max_length=2000)


class AskExpert(BaseModel):
    by: str
    question: str = Field(max_length=2000)


class NewExpertReport(BaseModel):
    by: str
    expert: str = Field(max_length=200)
    finding: str = Field(max_length=2000)
    amount: float | None = Field(default=None, ge=0, le=10_000_000)


class NewRecovery(BaseModel):
    by: str
    party: str = Field(max_length=200)
    reason: str = Field(max_length=2000)


class RecoveryResult(BaseModel):
    by: str
    result: str
    amount: float | None = Field(default=None, ge=0, le=10_000_000)
    reason: str = Field(default="", max_length=2000)


class NewFieldReview(BaseModel):
    by: str
    document_id: str
    field: str
    action: Literal["confirm", "correct"]
    value: str | None = Field(default=None, max_length=500)  # the typed text
    reason: str = Field(default="", max_length=500)
    seen: int = Field(ge=0)  # the number of reviews of the claim that the page showed


class NewDecision(BaseModel):
    action: str
    by: str
    reason: str = Field(default="", max_length=2000)
    amount: float | None = Field(default=None, ge=0, le=10_000_000)
    customer_reason: str = Field(default="", max_length=1000)
    seen: int | None = Field(default=None, ge=0)  # field reviews that the page showed


async def mcp_endpoint(scope: Scope, receive: Receive, send: Send) -> None:
    """`/mcp/<token>`: the tool gateway for the sandbox of a claim. It exists in
    `sandbox` mode only; in the other modes every path under it is a 404."""
    server = scope["app"].state.mcp
    if server is None:
        await PlainTextResponse("not found", 404)(scope, receive, send)
    else:
        await server(scope, receive, send)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    store = Store()  # reads CLAIMS_DB at startup
    reader = get_reader()  # unknown CLAIMS_READER stops the startup
    uploads = Path(os.environ.get("CLAIMS_UPLOADS", "uploads"))
    gateway = build_gateway(store, reader, uploads)
    app.state.agent = get_agent(gateway)  # CLAIMS_MODE: local, nim or sandbox
    app.state.uploads = uploads
    app.state.reader = reader  # the reader bench calls it too (issue #82)
    app.state.store = store
    app.state.gateway = gateway
    app.state.locks = {}
    app.state.mcp = None
    async with AsyncExitStack() as stack:
        if os.environ.get("CLAIMS_MODE") == "sandbox":
            from app.tools.mcp_server import McpServer, RedactToken

            # the path of a sandbox request holds its token: not in the access log
            logging.getLogger("uvicorn.access").addFilter(RedactToken())
            app.state.mcp = McpServer(gateway)
            await stack.enter_async_context(app.state.mcp.run())
        yield


def create_app() -> FastAPI:
    app = FastAPI(title="claims", lifespan=lifespan)

    def store(request: Request) -> Store:
        s: Store = request.app.state.store
        return s

    def claim_or_404(request: Request, claim_id: str) -> Claim:
        claim = store(request).get_claim(claim_id)
        if claim is None:
            raise HTTPException(404, "unknown claim")
        return claim

    @contextmanager
    def claim_lock(request: Request, claim_id: str) -> Iterator[None]:
        """One turn at a time per claim: a message, an upload or a policy change.

        ponytail: one lock per claim id, never freed (a few bytes per claim).
        ponytail: in `nim` mode a turn holds the lock for its model calls, at most 12
        of up to 60 s (a timeout), so worst case minutes for that claim only; one
        demo visitor types one message at a time. Other claims run in the thread
        pool. Take the model call out of the lock if one claim ever has two writers.
        """
        locks: dict[str, threading.Lock] = request.app.state.locks
        with locks.setdefault(claim_id, threading.Lock()):
            yield

    def say(request: Request, claim_id: str, replies: list[str]) -> list[Message]:
        """Each answer for the customer is stored and shown in the pipeline."""
        out = []
        for reply in replies:
            store(request).append_event(
                claim_id, "agent", "message", reply[:80], outputs={"text": reply}
            )
            out.append(store(request).add_message(claim_id, "agent", reply))
        return out

    def run_agent(
        request: Request, claim_id: str, text: str | None, document_id: str | None
    ) -> list[Message]:
        """The agent answers."""
        agent: Agent = request.app.state.agent
        return say(request, claim_id, agent.handle(claim_id, text, document_id))

    @app.get("/health")
    def health() -> dict[str, str | None]:
        mode = os.environ.get("CLAIMS_MODE", "local")
        model = os.environ.get("AGENT_MODEL") or None
        return {
            "status": "ok",
            "mode": mode,
            "agent_model": model if mode != "local" else None,
        }

    @app.get("/customers")
    def customers(request: Request) -> list[Customer]:
        return store(request).get_customers()

    @app.get("/customers/{customer_id}/claims")
    def customer_claims(customer_id: str, request: Request) -> list[CustomerView]:
        """The claims of one customer, newest first, as customer views (issue #107):
        a customer finds his claim again after he closed the page. A claim with no
        policy yet is not shown."""
        if customer_id not in {c.id for c in store(request).get_customers()}:
            raise HTTPException(404, "unknown customer")
        mine = [
            c
            for c in store(request).list_claims()
            if c.customer.id == customer_id and c.policy is not None
        ]
        return [customer_view(c) for c in reversed(mine)]

    @app.post("/claims", status_code=201)
    def create_claim(body: NewClaim, request: Request) -> CustomerView:
        claim = store(request).create_claim(body.customer_id)
        if claim is None:
            raise HTTPException(404, "unknown customer")
        return customer_view(claim)

    @app.get("/claims")
    def list_claims(request: Request) -> list[ClaimRow]:
        """The list for a handler. The customer panel never calls it."""
        return [claim_row(c) for c in store(request).list_claims()]

    @app.get("/handlers")
    def handlers() -> list[str]:
        return HANDLERS

    @app.get("/handlers/authority")
    def handlers_authority() -> dict[str, int]:
        """What each handler approves alone, in CHF (issue #105)."""
        return AUTHORITY

    @app.post("/claims/{claim_id}/decisions")
    def post_decision(claim_id: str, body: NewDecision, request: Request) -> Claim:
        """A handler decides (issue #84). The customer panel never calls it."""
        with claim_lock(request, claim_id):
            try:
                return decide(
                    store(request),
                    claim_id,
                    body.action,
                    body.by,
                    body.reason,
                    body.amount,
                    body.customer_reason,
                    body.seen,
                )
            except KeyError:
                raise HTTPException(404, "unknown claim") from None
            except BadDecision as e:
                raise HTTPException(422, str(e)) from None
            except IllegalMove as e:
                raise HTTPException(409, str(e)) from None

    @app.get("/claims/{claim_id}")
    def get_claim(claim_id: str, request: Request) -> Claim:
        """The pipeline view: everything. The customer panel never calls it."""
        return claim_or_404(request, claim_id)

    def investigate(
        request: Request, claim_id: str, by: str, change: Callable[[], Claim]
    ) -> Claim:
        """One change of an investigation case, by a known handler (issue #92)."""
        if by not in HANDLERS:
            raise HTTPException(422, "unknown handler")
        with claim_lock(request, claim_id):
            try:
                return change()
            except KeyError:
                raise HTTPException(404, "unknown claim") from None
            except LookupError:
                raise HTTPException(404, "unknown task") from None
            except NotAllowed as e:
                raise HTTPException(409, str(e)) from None
            except ValueError as e:
                raise HTTPException(422, str(e)) from None

    @app.post("/claims/{claim_id}/experts")
    def post_expert(claim_id: str, body: AskExpert, request: Request) -> Claim:
        s = store(request)
        return investigate(
            request,
            claim_id,
            body.by,
            lambda: ask_expert(s, claim_id, body.by, body.question),
        )

    @app.post("/claims/{claim_id}/experts/{request_id}/report")
    def post_expert_report(
        claim_id: str, request_id: str, body: NewExpertReport, request: Request
    ) -> Claim:
        """The report of an expert. A mock: in the demo a handler types it."""
        s = store(request)
        return investigate(
            request,
            claim_id,
            body.by,
            lambda: expert_report(
                s, claim_id, request_id, body.by, body.expert, body.finding, body.amount
            ),
        )

    @app.post("/claims/{claim_id}/recovery")
    def post_recovery(claim_id: str, body: NewRecovery, request: Request) -> Claim:
        s = store(request)
        return investigate(
            request,
            claim_id,
            body.by,
            lambda: open_recovery(s, claim_id, body.by, body.party, body.reason),
        )

    @app.post("/claims/{claim_id}/recovery/result")
    def post_recovery_result(
        claim_id: str, body: RecoveryResult, request: Request
    ) -> Claim:
        s = store(request)
        return investigate(
            request,
            claim_id,
            body.by,
            lambda: close_recovery(
                s, claim_id, body.by, body.result, body.amount, body.reason
            ),
        )

    @app.post("/claims/{claim_id}/investigation/tasks/{task_id}")
    def post_task(
        claim_id: str, task_id: str, body: TaskChange, request: Request
    ) -> Claim:
        s = store(request)
        return investigate(
            request,
            claim_id,
            body.by,
            lambda: set_task(s, claim_id, task_id, body.done, body.by, body.note),
        )

    @app.post("/claims/{claim_id}/investigation/notes")
    def post_note(claim_id: str, body: NewNote, request: Request) -> Claim:
        if not body.text.strip():
            raise HTTPException(422, "empty note")
        s = store(request)
        return investigate(
            request,
            claim_id,
            body.by,
            lambda: add_note(s, claim_id, body.by, body.text),
        )

    @app.get("/claims/{claim_id}/review")
    def get_review(claim_id: str, request: Request) -> ReviewView:
        """Can a handler review the fields now, and which ones still need a person
        (issue #28). The customer panel never calls it."""
        return review_view(claim_or_404(request, claim_id))

    @app.post("/claims/{claim_id}/review")
    def post_review(claim_id: str, body: NewFieldReview, request: Request) -> Claim:
        """A handler confirms or corrects one field; the checks and the routing run
        again (issue #28). Nothing is paid, approved or refused here."""
        with claim_lock(request, claim_id):
            try:
                s, uploads = store(request), request.app.state.uploads
                return review_field(s, uploads, claim_id, **body.model_dump())
            except Unknown as e:
                raise HTTPException(404, str(e)) from None
            except BadReview as e:
                raise HTTPException(422, str(e)) from None
            except NotAllowed as e:
                raise HTTPException(409, str(e)) from None

    @app.get("/claims/{claim_id}/export")
    def claim_export(claim_id: str, request: Request) -> ExportRecord:
        """What the mock claims system received for a paid claim (issue #94)."""
        claim = claim_or_404(request, claim_id)
        if claim.payment is None:
            raise HTTPException(404, "the claim is not paid")
        return export_record(claim)

    @app.get("/claims/{claim_id}/history")
    def claim_history(claim_id: str, request: Request) -> dict[str, Any]:
        """The earlier claims of the customer and the persons linked to him, for the
        handler desk (issue #90). The customer panel never calls it."""
        return profile(claim_or_404(request, claim_id).customer.id)

    @app.get("/claims/{claim_id}/customer")
    def get_customer_view(claim_id: str, request: Request) -> CustomerView:
        return customer_view(claim_or_404(request, claim_id))

    @app.get("/claims/{claim_id}/policies")
    def claim_policies(claim_id: str, request: Request) -> list[Policy]:
        claim = claim_or_404(request, claim_id)
        gateway: Gateway = request.app.state.gateway
        out = gateway.call(
            claim_id, "get_customer_policies", {"customer_id": claim.customer.id}
        )
        return [Policy.model_validate(p) for p in out["policies"]]

    @app.put("/claims/{claim_id}/policy")
    def set_policy(claim_id: str, body: ClaimPolicy, request: Request) -> CustomerView:
        claim_or_404(request, claim_id)
        with claim_lock(request, claim_id):
            claim = store(request).set_claim_policy(claim_id, body.policy_number)
            if claim is None:
                raise HTTPException(404, "policy not found for this customer")
            if not store(request).get_messages(claim_id):
                run_agent(request, claim_id, None, None)  # the greeting
                claim = claim_or_404(request, claim_id)
            return customer_view(claim)

    @app.get("/claims/{claim_id}/messages")
    def get_messages(claim_id: str, request: Request) -> list[Message]:
        claim_or_404(request, claim_id)
        return store(request).get_messages(claim_id)

    @app.post("/claims/{claim_id}/messages")
    def post_message(
        claim_id: str, body: NewMessage, request: Request
    ) -> list[Message]:
        with claim_lock(request, claim_id):
            if claim_or_404(request, claim_id).policy is None:
                raise HTTPException(409, "pick a policy first")
            text = body.text.strip()
            if not text:
                raise HTTPException(422, "empty message")
            store(request).add_message(claim_id, "customer", text)
            claim = claim_or_404(request, claim_id)
            if claim.status == ClaimStatus.open and wants_person(text):
                # a way to a person at any time (issue #98): trusted code, no model
                hand_over_on_request(store(request), claim_id)
                agent = request.app.state.agent
                if hasattr(agent, "release"):
                    agent.release(claim_id)
                return say(request, claim_id, [TO_A_SPECIALIST])
            return run_agent(request, claim_id, text, None)

    @app.post("/claims/{claim_id}/documents", status_code=201)
    def upload_document(claim_id: str, request: Request, file: UploadFile) -> Document:
        claim_or_404(request, claim_id)
        data = file.file.read(MAX_UPLOAD + 1)
        if len(data) > MAX_UPLOAD:
            raise HTTPException(413, "file larger than 10 MB")
        ext = next((e for m, e in MAGIC.items() if data.startswith(m)), None)
        if ext is None:
            raise HTTPException(415, "only PDF, PNG and JPEG files are accepted")
        pages = 1
        if ext == ".pdf":
            try:
                pages = max(1, len(PdfReader(BytesIO(data)).pages))
            except Exception:
                raise HTTPException(415, "the PDF cannot be read") from None
        doc_id = f"D-{uuid.uuid4().hex[:8]}"
        doc = Document(
            id=doc_id,
            file=f"{claim_id}/{doc_id}{ext}",
            pages=pages,
            file_metadata={"original_name": (file.filename or "")[:200]},
        )
        with claim_lock(request, claim_id):
            claim = claim_or_404(request, claim_id)
            if claim.agent_state == "closed":
                if claim.status != ClaimStatus.waiting_customer:
                    raise HTTPException(409, "the claim is closed")
                store(request).reopen(claim_id, "customer")  # the missing document
            path: Path = request.app.state.uploads / doc.file
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            store(request).save_document(claim_id, doc)
            name = doc.file_metadata["original_name"] or "a file"
            store(request).add_message(claim_id, "customer", f"Uploaded {name}")
            run_agent(request, claim_id, None, doc.id)
            found = store(request).find_document(doc.id)
            return found[1] if found else doc

    @app.get("/claims/{claim_id}/documents/{document_id}/file")
    def document_file(
        claim_id: str, document_id: str, request: Request
    ) -> FileResponse:
        """The stored file, for the pipeline panel. The path comes from the stored
        document of this claim (its id and extension), never from the request."""
        doc = next(
            (
                d
                for d in claim_or_404(request, claim_id).documents
                if d.id == document_id
            ),
            None,
        )
        path: Path = request.app.state.uploads / doc.file if doc else Path()
        if doc is None or not path.is_file():
            raise HTTPException(404, "unknown document")
        return FileResponse(
            path,
            media_type=MEDIA_TYPES[path.suffix],
            headers={"X-Content-Type-Options": "nosniff"},
        )

    @app.get("/claims/{claim_id}/sandbox")
    def sandbox_view(claim_id: str, request: Request) -> SandboxView:
        """The sandbox of a claim and its policy, for the pipeline panel only. The
        token in the path is cut to 6 characters."""
        claim_or_404(request, claim_id)
        record = store(request).get_sandbox(claim_id)
        if record is None:
            raise HTTPException(404, "this claim has no sandbox")
        made = [
            e
            for e in store(request).events_since(claim_id, 0)
            if e.actor == "sandbox" and e.stage == "created" and e.duration is not None
        ]
        try:
            return policy_view(
                record,
                round(made[-1].duration * 1000) if made and made[-1].duration else None,
            )
        except OSError:
            raise HTTPException(
                404, "the policy file of this sandbox is gone"
            ) from None

    @app.post("/claims/{claim_id}/sandbox/probe")
    def sandbox_probe(claim_id: str, request: Request) -> dict[str, Any]:
        """Runs the confinement test in the sandbox of the claim. It takes no input:
        the script is a constant of the backend."""
        claim_or_404(request, claim_id)
        if store(request).get_sandbox(claim_id) is None:
            raise HTTPException(404, "this claim has no sandbox")
        from app.agent.sandbox import SandboxAgent, SandboxNotRunning, ShellError

        agent = request.app.state.agent
        assert isinstance(agent, SandboxAgent)  # a record exists only in sandbox mode
        with claim_lock(request, claim_id):
            try:
                return agent.probe(claim_id)
            except SandboxNotRunning:
                raise HTTPException(409, "the sandbox is not running") from None
            except ShellError as e:
                raise HTTPException(502, clean(e)) from None

    @app.get("/claims/{claim_id}/events")
    def events(
        claim_id: str,
        request: Request,
        after: int | None = Query(None, ge=0),
        last_event_id: int | None = Header(None, ge=0),
    ) -> StreamingResponse:
        claim_or_404(request, claim_id)
        start = after if after is not None else last_event_id or 0
        return StreamingResponse(
            event_stream(store(request), claim_id, start, request.is_disconnected),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    app.include_router(demo_router)
    app.include_router(bench_router)
    app.include_router(numbers_router)
    app.include_router(metrics_router)
    app.mount("/mcp", mcp_endpoint)
    return app


app = create_app()
