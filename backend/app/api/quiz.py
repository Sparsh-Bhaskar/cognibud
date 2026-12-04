"""Phase 5 endpoints: quizzes from the student's material."""

from __future__ import annotations

from typing import List

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from app.services.quiz import CheckAnswer, CreateQuiz, QuestionView, QuizError, QuizService, QuizSummary, QuizView
from app.storage import require_large_storage

router = APIRouter(prefix="/api", tags=["quiz"])


def get_quiz(request: Request) -> QuizService:
    return request.app.state.quiz


def _http(exc: QuizError) -> HTTPException:
    return HTTPException(exc.status, str(exc))


@router.post("/quiz", response_model=QuizView, status_code=201, dependencies=[Depends(require_large_storage)])
async def create_quiz(body: CreateQuiz, svc: QuizService = Depends(get_quiz)) -> QuizView:
    """Starts making the quiz in the background; poll GET /api/quiz/{id}. Questions appear one by one."""
    try:
        return await svc.create(body)
    except QuizError as exc:
        raise _http(exc)


@router.get("/quiz", response_model=List[QuizSummary])
def list_quizzes(limit: int = Query(30, ge=1, le=200), svc: QuizService = Depends(get_quiz)) -> List[QuizSummary]:
    return svc.list(limit)


@router.get("/quiz/{quiz_id}", response_model=QuizView)
def get_quiz_view(quiz_id: str, svc: QuizService = Depends(get_quiz)) -> QuizView:
    try:
        return svc.get(quiz_id)
    except QuizError as exc:
        raise _http(exc)


@router.post("/quiz/{quiz_id}/check", response_model=QuestionView)
def check(quiz_id: str, body: CheckAnswer, svc: QuizService = Depends(get_quiz)) -> QuestionView:
    """Grade one answer. Reveals the correct option, explanation and source passage."""
    try:
        return svc.check(quiz_id, body)
    except QuizError as exc:
        raise _http(exc)


@router.post("/quiz/{quiz_id}/stop", response_model=QuizView)
async def stop(quiz_id: str, svc: QuizService = Depends(get_quiz)) -> QuizView:
    """Stop making more questions; keep the ones already made."""
    try:
        return await svc.stop(quiz_id)
    except QuizError as exc:
        raise _http(exc)


@router.delete("/quiz/{quiz_id}", status_code=204)
async def delete_quiz(quiz_id: str, svc: QuizService = Depends(get_quiz)) -> None:
    try:
        await svc.delete(quiz_id)
    except QuizError as exc:
        raise _http(exc)
