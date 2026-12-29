import pytest
import learn


@pytest.fixture(autouse=True)
def skip_daily_retraining(request, monkeypatch):
    """매매 규칙 시험은 수백 일을 하루씩 돌리므로 AI 학습만 생략합니다. AI는 test_learn.py에서 따로 시험합니다."""
    if request.module.__name__ == "test_bot":
        monkeypatch.setattr(learn, "walk_forward", lambda *a: {"days": 0, "need": 0})
