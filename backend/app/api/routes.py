from __future__ import annotations

import json
import logging
import queue
import threading
import traceback
from datetime import date, datetime
from collections.abc import Generator

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import StreamingResponse

from app.models import (
    AnalysisRequest,
    AnalysisResponse,
    DatasetInfo,
    DatasetListResponse,
    ReportGenerateRequest,
    ReportGenerateResponse,
    SemanticDraftRequest,
    SemanticDraftResponse,
    SemanticPublishRequest,
    SemanticPublishResponse,
)
from app.config import settings
from app.services.database_analyst_agent import DatabaseAnalystAgent
from app.services.dataset_registry import ensure_dataset_ready, get_dataset_specs
from app.services.orchestrator import AnalysisExecutionError, AnalysisOrchestrator
from app.services.report_agent import ReportAgent
from app.services.semantic_curation_service import SemanticCurationService


router = APIRouter()
logger = logging.getLogger(__name__)
analyst_agent = DatabaseAnalystAgent()
semantic_curation_service = SemanticCurationService()
report_agent = ReportAgent()
_dataset_specs = get_dataset_specs()
_orchestrators: dict[str, AnalysisOrchestrator] = {}


def _default_dataset_id() -> str:
    if settings.default_dataset_id in _dataset_specs:
        return settings.default_dataset_id
    if _dataset_specs:
        return next(iter(_dataset_specs.keys()))
    raise HTTPException(status_code=500, detail="no_dataset_available")


def _get_orchestrator(dataset_id: str) -> AnalysisOrchestrator:
    spec = _dataset_specs.get(dataset_id)
    if not spec:
        raise HTTPException(status_code=400, detail=f"unknown_dataset: {dataset_id}")

    if dataset_id not in _orchestrators:
        ensure_dataset_ready(dataset_id)
        _orchestrators[dataset_id] = AnalysisOrchestrator(
            dataset_id=dataset_id,
            database_url=spec.database_url,
            semantic_path=spec.semantic_path,
        )
    return _orchestrators[dataset_id]


def _json_default(value):
    # Make SSE serialization robust for debug payloads that may contain pydantic models or date-like objects.
    if hasattr(value, "model_dump"):
        try:
            return value.model_dump()
        except Exception:
            return str(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, set):
        return list(value)
    return str(value)


def _sse_event(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False, default=_json_default)}\n\n"


@router.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/datasets", response_model=DatasetListResponse)
def list_datasets() -> DatasetListResponse:
    datasets = [
        DatasetInfo(
            id=item.id,
            name=item.name,
            description=item.description,
            starter_questions=item.starter_questions,
        )
        for item in _dataset_specs.values()
    ]
    return DatasetListResponse(datasets=datasets, default_dataset_id=_default_dataset_id())


@router.get("/suggested-questions")
def suggested_questions(
    dataset_id: str = Query(default=_default_dataset_id()),
    last_question: str = Query(default=""),
) -> dict[str, list[str]]:
    if dataset_id not in _dataset_specs:
        raise HTTPException(status_code=400, detail=f"unknown_dataset: {dataset_id}")

    if not last_question.strip():
        return {"questions": analyst_agent.starter_questions(dataset_id)}

    return {
        "questions": analyst_agent.guided_next_questions(
            dataset_id=dataset_id,
            question=last_question,
            result=None,
        )
    }


@router.post("/semantic-curation/draft", response_model=SemanticDraftResponse)
def semantic_curation_draft(payload: SemanticDraftRequest) -> SemanticDraftResponse:
    if payload.dataset_id not in _dataset_specs:
        raise HTTPException(status_code=400, detail=f"unknown_dataset: {payload.dataset_id}")
    try:
        result = semantic_curation_service.generate_draft(
            dataset_id=payload.dataset_id,
            tables=payload.tables or None,
            max_tables=payload.max_tables,
        )
        return SemanticDraftResponse(**result)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"semantic_draft_failed: {exc}") from exc


@router.get("/semantic-curation/review-files")
def semantic_curation_review_files(
    dataset_id: str = Query(default=_default_dataset_id()),
) -> dict[str, list[str]]:
    if dataset_id not in _dataset_specs:
        raise HTTPException(status_code=400, detail=f"unknown_dataset: {dataset_id}")
    return {"files": semantic_curation_service.list_review_files(dataset_id)}


@router.post("/semantic-curation/publish", response_model=SemanticPublishResponse)
def semantic_curation_publish(payload: SemanticPublishRequest) -> SemanticPublishResponse:
    if payload.dataset_id not in _dataset_specs:
        raise HTTPException(status_code=400, detail=f"unknown_dataset: {payload.dataset_id}")
    try:
        result = semantic_curation_service.publish_review(
            dataset_id=payload.dataset_id,
            review_file=payload.review_file,
        )
        return SemanticPublishResponse(**result)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"semantic_publish_failed: {exc}") from exc


@router.post("/analyze")
def analyze(payload: AnalysisRequest):
    def event_stream() -> Generator[str, None, None]:
        event_queue: queue.Queue[str | None] = queue.Queue()

        def worker() -> None:
            try:
                dataset_id = payload.dataset_id or _default_dataset_id()
                orchestrator = _get_orchestrator(dataset_id)
                event_queue.put(_sse_event("started", {"message": "分析任务开始"}))

                def emit(event: dict):
                    event_queue.put(_sse_event("progress", event))

                response: AnalysisResponse = orchestrator.run_stream(payload.question, emit)
                event_queue.put(_sse_event("done", response.model_dump()))
            except Exception as exc:
                tb_lines = traceback.format_exc().splitlines()[-10:]
                debug_payload = {}
                if isinstance(exc, AnalysisExecutionError):
                    debug_payload = exc.debug_payload or {}
                debug_payload = {
                    **debug_payload,
                    "exception_type": exc.__class__.__name__,
                    "traceback_tail": tb_lines,
                }
                logger.exception("analysis_failed dataset=%s question=%s", payload.dataset_id, payload.question)
                event_queue.put(
                    _sse_event(
                        "error",
                        {
                            "detail": f"analysis_failed: {exc}",
                            "error_type": exc.__class__.__name__,
                            "debug": debug_payload,
                        },
                    )
                )
            finally:
                event_queue.put(None)

        threading.Thread(target=worker, daemon=True).start()

        try:
            while True:
                item = event_queue.get()
                if item is None:
                    break
                yield item
        except GeneratorExit:
            return

    return StreamingResponse(event_stream(), media_type="text/event-stream")


@router.post("/report/generate", response_model=ReportGenerateResponse)
def generate_report(payload: ReportGenerateRequest) -> ReportGenerateResponse:
    if payload.dataset_id not in _dataset_specs:
        raise HTTPException(status_code=400, detail=f"unknown_dataset: {payload.dataset_id}")
    logger.info("report_generate start dataset=%s question=%s", payload.dataset_id, payload.question)
    resp = report_agent.generate(
        question=payload.question,
        analysis=payload.analysis_result,
        analysis_history=payload.analysis_history,
    )
    logger.info(
        "report_generate done dataset=%s llm_used=%s warning=%s llm_request_id=%s",
        payload.dataset_id,
        resp.llm_used,
        resp.warning,
        resp.llm_request_id,
    )
    return resp
