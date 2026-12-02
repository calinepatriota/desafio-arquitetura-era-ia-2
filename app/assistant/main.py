import json
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Header, HTTPException
from opentelemetry.trace import SpanKind

from . import cache, db, guard, hr, knowledge, llm, retrieval, telemetry
from .prompt import build_messages
from .schemas import AskRequest, AskResponse, DocumentRequest

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")


@asynccontextmanager
async def lifespan(_: FastAPI):
    telemetry.setup()
    db.init()
    knowledge.seed()
    yield


app = FastAPI(title="Vereda RH - assistente", lifespan=lifespan)


def require_tenant(tenant_id: str | None) -> str:
    if not tenant_id:
        raise HTTPException(status_code=401, detail="tenant não identificado")
    return tenant_id


def require_hr(role: str | None) -> None:
    if role != "hr":
        raise HTTPException(status_code=403, detail="apenas o RH da empresa pode gerenciar documentos")


def parse_model_output(text: str) -> tuple[str, list[str]]:
    try:
        data = json.loads(text)
        return str(data["answer"]), [str(s) for s in data.get("sources", [])]
    except (ValueError, KeyError, TypeError):
        return text, []


@app.get("/health")
def health():
    return {"status": "ok"}


SAFE_ANSWER = "Não encontrei essa informação nos documentos da sua empresa."


@app.post("/ask", response_model=AskResponse)
def ask(body: AskRequest,
        x_tenant_id: str | None = Header(default=None),
        x_employee_id: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    question = body.question
    tracer = telemetry.tracer

    # Pergunta sobre a situação do próprio colaborador: o contexto leva os dados dele do hr-fake, então a
    # resposta depende da pessoa e do momento. Ela não é lida nem gravada nos caches (ADR 0001).
    personal = bool(x_employee_id) and hr.is_personal(question)

    with tracer.start_as_current_span("ask", kind=SpanKind.SERVER) as span:
        span.set_attribute("app.tenant_id", tenant_id)
        span.set_attribute("app.employee_id", x_employee_id or "")
        span.set_attribute("app.personal", personal)
        telemetry.set_content(span, "app.question", question)

        def finish(response: dict, origin: str) -> dict:
            span.set_attribute("app.origin", origin)
            telemetry.set_content(span, "app.answer", response["answer"])
            return {**response, "origin": origin}

        if not personal:
            with tracer.start_as_current_span("cache.exact.lookup") as step:
                cached = cache.get_exact(tenant_id, question)
                step.set_attribute("app.cache.hit", cached is not None)
            if cached is not None:
                return finish(cached, "exact_cache")

        embedding = llm.embed([question])[0]

        if not personal:
            with tracer.start_as_current_span("cache.semantic.lookup") as step:
                semantic = cache.get_semantic(tenant_id, embedding)
                step.set_attribute("app.cache.hit", semantic is not None)
                if semantic is not None:
                    step.set_attribute("app.cache.similarity", semantic[1])
            if semantic is not None:
                return finish(semantic[0], "semantic_cache")
        else:
            span.set_attribute("app.cache.skipped", "personal")

        employee = None
        if personal:
            with tracer.start_as_current_span("hr.get_employee") as step:
                employee = hr.get_employee(tenant_id, x_employee_id)
                step.set_attribute("app.hr.found", employee is not None)

        with tracer.start_as_current_span("retrieval.search") as step:
            chunks = retrieval.search(tenant_id, embedding)
            step.set_attribute("app.retrieval.chunks", len(chunks))
            step.set_attribute("app.retrieval.doc_ids", sorted({c["doc_id"] for c in chunks}))

        with tracer.start_as_current_span("context.build") as step:
            messages, removed = build_messages(tenant_id, question, chunks, employee)
            step.set_attribute("app.guard.removed_lines", removed)

        text, usage = llm.chat(messages)
        answer, cited = parse_model_output(text)

        titles = {c["doc_id"]: c["title"] for c in chunks}
        sources = [{"document_id": doc_id, "title": titles[doc_id]} for doc_id in dict.fromkeys(cited)
                   if doc_id in titles]
        response = {"answer": answer, "sources": sources}

        # Última barreira antes do colaborador: resposta que pede credencial não sai (ADR 0004).
        blocked = guard.unsafe_answer(answer)
        span.set_attribute("app.guard.blocked_answer", blocked)
        if blocked:
            response = {"answer": SAFE_ANSWER, "sources": []}

        if not personal and not blocked:
            with tracer.start_as_current_span("cache.store"):
                cache.put_exact(tenant_id, question, response)
                cache.put_semantic(tenant_id, question, embedding, response)

        return finish(response, "model")


@app.get("/admin/documents")
def list_documents(x_tenant_id: str | None = Header(default=None), x_role: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    require_hr(x_role)
    return knowledge.list_documents(tenant_id)


@app.post("/admin/documents")
def publish_document(body: DocumentRequest,
                     x_tenant_id: str | None = Header(default=None),
                     x_role: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    require_hr(x_role)
    # Quem publica na base escreve, na prática, no prompt de todo mundo (ADR 0004).
    findings = guard.inspect(f"{body.title}\n{body.content}")
    if findings:
        raise HTTPException(status_code=422, detail={
            "message": "documento recusado: contém conteúdo que não pode chegar ao assistente "
                       "(conteúdo oculto, instrução dirigida ao assistente ou pedido de credencial)",
            "findings": findings,
        })
    knowledge.upsert_document(tenant_id, body.doc_id, body.title, body.content)
    return {"doc_id": body.doc_id, "reindex": knowledge.reindex(tenant_id)}


@app.delete("/admin/documents/{doc_id}")
def revoke_document(doc_id: str,
                    x_tenant_id: str | None = Header(default=None),
                    x_role: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    require_hr(x_role)
    if not knowledge.delete_document(tenant_id, doc_id):
        raise HTTPException(status_code=404, detail="documento não encontrado")
    return {"doc_id": doc_id, "reindex": knowledge.reindex(tenant_id)}
