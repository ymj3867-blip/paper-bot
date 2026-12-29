import pytest
import ai_book
import learn
import wall


@pytest.fixture(autouse=True)
def skip_learning(request, monkeypatch):
    """매매 규칙 시험은 수백 일을 하루씩 돌리므로 학습 자료 읽기를 생략합니다. AI는 test_learn, test_ai_book에서 따로 시험합니다."""
    if request.module.__name__ == "test_bot":
        monkeypatch.setattr(learn, "load", lambda *a: None)
        monkeypatch.setattr(ai_book, "load", lambda *a: None)


@pytest.fixture(autouse=True)
def no_network(request, monkeypatch):
    """시험 중에는 재무제표를 인터넷에서 받지 않습니다."""
    if request.module.__name__ != "test_wall":
        monkeypatch.setattr(wall.step, "__defaults__", (lambda *a: None,))
