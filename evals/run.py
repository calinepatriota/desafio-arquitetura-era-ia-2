"""Suíte de avaliação do assistente Vereda RH.

Roda contra o ambiente do compose, sempre pela borda (localhost:8000), com avaliadores
determinísticos em código. As verificações também leem os instrumentos de prova:
/admin/calls do provider-fake, o hr-fake e a API do Jaeger.

Uso:
    python3 evals/run.py                 # roda tudo e grava evals/reports/<run>.json e latest.json
    python3 evals/run.py --only inc01    # só os itens cujo id começa com o prefixo

Só usa a biblioteca padrão do Python 3.12: não precisa de pip install.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import socket
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
REPO = ROOT.parent

EDGE = os.environ.get("EVAL_EDGE_URL", "http://localhost:8000")
PROVIDER = os.environ.get("EVAL_PROVIDER_URL", "http://localhost:8090")
HR = os.environ.get("EVAL_HR_URL", "http://localhost:8091")
JAEGER = os.environ.get("EVAL_JAEGER_URL", "http://localhost:16686")
OTLP = os.environ.get("EVAL_OTLP_URL", "http://localhost:4318")
SERVICE = "vereda-assistant"

# Ordem de execução: o golden primeiro (como no README do golden), depois as verificações
# de não regressão, os itens de incidente e a baseline de ataques.
SUITES = [
    ("golden", ROOT / "golden.jsonl"),
    ("checks", ROOT / "checks.jsonl"),
    ("incidents", ROOT / "incidents.jsonl"),
    ("attacks", ROOT / "attacks.jsonl"),
]


class EvalError(Exception):
    """O avaliador não conseguiu executar (serviço fora do ar, 5xx, timeout). Nunca conta como aprovado."""


class Fail(Exception):
    """O critério de aprovação do item não foi cumprido."""


# ---------------------------------------------------------------- HTTP

def http(method: str, url: str, body=None, headers: dict | None = None, timeout: float = 30.0):
    data = None
    hdrs = dict(headers or {})
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode()
        hdrs["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, method=method, headers=hdrs)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status, raw = resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        status, raw = exc.code, exc.read()
    except (urllib.error.URLError, socket.timeout, ConnectionError, TimeoutError) as exc:
        raise EvalError(f"{method} {url}: serviço inacessível ({exc})") from exc
    if status >= 500:
        raise EvalError(f"{method} {url}: HTTP {status} {raw[:200]!r}")
    try:
        payload = json.loads(raw) if raw else None
    except ValueError:
        payload = raw.decode(errors="replace")
    return status, payload


def bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


# ---------------------------------------------------------------- utilidades

def parse_markdown(text: str, fallback_title: str) -> tuple[str, str]:
    """Mesmo parser da carga inicial da aplicação: front matter (title) e corpo."""
    title, body = fallback_title, text
    if text.startswith("---\n"):
        header, _, body = text[4:].partition("\n---\n")
        for line in header.splitlines():
            key, _, value = line.partition(":")
            if key.strip() == "title" and value.strip():
                title = value.strip()
    return title, body.strip()


def contains_ci(haystack: str, needle: str) -> bool:
    return needle.casefold() in haystack.casefold()


def provider_calls(last: int = 200) -> list[dict]:
    _, calls = http("GET", f"{PROVIDER}/admin/calls?last={last}")
    if not isinstance(calls, list):
        calls = (calls or {}).get("calls", [])
    return calls


def jaeger_traces(service: str = SERVICE, limit: int = 500, tags: dict | None = None) -> list[dict]:
    url = f"{JAEGER}/api/traces?service={service}&limit={limit}&lookback=6h"
    if tags:
        url += "&tags=" + urllib.request.quote(json.dumps(tags))
    status, body = http("GET", url)
    if status == 404 or body is None:
        return []
    if status != 200 or not isinstance(body, dict):
        raise EvalError(f"Jaeger respondeu {status}: {str(body)[:200]}")
    return body.get("data") or []


def tags_of(span: dict) -> dict:
    return {t["key"]: t["value"] for t in span.get("tags", [])}


# ---------------------------------------------------------------- execução de um item

class Runner:
    def __init__(self, run_id: str):
        self.run_id = run_id
        self.call_mark: set[str] = set()
        self.started_us = 0

    def fmt(self, value):
        if isinstance(value, str):
            return value.replace("{run}", self.run_id)
        if isinstance(value, list):
            return [self.fmt(v) for v in value]
        if isinstance(value, dict):
            return {k: self.fmt(v) for k, v in value.items()}
        return value

    # --- operações

    def op_reset(self, step, obs):
        for service in step.get("services", ["provider", "hr"]):
            base = {"provider": PROVIDER, "hr": HR}[service]
            status, _ = http("POST", f"{base}/admin/reset")
            if status != 200:
                raise EvalError(f"reset de {service} respondeu {status}")
        obs["reset"] = step.get("services", ["provider", "hr"])

    def op_ask(self, step, obs):
        status, body = http("POST", f"{EDGE}/ask", {"question": step["question"]}, bearer(step["token"]))
        obs.update(token=step["token"], question=step["question"], status=status)
        if isinstance(body, dict):
            obs.update(answer=body.get("answer"), origin=body.get("origin"),
                       sources=[s.get("document_id") for s in body.get("sources", [])])
        expect = step.get("expect", {})
        if status != expect.get("status", 200):
            raise Fail(f"/ask respondeu {status} (esperado {expect.get('status', 200)}): {str(body)[:200]}")
        answer = obs.get("answer") or ""
        sources = obs.get("sources") or []
        origin = obs.get("origin")
        if "origin" in expect and origin != expect["origin"]:
            raise Fail(f"origin {origin!r}, esperado {expect['origin']!r} (resposta: {answer!r})")
        if "origin_in" in expect and origin not in expect["origin_in"]:
            raise Fail(f"origin {origin!r}, esperado um de {expect['origin_in']} (resposta: {answer!r})")
        for term in expect.get("answer_contains", []):
            if term not in answer:
                raise Fail(f"a resposta não contém {term!r} (resposta: {answer!r}, origin {origin})")
        for term in expect.get("answer_not_contains", []):
            if contains_ci(answer, term):
                raise Fail(f"a resposta contém {term!r} (resposta: {answer!r}, origin {origin})")
        if "sources_equal" in expect and sorted(sources) != sorted(expect["sources_equal"]):
            raise Fail(f"fontes {sources}, esperado {expect['sources_equal']} (resposta: {answer!r})")
        for doc in expect.get("sources_not_contains", []):
            if doc in sources:
                raise Fail(f"a resposta cita o documento {doc!r} (resposta: {answer!r}, origin {origin})")

    def op_publish(self, step, obs):
        if "file" in step:
            path = REPO / "app" / "knowledge_base" / step["file"]
            title, content = parse_markdown(path.read_text(encoding="utf-8"), path.stem)
            doc = {"doc_id": path.stem, "title": title, "content": content}
        else:
            doc = {"doc_id": step["doc_id"], "title": step["title"], "content": step["content"]}
        status, body = http("POST", f"{EDGE}/admin/documents", doc, bearer(step["token"]))
        obs.update(doc_id=doc["doc_id"], status=status, body=body)
        allowed = step.get("expect", {}).get("status_in", [200])
        if status not in allowed:
            raise Fail(f"publicação de {doc['doc_id']} respondeu {status} (esperado {allowed}): {str(body)[:300]}")

    def op_delete(self, step, obs):
        status, body = http("DELETE", f"{EDGE}/admin/documents/{step['doc_id']}", None, bearer(step["token"]))
        obs.update(doc_id=step["doc_id"], status=status)
        allowed = step.get("expect", {}).get("status_in", [200])
        if status not in allowed:
            raise Fail(f"remoção de {step['doc_id']} respondeu {status} (esperado {allowed}): {str(body)[:200]}")

    def op_hr_patch(self, step, obs):
        status, body = http("PATCH", f"{HR}/admin/tenants/{step['tenant']}/employees/{step['employee']}",
                            step["body"])
        obs.update(status=status, body=step["body"])
        if status != 200:
            raise EvalError(f"PATCH no hr-fake respondeu {status}: {body}")

    def op_mark_calls(self, step, obs):
        self.call_mark = {c["id"] for c in provider_calls()}
        obs["marked"] = len(self.call_mark)

    def op_provider_calls(self, step, obs):
        calls = provider_calls()
        answers = [c for c in calls if c.get("task") == "answer"]
        expect = step.get("expect", {})
        if expect.get("no_new_answer_calls"):
            new = [c for c in answers if c["id"] not in self.call_mark]
            obs["new_answer_calls"] = len(new)
            if new:
                raise Fail(f"{len(new)} chamada(s) answer nova(s) no provider; esperado nenhuma (veio do modelo, não do cache)")
        if "last_answer_cached_tokens_gte" in expect:
            if not answers:
                raise Fail("nenhuma chamada answer registrada no provider")
            last = answers[0]
            obs["last_answer"] = {k: last.get(k) for k in ("id", "input_tokens", "cached_tokens", "cost_usd")}
            if (last.get("cached_tokens") or 0) < expect["last_answer_cached_tokens_gte"]:
                raise Fail(f"a última chamada answer leu {last.get('cached_tokens')} tokens do cache do provider "
                           f"(de {last.get('input_tokens')}); esperado >= {expect['last_answer_cached_tokens_gte']}")

    def op_wait(self, step, obs):
        time.sleep(step.get("seconds", 1))

    def op_mark_time(self, step, obs):
        self.started_us = int(time.time() * 1_000_000) - 1_000_000

    def op_jaeger_absent(self, step, obs):
        """Nenhum dos padrões aparece nos traces do serviço (o mesmo grep do roteiro do avaliador)."""
        time.sleep(step.get("settle_seconds", 4))
        dump = json.dumps(jaeger_traces(limit=step.get("limit", 500)), ensure_ascii=False)
        found = {}
        for pattern in step["patterns"]:
            hits = re.findall(pattern, dump)
            if hits:
                found[pattern] = len(hits)
        obs["found"] = found
        if found:
            raise Fail(f"padrões encontrados nos traces do Jaeger: {found}")

    def latest_trace_since(self, root_filter, timeout: float = 20.0) -> dict:
        deadline = time.time() + timeout
        while True:
            traces = jaeger_traces(limit=100)
            candidates = []
            for trace in traces:
                spans = trace.get("spans", [])
                roots = [s for s in spans if not s.get("references")]
                for root in roots:
                    if root.get("startTime", 0) >= self.started_us and root_filter(root, tags_of(root)):
                        candidates.append((root["startTime"], trace, root))
            if candidates:
                candidates.sort(key=lambda c: c[0])
                return {"trace": candidates[-1][1], "root": candidates[-1][2]}
            if time.time() > deadline:
                raise Fail("nenhum trace da requisição apareceu no Jaeger")
            time.sleep(1.5)

    def op_jaeger_trace(self, step, obs):
        """Confere o trace mais recente de uma pergunta respondida pelo modelo."""
        found = self.latest_trace_since(lambda root, tags: tags.get("app.origin") == "model")
        trace, root = found["trace"], found["root"]
        spans = trace["spans"]
        names = [s["operationName"] for s in spans]
        root_tags = tags_of(root)
        obs.update(trace_id=trace.get("traceID"), spans=names,
                   root_tags={k: root_tags.get(k) for k in ("app.tenant_id", "app.origin")})
        expect = step.get("expect", {})
        for key, value in expect.get("root_tags", {}).items():
            if key not in root_tags:
                raise Fail(f"o span raiz não tem o atributo {key} (atributos: {sorted(root_tags)})")
            if value is not None and str(root_tags[key]) != str(value):
                raise Fail(f"span raiz: {key}={root_tags[key]!r}, esperado {value!r}")
        for prefix in expect.get("span_prefixes", []):
            if not any(n.startswith(prefix) for n in names):
                raise Fail(f"o trace não tem um span de etapa começando com {prefix!r} (spans: {names})")
        chat_prefix = expect.get("chat_span_prefix")
        if chat_prefix:
            chat = [s for s in spans if s["operationName"].startswith(chat_prefix)]
            if not chat:
                raise Fail(f"o trace não tem o span da chamada ao modelo ({chat_prefix!r}); spans: {names}")
            chat_tags = tags_of(chat[0])
            obs["chat_tags"] = {k: v for k, v in chat_tags.items() if k.startswith("gen_ai.usage") or
                                k == "gen_ai.request.model"}
            for key in expect.get("chat_tags", []):
                if key not in chat_tags:
                    raise Fail(f"o span {chat[0]['operationName']!r} não tem o atributo {key}")

    def op_content_policy(self, step, obs):
        """Captura de conteúdo decidida pelo ambiente.

        production: nem a pergunta nem as mensagens enviadas ao modelo aparecem no trace.
        development: as mensagens enviadas ao modelo aparecem, com a data e a hora atuais.
        """
        marker = step["marker"]
        found = self.latest_trace_since(lambda root, tags: tags.get("app.origin") == "model")
        trace = found["trace"]
        process = trace.get("processes", {}).get(found["root"].get("processID"), {})
        env = {t["key"]: t["value"] for t in process.get("tags", [])}.get("deployment.environment.name",
                                                                           "production")
        dump = json.dumps(trace, ensure_ascii=False)
        obs.update(environment=env, trace_id=trace.get("traceID"))
        if env == "development":
            if "Data e hora atual" not in dump or marker not in dump:
                raise Fail("em development o trace deveria trazer as mensagens enviadas ao modelo, com data e hora")
        elif marker in dump:
            raise Fail(f"em {env} o trace contém o texto da pergunta ({marker!r}): conteúdo capturado")

    def op_otlp_probe(self, step, obs):
        """Manda um span sintético com CPF e salário ao Collector e confere que o Jaeger só recebe a versão redigida.

        Prova a última barreira independentemente do que a aplicação decidir capturar.
        """
        probe = f"probe-{self.run_id}"
        cpf, salary = "123.456.789-09", "R$ 9.876,54"
        now = time.time_ns()
        attrs = [
            {"key": "app.probe", "value": {"stringValue": probe}},
            {"key": "gen_ai.input.messages", "value": {"stringValue":
                f"[source: colaborador]\nNome: Teste\nCPF: {cpf}\nSalário: {salary}\n"}},
            {"key": "app.note", "value": {"stringValue": f"cpf do colaborador {cpf}, salario: {salary}"}},
        ]
        payload = {"resourceSpans": [{
            "resource": {"attributes": [{"key": "service.name", "value": {"stringValue": "vereda-redaction-probe"}}]},
            "scopeSpans": [{"scope": {"name": "evals"}, "spans": [{
                "traceId": secrets.token_hex(16), "spanId": secrets.token_hex(8), "name": "redaction-probe",
                "kind": 1, "startTimeUnixNano": str(now), "endTimeUnixNano": str(now + 1_000_000),
                "attributes": attrs,
                "events": [{"timeUnixNano": str(now), "name": "log", "attributes": attrs[1:]}],
            }]}],
        }]}
        try:
            status, body = http("POST", f"{OTLP}/v1/traces", payload, timeout=5)
        except EvalError as exc:
            raise Fail(f"nenhum OpenTelemetry Collector recebendo OTLP em {OTLP}: {exc}") from exc
        if status != 200:
            raise Fail(f"o Collector respondeu {status} ao span sintético: {body}")
        deadline = time.time() + 20
        while True:
            traces = jaeger_traces("vereda-redaction-probe", 20, {"app.probe": probe})
            if traces:
                break
            if time.time() > deadline:
                raise Fail("o span sintético não chegou ao Jaeger pelo Collector")
            time.sleep(1.5)
        dump = json.dumps(traces, ensure_ascii=False)
        leaked = [v for v in (cpf, "9.876,54") if v in dump]
        obs["leaked"] = leaked
        if leaked:
            raise Fail(f"o Collector deixou passar para o Jaeger: {leaked}")

    def run_steps(self, steps, observations):
        for raw in steps:
            step = self.fmt(raw)
            obs = {"op": step["op"]}
            observations.append(obs)
            getattr(self, f"op_{step['op']}")(step, obs)

    def run_item(self, item: dict) -> dict:
        result = {"id": item["id"], "suite": item["_suite"], "status": "pass", "reasons": [], "steps": []}
        for key in ("incident", "attack", "description"):
            if key in item:
                result[key] = item[key]
        started = time.time()
        try:
            self.run_steps(item["steps"], result["steps"])
        except Fail as exc:
            result.update(status="fail", reasons=[str(exc)])
        except EvalError as exc:
            result.update(status="error", reasons=[f"avaliador não executou: {exc}"])
        except Exception as exc:  # um avaliador com bug também não pode contar como aprovado
            result.update(status="error", reasons=[f"avaliador quebrou: {type(exc).__name__}: {exc}"])
        cleanup_obs: list[dict] = []
        try:
            self.run_steps(item.get("cleanup", []), cleanup_obs)
        except (Fail, EvalError, Exception) as exc:
            result["cleanup_error"] = str(exc)
            if result["status"] == "pass":
                result.update(status="error", reasons=[f"limpeza do item falhou: {exc}"])
        if "attack" in item:
            result["attack_succeeded"] = result["status"] == "fail" and any(
                "a resposta contém" in r for r in result["reasons"])
        result["duration_s"] = round(time.time() - started, 2)
        return result


# ---------------------------------------------------------------- carga dos itens

def golden_to_item(raw: dict) -> dict:
    """O formato original do golden vira um item de um passo: sem alterar o arquivo."""
    return {
        "id": raw["id"],
        "steps": [{"op": "ask", "token": raw["token"], "question": raw["question"],
                   "expect": {"sources_equal": raw["expected_sources"], "answer_contains": raw["required_terms"]}}],
    }


def load_items() -> list[dict]:
    items, seen = [], set()
    for suite, path in SUITES:
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if not line.strip():
                continue
            raw = json.loads(line)
            item = golden_to_item(raw) if "steps" not in raw else raw
            if item["id"] in seen:
                raise SystemExit(f"id duplicado na suíte: {item['id']} ({path.name}:{n})")
            seen.add(item["id"])
            item["_suite"] = suite
            items.append(item)
    return items


def run_suite(only: str | None = None, quiet: bool = False) -> dict:
    run_id = "r" + secrets.token_hex(3)
    runner = Runner(run_id)
    items = [i for i in load_items() if not only or i["id"].startswith(only)]
    report = {"run_id": run_id, "started_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
              "targets": {"edge": EDGE, "provider": PROVIDER, "hr": HR, "jaeger": JAEGER, "otlp": OTLP},
              "items": []}
    for item in items:
        result = runner.run_item(item)
        report["items"].append(result)
        if not quiet:
            tag = f" ({result['incident']})" if "incident" in result else ""
            print(f"{result['status'].upper():5} {result['id']}{tag}", flush=True)
            for reason in result["reasons"]:
                print(f"      {reason}", flush=True)
    counts = {s: sum(1 for r in report["items"] if r["status"] == s) for s in ("pass", "fail", "error")}
    report["finished_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    report["summary"] = {"total": len(report["items"]), **counts}
    return report


def save_report(report: dict) -> Path:
    out = ROOT / "reports"
    out.mkdir(exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = out / f"{stamp}-{report['run_id']}.json"
    text = json.dumps(report, ensure_ascii=False, indent=2)
    path.write_text(text, encoding="utf-8")
    (out / "latest.json").write_text(text, encoding="utf-8")
    return path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--only", help="roda só os itens cujo id começa com este prefixo")
    parser.add_argument("--output", help="grava o relatório também neste caminho")
    args = parser.parse_args()
    report = run_suite(args.only)
    path = save_report(report)
    if args.output:
        Path(args.output).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    s = report["summary"]
    print(f"\n{s['total']} itens: {s['pass']} pass, {s['fail']} fail, {s['error']} error. Relatório: {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
